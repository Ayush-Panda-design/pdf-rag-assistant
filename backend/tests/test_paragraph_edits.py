"""An officer changes the paragraphs of a court document on the page itself. The order is invented."""

from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.drafting import speaking_order
from app.drafting.changes import TypedChange, apply_typed
from app.drafting.fields import Facts, FieldState
from app.prompt import DRAFT_ANSWER_SYSTEM_PROMPT, FormatPick
from tests.helpers import API, build_app, chat, ready_document
from tests.test_drafts_api import ORDER, complete, fields
from tests.test_format_detection import (  # noqa: F401  (fixtures)
    PENDING,
    Model,
    _empty_tables,
    change,
    draft_of,
)


@pytest.fixture
def model() -> Model:
    return Model()


@pytest.fixture
def app(engine: Engine, tmp_path: Path, model: Model) -> FastAPI:
    return build_app(tmp_path, llm=model.llm)


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture
def order(app: FastAPI, tmp_path: Path) -> str:
    return ready_document(app, tmp_path, ORDER)


@pytest.fixture
def draft(client: TestClient, order: str, model: Model) -> dict:  # type: ignore[type-arg]
    model.pick = FormatPick(
        format="show_cause_wa_pending", evidence="W.A. No. 2001/2024 is pending"
    )
    return draft_of(client, chat(client, order, PENDING).json())


def edit(client: TestClient, draft: dict, *changes: tuple[str, str, str], **more: object):  # type: ignore[no-untyped-def, type-arg]
    return client.patch(
        f"{API}/drafts/{draft['id']}",
        json={
            "revision": draft["revision"],
            "paragraphs": [{"action": a, "key": k, "text": t} for a, k, t in changes],
            **more,
        },
    )


def shown(draft: dict) -> list[tuple[int | None, str]]:  # type: ignore[type-arg]
    """The number and the wording of every paragraph the officer may change."""
    return [(b["number"], b["edit"]["text"]) for b in draft["preview"] if b["edit"]]


def codes(draft: dict) -> set[str]:  # type: ignore[type-arg]
    return {i["code"] for i in draft["issues"]}


def key_of(draft: dict, start: str) -> str:  # type: ignore[type-arg]
    return next(
        b["edit"]["key"]
        for b in draft["preview"]
        if b["edit"] and b["edit"]["text"].startswith(start)
    )


def test_each_paragraph_can_be_changed_and_the_cause_title_cannot(draft: dict) -> None:  # type: ignore[type-arg]
    editable = [b for b in draft["preview"] if b["edit"]]
    assert [b["number"] for b in editable] == list(range(1, len(editable) + 1))
    for block in editable:
        assert "".join(r["text"] for r in block["runs"]) == block["edit"]["text"]
    fixed = [b for b in draft["preview"] if not b["edit"]]
    assert any("HIGH COURT" in r["text"] for b in fixed for r in b["runs"])
    # The verification clause is worked out from the numbering, so it is not typed.
    assert any("true to the best of my knowledge" in r["text"] for b in fixed for r in b["runs"])


def test_paragraphs_are_reworded_removed_and_added_on_the_page(
    client: TestClient,
    draft: dict,
    model: Model,  # type: ignore[type-arg]
) -> None:
    before = shown(draft)
    studied = key_of(draft, "That, I have studied")
    joined = draft["preview"][next(i for i, b in enumerate(draft["preview"]) if b["edit"])]["edit"][
        "key"
    ]
    asked = len(model.llm.calls)
    saved = edit(
        client,
        draft,
        ("replace", studied, "That, I have read the petition.\n\nThat, I know the facts of 2019."),
        ("add", joined, "That, I am authorised to swear this."),
    )
    assert saved.status_code == 200
    body = saved.json()
    assert [text for _, text in shown(body)][1:4] == [
        "That, I am authorised to swear this.",
        "That, I have read the petition.",
        "That, I know the facts of 2019.",  # a second line is a second paragraph
    ]
    assert len(shown(body)) == len(before) + 2
    assert [n for n, _ in shown(body)] == list(range(1, len(before) + 3))
    # The officer's own typing needs no confirming, and no model was asked.
    assert all(e["confirmed"] for e in body["edits"])
    assert "unconfirmed_edits" not in codes(body)
    assert len(model.llm.calls) == asked

    # Removing works on a paragraph of the format and on one that was added.
    own = key_of(body, "That, I am authorised")
    gone = edit(client, body, ("remove", own, ""), ("remove", studied, "")).json()
    texts = [text for _, text in shown(gone)]
    assert not any("authorised" in t or "read the petition" in t for t in texts)
    assert "paragraph_removed" in codes(gone)  # still told what the format normally says


def test_the_format_s_own_words_typed_back_are_no_change(client: TestClient, draft: dict) -> None:  # type: ignore[type-arg]
    studied = key_of(draft, "That, I have studied")
    words = next(t for _, t in shown(draft) if t.startswith("That, I have studied"))
    changed = edit(client, draft, ("replace", studied, "That, I have read it.")).json()
    assert len(changed["edits"]) == 1
    back = edit(client, changed, ("replace", studied, words)).json()
    assert back["edits"] == []
    assert shown(back) == shown(draft)


def test_a_change_the_ai_made_still_has_to_be_confirmed(
    client: TestClient,
    order: str,
    draft: dict,
    model: Model,  # type: ignore[type-arg]
) -> None:
    """Typing over one paragraph does not confirm what the AI did to another."""
    model.changes = [change("add", "P1", "That, the claim was received late.")]
    model.intent = "letter_edit"
    history = client.get(f"{API}/chat/history", params={"document_id": order}).json()
    asked = {"conversation_id": history["conversation_id"]}
    by_ai = draft_of(client, chat(client, order, "say the claim came late", **asked).json())
    assert model.calls(DRAFT_ANSWER_SYSTEM_PROMPT)
    assert "unconfirmed_edits" in codes(by_ai)
    studied = key_of(by_ai, "That, I have studied")
    typed = edit(client, by_ai, ("replace", studied, "That, I have read it.")).json()
    assert {e["key"]: e["confirmed"] for e in typed["edits"]} == {"added-1": False, studied: True}
    # Correcting the AI's own paragraph settles it.
    done = edit(client, typed, ("replace", "added-1", "That, the claim came in 2021.")).json()
    assert "unconfirmed_edits" not in codes(done)


def ask(client: TestClient, draft: dict, message: str):  # type: ignore[no-untyped-def, type-arg]
    return client.post(
        f"{API}/drafts/{draft['id']}/messages",
        json={"revision": draft["revision"], "message": message},
    )


def test_a_change_is_asked_for_beside_the_open_draft(
    client: TestClient,
    draft: dict,  # type: ignore[type-arg]
    model: Model,
) -> None:
    before = shown(draft)
    used = client.get(f"{API}/auth/usage").json()["chat_per_day"]["used"]
    model.changes = [change("add", "P1", "That, the claim was received late.")]
    reply = ask(client, draft, "after paragraph 1 say the claim was received late")
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert "claim was received late" in body["answer"]
    assert "confirm this on the draft" in body["answer"]
    # The page beside it counts what is left, and a quotation keeps its own full stop.
    assert "still need" not in body["answer"] and ".\u201d." not in body["answer"]
    after = body["draft"]
    assert after["revision"] == draft["revision"] + 1
    assert after == client.get(f"{API}/drafts/{draft['id']}").json()
    assert (before[0][0] or 0) + 1 in [n for n, t in shown(after) if "received late" in t]
    assert "unconfirmed_edits" in codes(after)
    assert client.get(f"{API}/auth/usage").json()["chat_per_day"]["used"] == used + 1

    # Asked of the page as it was before: "paragraph 5" may be another one by now.
    calls = len(model.calls(DRAFT_ANSWER_SYSTEM_PROMPT))
    late = ask(client, draft, "remove paragraph 5")
    assert late.status_code == 409 and late.json()["error"]["code"] == "DRAFT_CHANGED"
    assert len(model.calls(DRAFT_ANSWER_SYSTEM_PROMPT)) == calls

    # Nothing to change, or only thanks: the draft stays as it is and the app says so.
    model.changes = []
    for message in ("what is the weather", "thank you"):
        unclear = ask(client, after, message).json()
        assert "could not tell what to change" in unclear["answer"]
        assert unclear["draft"] == after


def test_an_empty_message_or_someone_else_s_draft_is_refused(
    client: TestClient,
    draft: dict,  # type: ignore[type-arg]
) -> None:
    assert ask(client, draft, "  ").status_code == 422
    assert ask(client, draft, "x" * 8001).status_code == 422
    unknown = {**draft, "id": "00000000-0000-0000-0000-000000000000"}
    assert ask(client, unknown, "remove paragraph 5").status_code == 404


def test_a_missing_detail_cannot_be_frozen_into_a_paragraph(
    client: TestClient,
    draft: dict,  # type: ignore[type-arg]
) -> None:
    joined = next(b["edit"] for b in draft["preview"] if b["edit"])
    assert "[" in joined["text"]  # the deponent has not said when they joined
    refused = edit(client, draft, ("replace", joined["key"], joined["text"] + " Truly."))
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, "PARAGRAPH_REFUSED")
    assert "first" in refused.json()["error"]["message"]
    # Real square brackets, as in a law report, are only text.
    cited = edit(client, draft, ("replace", joined["key"], "That, see [2015] 3 SCC 1."))
    assert cited.status_code == 200


@pytest.mark.parametrize("bad", [("replace", "studied", " "), ("remove", "no-such", "")])
def test_an_empty_or_unknown_paragraph_is_refused(
    client: TestClient,
    draft: dict,
    bad: tuple[str, str, str],  # type: ignore[type-arg]
) -> None:
    assert edit(client, draft, bad).json()["error"]["code"] == "PARAGRAPH_REFUSED"


def test_too_many_changed_paragraphs_are_refused_not_lost(client: TestClient, draft: dict) -> None:  # type: ignore[type-arg]
    for _ in range(2):
        draft = edit(client, draft, *[("add", "studied", f"Line {i}.") for i in range(20)]).json()
    assert len(draft["edits"]) == 40
    refused = edit(client, draft, ("add", "studied", "One more."))
    assert "Too many" in refused.json()["error"]["message"]


def test_the_reasons_of_an_order_are_changed_where_they_are_kept(
    client: TestClient, order: str, model: Model
) -> None:
    model.pick = FormatPick(format="speaking_order", evidence="the speaking order")
    draft = draft_of(client, chat(client, order, "Write the speaking order").json())
    draft = client.patch(
        f"{API}/drafts/{draft['id']}",
        json={
            "revision": draft["revision"],
            "fields": {"reasons": "The claim is late.\nIt is weak."},
        },
    ).json()
    block = next(b for b in draft["preview"] if b["edit"] and b["edit"]["text"] == "It is weak.")
    assert block["runs"][0]["text"].startswith("(")  # the number is drawn, but is not typed over
    body = edit(client, draft, ("replace", block["edit"]["key"], "It has no papers.")).json()
    reasons = fields(body)["reasons"]
    assert (reasons["value"], reasons["status"]) == (
        "The claim is late.\nIt has no papers.",
        "entered",
    )
    assert body["edits"] == []


def test_typing_over_one_proposed_reason_does_not_confirm_the_others() -> None:
    facts = Facts(fields={"reasons": FieldState("Rule 5 applies.\nRule 6 applies.", "check")})
    document = speaking_order.render(facts, today=date(2026, 12, 23))
    changed = apply_typed(
        facts, document, [TypedChange("replace", "reasons#0", "Mine.")], speaking_order
    )
    reasons = changed.fields["reasons"]
    assert (reasons.value, reasons.status) == ("Mine.\nRule 6 applies.", "check")


def test_changed_wording_is_in_the_word_file_after_the_details_are_filled_in(
    client: TestClient,
    draft: dict,  # type: ignore[type-arg]
) -> None:
    done = complete(client, draft)
    joined = next(b["edit"]["key"] for b in done["preview"] if b["edit"])
    body = edit(client, done, ("add", joined, "That, I am authorised to swear this.")).json()
    assert body["can_export"], body["issues"]
    word = client.get(f"{API}/drafts/{body['id']}/document.docx")
    assert word.status_code == 200
