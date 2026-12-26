"""An officer asks for a document in their own words and the app works out the format, asking only
when neither the request nor the paper settles it. The model is faked; the cases are invented."""

from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import Engine, text

from app.core.errors import ProviderBusy
from app.llm.base import LLMMessage
from app.llm.fake import FakeLLM, Handler
from app.prompt import (
    APPEAL_QUESTION,
    BOOK_SEARCH_SYSTEM_PROMPT,
    BOOK_SKIM_SYSTEM_PROMPT,
    DRAFT_ANSWER_SYSTEM_PROMPT,
    DRAFT_EXTRACT_SYSTEM_PROMPT,
    DRAFT_TOLD_SYSTEM_PROMPT,
    FORMAT_PICK_SYSTEM_PROMPT,
    FORMAT_QUESTION,
    INTENT_SYSTEM_PROMPT,
    LETTER_SYSTEM_PROMPT,
    ORDINARY_LETTER_OPTION,
    QA_SYSTEM_PROMPT,
    RULE_PICK_SYSTEM_PROMPT,
    BookSearch,
    BookSkim,
    DraftAnswer,
    DraftAnswers,
    DraftChange,
    DraftExtraction,
    DraftTold,
    FormatPick,
    IntentOutput,
    LetterModelOutput,
    RulePick,
)
from app.services.formats import APPEAL_OPTIONS, FORMAT_OPTIONS
from tests.helpers import API, build_app, chat, qa_output, ready_document, system_of
from tests.test_drafts_api import DIRECTIONS, FACTS, ORDER, fields
from tests.test_rules_in_letters import FULL_PENSION, PENSION, manual

PENDING = "Make the show cause affidavit, our W.A. No. 2001/2024 is pending"


class Model:
    """Answers every kind of call; tests set what it says about the format."""

    def __init__(self) -> None:
        self.intent = "letter"
        self.standalone = "q"
        self.earlier = "no"  # whether the message needs what was told before in the chat
        self.pick = FormatPick(format="unknown", evidence="")
        self.answers: list[tuple[str, str]] = []
        self.told: list[tuple[str, str]] = []  # what it finds in the first message
        self.points: list[str] = []  # the officer's own reasons it finds there
        self.busy_on = ""  # the system prompt of the call that fails
        self.changes: list[DraftChange] = []
        self.rule_not_found = False
        self.directions = DIRECTIONS
        self.doubt: dict[str, str] = {}  # makes the rule it picks one that may not fit
        self.no_rule = False
        self.qa: Handler = lambda _messages: qa_output(answerable=False)
        self.llm = FakeLLM(self)

    def __call__(self, messages: Sequence[LLMMessage]) -> BaseModel:
        system = system_of(messages)
        if system == self.busy_on:
            raise ProviderBusy()
        if system.startswith(INTENT_SYSTEM_PROMPT):
            return IntentOutput(
                intent=self.intent,  # type: ignore[arg-type]
                standalone_question=self.standalone,
                earlier=self.earlier,  # type: ignore[arg-type]
            )
        if system == FORMAT_PICK_SYSTEM_PROMPT:
            return self.pick
        if system == DRAFT_ANSWER_SYSTEM_PROMPT:
            return DraftAnswers(
                answers=[DraftAnswer(field=f, value=v) for f, v in self.answers],
                changes=self.changes,
                rule_not_found=self.rule_not_found,
            )
        if system == DRAFT_TOLD_SYSTEM_PROMPT:
            return DraftTold(
                answers=[DraftAnswer(field=f, value=v) for f, v in self.told], points=self.points
            )
        if system == DRAFT_EXTRACT_SYSTEM_PROMPT:
            return DraftExtraction(
                document_kind="writ_petition_order", facts=FACTS, directions=self.directions
            )
        if system == BOOK_SEARCH_SYSTEM_PROMPT:
            return BookSearch(laws=["L1"], searches=["Full pension shall be sanctioned"])
        if system == BOOK_SKIM_SYSTEM_PROMPT:
            return BookSkim(passages=[])
        if system == RULE_PICK_SYSTEM_PROMPT:
            shown = messages[-1].content
            number = shown[: shown.index("5. (1)")].count("<source id=")
            rule = FULL_PENSION.model_copy(update={"source": f"S{number}", **self.doubt})
            return RulePick(working="", rules=[] if self.no_rule else [rule])
        if system == LETTER_SYSTEM_PROMPT:
            return LetterModelOutput(
                working="", status="needs_info", questions=["Your name?"], segments=[], issues=[]
            )
        assert system.startswith(QA_SYSTEM_PROMPT)
        return self.qa(messages)

    def calls(self, system: str) -> list[Sequence[LLMMessage]]:
        return [c for c in self.llm.calls if system_of(c) == system]


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents, officer_profiles, outbox, rate_events CASCADE"))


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


def draft_of(client: TestClient, reply: dict) -> dict:  # type: ignore[type-arg]
    assert reply["kind"] == "draft_ready", reply
    response = client.get(f"{API}/drafts/{reply['draft']['id']}")
    assert response.status_code == 200
    return response.json()  # type: ignore[no-any-return]


def test_the_format_is_taken_from_the_officer_s_own_words(
    client: TestClient, order: str, model: Model, engine: Engine
) -> None:
    model.pick = FormatPick(
        format="show_cause_wa_pending", evidence="our W.A. No. 2001/2024 is pending"
    )
    reply = chat(client, order, PENDING).json()
    draft = draft_of(client, reply)
    assert draft["template"] == reply["draft"]["template"] == "show_cause_wa_pending"
    assert "you wrote \u201cour W.A. No. 2001/2024 is pending\u201d" in reply["answer"]
    got = fields(draft)
    assert got["wp_number"]["status"] == "found"
    assert (got["wa_number"]["value"], got["wa_number"]["status"]) == ("2001", "entered")
    assert draft["can_export"] is False  # nothing is sworn without the officer
    with engine.connect() as conn:
        kinds = set(conn.execute(text("SELECT kind FROM generations")).scalars())
    assert kinds == {"intent", "format_pick", "draft_extract"}
    # Still there after a reload.
    saved = client.get(f"{API}/chat/history?document_id={order}").json()["items"][-1]["response"]
    assert saved["draft"] == reply["draft"]


@pytest.mark.parametrize(
    ("pick", "message", "question"),
    [
        # Words that are in neither the request nor the paper prove nothing.
        ("show_cause_wa_pending", "Make the affidavit", APPEAL_QUESTION),
        ("affidavit_appeal_unknown", "Make the affidavit", APPEAL_QUESTION),
        ("unknown", "Make a letter based on this", FORMAT_QUESTION),
        # The court's direction alone does not mean a speaking order is wanted.
        ("speaking_order", "Make a letter based on this", FORMAT_QUESTION),
    ],
)
def test_an_unproved_format_is_asked_about_not_guessed(
    client: TestClient, order: str, model: Model, pick: str, message: str, question: str
) -> None:
    evidence = (
        "shall do well to take a lawful decision"
        if pick == "speaking_order"
        else "the State's writ appeal is pending"
    )
    model.pick = FormatPick(format=pick, evidence=evidence)  # type: ignore[arg-type]
    reply = chat(client, order, message).json()
    assert (reply["kind"], reply["answer"], reply["draft"]) == ("clarification", question, None)
    assert reply["options"] == list(
        APPEAL_OPTIONS if question == APPEAL_QUESTION else FORMAT_OPTIONS
    )
    assert not model.calls(DRAFT_EXTRACT_SYSTEM_PROMPT)


def test_words_that_do_not_fit_the_format_do_not_prove_it(
    client: TestClient, order: str, model: Model
) -> None:
    model.pick = FormatPick(format="show_cause_order_set_aside", evidence="Make the affidavit")
    assert chat(client, order, "Make the affidavit").json()["answer"] == APPEAL_QUESTION


def test_one_click_settles_the_format_without_asking_the_model_again(
    client: TestClient, order: str, model: Model
) -> None:
    first = chat(client, order, "Make the affidavit for W.A. No. 2001/2024").json()
    option = next(o for o, t in FORMAT_OPTIONS.items() if t == "show_cause_wa_pending_rules")
    second = chat(client, order, option, conversation_id=first["conversation_id"]).json()
    draft = draft_of(client, second)
    assert draft["template"] == "show_cause_wa_pending_rules"
    assert fields(draft)["wa_number"]["value"] == "2001"  # from the first message
    assert fields(draft)["rules_relied_on"]["value"] is None  # no manual here to take one from
    assert len(model.calls(FORMAT_PICK_SYSTEM_PROMPT)) == 1
    assert len(model.calls(INTENT_SYSTEM_PROMPT)) == 1


def test_a_typed_answer_is_read_together_with_the_request(
    client: TestClient, order: str, model: Model
) -> None:
    first = chat(client, order, "Make the affidavit").json()
    model.pick = FormatPick(format="show_cause_order_set_aside", evidence="set aside in appeal")
    second = chat(
        client, order, "it was set aside in appeal", conversation_id=first["conversation_id"]
    ).json()
    assert draft_of(client, second)["template"] == "show_cause_order_set_aside"
    asked = next(m.content for m in model.calls(FORMAT_PICK_SYSTEM_PROMPT)[-1] if m.role == "user")
    assert "Make the affidavit\nit was set aside in appeal" in asked


def test_a_question_in_reply_is_answered_as_a_question(
    client: TestClient, order: str, model: Model
) -> None:
    first = chat(client, order, "Make the affidavit").json()
    model.intent, model.pick = "question", FormatPick(format="not_a_request", evidence="")
    reply = chat(
        client, order, "What did the court say?", conversation_id=first["conversation_id"]
    ).json()
    assert reply["kind"] == "insufficient_context"


def test_an_ordinary_letter_still_works(client: TestClient, order: str, model: Model) -> None:
    model.pick = FormatPick(format="ordinary_letter", evidence="")
    asked = "Write to the Principal for the service book"
    assert chat(client, order, asked).json()["kind"] == "letter_needs_info"

    # ... also when it is the answer to the question; the first request is not lost.
    model.pick = FormatPick(format="unknown", evidence="")
    first = chat(client, order, asked).json()
    reply = chat(
        client, order, ORDINARY_LETTER_OPTION, conversation_id=first["conversation_id"]
    ).json()
    assert reply["kind"] == "letter_needs_info"
    sent = "\n".join(m.content for m in model.calls(LETTER_SYSTEM_PROMPT)[-1])
    assert asked in sent


def test_a_letter_from_any_other_pdf_never_costs_an_extra_call(
    app: FastAPI, client: TestClient, tmp_path: Path, model: Model
) -> None:
    policy = ready_document(app, tmp_path)
    assert chat(client, policy, "Write a leave application").json()["kind"] == "letter_needs_info"
    assert not model.calls(FORMAT_PICK_SYSTEM_PROMPT)


def test_naming_the_document_is_enough_even_if_it_was_taken_for_a_question(
    client: TestClient, order: str, model: Model
) -> None:
    model.intent = "question"
    model.pick = FormatPick(format="speaking_order", evidence="the speaking order")
    reply = chat(client, order, "I need the speaking order for this case").json()
    draft = draft_of(client, reply)
    assert draft["template"] == "speaking_order"
    assert fields(draft)["decision"]["value"] is None  # the officer decides


def test_a_wrong_format_is_changed_without_losing_anything(
    client: TestClient, order: str, model: Model
) -> None:
    model.pick = FormatPick(format="speaking_order", evidence="the speaking order")
    draft = draft_of(client, chat(client, order, "Write the speaking order").json())
    saved = client.patch(
        f"{API}/drafts/{draft['id']}",
        json={"revision": draft["revision"], "fields": {"petitioner_pronoun": "she"}},
    ).json()
    changed = client.post(
        f"{API}/drafts/{draft['id']}/format",
        json={"revision": saved["revision"], "template": "show_cause_order_set_aside"},
    )
    assert changed.status_code == 200, changed.text
    got = fields(changed.json())
    assert changed.json()["template"] == "show_cause_order_set_aside"
    assert got["petitioner_pronoun"]["value"] == "she"
    assert got["wp_number"]["status"] == "found"
    assert got["contemnor_label"]["value"] == "Opp. Party"  # the new format's usual wording
    assert changed.json()["directions"] == draft["directions"]
    assert len(model.calls(DRAFT_EXTRACT_SYSTEM_PROMPT)) == 1

    stale = client.post(
        f"{API}/drafts/{draft['id']}/format",
        json={"revision": draft["revision"], "template": "speaking_order"},
    )
    assert stale.status_code == 409
    unknown = client.post(
        f"{API}/drafts/{draft['id']}/format",
        json={"revision": changed.json()["revision"], "template": "no_such"},
    )
    assert unknown.status_code == 422


def test_the_chat_asks_for_what_is_missing_and_takes_the_answers(
    client: TestClient, order: str, model: Model, engine: Engine
) -> None:
    model.pick = FormatPick(
        format="show_cause_wa_pending", evidence="our W.A. No. 2001/2024 is pending"
    )
    first = chat(client, order, PENDING).json()
    assert first["questions"][0].startswith("The contempt case number and year")
    assert len(first["questions"]) <= 5
    assert not any("writ appeal number" in q for q in first["questions"])  # already told
    asked = {"conversation_id": first["conversation_id"]}

    model.answers = [
        ("contc_number", "7001"),
        ("contc_year", "2024"),
        ("interim_order", "no"),
        ("deponent_joined_on", "12.06.2023"),
        ("deponent_name", "Somebody Else"),  # not in the reply: not taken
        ("deponent_age", "45"),
    ]
    said = "contempt case 7001 of 2024, no stay was given, the officer joined on 12 June 2023"
    second = chat(client, order, said, **asked).json()
    assert second["kind"] == "draft_ready" and second["draft"]["id"] == first["draft"]["id"]
    assert "CONTC number: 7001" in second["answer"] and "Please confirm" in second["answer"]
    got = fields(draft_of(client, second))
    assert (got["contc_number"]["value"], got["contc_number"]["status"]) == ("7001", "entered")
    assert got["deponent_joined_on"]["value"] == "12.06.2023"
    assert (got["interim_order"]["value"], got["interim_order"]["status"]) == ("no", "check")
    assert got["deponent_name"]["value"] is None and got["deponent_age"]["value"] is None
    [about] = [q for q in second["questions"] if q.startswith("About the officer")]
    assert "name" in about and "age" in about and "joined" not in about
    with engine.connect() as conn:
        kinds = set(conn.execute(text("SELECT kind FROM generations")).scalars())
    assert "draft_answer" in kinds

    # A question is still answered as a question, and "thanks" costs no call; both keep the draft.
    model.answers, model.intent = [], "question"
    model.pick = FormatPick(format="not_a_request", evidence="")
    reply = chat(client, order, "What did the court say?", **asked).json()
    assert reply["kind"] == "insufficient_context"


def test_thanks_does_not_lose_the_open_questions(
    client: TestClient, order: str, model: Model
) -> None:
    model.pick = FormatPick(format="speaking_order", evidence="the speaking order")
    first = chat(client, order, "Write the speaking order").json()
    asked = {"conversation_id": first["conversation_id"]}
    assert chat(client, order, "thanks", **asked).json()["kind"] == "chat"
    assert not model.calls(DRAFT_ANSWER_SYSTEM_PROMPT)
    model.answers = [("petitioner_post", "Head Clerk"), ("decision", "Claim rejected")]
    reply = chat(client, order, "He was Head Clerk and we reject the claim", **asked).json()
    got = fields(draft_of(client, reply))
    assert got["petitioner_post"]["value"] == "Head Clerk"
    # The decision is never taken as settled until the officer confirms it on the draft.
    assert (got["decision"]["value"], got["decision"]["status"]) == ("Claim rejected", "check")


def change(action: str, target: str, text: str = "", heading: str = "") -> DraftChange:
    return DraftChange(action=action, target=target, text=text, heading=heading, source="")  # type: ignore[arg-type]


def test_paragraphs_are_removed_added_and_changed_in_the_chat(
    client: TestClient, order: str, model: Model
) -> None:
    model.pick = FormatPick(
        format="show_cause_wa_pending", evidence="W.A. No. 2001/2024 is pending"
    )
    first = chat(client, order, PENDING).json()
    asked = {"conversation_id": first["conversation_id"]}
    before = paragraphs(draft_of(client, first))
    assert before[1].startswith("That, I have studied the contempt petition")

    model.changes = [
        change("remove", "P2"),
        change("add", "P4", "That, the claim was received late.", "DELAY"),
        change("add", "P4", "That, the file is with the Finance Department."),
        change("replace", "P1", "That, I joined on 01.01.1999."),  # a date nobody gave
    ]
    reply = chat(client, order, "remove paragraph 2 and say the claim came late", **asked).json()
    assert reply["draft"]["id"] == first["draft"]["id"]
    assert "removed" in reply["answer"] and "claim was received late" in reply["answer"]
    draft = draft_of(client, reply)
    after = paragraphs(draft)
    assert after[:3] == [before[0], *before[2:4]]  # everything else is as it was, renumbered
    assert after[3:5] == [
        "That, the claim was received late.",
        "That, the file is with the Finance Department.",
    ]
    assert "Paragraphs 01 are true to the best of my knowledge" in after[-1]
    assert "Paragraphs 02 to 05 are true to my information" in after[-1]
    codes = {i["code"]: i["severity"] for i in draft["issues"]}
    assert codes["unconfirmed_edits"] == "blocking"
    assert codes["paragraph_removed"] == codes["added_from_records"] == "warning"

    # Put one back on the draft, confirm the rest.
    removed = next(e for e in draft["edits"] if e["action"] == "remove")
    saved = client.patch(
        f"{API}/drafts/{draft['id']}",
        json={"revision": draft["revision"], "undo_edits": [removed["key"]], "confirm": ["edits"]},
    ).json()
    assert paragraphs(saved)[1] == before[1]
    assert "unconfirmed_edits" not in {i["code"] for i in saved["issues"]}
    assert all(e["confirmed"] for e in saved["edits"])

    # An added paragraph can be reworded, which must be confirmed again.
    model.changes = [change("replace", "P6", "That, the claim was received very late.")]
    again = draft_of(client, chat(client, order, "say very late", **asked).json())
    assert "That, the claim was received very late." in paragraphs(again)
    assert "unconfirmed_edits" in {i["code"] for i in again["issues"]}


def test_an_edit_asked_for_later_still_reaches_the_draft(
    client: TestClient, order: str, model: Model
) -> None:
    model.pick = FormatPick(format="speaking_order", evidence="the speaking order")
    first = chat(client, order, "Write the speaking order").json()
    asked = {"conversation_id": first["conversation_id"]}
    model.intent = "question"
    model.pick = FormatPick(format="not_a_request", evidence="")
    chat(client, order, "What did the court say?", **asked)
    model.intent, model.changes = "letter_edit", [change("remove", "P6")]
    reply = chat(client, order, "remove the line that all concerned be informed", **asked).json()
    assert reply["draft"]["id"] == first["draft"]["id"], reply
    model.changes, model.intent = [], "letter_edit"
    unclear = chat(client, order, "change it a bit", **asked).json()
    assert unclear["kind"] == "chat" and "could not tell what to change" in unclear["answer"]

    model.rule_not_found = True
    none = chat(client, order, "add the rule on festival bonus", **asked).json()
    assert "did not find that rule in the manual" in none["answer"]


def paragraphs(draft: dict) -> list[str]:  # type: ignore[type-arg]
    """The numbered paragraphs of an affidavit's preview."""
    return ["".join(r["text"] for r in b["runs"]) for b in draft["preview"] if b["number"]]


@pytest.fixture
def book(engine: Engine, tmp_path: Path, model: Model) -> tuple[TestClient, str]:
    """The app with a built-in rule book, and the book's id."""
    shipped = manual(tmp_path / "books")
    app = build_app(tmp_path, llm=model.llm, books=[shipped])
    app.state.container.library.load()
    return TestClient(app), str(shipped.document_id)


def test_in_the_rule_book_the_officer_tells_the_case_and_gets_the_same_format(
    book: tuple[TestClient, str], model: Model
) -> None:
    client, manual_id = book
    model.pick = FormatPick(
        format="show_cause_wa_pending_rules", evidence="order is against the rules"
    )
    request = "our appeal W.A. 2001/2024 is pending, order is against the rules. make the reply"
    first = chat(client, manual_id, request).json()
    draft = draft_of(client, first)
    assert draft["pages_total"] is None
    assert client.get(f"{API}/drafts").json()[0]["order"] is None
    got = fields(draft)
    assert (got["wa_number"]["value"], got["wa_number"]["status"]) == ("2001", "entered")
    # The faked extraction proposes facts that are not in the request: none is taken as true.
    assert "found" not in {f["status"] for f in draft["fields"]}
    assert not draft["can_export"]
    assert "not a court order" in first["answer"] and first["questions"]
    assert not any("law" in q for q in first["questions"])

    talk = first["conversation_id"]
    model.answers = [
        ("relief_sought", "sanction his full pension"),
        ("court_direction", "The petitioner shall be paid within three months."),
    ]
    reply = "He asked the court to sanction his full pension. The court said: The petitioner "
    reply += "shall be paid within three months."
    draft = draft_of(client, chat(client, manual_id, reply, conversation_id=talk).json())
    assert fields(draft)["relief_sought"]["value"] == "sanction his full pension"
    said = " ".join(run["text"] for b in draft["preview"] for run in b.get("runs", []))
    assert "Court for sanction his full pension" in said
    assert [r["law"] for r in draft["rules"]] == [PENSION]  # looked up once the claim is known
    assert PENSION in fields(draft)["rules_relied_on"]["value"]
    again = client.post(f"{API}/drafts/{draft['id']}/reread", json={"revision": draft["revision"]})
    assert again.status_code == 422


def test_in_the_rule_book_the_court_s_words_must_be_the_officer_s(
    book: tuple[TestClient, str], model: Model
) -> None:
    client, manual_id = book
    model.directions = []
    model.pick = FormatPick(format="show_cause_wa_pending", evidence="writ appeal is pending")
    first = chat(client, manual_id, "writ appeal is pending, make the affidavit").json()
    talk = first["conversation_id"]
    model.answers = [("court_direction", "Pay him at once."), ("wp_number", "11")]
    draft = draft_of(
        client, chat(client, manual_id, "W.P. number is 11", conversation_id=talk).json()
    )
    assert draft["directions"] == []
    model.answers = [("court_direction", "Decide the claim in two months.")]
    words = "The court said Decide the claim in two months."
    draft = draft_of(client, chat(client, manual_id, words, conversation_id=talk).json())
    assert [(d["text"], d["status"]) for d in draft["directions"]] == [
        ("Decide the claim in two months.", "entered")
    ]


def test_a_letter_that_is_not_about_a_case_is_still_written_from_the_rule_book(
    book: tuple[TestClient, str], model: Model
) -> None:
    client, manual_id = book
    reply = chat(client, manual_id, "Write a letter to the Principal about the leave rule").json()
    assert reply["kind"] == "letter_needs_info"
    assert not model.calls(FORMAT_PICK_SYSTEM_PROMPT)
