"""Sarvam chat and embeddings, against replies shaped like the ones in Sarvam's documentation.

No test calls the real service: these prove our side of the contract, not Sarvam's behaviour.
"""

import json
import logging
from collections.abc import Callable
from typing import Any, Literal

import httpx
import pytest
from pydantic import BaseModel, ValidationError

from app.container import build_embedder, build_llm
from app.core.breaker import CircuitBreaker
from app.core.errors import (
    ProviderBusy,
    ProviderError,
    ProviderQuotaExhausted,
    ProviderTimeout,
    ProviderUnavailable,
)
from app.core.logging import JsonFormatter
from app.core.provider_errors import ProviderCredentialRejected, TransientProviderError
from app.core.sarvam import SarvamApi
from app.llm.base import LLMMessage
from app.llm.sarvam_client import SarvamLLMClient, strict_schema
from app.prompt import letter_output_schema, qa_output_schema
from app.rag.sarvam_embedder import SarvamEmbedder
from tests.conftest import make_settings
from tests.test_provider_schemas import SENT_TO_PROVIDER

KEY = "test-sarvam-key-123456"
SPARE = "test-sarvam-key-spare-789"
BASE_URL = "https://sarvam.test"
Reply = httpx.Response | Exception


class Answer(BaseModel):
    text: str
    kind: Literal["fact", "other"] = "other"


class Sarvam:
    """Stands in for the service: answers with the given replies in turn and keeps what it got."""

    def __init__(self, *replies: Reply | Callable[[httpx.Request], httpx.Response]) -> None:
        self._replies = list(replies)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self._replies.pop(0) if len(self._replies) > 1 else self._replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, httpx.Response) else reply(request)

    def body(self, n: int = -1) -> dict[str, Any]:
        body: dict[str, Any] = json.loads(self.requests[n].content)
        return body

    def keys(self) -> list[str]:
        """The key each request was made with."""
        return [r.headers["api-subscription-key"] for r in self.requests]

    def api(self, *keys: str, **kwargs: Any) -> SarvamApi:
        return SarvamApi(
            api_keys=keys or (KEY,),
            base_url=BASE_URL,
            timeout_seconds=5,
            transport=httpx.MockTransport(self),
            **kwargs,
        )


def chat_reply(content: str | None, finish: str = "stop") -> httpx.Response:
    message = {"role": "assistant", "content": content}
    return httpx.Response(
        200,
        json={
            "choices": [{"index": 0, "message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        },
    )


def error_reply(status: int, code: str, message: str = "no", **headers: str) -> httpx.Response:
    error = {"message": message, "code": code, "request_id": "req_1"}
    return httpx.Response(status, json={"error": error}, headers=headers)


def vector_for(text: str) -> list[float]:
    return [float(len(text)), 0.0, 1.0]


def embed_reply(request: httpx.Request) -> httpx.Response:
    texts = json.loads(request.content)["input"]
    data = [
        {"object": "embedding", "index": i, "embedding": vector_for(t)} for i, t in enumerate(texts)
    ]
    return httpx.Response(200, json={"data": data[::-1]})  # order must come from "index"


def chat(sarvam: Sarvam, *, retries: int = 2, **overrides: Any) -> SarvamLLMClient:
    values: dict[str, Any] = {"max_output_tokens": 900, "reasoning_effort": None}
    values.update(overrides)
    return SarvamLLMClient(api=sarvam.api(), model="chat-model", max_retries=retries, **values)


def ask(client: SarvamLLMClient, **kwargs: Any) -> Any:
    messages = [
        LLMMessage(role="system", content="Be brief."),
        LLMMessage(role="user", content="Hello"),
    ]
    return client.generate_structured(messages=messages, schema=Answer, temperature=0.1, **kwargs)


def embedder(sarvam: Sarvam, **overrides: Any) -> SarvamEmbedder:
    values: dict[str, Any] = {
        "dimension": 3,
        "batch_size": 2,
        "requests_per_minute": 0,
        "max_retries": 3,
        "query_max_retries": 1,
    }
    values.update(overrides)
    return SarvamEmbedder(api=sarvam.api(), model="embed-model", **values)


@pytest.fixture(autouse=True)
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waited: list[float] = []
    monkeypatch.setattr("app.core.retry.time.sleep", waited.append)
    return waited


# --- chat ---------------------------------------------------------------------------------------


def test_a_chat_request_has_the_documented_shape() -> None:
    sarvam = Sarvam(chat_reply('{"text": "Hi", "kind": "fact"}'))
    response = ask(chat(sarvam))

    assert response.parsed == Answer(text="Hi", kind="fact")
    assert (response.model, response.tokens_in, response.tokens_out) == ("chat-model", 11, 7)
    request, body = sarvam.requests[0], sarvam.body()
    assert str(request.url) == f"{BASE_URL}/v2/chat/completions"
    assert request.headers["api-subscription-key"] == KEY
    assert body["model"] == "chat-model"
    system, user = body["messages"]
    assert user == {"role": "user", "content": "Hello"}
    assert system["role"] == "system" and system["content"].startswith("Be brief.\n\n")
    assert (body["temperature"], body["max_tokens"]) == (0.1, 900)
    # Leaving the field out would mean thinking is on, so null has to be sent.
    assert "reasoning_effort" in body and body["reasoning_effort"] is None
    sent = body["response_format"]["json_schema"]
    assert (body["response_format"]["type"], sent["name"], sent["strict"]) == (
        "json_schema",
        "Answer",
        True,
    )
    # The service enforces the schema without showing it to the model, so we do.
    assert json.loads(system["content"].splitlines()[-1]) == sent["schema"]


def test_the_schema_is_shown_even_without_a_system_message() -> None:
    sarvam = Sarvam(chat_reply('{"text": "Hi"}'))
    chat(sarvam).generate_structured(
        messages=[LLMMessage(role="user", content="Hello")], schema=Answer, temperature=0
    )
    assert [m["role"] for m in sarvam.body()["messages"]] == ["system", "user"]


def test_the_stricter_schema_is_sent_and_the_reply_is_read_with_the_plain_one() -> None:
    class Limited(Answer):
        text: Literal["S1", "S2"]  # type: ignore[assignment]

    sarvam = Sarvam(chat_reply('{"text": "S9", "kind": "fact"}'))
    assert ask(chat(sarvam), constrain=Limited).parsed.text == "S9"
    sent = sarvam.body()["response_format"]["json_schema"]["schema"]
    assert sent["properties"]["text"]["enum"] == ["S1", "S2"]


def test_a_cut_off_reply_says_so_without_quoting_it() -> None:
    sarvam = Sarvam(chat_reply('{"text": "The petitioner', finish="length"))
    with pytest.raises(ProviderError) as exc:
        ask(chat(sarvam))
    assert "finish_reason=length" in str(exc.value.reason)
    assert "petitioner" not in str(exc.value.reason)
    assert len(sarvam.requests) == 1  # the same prompt would be cut off again


@pytest.mark.parametrize(
    "reply",
    [
        chat_reply(None, finish="length"),  # thinking used up the whole limit
        chat_reply(""),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json={"choices": [None]}),
        httpx.Response(200, json=["not", "an", "object"]),
        httpx.Response(200, text="<html>maintenance</html>"),
    ],
)
def test_an_unusable_reply_is_a_provider_error(reply: httpx.Response) -> None:
    with pytest.raises(ProviderError):
        ask(chat(Sarvam(reply)))


def test_a_busy_or_failing_service_is_tried_again(sleeps: list[float]) -> None:
    sarvam = Sarvam(
        error_reply(503, "server_error"),
        error_reply(429, "rate_limit_exceeded_error"),
        chat_reply('{"text": "Hi"}'),
    )
    assert ask(chat(sarvam)).parsed.text == "Hi"
    assert len(sarvam.requests) == 3


def test_a_refused_chat_call_waits_as_told_but_never_long(sleeps: list[float]) -> None:
    busy = error_reply(429, "rate_limit_exceeded_error", **{"retry-after": "4"})
    forever = error_reply(429, "rate_limit_exceeded_error", **{"retry-after": "9999"})
    assert ask(chat(Sarvam(busy, forever, chat_reply('{"text": "Hi"}')))).parsed.text == "Hi"
    assert sleeps == [4.0, 12.0]


def test_the_breaker_opens_for_outages_only() -> None:
    def client(sarvam: Sarvam) -> SarvamLLMClient:
        breaker = CircuitBreaker(failure_threshold=1, reset_seconds=60)
        return chat(sarvam, retries=0, breaker=breaker)

    down = client(Sarvam(error_reply(500, "server_error")))
    with pytest.raises(TransientProviderError):
        ask(down)
    with pytest.raises(ProviderUnavailable):
        ask(down)

    unpaid = client(Sarvam(error_reply(402, "insufficient_quota_error")))
    for _ in range(2):
        with pytest.raises(ProviderQuotaExhausted):
            ask(unpaid)


# --- errors -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (error_reply(400, "invalid_request_error"), ProviderError),
        (error_reply(401, "invalid_api_key_error"), ProviderCredentialRejected),
        (error_reply(402, "insufficient_quota_error"), ProviderQuotaExhausted),
        (error_reply(403, "invalid_api_key_error"), ProviderCredentialRejected),
        (error_reply(404, "not_found_error"), ProviderError),
        (error_reply(429, "rate_limit_exceeded_error"), ProviderBusy),
        (error_reply(503, "server_error"), TransientProviderError),
        (httpx.Response(302, headers={"location": "https://elsewhere.test"}), ProviderError),
        (httpx.Response(502, text="<html>bad gateway</html>"), TransientProviderError),
        (httpx.Response(400, json={"error": "a plain string"}), ProviderError),
        (httpx.ReadTimeout("slow"), ProviderTimeout),
        (httpx.ConnectError("no route"), TransientProviderError),
    ],
)
def test_failures_become_typed_errors(reply: Reply, expected: type[Exception]) -> None:
    sarvam = Sarvam(reply)
    with pytest.raises(expected) as exc:
        sarvam.api().post("/v2/x", {})
    assert type(exc.value) is expected
    assert len(sarvam.requests) == 1  # a redirect is not followed: the key would go with it


def test_the_reason_names_the_code_and_the_request_id() -> None:
    with pytest.raises(ProviderError) as exc:
        Sarvam(error_reply(400, "invalid_request_error", "Bad\nmodel")).api().post("/v2/x", {})
    assert exc.value.reason == "HTTP 400 invalid_request_error: Bad model: req_1"


# --- the schema sent to the provider --------------------------------------------------------------


def _nodes(node: Any) -> list[dict[str, Any]]:
    if isinstance(node, list):
        return [n for item in node for n in _nodes(item)]
    if not isinstance(node, dict):
        return []
    return [node, *(n for value in node.values() for n in _nodes(value))]


@pytest.mark.parametrize("name", list(SENT_TO_PROVIDER))
def test_every_schema_we_send_is_strict_and_self_contained(name: str) -> None:
    schema = strict_schema(SENT_TO_PROVIDER[name])
    assert "$ref" not in json.dumps(schema) and "$defs" not in schema
    objects = [n for n in _nodes(schema) if n.get("type") == "object"]
    assert objects
    for node in objects:
        assert node["additionalProperties"] is False
        assert node["required"] == list(node["properties"])


def test_source_ids_stay_limited_after_references_are_written_out() -> None:
    qa = strict_schema(qa_output_schema(["S1", "S2"]))["properties"]
    assert qa["claims"]["items"]["properties"]["citations"]["items"]["enum"] == ["S1", "S2"]
    assert qa["parts"]["items"]["properties"]["source"]["enum"] == ["S1", "S2", "none"]
    letter = strict_schema(letter_output_schema(["S1", "S2"]))["properties"]
    assert letter["segments"]["items"]["properties"]["citations"]["items"]["enum"] == ["S1", "S2"]


def test_a_field_called_title_is_kept() -> None:
    class Heading(BaseModel):
        title: str
        default: int | None = None

    schema = strict_schema(Heading)
    assert list(schema["properties"]) == ["title", "default"]
    assert "title" not in schema


# --- embeddings -----------------------------------------------------------------------------------


def test_documents_are_prefixed_batched_and_returned_in_order() -> None:
    sarvam = Sarvam(embed_reply)
    prefix = "title: none | text: "
    assert embedder(sarvam).embed_documents(["a", "bbb", "cc"]) == [
        vector_for(prefix + t) for t in ("a", "bbb", "cc")
    ]
    assert str(sarvam.requests[0].url) == f"{BASE_URL}/v2/embeddings"
    assert sarvam.body(0) == {"model": "embed-model", "input": [prefix + "a", prefix + "bbb"]}
    assert sarvam.body(1)["input"] == [prefix + "cc"]
    assert embedder(sarvam).embed_documents([]) == []


def test_a_question_gets_the_question_prefix() -> None:
    sarvam = Sarvam(embed_reply)
    embedder(sarvam).embed_query("What is leave?")
    assert sarvam.body()["input"] == ["task: search result | query: What is leave?"]


@pytest.mark.parametrize(
    "data",
    [
        [],
        [{"index": 0, "embedding": [1.0, 2.0]}],  # not the configured length
        [{"index": 1, "embedding": [1.0, 2.0, 3.0]}],
        [{"index": i, "embedding": [1.0, 2.0, 3.0]} for i in range(2)],
        [{"index": 0, "embedding": None}],
        [{"index": 0, "embedding": ["x", "y", "z"]}],
        None,
    ],
)
def test_vectors_of_the_wrong_shape_are_refused(data: Any) -> None:
    sarvam = Sarvam(httpx.Response(200, json={"data": data}))
    with pytest.raises(ProviderError):
        embedder(sarvam).embed_query("q")
    assert len(sarvam.requests) == 1


def test_a_batch_waits_as_long_as_it_is_told(sleeps: list[float]) -> None:
    busy = error_reply(429, "rate_limit_exceeded_error", **{"retry-after": "7"})
    forever = error_reply(429, "rate_limit_exceeded_error", **{"retry-after": "9999"})
    embedder(Sarvam(busy, forever, embed_reply)).embed_documents(["a"])
    assert sleeps == [7.0, 120.0]


def test_a_question_gives_up_sooner_than_a_document() -> None:
    down = error_reply(503, "server_error")
    for_question, for_document = Sarvam(down), Sarvam(down)
    with pytest.raises(TransientProviderError):
        embedder(for_question).embed_query("q")
    with pytest.raises(TransientProviderError):
        embedder(for_document).embed_documents(["a"])
    assert (len(for_question.requests), len(for_document.requests)) == (2, 4)


def test_document_requests_are_paced_and_questions_are_not() -> None:
    client = embedder(Sarvam(error_reply(503, "server_error"), embed_reply))
    spent: list[int] = []
    client._pacer.acquire = spent.append  # type: ignore[method-assign]
    client.embed_documents(["a", "b", "c"])
    client.embed_query("q")
    assert spent == [1, 1, 1]  # two batches, and the retry of the first


# --- several keys ------------------------------------------------------------------------------------


def by_key(**replies: httpx.Response) -> Callable[[httpx.Request], httpx.Response]:
    """Answers by the key used: `main` for KEY and `spare` for SPARE."""
    names = {KEY: "main", SPARE: "spare"}
    return lambda request: replies[names[request.headers["api-subscription-key"]]]


@pytest.mark.parametrize(
    "failure", [error_reply(402, "insufficient_quota_error"), error_reply(403, "invalid_key")]
)
def test_the_next_key_answers_when_one_is_used_up_or_refused(
    failure: httpx.Response, sleeps: list[float], caplog: pytest.LogCaptureFixture
) -> None:
    sarvam = Sarvam(by_key(main=failure, spare=chat_reply('{"text": "Hi"}')))
    client = SarvamLLMClient(
        api=sarvam.api(KEY, SPARE),
        model="chat-model",
        max_retries=2,
        max_output_tokens=900,
        reasoning_effort=None,
    )
    with caplog.at_level(logging.WARNING, logger="app.sarvam"):
        assert ask(client).parsed.text == "Hi"  # the same question, answered by the spare key
        assert ask(client).parsed.text == "Hi"
    assert sarvam.keys() == [KEY, SPARE, SPARE]  # the used-up key is not asked every time
    assert sleeps == []
    assert [r.message for r in caplog.records] == ["sarvam_key_set_aside"]
    logged = JsonFormatter().format(caplog.records[0])
    assert "1 of 2" in logged and KEY not in logged


def test_a_key_that_was_set_aside_is_tried_again_later() -> None:
    now = [0.0]
    replies = {"main": error_reply(402, "insufficient_quota_error"), "spare": chat_reply("{}")}
    sarvam = Sarvam(lambda request: by_key(**replies)(request))
    api = sarvam.api(KEY, SPARE, clock=lambda: now[0])
    api.post("/chat", {})
    replies["main"] = chat_reply("{}")  # topped up
    now[0] = 599.0
    api.post("/chat", {})
    now[0] = 601.0
    api.post("/chat", {})
    api.post("/chat", {})
    assert sarvam.keys() == [KEY, SPARE, SPARE, KEY, KEY]


def test_when_every_key_fails_the_officer_is_told_and_a_top_up_works_at_once() -> None:
    replies = {
        "main": error_reply(402, "insufficient_quota_error"),
        "spare": error_reply(403, "invalid_key"),
    }
    sarvam = Sarvam(lambda request: by_key(**replies)(request))
    api = sarvam.api(KEY, SPARE)
    with pytest.raises(ProviderQuotaExhausted):  # says more than "refused"
        api.post("/chat", {})
    assert sarvam.keys() == [KEY, SPARE]  # each key once, not round and round
    replies["main"] = chat_reply("{}")
    api.post("/chat", {})
    assert sarvam.keys()[2:] == [KEY]


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (error_reply(429, "rate_limit_exceeded_error"), ProviderBusy),
        (error_reply(500, "internal_server_error"), TransientProviderError),
        (error_reply(400, "invalid_request_error"), ProviderError),
    ],
)
def test_other_failures_do_not_move_to_another_key(
    reply: httpx.Response, error: type[Exception]
) -> None:
    sarvam = Sarvam(reply)
    with pytest.raises(error):
        sarvam.api(KEY, SPARE).post("/chat", {})
    assert sarvam.keys() == [KEY]


def test_search_moves_to_the_next_key_too() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        used_up = request.headers["api-subscription-key"] == KEY
        return error_reply(402, "insufficient_quota_error") if used_up else embed_reply(request)

    sarvam = Sarvam(answer)
    vectors = SarvamEmbedder(
        api=sarvam.api(KEY, SPARE),
        model="embed-model",
        dimension=3,
        batch_size=2,
        requests_per_minute=0,
        max_retries=3,
        query_max_retries=1,
    )
    assert len(vectors.embed_documents(["a", "bb", "ccc"])) == 3
    assert sarvam.keys() == [KEY, SPARE, SPARE]


# --- settings and wiring ----------------------------------------------------------------------------

SARVAM: dict[str, object] = {
    "llm_provider": "sarvam",
    "embedding_provider": "sarvam",
    "sarvam_api_key": KEY,
    "sarvam_api_base_url": BASE_URL,
    "sarvam_model": "chat-model",
    "sarvam_embedding_model": "embed-model",
    "gemini_api_key": None,
    "gemini_model": None,
    "gemini_embedding_model": None,
}


def test_sarvam_runs_without_any_gemini_setting() -> None:
    settings = make_settings(**SARVAM, embedding_dim=768)
    llm, vectors = build_llm(settings), build_embedder(settings)
    assert isinstance(llm, SarvamLLMClient) and isinstance(vectors, SarvamEmbedder)
    assert isinstance(llm._breaker, CircuitBreaker)
    assert llm._reasoning_effort is None  # "off"
    assert (vectors.model_name, vectors.dimension) == ("embed-model", 768)


def test_each_job_can_use_a_different_provider() -> None:
    chat_only = make_settings(
        llm_provider="sarvam",
        sarvam_api_key=KEY,
        sarvam_api_base_url=BASE_URL,
        sarvam_model="chat-model",
        sarvam_reasoning_effort="low",
    )
    llm = build_llm(chat_only)
    assert isinstance(llm, SarvamLLMClient) and llm._reasoning_effort == "low"
    assert build_embedder(chat_only).model_name == "test-embedding-model"  # still Gemini


@pytest.mark.parametrize(
    "name", ["sarvam_api_key", "sarvam_api_base_url", "sarvam_model", "sarvam_embedding_model"]
)
def test_a_missing_sarvam_setting_is_named_at_startup(name: str) -> None:
    with pytest.raises(ValidationError, match=name.upper()):
        make_settings(**{**SARVAM, name: None})


def test_keys_are_separated_by_commas() -> None:
    settings = make_settings(**{**SARVAM, "sarvam_api_key": f" {KEY} , {SPARE},,{KEY}, "})
    assert settings.sarvam_api_keys == [KEY, SPARE]  # in the order given, each once
    assert KEY not in repr(settings) and SPARE not in repr(settings)
    with pytest.raises(ValidationError, match="SARVAM_API_KEY"):
        make_settings(**{**SARVAM, "sarvam_api_key": " , "})


def test_the_key_is_never_sent_unencrypted_in_production() -> None:
    plain = {**SARVAM, "sarvam_api_base_url": "http://sarvam.test"}
    with pytest.raises(ValidationError, match="https"):
        make_settings(**plain, environment="production", auth_mode="session", cookie_secure=True)
    with pytest.raises(ValidationError, match="full address"):
        make_settings(**{**SARVAM, "sarvam_api_base_url": "sarvam.test"})


def test_the_key_is_removed_from_logs() -> None:
    build_llm(make_settings(**{**SARVAM, "sarvam_api_key": f"{KEY},{SPARE}"}))
    record = logging.LogRecord("app", logging.INFO, "", 0, f"refused {KEY} {SPARE}", None, None)
    line = JsonFormatter().format(record)
    assert KEY not in line and SPARE not in line
