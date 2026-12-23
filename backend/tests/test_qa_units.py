"""QA pieces that need no database: citation rules and the Gemini adapter (SDK stubbed)."""

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from google.genai import errors as genai_errors

from app.core.errors import ProviderBusy, ProviderError
from app.llm.base import LLMMessage
from app.llm.gemini_client import GeminiLLMClient
from app.prompt import AnswerClaim, QAModelOutput, qa_output_schema
from app.rag.citations import check_claims, render_claims
from app.rag.context import ContextItem
from app.rag.ports import RetrievedChunk
from tests.conftest import FAKE_KEY

# --- citation check (pure) --------------------------------------------------------------------


def item(source_id: str) -> ContextItem:
    chunk = RetrievedChunk(
        chunk_id=f"c-{source_id}", document_id="d", page_start=1, page_end=1,
        section=None, raw_text="t", score=1.0,
    )  # fmt: skip
    return ContextItem(source_id=source_id, chunk=chunk)


def fact(text: str, *ids: str) -> AnswerClaim:
    return AnswerClaim(kind="fact", text=text, citations=list(ids))


def test_each_claim_is_checked_on_its_own() -> None:
    context = [item("S1"), item("S2")]
    checked = check_claims(
        answerable=True,
        claims=[fact("Leave is 20 days.", "S1"), fact("Carry-over is unlimited.")],
        context=context,
    )
    # One real citation no longer lets the uncited sentence through.
    assert checked.accepted and checked.answer == "Leave is 20 days."
    assert checked.dropped == 1


def test_claim_citing_only_an_invented_id_is_dropped() -> None:
    context = [item("S1")]
    checked = check_claims(
        answerable=True,
        claims=[fact("Leave is 20 days.", "S1"), fact("Notice is 3 days.", "S7")],
        context=context,
    )
    assert checked.answer == "Leave is 20 days." and checked.unknown_ids == ["S7"]
    assert checked.dropped == 1


def test_claim_sources_are_normalised_deduplicated_and_per_claim() -> None:
    context = [item("S1"), item("S2")]
    checked = check_claims(
        answerable=True,
        claims=[fact(" Yes. ", "[S2]", "S1", "S2"), fact("Also this.", "S1")],
        context=context,
    )
    assert [c.text for c in checked.claims] == ["Yes.", "Also this."]
    assert [[s.source_id for s in c.sources] for c in checked.claims] == [["S2", "S1"], ["S1"]]
    assert [s.source_id for s in checked.sources] == ["S2", "S1"]


def test_not_stated_claims_are_kept_only_without_facts() -> None:
    context = [item("S1")]
    gap = AnswerClaim(
        kind="not_stated", text="The document does not say how to appeal.", citations=[]
    )
    smuggled = AnswerClaim(kind="not_stated", text="Not stated, but it is 30 days.", citations=[])
    checked = check_claims(
        answerable=True, claims=[fact("Leave is 20 days.", "S1"), gap, smuggled], context=context
    )
    assert [c.kind for c in checked.claims] == ["fact", "not_stated"] and checked.dropped == 1


def test_answer_needs_at_least_one_supported_fact() -> None:
    context = [item("S1")]
    gap = AnswerClaim(kind="not_stated", text="The document does not say.", citations=[])
    reasons = {
        "model_refused": check_claims(answerable=False, claims=[fact("x", "S1")], context=context),
        "empty_answer": check_claims(answerable=True, claims=[fact("  ", "S1")], context=context),
        "no_valid_citations": check_claims(
            answerable=True, claims=[fact("x", "S7"), gap], context=context
        ),
    }
    assert {name: check.reason for name, check in reasons.items()} == {n: n for n in reasons}
    assert check_claims(answerable=True, claims=[gap], context=context).reason == "empty_answer"


def test_claims_render_list_items_on_their_own_lines() -> None:
    claims = check_claims(
        answerable=True,
        claims=[fact("The steps are:", "S1"), fact("- Apply.", "S1"), fact("- Wait.", "S1")],
        context=[item("S1")],
    ).claims
    assert render_claims(claims) == "The steps are:\n- Apply.\n- Wait."


def test_constrained_schema_rejects_ids_that_were_not_supplied() -> None:
    schema = qa_output_schema(["S1", "S2"])
    good = {
        "parts": [{"asked": "leave", "source": "none"}],
        "working": "",
        "answerable": True,
        "claims": [{"kind": "fact", "text": "x", "citations": ["S2"]}],
        "clarification": "",
        "options": [],
    }
    schema.model_validate(good)
    bad = {**good, "claims": [{"kind": "fact", "text": "x", "citations": ["S9"]}]}
    with pytest.raises(ValueError):
        schema.model_validate(bad)
    enum = schema.model_json_schema()["$defs"]["AnswerClaim"]["properties"]["citations"]
    assert enum["items"]["enum"] == ["S1", "S2"]
    # Same fields in the same order as the plain schema, so the prompt's field order holds.
    assert list(schema.model_fields) == list(QAModelOutput.model_fields)


def test_every_law_has_to_be_judged_before_the_answer() -> None:
    schema = qa_output_schema(["S1", "S2", "S3"], {"L1": ["S1", "S3"], "L2": ["S2"]})
    assert list(schema.model_fields) == ["laws", *QAModelOutput.model_fields]
    laws = schema.model_json_schema()["$defs"]["Laws"]
    assert laws["required"] == ["L1", "L2"]
    assert laws["properties"]["L1"]["enum"] == ["S1", "S3", "none"]


# --- Gemini adapter (SDK stubbed) -------------------------------------------------------------


class _StubModels:
    def __init__(self, outcomes: list[object]) -> None:
        self.outcomes = outcomes
        self.requests: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
        self.requests.append({"model": model, "contents": contents, "config": config})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def gemini_reply(text_: str | None, *, usage: tuple[int, int] | None = (7, 3)) -> Any:
    meta = (
        SimpleNamespace(prompt_token_count=usage[0], candidates_token_count=usage[1])
        if usage
        else None
    )
    return SimpleNamespace(text=text_, usage_metadata=meta)


def gemini(outcomes: list[object], retries: int = 2) -> GeminiLLMClient:
    client = GeminiLLMClient(
        api_key=FAKE_KEY, model="test-model", timeout_seconds=5, max_retries=retries
    )
    client._client = SimpleNamespace(models=_StubModels(outcomes))  # type: ignore[assignment]
    return client


GOOD = (
    '{"parts": [], "working": "", "answerable": true,'
    ' "claims": [{"kind": "fact", "text": "Twenty days.", "citations": ["S1"]}],'
    ' "clarification": "", "options": []}'
)
MESSAGES = [LLMMessage("system", "rules"), LLMMessage("user", "q")]


def call(client: GeminiLLMClient) -> Any:
    return client.generate_structured(messages=MESSAGES, schema=QAModelOutput, temperature=0.0)


@pytest.fixture(autouse=False)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr("app.core.retry.time.sleep", lambda _: None)
    yield


def test_gemini_client_parses_structured_reply_and_reports_usage() -> None:
    client = gemini([gemini_reply(GOOD)])
    result = call(client)
    assert result.parsed == QAModelOutput(
        parts=[],
        working="",
        answerable=True,
        claims=[AnswerClaim(kind="fact", text="Twenty days.", citations=["S1"])],
        clarification="",
        options=[],
    )
    assert (result.model, result.tokens_in, result.tokens_out) == ("test-model", 7, 3)

    request = client._client.models.requests[0]  # type: ignore[attr-defined]
    assert request["config"].system_instruction == "rules"
    assert request["config"].temperature == 0.0
    assert request["config"].response_mime_type == "application/json"
    assert [c.role for c in request["contents"]] == ["user"]  # the system message is not a turn
    assert request["config"].response_schema is QAModelOutput


def test_gemini_client_sends_the_constrained_schema_but_parses_the_plain_one() -> None:
    client = gemini([gemini_reply(GOOD)])
    constrained = qa_output_schema(["S1"])
    result = client.generate_structured(
        messages=MESSAGES, schema=QAModelOutput, temperature=0.0, constrain=constrained
    )
    request = client._client.models.requests[0]  # type: ignore[attr-defined]
    assert request["config"].response_schema is constrained
    assert type(result.parsed) is QAModelOutput


@pytest.mark.usefixtures("_no_sleep")
def test_gemini_client_retries_busy_then_succeeds() -> None:
    client = gemini([genai_errors.APIError(429, {}), gemini_reply(GOOD)])
    assert call(client).parsed.answerable is True
    assert len(client._client.models.requests) == 2  # type: ignore[attr-defined]


@pytest.mark.usefixtures("_no_sleep")
def test_gemini_client_gives_up_after_retries_with_a_typed_error() -> None:
    client = gemini([genai_errors.APIError(429, {})] * 3, retries=2)
    with pytest.raises(ProviderBusy):
        call(client)


def test_gemini_client_does_not_retry_client_errors() -> None:
    client = gemini([genai_errors.APIError(400, {}), gemini_reply(GOOD)])
    with pytest.raises(ProviderError):
        call(client)
    assert len(client._client.models.requests) == 1  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "bad", [None, "", "not json", '{"answerable": true}', '{"answerable": "maybe"}']
)
def test_gemini_client_rejects_empty_or_malformed_replies(bad: str | None) -> None:
    with pytest.raises(ProviderError):
        call(gemini([gemini_reply(bad)]))


def test_gemini_client_tolerates_missing_usage() -> None:
    result = call(gemini([gemini_reply(GOOD, usage=None)]))
    assert (result.tokens_in, result.tokens_out) == (None, None)


# --- daily quota is not "busy" ---------------------------------------------------------------


def quota_error(message: str) -> genai_errors.APIError:
    return genai_errors.APIError(429, {"error": {"code": 429, "message": message}})


def test_a_spent_daily_quota_is_reported_as_such_and_not_retried() -> None:
    from app.core.errors import ProviderQuotaExhausted
    from app.core.provider_errors import is_retryable, translate_provider_error

    daily = translate_provider_error(
        quota_error("Quota exceeded: Generate content requests per day limit exceeded on Free Tier")
    )
    assert isinstance(daily, ProviderQuotaExhausted) and daily.code == "LLM_QUOTA_EXHAUSTED"
    assert not is_retryable(daily)


def test_a_per_minute_limit_is_still_just_busy_and_retried() -> None:
    from app.core.errors import ProviderBusy
    from app.core.provider_errors import is_retryable, translate_provider_error

    minute = translate_provider_error(quota_error("Rate limit: requests per minute exceeded"))
    assert isinstance(minute, ProviderBusy) and is_retryable(minute)


# --- the log-only reason behind a provider error -----------------------------------------------


def test_a_refused_request_keeps_googles_status_and_message_as_the_reason() -> None:
    refused = genai_errors.APIError(
        403, {"error": {"code": 403, "status": "PERMISSION_DENIED", "message": "API key revoked."}}
    )
    with pytest.raises(ProviderError) as caught:
        call(gemini([refused]))
    assert caught.value.reason == "HTTP 403 PERMISSION_DENIED: API key revoked."
    assert caught.value.message == ProviderError.message  # the client still sees the generic text
    assert FAKE_KEY not in (caught.value.reason or "")


def test_an_empty_reply_records_why_gemini_stopped() -> None:
    blocked = SimpleNamespace(
        text=None,
        usage_metadata=None,
        prompt_feedback=SimpleNamespace(block_reason=SimpleNamespace(name="SAFETY")),
        candidates=[],
    )
    with pytest.raises(ProviderError) as caught:
        call(gemini([blocked]))
    assert caught.value.reason == "empty reply (block_reason=SAFETY)"


def test_a_malformed_reply_is_described_without_its_text() -> None:
    cut_off = SimpleNamespace(
        text='{"answerable": true, "claims": [{"kind": "fact", "text": "Secret clause',
        usage_metadata=None,
        candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="MAX_TOKENS"))],
    )
    with pytest.raises(ProviderError) as caught:
        call(gemini([cut_off]))
    reason = caught.value.reason or ""
    assert reason.startswith("reply did not match QAModelOutput:")
    assert "finish_reason=MAX_TOKENS" in reason
    assert "Secret clause" not in reason
