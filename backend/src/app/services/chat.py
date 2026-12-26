"""One chat turn: route to question answering, letter drafting or a fixed reply, then persist."""

import logging
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace
from textwrap import shorten
from typing import Any

from sqlalchemy.orm import Session

from app.core.dates import todays_date_line
from app.core.errors import (
    DocumentNeedsReprocessing,
    LetterChanged,
    NotFoundError,
    ValidationFailed,
)
from app.drafting.letter import letter_document, letter_file_name
from app.drafting.questions import MAX_QUESTIONS
from app.drafting.word import LETTER, to_docx
from app.prompt import (
    ATTACH_ORDER_HINT,
    DRAFT_ANSWER_PROMPT_VERSION,
    DRAFT_CHANGE_UNCLEAR,
    DRAFT_REQUEST_UNCLEAR,
    FORMAT_PICK_PROMPT_VERSION,
    INTENT_PROMPT_VERSION,
    LETTER_NEEDS_INFO_INTRO,
    SUGGESTED_TOPIC_QUESTION,
    WHICH_CASE_QUESTION,
    TranscriptTurn,
    render_draft_answered,
    render_draft_questions,
    render_draft_ready,
    render_rule_doubt,
)
from app.rag.ports import Embedder, RetrievedChunk
from app.repositories.chunks import ChunkRepository
from app.repositories.conversations import ConversationRepository, MessageRow
from app.repositories.documents import DocumentRepository, DocumentRow
from app.repositories.generations import GenerationRepository
from app.schemas.chat import (
    AttachedOrder,
    ChatHistory,
    ChatHistoryItem,
    ChatListItem,
    ChatResponse,
    CitationView,
    DraftLink,
    Kind,
    LetterSegmentView,
)
from app.schemas.drafts import DraftMessageReply, DraftView, Exchange
from app.services.drafting import LEAVE_RULE, USE_RULE, DraftingService, DraftReply
from app.services.formats import (
    FIRST_PAGES,
    FormatChoice,
    FormatPicker,
    about_a_case,
    chosen_option,
    looks_like_court_paper,
    names_a_format,
)
from app.services.grounding import rule_view
from app.services.intent import IntentClassifier, IntentResult
from app.services.letter_edits import mark_changes, own_words
from app.services.letters import LetterResponder
from app.services.order_rules import order_rules_turn
from app.services.qa import QAResponder
from app.services.rulebook import Rulebook, claim_in
from app.services.search import ensure_searchable
from app.services.shortcuts import asks_what_it_holds, match_shortcut, opens_a_question
from app.services.smalltalk import SmallTalkResponder
from app.services.suggestions import suggest_topics
from app.services.transcript import (
    LETTER_EDIT,
    HistoryItem,
    attached_order,
    finished_letter,
    last_was_clarification,
    latest_draft,
    letter_transcript,
    older_messages,
    open_draft,
    open_format_question,
    pending_letter,
    recent_turns,
    said_of_order,
    told_earlier,
    unclear_request,
    without_small_talk,
)
from app.services.turn import GenerationRecord, Turn, add_tokens

_MAX_CHATS_LISTED = 50
_TITLE_CHARS = 70
_OFFICE_TIME_ZONE = "Asia/Kolkata"  # drafts are for offices in Odisha, whatever the browser says
# Words that only a question about the attached order uses, not one about a rule.
_ABOUT_ORDER = re.compile(
    r"\b(?:orders?|court|judge|petitioners?|petition|direct(?:s|ed|ions?)?)\b", re.IGNORECASE
)

logger = logging.getLogger("app.chat")


def _normalise(text: str) -> str:
    """Case, spacing and trailing punctuation do not make a rewrite worth showing."""
    return " ".join(text.casefold().split()).rstrip("?.! ")


def _id_in(payload: Mapping[str, Any] | None, what: str) -> uuid.UUID | None:
    """The id of the draft or the order saved with a message."""
    saved = (payload or {}).get(what)
    return uuid.UUID(saved["id"]) if saved else None


def _what_was_done(reply: DraftReply, *, beside_draft: bool = False) -> str:
    to_do = sum(i.severity == "blocking" for i in reply.draft.issues)
    return render_draft_answered(
        [(f.label, f.value or "") for f in reply.filled],
        reply.changed,
        chosen=any(f.status == "check" for f in reply.filled),
        unclear_rules=reply.unclear_rules,
        rule_not_found=reply.rule_not_found,
        to_do=None if beside_draft else to_do,
    )


def _to_read(
    order: DocumentRow | None, books: Sequence[DocumentRow], message: str
) -> list[DocumentRow]:
    """With an order there are two places to look: the order first for a question about the case,
    the manual first for one about the rules."""
    if order is None:
        return list(books)
    return [order, *books] if _ABOUT_ORDER.search(message) else [*books, order]


def _typed_in(message: MessageRow) -> str:
    """The officer's own words in a letter they changed on the screen; empty for any other."""
    saved = message.payload or {}
    if "drafted" not in saved:
        return ""
    letter = [LetterSegmentView(**s) for s in saved.get("letter") or []]
    return own_words(letter) if letter else message.content


class ChatService:
    def __init__(
        self,
        *,
        session: Session,
        embedder: Embedder,
        classifier: IntentClassifier,
        qa: QAResponder,
        letters: LetterResponder,
        small_talk: SmallTalkResponder,
        formats: FormatPicker,
        drafting: DraftingService,
        rulebook: Rulebook,
        book_topics: Mapping[uuid.UUID, Sequence[str]] | None = None,
    ) -> None:
        self._book_topics = book_topics or {}
        self._session = session
        self._documents = DocumentRepository(session)
        self._chunks = ChunkRepository(session)
        self._conversations = ConversationRepository(session)
        self._generations = GenerationRepository(session)
        self._embedder = embedder
        self._classifier = classifier
        self._qa = qa
        self._letters = letters
        self._small_talk = small_talk
        self._formats = formats
        self._drafting = drafting
        self._rulebook = rulebook

    def chats(self, *, owner_id: str, document_id: uuid.UUID) -> list[ChatListItem]:
        """This person's saved chats about a document, the one used last first."""
        self._documents.get_readable(owner_id=owner_id, document_id=document_id)
        found = self._conversations.list_for_document(
            owner_id=owner_id, document_id=document_id, limit=_MAX_CHATS_LISTED
        )
        return [
            ChatListItem(
                id=chat_id,
                title=shorten(asked, _TITLE_CHARS, placeholder="\u2026") or "Chat",
                last_message_at=last,
            )
            for chat_id, asked, last in found
        ]

    def history(
        self,
        *,
        owner_id: str,
        document_id: uuid.UUID,
        conversation_id: uuid.UUID | None = None,
    ) -> ChatHistory:
        """A saved chat about a document, or the latest one, so it can be shown again after a
        reload, a logout or on another device. Someone else's document or chat is 'not found'."""
        self._documents.get_readable(owner_id=owner_id, document_id=document_id)
        conversation = (
            self._conversations.latest_for_document(owner_id=owner_id, document_id=document_id)
            if conversation_id is None
            else self._conversations.get(
                owner_id=owner_id, conversation_id=conversation_id, document_id=document_id
            )
        )
        if conversation is None:
            return ChatHistory(conversation_id=None, items=[])
        items: list[ChatHistoryItem] = []
        for message in self._conversations.list_messages(conversation_id=conversation.id):
            if message.role == "user":
                items.append(
                    ChatHistoryItem(
                        role="user",
                        text=message.content,
                        order=(message.payload or {}).get("order"),
                    )
                )
                continue
            items.append(
                ChatHistoryItem(
                    role="assistant", text=message.content, response=self._shown(message)
                )
            )
        return ChatHistory(conversation_id=conversation.id, items=items)

    @staticmethod
    def _shown(message: MessageRow) -> ChatResponse:
        """A saved reply as the page shows it."""
        saved = message.payload or {}
        kind: Kind = message.kind or "answer"  # type: ignore[assignment]
        questions = saved.get("questions")
        if questions is None and kind == "letter_needs_info":  # saved before payloads existed
            lines = message.content.removeprefix(LETTER_NEEDS_INFO_INTRO).splitlines()
            questions = [line.removeprefix("- ") for line in lines if line.startswith("- ")]
        return ChatResponse(
            kind=kind,
            answer=message.content,
            citations=[CitationView(**c) for c in message.citations or []],
            claims=saved.get("claims") or [],
            dropped_claims=saved.get("dropped_claims", 0),
            questions=questions or [],
            letter=saved.get("letter"),
            letter_revision=saved.get("letter_revision", 0),
            letter_original=saved["drafted"]["text"] if "drafted" in saved else None,
            options=saved.get("options", []),
            rule_question=saved.get("rule_question"),
            issues=saved.get("issues", []),
            interpreted_as=saved.get("interpreted_as"),
            draft=saved.get("draft"),
            conversation_id=message.conversation_id,
            message_id=message.id,
        )

    def edit_letter(
        self, *, owner_id: str, message_id: uuid.UUID, revision: int, text: str
    ) -> ChatResponse:
        """Save the officer's own changes to a finished letter. The Word file, the saved chat and
        later requests such as "make it shorter" all use the new text. No model is asked.

        The letter as first written is kept, and the changes are always compared with that, so
        typing the old words back also brings back the page they came from."""
        message = self._conversations.reply(
            owner_id=owner_id, message_id=message_id, kind="letter_ready", lock=True
        )
        if text == message.content.strip():  # nothing new, or the same save sent twice
            return self._shown(message)
        saved = dict(message.payload or {})
        if revision != saved.get("letter_revision", 0):
            raise LetterChanged()
        drafted = saved.pop("drafted", None) or {
            "text": message.content,
            "letter": saved.get("letter"),
            "citations": message.citations or [],
        }
        letter, citations = drafted["letter"], drafted["citations"]
        if text == drafted["text"].strip():
            text = drafted["text"]
        else:
            saved["drafted"] = drafted
            if letter:  # letters from before their parts were kept have no marks to update
                marked = mark_changes(text, [LetterSegmentView(**s) for s in letter])
                letter = [s.model_dump(mode="json") for s in marked]
                cited = {c.source_id for s in marked for c in s.citations}
                citations = [c for c in citations if c["source_id"] in cited]
        self._conversations.rewrite(
            message,
            content=text,
            citations=citations,
            payload={**saved, "letter": letter, "letter_revision": revision + 1},
        )
        self._session.commit()
        logger.info("letter_edited", extra={"ctx": {"message_id": str(message_id)}})
        return self._shown(message)

    def export_letter(self, *, owner_id: str, message_id: uuid.UUID) -> tuple[str, bytes]:
        """A finished letter as a Word file (name, content), with exactly the saved wording."""
        message = self._conversations.reply(
            owner_id=owner_id, message_id=message_id, kind="letter_ready"
        )
        content = to_docx(letter_document(message.content), LETTER)
        logger.info("letter_exported", extra={"ctx": {"message_id": str(message_id)}})
        return letter_file_name(message.content), content

    def handle(
        self,
        *,
        owner_id: str,
        document_id: uuid.UUID,
        message: str,
        conversation_id: uuid.UUID | None = None,
        order_id: uuid.UUID | None = None,
        timezone: str | None = None,
    ) -> ChatResponse:
        today = todays_date_line(timezone)
        document = self._documents.get_readable(owner_id=owner_id, document_id=document_id)
        ensure_searchable(document, self._embedder)

        history: list[HistoryItem] = []
        if conversation_id is None:
            conversation = self._conversations.create(owner_id=owner_id, document_id=document_id)
        else:
            conversation = self._conversations.get(
                owner_id=owner_id, conversation_id=conversation_id, document_id=document_id
            )
            history = [
                HistoryItem(
                    role=m.role,
                    kind=m.kind,
                    content=m.content,
                    draft_id=_id_in(m.payload, "draft"),
                    order_id=_id_in(m.payload, "order"),
                    typed=_typed_in(m),
                    refers_back=bool((m.payload or {}).get("refers_back")),
                )
                for m in self._conversations.list_messages(conversation_id=conversation.id)
            ]

        in_book = document_id in self._book_topics
        if order_id is not None and not in_book:
            raise ValidationFailed("A court order can be attached only in the chat of the manual.")
        order = self._order(owner_id, order_id or attached_order(history), new=bool(order_id))
        case_id = order.id if order else document_id  # what the facts of a case are read from
        court_order = order is not None or (
            not in_book and self._can_compare(owner_id, document_id)
        )

        # The chat belongs to the person asking; the text belongs to whoever owns the document.
        text_owner = document.owner_id
        if document_id in self._book_topics:
            topics = list(self._book_topics[document_id])
        else:
            topics = suggest_topics(
                self._chunks.section_labels(owner_id=text_owner, document_id=document_id)
            )
        recent, older = recent_turns(history), older_messages(history)
        history = without_small_talk(history)
        picked_topic = message in topics and not pending_letter(history)
        typed = message
        # The reply to "which person do you mean?" completes the request that raised the question.
        unclear = unclear_request(history)
        if picked_topic or match_shortcut(message, awaiting_reply=True) is not None:
            unclear = None
        if unclear is not None:
            message, history = f"{unclear}\n{message}", history[:-2]
        drafted = open_draft(history) if unclear is None else None
        turn: Turn | None = None
        if drafted is not None and order is not None and order_id and not names_a_format(message):
            turn = self._from_order(owner_id, drafted, order.id, message)
        elif drafted is not None and not picked_topic:
            turn = self._change_draft(owner_id, drafted, message)
        if turn is not None:
            intent = IntentResult(intent="letter", standalone_question=message)
            choice, asked = None, [message]
        else:
            intent, choice, asked = self._understand(
                message,
                history,
                recent,
                older,
                owner_id,
                case_id,
                in_book=in_book and order is None,
                court_order=court_order,
                picked_topic=picked_topic,
                settled=unclear is not None or order is not None,
            )
            # "how many rules are there in total" says which document only once it is reworded.
            if (
                in_book
                and order is None
                and intent.intent == "question"
                and asks_what_it_holds(intent.standalone_question, document.filename)
            ):
                intent = replace(intent, intent="about_contents")
            changing = latest_draft(history) if intent.intent == "letter_edit" else None
            if changing is not None:
                if changing != drafted:  # otherwise it was tried above
                    turn = self._change_draft(owner_id, changing, message)
                turn = turn or Turn(
                    kind="chat",
                    text=DRAFT_CHANGE_UNCLEAR,
                    prompt_version=DRAFT_ANSWER_PROMPT_VERSION,
                    reason="change_unclear",
                )
        if turn is None and intent.earlier == "unclear":
            turn = Turn(
                kind="clarification",
                text=WHICH_CASE_QUESTION,
                prompt_version=INTENT_PROMPT_VERSION,
                reason="case_unclear",
            )
        interpreted_as: str | None = None
        editing = intent.intent == "letter_edit" and turn is None
        refers_back = intent.earlier != "no"
        if turn is not None:
            pass
        elif choice is not None and choice.outcome in ("draft", "ask"):
            turn = self._court_document(
                choice,
                asked,
                owner_id,
                case_id,
                earlier=told_earlier(history, refers_back=refers_back),
            )
        elif intent.intent == "letter" or intent.intent == "letter_edit":
            rules, searched = self._rules_for(owner_id, case_id, attached=order is not None)
            turn = self._letters.draft(
                transcript=letter_transcript(
                    history, message, editing=editing, refers_back=refers_back
                ),
                owner_id=owner_id if order else text_owner,
                document_id=str(case_id),
                today=today,
                rules=rules,
            )
            turn.generations[:0] = searched
        elif intent.intent == "order_rules":
            turn = self._order_rules(owner_id, case_id, history, message)
        elif intent.intent in ("question", "off_topic") or (
            intent.intent == "about_contents" and not document.built_in
        ):
            # The router can't see the document, so "off topic" is only a guess: search anyway,
            # and use the friendlier reply only when the document really has nothing.
            off_topic = intent.intent == "off_topic"
            # With an order attached there are two places to look: the order first for a question
            # about the case, the manual first for one about the rules.
            read = [(text_owner, document_id)]
            if order is not None:
                about_order = bool(order_id) or bool(_ABOUT_ORDER.search(message))
                read.insert(0 if about_order else 1, (owner_id, order.id))
            turn = self._answer(
                read,
                question=intent.standalone_question,
                typed=None if picked_topic else message,
                allow_clarification=not (
                    off_topic
                    or picked_topic
                    or unclear is not None
                    or last_was_clarification(history)
                ),
                today=today,
            )
            if off_topic and turn.kind == "insufficient_context":
                refusal = turn
                turn = self._small_talk.reply(
                    "off_topic", owner_id=owner_id, document=document, topics=topics
                )
                turn.model = refusal.model
                turn.tokens_in, turn.tokens_out = refusal.tokens_in, refusal.tokens_out
                turn.retrieved, turn.expanded = refusal.retrieved, refusal.expanded
                turn.timings_ms = refusal.timings_ms
                turn.generations = refusal.generations
            elif not picked_topic and _normalise(intent.standalone_question) != _normalise(message):
                interpreted_as = intent.standalone_question
            if (
                turn.kind == "insufficient_context"
                and in_book
                and order is None
                and _ABOUT_ORDER.search(message)
            ):
                turn.text += ATTACH_ORDER_HINT
        else:
            turn = self._small_talk.reply(
                intent.intent,
                owner_id=owner_id,
                document=document,
                topics=topics,
                message=message,
            )

        tokens_in = add_tokens(intent.tokens_in, turn.tokens_in)
        tokens_out = add_tokens(intent.tokens_out, turn.tokens_out)
        if choice is not None and choice.generation is not None:
            tokens_in = add_tokens(tokens_in, choice.generation.tokens_in)
            tokens_out = add_tokens(tokens_out, choice.generation.tokens_out)
        reply = self._save(
            owner_id,
            conversation.id,
            typed,
            turn,
            intent.model,
            tokens_in,
            tokens_out,
            message_kind=LETTER_EDIT if editing else None,
            order=AttachedOrder(id=order.id, filename=order.filename)
            if order is not None and order_id
            else None,
            interpreted_as=interpreted_as,
            refers_back=refers_back,
            generations=[
                intent.generation,
                choice.generation if choice else None,
                *turn.generations,
            ],
        )
        self._session.commit()

        logger.info(
            "chat_turn",
            extra={
                "ctx": {
                    "document_id": str(document_id),
                    "conversation_id": str(conversation.id),
                    "intent": intent.intent,
                    "kind": turn.kind,
                    "reason": turn.reason,
                    "retrieved": turn.retrieved,
                    "expanded": turn.expanded,
                    "drafts": turn.drafts,
                    "rewritten": interpreted_as is not None,
                    "earlier": intent.earlier,
                    "cited": len(turn.citations),
                    "dropped_claims": turn.dropped_claims,
                    "unknown_citations": turn.unknown_citations,
                    "tokens_in": tokens_in,
                    "tokens_out": tokens_out,
                    "timings_ms": turn.timings_ms,
                }
            },
        )
        return ChatResponse(
            kind=turn.kind,
            answer=turn.text,
            citations=turn.citations,
            claims=turn.claims,
            dropped_claims=turn.dropped_claims if turn.kind == "answer" else 0,
            questions=turn.questions,
            letter=turn.letter,
            options=turn.options,
            rule_question=turn.rule_question,
            issues=turn.issues,
            interpreted_as=interpreted_as,
            draft=turn.draft,
            conversation_id=conversation.id,
            message_id=reply,
        )

    def _answer(
        self,
        read: Sequence[tuple[str, uuid.UUID]],
        *,
        question: str,
        typed: str | None,
        allow_clarification: bool,
        today: str | None,
    ) -> Turn:
        """The answer from the first of these documents (owner, id) that has one."""
        (owner_id, document_id), *others = read
        # While there is another place to look, look there instead of asking what is meant.
        turn = self._qa.answer(
            question=question,
            typed=typed,
            owner_id=owner_id,
            document_id=str(document_id),
            allow_clarification=allow_clarification and not others,
            today=today,
        )
        if turn.kind != "insufficient_context" or not others:
            return turn
        found = self._answer(
            others,
            question=question,
            typed=typed,
            allow_clarification=allow_clarification,
            today=today,
        )
        found.generations = [*turn.generations, *found.generations]
        found.tokens_in = add_tokens(turn.tokens_in, found.tokens_in)
        found.tokens_out = add_tokens(turn.tokens_out, found.tokens_out)
        return found

    def _order(self, owner_id: str, order_id: uuid.UUID | None, *, new: bool) -> DocumentRow | None:
        """The court order attached in the chat; None when there is none, or when one attached
        earlier has been deleted since."""
        if order_id is None:
            return None
        try:
            order = self._documents.get(owner_id=owner_id, document_id=order_id)
        except NotFoundError:
            if new:
                raise
            return None
        ensure_searchable(order, self._embedder)
        return order

    def _can_compare(self, owner_id: str, document_id: uuid.UUID) -> bool:
        """Whether the open document is a court paper and there is a manual to compare it with."""
        return bool(self._book_topics) and looks_like_court_paper(
            self._drafting.source(owner_id=owner_id, document_id=document_id, first=FIRST_PAGES)
        )

    def _order_rules(
        self, owner_id: str, order_id: uuid.UUID, history: Sequence[HistoryItem], message: str
    ) -> Turn:
        """Which rules of the manual the court order comes under."""
        pages = self._drafting.source(owner_id=owner_id, document_id=order_id)
        if not pages:
            raise DocumentNeedsReprocessing()
        rules, records = self._rulebook.for_order(pages, told=said_of_order(history, message))
        return order_rules_turn(rules, records, offer_document=latest_draft(history) is None)

    def _rules_for(
        self, owner_id: str, document_id: uuid.UUID, *, attached: bool
    ) -> tuple[list[tuple[str, RetrievedChunk]], list[GenerationRecord]]:
        """What the rule book says on the matter of a court paper. Letters from any other PDF use
        that PDF alone: a company's leave policy has nothing to do with the department's rules.
        One `attached` in the manual's chat is meant to be read with the manual."""
        pages = self._drafting.source(owner_id=owner_id, document_id=document_id)
        if not pages or not (attached or looks_like_court_paper(pages)):
            return [], []
        return self._rulebook.for_letter(claim_in(pages))

    def _from_order(
        self, owner_id: str, draft_id: uuid.UUID, order_id: uuid.UUID, message: str
    ) -> Turn | None:
        """The open document again, now with the facts and the direction read from its order."""
        try:
            draft = self._drafting.attach_order(
                owner_id=owner_id, draft_id=draft_id, document_id=order_id, message=message
            )
        except NotFoundError:  # the draft was deleted meanwhile
            return None
        return self._ready_turn(draft, because=None, said_by_officer=False)

    def _understand(
        self,
        message: str,
        history: Sequence[HistoryItem],
        recent: Sequence[TranscriptTurn],
        older: Sequence[str],
        owner_id: str,
        document_id: uuid.UUID,
        *,
        in_book: bool,
        court_order: bool,
        picked_topic: bool,
        settled: bool,
    ) -> tuple[IntentResult, FormatChoice | None, list[str]]:
        """What the message is and, when a document is wanted from a court paper, which of the
        department's formats fits, with everything the officer wrote towards it. `document_id` is
        the court paper, or the rule book when no order is open (`in_book`). `settled`: it is
        known whose case is meant, from the order or because the officer has just said so."""
        earlier = told_earlier(history, refers_back=False)
        waiting = open_format_question(history)
        if waiting is not None:
            question, said = waiting
            asked = [*said, message]
            as_letter = IntentResult(intent="letter", standalone_question=message)
            choice = chosen_option(question, message)
            if choice is None:  # typed an answer instead of picking one
                pages = self._drafting.source(owner_id=owner_id, document_id=document_id)
                choice = self._formats.pick([*earlier, *asked], pages)
            if choice.outcome != "other":
                return as_letter, choice, asked
            return (
                self._route(
                    message,
                    history,
                    recent,
                    older,
                    court_order=court_order,
                    picked_topic=picked_topic,
                ),
                choice,
                [message],
            )
        intent = self._route(
            message, history, recent, older, court_order=court_order, picked_topic=picked_topic
        )
        if intent.earlier == "unclear":
            if not settled and intent.intent in ("question", "letter"):
                return intent, None, [message]
            intent = replace(intent, earlier="yes")
        if intent.intent == "letter_edit" and latest_draft(history) is not None:
            return intent, None, [message]
        wanted = intent.intent == "letter" and not pending_letter(history)
        if not (wanted or (not picked_topic and names_a_format(message))):
            return intent, None, [message]
        pages = self._drafting.source(owner_id=owner_id, document_id=document_id)
        # In a built-in rule book the officer has no order open and tells the case in the chat.
        earlier = told_earlier(history, refers_back=intent.earlier == "yes")
        told = in_book and any(about_a_case(text) for text in (message, *earlier))
        if not (told or looks_like_court_paper(pages)):
            return intent, None, [message]
        choice = self._formats.pick([*earlier, message], pages)
        if choice.outcome == "letter":
            intent = replace(intent, intent="letter")
        return intent, choice, [message]

    def _court_document(
        self,
        choice: FormatChoice,
        asked: Sequence[str],
        owner_id: str,
        document_id: uuid.UUID,
        *,
        earlier: Sequence[str],
    ) -> Turn:
        """Prepare the document, or ask the one question that settles its format."""
        if choice.template is None:
            return Turn(
                kind="clarification",
                text=choice.question or "",
                prompt_version=FORMAT_PICK_PROMPT_VERSION,
                reason="format_unclear",
                options=choice.options,
            )
        draft = self._drafting.create(
            owner_id=owner_id,
            document_id=document_id,
            template=choice.template,
            request="\n".join(asked),
            earlier="\n".join(earlier),
        )
        return self._ready_turn(
            draft, because=choice.because, said_by_officer=choice.said_by_officer
        )

    def _ready_turn(self, draft: DraftView, *, because: str | None, said_by_officer: bool) -> Turn:
        text = render_draft_ready(
            draft.title,
            because=because,
            said_by_officer=said_by_officer,
            found=None
            if draft.pages_total is None
            else sum(f.status == "found" for f in draft.fields),
            to_do=sum(i.severity == "blocking" for i in draft.issues),
        )
        return self._draft_turn(draft, text, FORMAT_PICK_PROMPT_VERSION)

    def _change_draft(self, owner_id: str, draft_id: uuid.UUID, message: str) -> Turn | None:
        """Complete or change a court document as the officer's message says; None when it is
        about something else."""
        if match_shortcut(message, awaiting_reply=False):
            return None
        try:
            reply = self._drafting.apply_message(
                owner_id=owner_id, draft_id=draft_id, message=message
            )
        except NotFoundError:  # deleted meanwhile
            return None
        if reply is None:
            return None
        return self._draft_turn(reply.draft, _what_was_done(reply), DRAFT_ANSWER_PROMPT_VERSION)

    def message_draft(
        self,
        *,
        owner_id: str,
        draft_id: uuid.UUID,
        revision: int,
        message: str,
        earlier: Sequence[Exchange] = (),
    ) -> DraftMessageReply:
        """A message typed beside the open draft: the same changes as in the chat, on the page the
        officer is looking at, and the same answers from the manual and the court order. It is not
        part of a saved chat; what it changes is kept in the draft, where each change can be
        undone. What opens like a question is first taken as one, so that asking about a rule
        does not write it into the document."""
        reply = None
        if not match_shortcut(message, awaiting_reply=False):
            is_question = opens_a_question(message)
            if is_question:
                reply = self._answer_beside(owner_id, draft_id, message, earlier)
            if reply is None:
                done = self._drafting.apply_message(
                    owner_id=owner_id, draft_id=draft_id, message=message, revision=revision
                )
                if done is not None:
                    text = _what_was_done(done, beside_draft=True)
                    return DraftMessageReply(answer=text, draft=done.draft)
                if not is_question:
                    reply = self._answer_beside(owner_id, draft_id, message, earlier)
        if reply is None:
            draft = self._drafting.get(owner_id=owner_id, draft_id=draft_id)
            reply = DraftMessageReply(answer=DRAFT_REQUEST_UNCLEAR, draft=draft)
        return reply

    def _answer_beside(
        self, owner_id: str, draft_id: uuid.UUID, message: str, earlier: Sequence[Exchange]
    ) -> DraftMessageReply | None:
        """The answer to a question asked beside the open draft; None when it is no question."""
        draft = self._drafting.get(owner_id=owner_id, draft_id=draft_id)
        document = self._documents.get_readable(owner_id=owner_id, document_id=draft.document_id)
        order = None if document.built_in else document
        recent = [
            line
            for said in earlier
            for line in (
                TranscriptTurn(role="user", content=said.asked),
                TranscriptTurn(role="assistant", content=said.answer),
            )
        ]
        intent = self._classifier.classify(
            message,
            pending_letter=False,
            finished_letter=True,
            court_order=order is not None and bool(self._book_topics),
            recent=recent,
        )
        turn: Turn | None = None
        if order is not None and intent.intent == "order_rules":
            turn = self._order_rules(owner_id, order.id, (), message)
        elif intent.intent in ("question", "off_topic", "about_contents", "order_rules"):
            books = [
                self._documents.get_readable(owner_id=owner_id, document_id=book)
                for book in self._book_topics
            ]
            read = _to_read(order, books or [document], message)
            for paper in read:
                ensure_searchable(paper, self._embedder)
            turn = self._answer(
                [(paper.owner_id, paper.id) for paper in read],
                question=intent.standalone_question,
                typed=message,
                allow_clarification=False,
                today=todays_date_line(_OFFICE_TIME_ZONE),
            )
        records = [intent.generation, *(turn.generations if turn else [])]
        self._generations.add_many(
            owner_id=owner_id,
            conversation_id=None,
            message_id=None,
            draft_id=draft_id,
            records=[r.as_row() for r in records if r is not None],
        )
        self._session.commit()
        logger.info(
            "draft_question",
            extra={
                "ctx": {
                    "draft_id": str(draft_id),
                    "intent": intent.intent,
                    "kind": turn.kind if turn else None,
                    "cited": len(turn.citations) if turn else 0,
                }
            },
        )
        if turn is None or (turn.kind == "insufficient_context" and intent.intent == "off_topic"):
            return None
        understood = intent.standalone_question
        return DraftMessageReply(
            answer=turn.text,
            draft=draft,
            claims=turn.claims,
            citations=turn.citations,
            dropped_claims=turn.dropped_claims if turn.kind == "answer" else 0,
            interpreted_as=understood if _normalise(understood) != _normalise(message) else None,
        )

    def _draft_turn(self, draft: DraftView, text: str, prompt_version: str) -> Turn:
        """A court document, with the questions whose answers would complete it. Whether a rule
        of the manual applies is asked one rule at a time, with its page to read."""
        questions = self._drafting.questions(draft)
        asked = questions[:MAX_QUESTIONS]
        turn = Turn(
            kind="draft_ready",
            text=text + render_draft_questions(len(asked), more=len(questions) > len(asked)),
            prompt_version=prompt_version,
            questions=asked,
            draft=DraftLink(
                id=draft.id,
                template=draft.template,
                title=draft.title,
                document_id=draft.document_id,
            ),
        )
        in_doubt = [r for r in draft.rules if r.origin == "doubt"]
        if in_doubt:
            rule = in_doubt[0]
            turn.rule_question = render_rule_doubt(
                rule.provision or "A rule",
                rule.law,
                rule.states,
                rule.question,
                more=len({r.question for r in in_doubt}) - 1,
            )
            turn.options = [USE_RULE + rule.key, LEAVE_RULE + rule.key]
            turn.citations = [rule_view("S1", rule)]
        return turn

    def _route(
        self,
        message: str,
        history: Sequence[HistoryItem],
        recent: Sequence[TranscriptTurn],
        older: Sequence[str],
        *,
        court_order: bool,
        picked_topic: bool,
    ) -> IntentResult:
        """Clear cases are settled here for free; everything else asks the model."""
        if picked_topic:  # one of our own suggestion buttons
            return IntentResult(
                intent="question",
                standalone_question=SUGGESTED_TOPIC_QUESTION.format(topic=message),
            )
        letter_open = pending_letter(history)
        shortcut = match_shortcut(
            message, awaiting_reply=letter_open or last_was_clarification(history)
        )
        if shortcut is not None:
            return IntentResult(intent=shortcut, standalone_question=message)
        return self._classifier.classify(
            message,
            pending_letter=letter_open,
            finished_letter=finished_letter(history) or latest_draft(history) is not None,
            court_order=court_order,
            recent=recent,
            earlier=older,
        )

    def _save(
        self,
        owner_id: str,
        conversation_id: uuid.UUID,
        message: str,
        turn: Turn,
        intent_model: str | None,
        tokens_in: int | None,
        tokens_out: int | None,
        *,
        message_kind: str | None = None,
        interpreted_as: str | None = None,
        order: AttachedOrder | None = None,
        refers_back: bool = False,
        generations: Sequence[GenerationRecord | None] = (),
    ) -> uuid.UUID:
        about: dict[str, Any] = {}
        if order is not None:
            about["order"] = order.model_dump(mode="json")
        if refers_back:  # so that the next messages about the same letter know it too
            about["refers_back"] = True
        self._conversations.add_message(
            conversation_id=conversation_id,
            role="user",
            content=message,
            kind=message_kind,
            payload=about or None,
        )
        answerable = {
            "answer": True,
            "letter_ready": True,
            "draft_ready": True,
            "insufficient_context": False,
            "letter_needs_info": None,
            "letter_rejected": None,
            "clarification": None,
            "chat": None,
        }[turn.kind]
        saved = self._conversations.add_message(
            conversation_id=conversation_id,
            role="assistant",
            content=turn.text,
            kind=turn.kind,
            citations=[c.model_dump(mode="json") for c in turn.citations],
            payload={
                "questions": turn.questions,
                "letter": [s.model_dump(mode="json") for s in turn.letter] if turn.letter else None,
                "claims": [c.model_dump(mode="json") for c in turn.claims],
                "dropped_claims": turn.dropped_claims if turn.kind == "answer" else 0,
                "options": turn.options,
                "rule_question": turn.rule_question,
                "issues": turn.issues,
                "interpreted_as": interpreted_as,
                "draft": turn.draft.model_dump(mode="json") if turn.draft else None,
            },
            answerable=answerable,
            model=turn.model or intent_model,
            prompt_version=turn.prompt_version,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=round(sum(turn.timings_ms.values())),
        )
        self._generations.add_many(
            owner_id=owner_id,
            conversation_id=conversation_id,
            message_id=saved.id,
            records=[g.as_row() for g in generations if g is not None],
        )
        return saved.id
