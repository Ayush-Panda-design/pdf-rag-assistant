"""What the officer told earlier in the same chat reaches the next question, letter and court
document, and a long first message is used whole. The model is faked; the cases are invented."""

from collections.abc import Sequence
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from app.core.text import gist
from app.llm.base import LLMMessage
from app.prompt import (
    DRAFT_EXTRACT_SYSTEM_PROMPT,
    DRAFT_TOLD_SYSTEM_PROMPT,
    FORMAT_PICK_SYSTEM_PROMPT,
    FORMAT_QUESTION,
    INTENT_SYSTEM_PROMPT,
    LETTER_SYSTEM_PROMPT,
    WHICH_CASE_QUESTION,
    FormatPick,
)
from app.services.transcript import (
    HistoryItem,
    letter_transcript,
    older_messages,
    open_format_question,
    recent_turns,
    told_earlier,
    unclear_request,
)
from tests.helpers import qa_output, system_of
from tests.test_attached_orders import Case
from tests.test_format_detection import draft_of, fields

LECTURER = "Mohan Testkumar was a lecturer in Example College and retired on 31.05.2019."
CLERK = "Asha Placeholder was a head clerk in Exampur High School and died on 04.03.2021."
FOR_HIM = "now write a letter for him to the Director"


@pytest.fixture(autouse=True)
def _empty_tables(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE documents, officer_profiles, outbox, rate_events CASCADE"))


@pytest.fixture
def case(engine: Engine, tmp_path: Path) -> Case:
    found = Case(tmp_path)
    found.model.qa = lambda _messages: qa_output(answer="Thirty years.", citations=["S1"])
    return found


def _asks(case: Case, message: str, talk: str | None = None, *, earlier: str = "no") -> str:
    case.model.intent, case.model.earlier = "question", earlier
    return str(case.say(message, **({"conversation_id": talk} if talk else {}))["conversation_id"])


def _writes(case: Case, message: str, talk: str, *, earlier: str) -> dict:  # type: ignore[type-arg]
    case.model.intent, case.model.earlier = "letter", earlier
    return case.say(message, conversation_id=talk)


def _last(case: Case, system: str) -> str:
    calls: list[Sequence[LLMMessage]] = [
        c for c in case.model.llm.calls if system_of(c).startswith(system)
    ]
    return calls[-1][-1].content


# --- questions ----------------------------------------------------------------------------------


def test_a_question_is_understood_with_all_that_was_told_before(case: Case) -> None:
    long_story = f"{'The file is old. ' * 40}{LECTURER}"  # far beyond the first 400 characters
    talk = _asks(case, long_story)
    for question in ("What is gratuity?", "Who sanctions it?", "By when?"):
        assert LECTURER in _last(case, INTENT_SYSTEM_PROMPT)
        _asks(case, question, talk)
    _asks(case, "is he eligible for pension?", talk, earlier="yes")
    read = _last(case, INTENT_SYSTEM_PROMPT)
    assert read.index(LECTURER) < read.index("Recent conversation") < read.index("By when?")


def test_another_chat_knows_nothing_of_it(case: Case) -> None:
    _asks(case, LECTURER)
    _asks(case, "is he eligible for pension?")
    assert "Testkumar" not in _last(case, INTENT_SYSTEM_PROMPT)


# --- letters ------------------------------------------------------------------------------------


def test_a_letter_for_him_is_written_from_what_was_told_before(case: Case) -> None:
    talk = _asks(case, f"{LECTURER} Which rule applies?")
    reply = _writes(case, FOR_HIM, talk, earlier="yes")
    assert reply["kind"] == "letter_needs_info"
    asked = _last(case, LETTER_SYSTEM_PROMPT)
    assert asked.index(LECTURER) < asked.index(FOR_HIM)

    # The next message completes the same letter, which still knows it.
    _writes(case, "I am his son", talk, earlier="no")
    asked = _last(case, LETTER_SYSTEM_PROMPT)
    assert asked.index(LECTURER) < asked.index(FOR_HIM) < asked.index("I am his son")


def test_a_letter_about_something_else_does_not_get_it(case: Case) -> None:
    talk = _asks(case, LECTURER)
    _writes(case, "Write a leave letter for Farhan", talk, earlier="no")
    assert "Testkumar" not in _last(case, LETTER_SYSTEM_PROMPT)


def test_it_asks_whom_a_letter_is_about_when_that_is_not_clear(case: Case) -> None:
    talk = _asks(case, LECTURER)
    _asks(case, CLERK, talk)
    reply = _writes(case, "write a letter about that case", talk, earlier="unclear")
    assert (reply["kind"], reply["answer"]) == ("clarification", WHICH_CASE_QUESTION)
    assert not case.model.calls(LETTER_SYSTEM_PROMPT)

    # The answer completes the request, and it is not asked twice.
    reply = _writes(case, "the lecturer", talk, earlier="unclear")
    assert reply["kind"] == "letter_needs_info"
    asked = _last(case, LETTER_SYSTEM_PROMPT)
    assert LECTURER in asked and "write a letter about that case\nthe lecturer" in asked
    saved = case.client.get(f"/api/v1/chat/history?document_id={case.manual}").json()["items"]
    assert [i["text"] for i in saved if i["role"] == "user"][-1] == "the lecturer"

    _writes(case, "I am his son", talk, earlier="no")
    asked = _last(case, LETTER_SYSTEM_PROMPT)
    assert LECTURER in asked and "write a letter about that case" in asked


def test_thanks_after_that_question_does_not_start_the_letter(case: Case) -> None:
    talk = _asks(case, LECTURER)
    _writes(case, "write a letter about that case", talk, earlier="unclear")
    reply = case.say("thank you", conversation_id=talk)
    assert not case.model.calls(LETTER_SYSTEM_PROMPT) and reply["answer"] != WHICH_CASE_QUESTION


# --- court documents ----------------------------------------------------------------------------


def test_the_order_for_this_case_is_prepared_from_what_was_told_before(case: Case) -> None:
    told = f"The High Court directed us to decide a claim. {LECTURER} File number: HE-1-2026."
    talk = _asks(case, told)
    request = "prepare the speaking order, for this case the college is Example College"
    case.model.pick = FormatPick(format="speaking_order", evidence="prepare the speaking order")
    case.model.told = [("file_number", "HE-1-2026"), ("institution", "Example College")]
    reply = _writes(case, request, talk, earlier="yes")
    got = fields(draft_of(case.client, reply))
    # Told before the request: it may be about somebody else, so the officer confirms it.
    assert (got["file_number"]["value"], got["file_number"]["status"]) == ("HE-1-2026", "check")
    assert got["institution"]["status"] == "entered"
    for system in (
        FORMAT_PICK_SYSTEM_PROMPT,
        DRAFT_EXTRACT_SYSTEM_PROMPT,
        DRAFT_TOLD_SYSTEM_PROMPT,
    ):
        assert LECTURER in _last(case, system)


SPEAKING = FormatPick(format="speaking_order", evidence="Write the speaking order")
REASONS = [
    "The appointment of the petitioner was never sent to the Director for approval.",
    "The petitioner was heard in person on 15.09.2026.",
]
LONG = f"""Write the speaking order. We are rejecting the claim.
{"Keep the language formal and polite. " * 90}
The college never sent his appointment to the Director for approval.
Also state that he was heard in person on 15.09.2026."""


def test_the_officer_s_own_reasons_stand_in_the_order_from_one_message(case: Case) -> None:
    assert 2000 < len(LONG) < 8000
    case.model.pick = SPEAKING
    invented = "The petitioner was warned on 01.01.2001."
    case.model.points = [*REASONS, invented]
    draft = draft_of(case.client, case.say(LONG, order_id=case.order))
    reasons = fields(draft)["reasons"]
    lines = reasons["value"].splitlines()
    assert lines[-2:] == REASONS and len(lines) > 2  # after the rules of the manual
    assert invented not in reasons["value"]  # nobody wrote that date
    assert reasons["status"] == "check" and draft["can_export"] is False


def test_an_affidavit_gets_the_officer_s_point_as_a_paragraph_to_confirm(case: Case) -> None:
    point = "That, the college was asked for the service records on 10.02.2026."
    case.model.points = [point]
    request = (
        "W.A. 2001/2024 is pending as the order goes against the pension rules. Make the reply. "
        "Also say: we asked the college for the service records on 10.02.2026."
    )
    draft = draft_of(case.client, case.say(request, order_id=case.order))
    [edit] = draft["edits"]
    assert (edit["action"], edit["text"], edit["confirmed"]) == ("add", point, False)
    shown = ["".join(r["text"] for r in b["runs"]) for b in draft["preview"] if "runs" in b]
    at = next(i for i, t in enumerate(shown) if point in t)
    assert "status report" in shown[at - 1] and "highest regard" in shown[at + 1]


def test_the_model_is_told_what_an_affidavit_says_anyway(case: Case) -> None:
    request = (
        "W.A. 2001/2024 is pending as the order goes against the pension rules. Make the reply."
    )
    case.say(f"{request} Also say that he was informed on 10.02.2026.", order_id=case.order)
    asked = _last(case, DRAFT_TOLD_SYSTEM_PROMPT)
    assert "The document already says:" in asked and "pending adjudication" in asked

    # Reasons for a decision are not compared: one too many is better than one lost.
    case.model.pick = SPEAKING
    case.say(LONG, order_id=case.order)
    assert "The document already says:" not in _last(case, DRAFT_TOLD_SYSTEM_PROMPT)


def test_an_affidavit_does_not_say_the_same_thing_twice(case: Case) -> None:
    request = (
        "W.A. 2001/2024 is pending as the order goes against the pension rules. Make the reply. "
        "The petitioner had filed the writ petition. I have not studied the contempt petition."
    )
    other = "That, I have not studied the contempt petition."
    case.model.points = [
        "That, I have studied the contempt petition.",
        "That, the petitioner had earlier filed the writ petition.",
        other,
    ]
    draft = draft_of(case.client, case.say(request, order_id=case.order))
    assert [edit["text"] for edit in draft["edits"]] == [other]


def test_the_officer_s_reasons_stay_when_the_order_is_read_again(case: Case) -> None:
    case.model.pick, case.model.points = SPEAKING, REASONS
    draft = draft_of(case.client, case.say(LONG, order_id=case.order))
    again = case.client.post(
        f"/api/v1/drafts/{draft['id']}/reread", json={"revision": draft["revision"]}
    )
    assert again.status_code == 200, again.text
    assert fields(again.json())["reasons"]["value"] == fields(draft)["reasons"]["value"]


def test_a_message_longer_than_the_limit_is_refused(case: Case) -> None:
    body = {"document_id": case.manual, "message": "x" * 8001}
    assert case.client.post("/api/v1/chat", json=body).status_code == 422


# --- which messages belong to what, without a database --------------------------------------------


def _user(said: str, *, back: bool = False) -> HistoryItem:
    return HistoryItem("user", None, said, refers_back=back)


def _app(kind: str, said: str = "...") -> HistoryItem:
    return HistoryItem("assistant", kind, said)


def test_the_format_question_and_the_question_whose_case_it_is_can_follow_each_other() -> None:
    talk = [
        _user(LECTURER),
        _app("answer"),
        _user("prepare the paper for that case", back=True),
        _app("clarification", WHICH_CASE_QUESTION),
    ]
    assert unclear_request(talk) == "prepare the paper for that case"
    assert open_format_question(talk) is None
    talk += [_user("the lecturer", back=True), _app("clarification", FORMAT_QUESTION)]
    assert unclear_request(talk) is None
    assert open_format_question(talk) == (
        FORMAT_QUESTION,
        ["prepare the paper for that case", "the lecturer"],
    )
    assert told_earlier(talk, refers_back=False) == [LECTURER]


def test_only_a_request_that_refers_back_gets_what_was_told() -> None:
    talk = [_user(LECTURER), _app("answer")]
    assert told_earlier(talk, refers_back=False) == []
    assert told_earlier(talk, refers_back=True) == [LECTURER]
    assert len(letter_transcript(talk, "Write a letter for Meera")) == 1


def test_an_edit_can_use_what_was_told_after_the_letter() -> None:
    talk = [_user("Write a letter"), _app("letter_ready", "Dear Sir"), _user(LECTURER)]
    talk.append(_app("answer"))
    plain = letter_transcript(talk, "Make it shorter", editing=True)
    assert [t.content for t in plain] == ["Write a letter", "Dear Sir", "Make it shorter"]
    turns = letter_transcript(talk, "add his retirement date", editing=True, refers_back=True)
    assert LECTURER in turns[0].content and [t.content for t in turns[1:3]] == [
        "Write a letter",
        "Dear Sir",
    ]


def test_the_newest_is_kept_when_more_was_told_than_fits() -> None:
    talk: list[HistoryItem] = []
    for n in range(20):
        talk += [_user(f"fact {n}: " + "x" * 1000), _app("answer")]
    told = told_earlier(talk, refers_back=True)
    assert told[-1].startswith("fact 19") and not any(t.startswith("fact 0:") for t in told)
    assert sum(map(len, told)) < 9000
    older = older_messages(talk)
    assert older[-1].startswith("fact 16") and recent_turns(talk)[0].content.startswith("fact 17")


def test_a_long_text_is_shortened_in_the_middle() -> None:
    assert gist("short", 100) == "short"
    short = gist("what is wanted " + "x" * 500 + " the details", 60)
    assert short.startswith("what is wanted") and short.endswith("the details") and len(short) < 70
