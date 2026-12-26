"""Court-document drafts: read the attached order, let the officer check and complete the facts,
render the department's format and export it to Word.

The model proposes facts from the order with page and quote, rules from the rule book, and what an
officer's chat message fills in or changes; app.drafting checks each against the text it came
from. The document's wording comes from the template the officer chose and their own changes.
Nothing is exported while a check blocks it.
"""

import logging
import re
import time
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import (
    AppError,
    DetailRefused,
    DocumentNeedsReprocessing,
    DocumentNotReady,
    DraftChanged,
    DraftHasIssues,
    ParagraphRefused,
    ValidationFailed,
)
from app.core.text import gist
from app.drafting.changes import (
    TypedChange,
    add_points,
    apply_changes,
    apply_typed,
    editable,
    field_line,
    keep_own_lines,
    show,
    without_repeats,
)
from app.drafting.checks import Issue, blocking, check_edits, check_rules
from app.drafting.edits import Change, undo
from app.drafting.evidence import PageText, find_quote, tidy
from app.drafting.fields import (
    Direction,
    Facts,
    FieldState,
    InvalidValue,
    clean_value,
)
from app.drafting.intake import (
    Proposal,
    accept_directions,
    accept_facts,
    facts_in_request,
    facts_told,
    may_give_details,
)
from app.drafting.questions import (
    DIRECTION_LINE,
    DIRECTION_QUESTION,
    accept_answers,
    accept_direction,
    questions,
)
from app.drafting.rules import Rule, about_pension, doubts, settle
from app.drafting.templates import EXTRACT_SPECS, PROFILE_SPECS, TEMPLATES
from app.drafting.word import to_docx
from app.llm.base import LLMClient, LLMMessage
from app.prompt import (
    DRAFT_ANSWER_PROMPT_VERSION,
    DRAFT_EXTRACT_PROMPT_VERSION,
    DRAFT_TOLD_PROMPT_VERSION,
    DraftAnswers,
    DraftExtraction,
    DraftTold,
    build_draft_answer_messages,
    build_draft_extract_messages,
    build_draft_told_messages,
)
from app.repositories.documents import DocumentRepository
from app.repositories.drafts import (
    DocumentPageRepository,
    DraftConflict,
    DraftRepository,
    DraftRow,
    OfficerProfileRepository,
)
from app.repositories.generations import GenerationRepository
from app.schemas.drafts import (
    DirectionView,
    DraftSummary,
    DraftView,
    EditableView,
    EditView,
    FieldView,
    IssueView,
    ParagraphChange,
    PreviewBlock,
    ProfileView,
    RuleView,
    TemplateView,
)
from app.services.rulebook import Rulebook, case_in, claim_in
from app.services.turn import generation_record

logger = logging.getLogger("app.drafting")

IST = timezone(timedelta(hours=5, minutes=30))
# How much of the PDF the model reads. A court order is a few pages; a longer upload is read
# from the start, and the draft says how much was read.
MAX_SOURCE_CHARS = 80_000
MAX_DRAFTS_LISTED = 100
MAX_ORDER_CHARS = 20_000  # shown again when the officer changes the draft in the chat
_MAX_TOLD_CHARS = 16_000  # of what the officer wrote about the case, kept with the draft
_MAX_JUDGED_CHARS = 4000  # of that, to judge which rules fit
# The buttons under a question about a rule of the manual; the rule's key follows.
USE_RULE, LEAVE_RULE = "Yes, use ", "No, leave out "
_ABOUT_RULES = re.compile(
    r"\b(?:rules?|sections?|acts?|laws?|manual|provisions?|clauses?|details?|detailed|explain)\b",
    re.IGNORECASE,
)


def today_in_india() -> date:
    return datetime.now(IST).date()


@dataclass(frozen=True)
class DraftReply:
    """A draft after the officer's chat message was applied to it."""

    draft: DraftView
    filled: list[FieldView]
    changed: list[str]  # in words, for the officer
    unclear_rules: list[str]  # found, but the scan is not clear enough to write them
    rule_not_found: bool


class DraftingService:
    def __init__(
        self,
        *,
        session: Session,
        llm: LLMClient,
        temperature: float,
        rulebook: Rulebook,
        today: Callable[[], date] = today_in_india,
        max_source_chars: int = MAX_SOURCE_CHARS,
    ) -> None:
        self._session = session
        self._llm = llm
        self._temperature = temperature
        self._rulebook = rulebook
        self._today = today
        self._max_chars = max_source_chars
        self._drafts = DraftRepository(session)
        self._profiles = OfficerProfileRepository(session)
        self._pages = DocumentPageRepository(session)

    # --- templates and profile ------------------------------------------------------------

    @staticmethod
    def templates() -> list[TemplateView]:
        return [
            TemplateView(id=t.TEMPLATE_ID, title=t.TITLE, when=t.WHEN) for t in TEMPLATES.values()
        ]

    def profile(self, owner_id: str) -> ProfileView:
        row = self._profiles.get(owner_id=owner_id)
        data = row.data if row else {}
        return ProfileView(
            fields=dict(data.get("fields") or {}), age_recorded_on=data.get("age_recorded_on")
        )

    def save_profile(self, owner_id: str, values: Mapping[str, str | None]) -> ProfileView:
        cleaned = {name: _clean(name, raw, PROFILE_SPECS) for name, raw in values.items()}
        self._store_profile(owner_id, cleaned)
        self._session.commit()
        return self.profile(owner_id)

    def _store_profile(self, owner_id: str, values: Mapping[str, str | None]) -> None:
        current = self.profile(owner_id)
        fields = {**current.fields, **values}
        recorded = current.age_recorded_on
        if values.get("deponent_age") and values.get("deponent_age") != current.fields.get(
            "deponent_age"
        ):
            recorded = self._today().isoformat()
        self._profiles.put(owner_id=owner_id, data={"fields": fields, "age_recorded_on": recorded})

    # --- drafts -----------------------------------------------------------------------------

    def create(
        self,
        *,
        owner_id: str,
        document_id: uuid.UUID,
        template: str,
        request: str = "",
        earlier: str = "",
        before: Facts | None = None,
    ) -> DraftView:
        """`request` is what the officer asked for in the chat, which may name the appeal and give
        facts that no order holds. In a built-in rule book there is no order: the facts are only
        what the officer tells. `earlier` is what they had told in the chat before the request,
        when it refers back to that. Some of it may be about another person, so they confirm each
        such fact. `before` is the draft made that way, when its order is attached afterwards."""
        module = _template(template)
        document = DocumentRepository(self._session).get_readable(
            owner_id=owner_id, document_id=document_id
        )
        if document.status != "ready":
            raise DocumentNotReady()
        told = {
            **{n: replace(s, status="check") for n, s in facts_in_request(earlier).items()},
            **facts_in_request(request),
        }
        said = f"{earlier}\n{request}".strip()
        pages: list[PageText] = []
        extracted: dict[str, FieldState] = {}
        directions: list[Direction] = []
        read, record = None, None
        if not document.built_in:
            pages = self._source(owner_id, document_id)
            extracted, directions, read, record = self._extract(pages)
        elif said:
            extracted, directions, _, record = self._extract([PageText(1, said)])
            extracted, directions = facts_told(extracted, directions, told)
        entered = _entered(before)
        about = f"{before.told if before else ''}\n{said}".strip()[-_MAX_TOLD_CHARS:]
        rules, picked = self._rules(extracted, pages, module, about)
        facts = Facts(
            fields={
                **self._start(owner_id, module, rules),
                **entered,
                **{n: _compared(s, entered.get(n)) for n, s in extracted.items()},
                **told,
            },
            directions=directions or (before.directions if before else ()),
            pages_read=read,
            pages_total=len(pages) or None,
            rules=rules,
            told=about,
        )
        facts = facts.with_fields(module.derived_defaults(facts))
        given, points, heard = self._given_in_request(request, earlier, module, facts, known=told)
        facts = facts.with_fields(given)
        facts = facts.with_fields(module.derived_defaults(facts))
        if points:
            document_now = module.render(facts, today=self._today())
            stated = [s.value for s in facts.fields.values() if s.value]
            facts = add_points(facts, document_now, points, module, request=said, given=stated)
        row = self._drafts.add(
            owner_id=owner_id,
            document_id=document_id,
            template=module.TEMPLATE_ID,
            template_version=module.TEMPLATE_VERSION,
            facts=facts.to_json(),
        )
        self._record(owner_id, row.id, *(r for r in (record, heard) if r), *picked)
        self._session.commit()
        logger.info(
            "draft_created",
            extra={
                "ctx": {
                    "draft_id": str(row.id),
                    "template": module.TEMPLATE_ID,
                    "found": sum(s.status == "found" for s in extracted.values()),
                    "to_check": sum(s.status == "check" for s in extracted.values()),
                    "given": len(given),
                    "points": len(points),
                }
            },
        )
        return self._view(row, facts)

    def _given_in_request(
        self,
        request: str,
        earlier: str,
        module: Any,
        facts: Facts,
        known: Collection[str],
    ) -> tuple[dict[str, FieldState], list[str], dict[str, Any] | None]:
        """What else the document needs and the officer's first message already gives, so that one
        message can be enough: facts, and the officer's own reasons and points. What was read from
        the order, and what is `known`, is not looked for again. The draft does not fail with this
        step: the app then asks for what is missing."""
        read = {n for n, s in facts.fields.items() if s.value and s.status in ("found", "check")}
        names = [n for n in module.SPECS if n not in {*read, *known, *module.PROPOSED}]
        if not (earlier or may_give_details(request)):
            return {}, [], None
        # An affidavit says much of it anyway. A decision's reasons are not compared with its text:
        # one too many is better than one lost.
        own_field = module.OWN_POINTS in module.SPECS
        draft = None if own_field else module.render(facts, today=self._today())
        prompt = build_draft_told_messages(
            module.TITLE,
            [field_line(module.SPECS[n], facts.value(n)) for n in names],
            request,
            earlier=earlier,
            says=[p.text for p in draft.parts] if draft else (),
        )
        messages = [LLMMessage(role=m.role, content=m.content) for m in prompt]  # type: ignore[arg-type]
        started = time.perf_counter()
        try:
            response = self._llm.generate_structured(
                messages=messages, schema=DraftTold, temperature=self._temperature
            )
        except AppError as exc:
            logger.warning("draft_request_not_read", extra={"ctx": {"error": type(exc).__name__}})
            return {}, [], None
        record = generation_record(
            kind="draft_told",
            prompt_version=DRAFT_TOLD_PROMPT_VERSION,
            messages=messages,
            schema=DraftTold,
            response=response,
            temperature=self._temperature,
            latency_ms=(time.perf_counter() - started) * 1000,
        ).as_row()
        answers = [(a.field, a.value) for a in response.parsed.answers]
        given = {
            **{
                n: replace(s, status="check")
                for n, s in accept_answers(module.SPECS, names, answers, earlier).items()
            },
            **accept_answers(module.SPECS, names, answers, request),
        }
        new = {n: s for n, s in given.items() if s.value != facts.value(n)}
        return new, response.parsed.points, record

    def attach_order(
        self, *, owner_id: str, draft_id: uuid.UUID, document_id: uuid.UUID, message: str
    ) -> DraftView:
        """Start the same document again from its court order, which came after the officer had
        told the case. What they entered is kept; where the order says something else, they
        check it."""
        row = self._drafts.get(owner_id=owner_id, draft_id=draft_id)
        return self.create(
            owner_id=owner_id,
            document_id=document_id,
            template=row.template,
            request=message,
            before=Facts.from_json(row.facts),
        )

    def _rules(
        self,
        extracted: Mapping[str, FieldState],
        pages: list[PageText],
        module: Any,
        told: str,
    ) -> tuple[list[Rule], list[dict[str, Any]]]:
        relief = extracted.get("relief_sought")
        claim = (relief and relief.value) or claim_in(pages)
        if not claim:
            return [], []
        about = [claim_in(pages) if pages else "", gist(told, _MAX_JUDGED_CHARS), case_in(pages)]
        rules, records = self._rulebook.rules_for(claim, about="\n".join(filter(None, about)))
        return self._with_usual(rules, claim, module), [r.as_row() for r in records]

    def _rules_for_told(
        self, before: Facts, facts: Facts, module: Any
    ) -> tuple[Facts, list[dict[str, Any]]]:
        """Without an order the claim is known only once the officer has told it: look its rules
        up then. What they entered themselves stays."""
        claim = facts.value("relief_sought")
        if facts.pages_total is not None or not claim or claim == before.value("relief_sought"):
            return facts, []
        known = ("petitioner_post", "institution", "approval_order", "decision_text")
        told = gist(facts.told, _MAX_JUDGED_CHARS)
        about = "\n".join([*(facts.value(n) or "" for n in known), told]).strip()
        found, records = self._rulebook.rules_for(claim, about=about)
        rules = self._with_usual(found, claim, module)
        entered = {n for n, s in facts.fields.items() if s.status == "entered" and s.value}
        proposed = self._proposed_again(facts, rules, module, entered)
        edits = [r for r in facts.rules if r.origin == "edit"]
        facts = replace(facts, rules=[*rules, *edits]).with_fields(proposed)
        return facts, [r.as_row() for r in records]

    @staticmethod
    def _proposed_again(
        facts: Facts, rules: Sequence[Rule], module: Any, entered: Collection[str]
    ) -> dict[str, FieldState]:
        """The usual wording for other rules than before; the officer's own lines in it stay."""
        lines = keep_own_lines(
            {n: facts.value(n) for n in module.PROPOSED},
            module.proposed(facts.rules),
            module.proposed(rules),
        )
        return {n: FieldState(v, "check") for n, v in lines.items() if n not in entered}

    def _settled(self, facts: Facts, answers: Mapping[str, bool], module: Any) -> Facts:
        """A rule the officer accepts is written into the draft beside what stands there."""
        rules = settle(facts.rules, answers)
        was, now = module.proposed(facts.rules), module.proposed(rules)
        updates: dict[str, FieldState] = {}
        for name, value in now.items():
            present = facts.value(name)
            if not present or present == was.get(name):
                updates[name] = FieldState(value, "check")
                continue
            have = set((was.get(name) or "").splitlines()) | set(present.splitlines())
            new = [line for line in value.splitlines() if line not in have]
            if new:
                updates[name] = FieldState("\n".join([present, *new]), "check")
        return replace(facts, rules=rules).with_fields(updates)

    def _with_usual(self, rules: Sequence[Rule], claim: str, module: Any) -> list[Rule]:
        """Add the laws that this format's standard wording names, if the rule book has them."""
        found = [r for r in rules if r.origin != "usual"]
        if not about_pension(claim, found):
            return found
        have = {r.law for r in found if r.origin == "claim"}
        return [*found, *self._rulebook.laws([n for n in module.USUAL_LAWS if n not in have])]

    def _start(self, owner_id: str, module: Any, rules: Sequence[Rule]) -> dict[str, FieldState]:
        """What a draft knows before the order is read: the usual wording and the officer."""
        return {
            **{name: FieldState(value, "default") for name, value in module.DEFAULTS.items()},
            **_proposed(module, rules),
            **{
                name: FieldState(value, "profile")
                for name, value in self.profile(owner_id).fields.items()
                if value and name in module.SPECS
            },
        }

    def change_format(
        self, *, owner_id: str, draft_id: uuid.UUID, revision: int, template: str
    ) -> DraftView:
        """Put the same facts into another of the department's formats. The order is not read
        again, and what the officer entered is kept."""
        row = self._drafts.get(owner_id=owner_id, draft_id=draft_id)
        module = _template(template)
        facts = Facts.from_json(row.facts)
        # Only the old format's usual wording is left behind.
        old = _template(row.template).PROPOSED
        kept = {
            n: s
            for n, s in facts.fields.items()
            if s.status != "default" and not (s.status == "check" and n in old)
        }
        rules = self._with_usual(facts.rules, facts.value("relief_sought") or "", module)
        facts = Facts(
            fields={**self._start(owner_id, module, rules), **kept},
            directions=facts.directions,
            pages_read=facts.pages_read,
            pages_total=facts.pages_total,
            told=facts.told,
            # Written for the old format: kept, and confirmed again in the new one.
            edits=[replace(e, status="check") for e in facts.edits],
            rules=rules,
        )
        facts = facts.with_fields(module.derived_defaults(facts))
        self._save(row, revision, facts, template=(module.TEMPLATE_ID, module.TEMPLATE_VERSION))
        self._session.commit()
        return self.get(owner_id=owner_id, draft_id=draft_id)

    def reread(self, *, owner_id: str, draft_id: uuid.UUID, revision: int) -> DraftView:
        """Ask the model again; what the officer entered or confirmed is kept."""
        row = self._drafts.get(owner_id=owner_id, draft_id=draft_id)
        module = _template(row.template)
        facts = Facts.from_json(row.facts)
        if facts.pages_total is None:
            raise ValidationFailed("This draft was made without a court order to read.")
        pages = self._source(owner_id, row.document_id)
        extracted, directions, read, record = self._extract(pages)
        rules, picked = self._rules(extracted, pages, module, facts.told)
        kept = {n: s for n, s in facts.fields.items() if s.status in ("entered", "profile")}
        dropped = {
            n: FieldState(None, "check")
            for n, s in facts.fields.items()
            if s.status in ("found", "check") and n not in extracted and n not in module.PROPOSED
        }
        officer_directions = any(d.status == "entered" for d in facts.directions)
        facts = Facts(
            fields={
                **facts.fields,
                **dropped,
                **self._proposed_again(facts, rules, module, kept),
                **extracted,
                **kept,
            },
            directions=facts.directions if officer_directions else directions,
            pages_read=read,
            pages_total=len(pages),
            told=facts.told,
            edits=facts.edits,
            rules=[
                *rules,
                *(r for r in facts.rules if r.origin == "edit"),
            ],  # those of the edits stay
        )
        facts = _without_empty(facts)
        facts = facts.with_fields(module.derived_defaults(facts))
        self._save(row, revision, facts)
        self._record(owner_id, row.id, *([record] if record else []), *picked)
        self._session.commit()
        return self.get(owner_id=owner_id, draft_id=draft_id)

    def get(self, *, owner_id: str, draft_id: uuid.UUID) -> DraftView:
        row = self._drafts.get(owner_id=owner_id, draft_id=draft_id)
        return self._view(row, Facts.from_json(row.facts))

    def list_saved(
        self, *, owner_id: str, document_id: uuid.UUID | None = None
    ) -> list[DraftSummary]:
        """The drafts saved last, with how much is still to do in each."""
        rows = self._drafts.list_saved(
            owner_id=owner_id, document_id=document_id, limit=MAX_DRAFTS_LISTED
        )
        age_recorded = self._age_recorded(owner_id)
        summaries = []
        for row, order in rows:
            module = _template(row.template)
            issues = self._issues(Facts.from_json(row.facts), module, age_recorded)
            summaries.append(
                DraftSummary(
                    id=row.id,
                    template=row.template,
                    title=module.TITLE,
                    order=order,
                    to_do=sum(i.severity == "blocking" for i in issues),
                    created_at=row.created_at,
                    updated_at=row.updated_at,
                    exported_at=row.exported_at,
                )
            )
        return summaries

    def update(
        self,
        *,
        owner_id: str,
        draft_id: uuid.UUID,
        revision: int,
        values: Mapping[str, str | None],
        confirm: list[str],
        directions: list[str] | None,
        save_profile: bool,
        undo_edits: Sequence[str] = (),
        paragraphs: Sequence[ParagraphChange] = (),
        rule_answers: Mapping[str, bool] | None = None,
    ) -> DraftView:
        row = self._drafts.get(owner_id=owner_id, draft_id=draft_id)
        module = _template(row.template)
        facts = Facts.from_json(row.facts)
        updates: dict[str, FieldState] = {}
        for name, raw in values.items():
            value = _clean(name, raw, module.SPECS)
            old = facts.fields.get(name)
            same = old is not None and old.value == value
            updates[name] = FieldState(
                value=value,
                status="entered",
                page=old.page if same and old else None,
                quote=old.quote if same and old else None,
            )
        for name in confirm:
            if name in ("directions", "edits"):
                continue
            old = facts.fields.get(name)
            if name not in module.SPECS:
                raise ValidationFailed(f"Unknown field: {name}.")
            if old is not None and old.value and name not in updates:
                updates[name] = FieldState(old.value, "entered", old.page, old.quote)
        facts = facts.with_fields(updates)
        edits = undo(facts.edits, undo_edits)
        if "edits" in confirm:
            edits = [replace(e, status="entered") for e in edits]
        facts = replace(facts, edits=edits)
        if paragraphs:
            typed = [TypedChange(p.action, p.key, p.text) for p in paragraphs]
            try:
                facts = apply_typed(facts, module.render(facts, today=self._today()), typed, module)
            except ValueError as error:
                raise ParagraphRefused(str(error)) from None
        facts = _without_empty(facts)

        if directions is not None:
            pages = [
                PageText(n, t)
                for n, t in self._pages.pages(owner_id=owner_id, document_id=row.document_id)
            ]
            texts = [tidy(t)[:3000] for t in directions if t.strip()]
            new_directions = []
            for text in texts:
                page = find_quote(text, pages, None)
                # Still word for word in the PDF: keep it marked as found, with its page.
                new_directions.append(
                    Direction(text, page, "found" if page is not None else "entered")
                )
            facts = replace(facts, directions=new_directions)
        elif "directions" in confirm:
            facts = replace(
                facts,
                directions=[
                    Direction(d.text, d.page, "found" if d.status == "found" else "entered")
                    for d in facts.directions
                ],
            )
        if rule_answers:
            facts = self._settled(facts, rule_answers, module)
        facts, picked = self._rules_for_told(Facts.from_json(row.facts), facts, module)
        facts = facts.with_fields(module.derived_defaults(facts))
        self._save(row, revision, facts)
        self._record(owner_id, row.id, *picked)
        if save_profile:
            self._store_profile(
                owner_id,
                {s.name: facts.value(s.name) for s in module.FIELDS if s.profile},
            )
        self._session.commit()
        return self.get(owner_id=owner_id, draft_id=draft_id)

    def questions(self, draft: DraftView) -> list[str]:
        """What to ask the officer for; everything can also be filled in on the draft."""
        missing = [n for i in draft.issues if i.code == "missing" for n in i.fields]
        # The manual is searched once the claim is known, and a rule in doubt is asked about first.
        if "relief_sought" in missing or any(r.origin == "doubt" for r in draft.rules):
            missing = [n for n in missing if n not in _template(draft.template).PROPOSED]
        asked = questions(missing, _template(draft.template).SPECS)
        if any(i.code == "missing_directions" for i in draft.issues):
            asked.append(DIRECTION_QUESTION)
        return asked

    def apply_message(
        self, *, owner_id: str, draft_id: uuid.UUID, message: str, revision: int | None = None
    ) -> DraftReply | None:
        """Take facts and changes from what the officer wrote in the chat; None when the message
        is about something else. The court's quoted words can be given this way while there are
        none, but never changed. `revision` is the draft the officer was looking at, when it is
        open: "paragraph 5" may be another one in a newer draft."""
        row = self._drafts.get(owner_id=owner_id, draft_id=draft_id)
        if revision is not None and revision != row.revision:
            raise DraftChanged()
        module = _template(row.template)
        facts = Facts.from_json(row.facts)
        open_rules = {f"rule_{n}": r for n, r in enumerate(doubts(facts.rules), start=1)}
        clicked = _rule_clicked(message, list(open_rules.values()))
        if clicked:
            return self._settle_rules(row, facts, clicked, module)
        facts = replace(facts, told=f"{facts.told}\n{message}".strip()[-_MAX_TOLD_CHARS:])
        document = module.render(facts, today=self._today())
        shown = show(document, facts, module)
        source = self.source(owner_id=owner_id, document_id=row.document_id)
        order = "\n".join(p.text for p in source)[:MAX_ORDER_CHARS]
        # The manual is read again only when the message is about a rule or asks for more detail.
        passages, blocks, searched = (
            self._rulebook.passages(f"{message} {facts.value('relief_sought') or ''}")
            if _ABOUT_RULES.search(message)
            else ([], [], [])
        )
        messages = [
            LLMMessage(role="system" if m.role == "system" else "user", content=m.content)
            for m in build_draft_answer_messages(
                [
                    *shown.fields,
                    *([] if facts.directions else [DIRECTION_LINE]),
                    *(_rule_line(name, rule) for name, rule in open_rules.items()),
                ],
                shown.paragraphs,
                order,
                blocks,
                message,
            )
        ]
        started = time.perf_counter()
        response = self._llm.generate_structured(
            messages=messages, schema=DraftAnswers, temperature=self._temperature
        )
        record = generation_record(
            kind="draft_answer",
            prompt_version=DRAFT_ANSWER_PROMPT_VERSION,
            messages=messages,
            schema=DraftAnswers,
            response=response,
            temperature=self._temperature,
            latency_ms=(time.perf_counter() - started) * 1000,
        )
        self._record(owner_id, row.id, *(s.as_row() for s in searched), record.as_row())
        output = response.parsed
        by_line = {name for name, _ in shown.lines.values()}
        answers = [(a.field, a.value) for a in output.answers]
        given = accept_answers(
            module.SPECS,
            module.SPECS.keys() - by_line,
            answers,
            message,
        )
        directions = [] if facts.directions else accept_direction(answers, message)
        given = {n: s for n, s in given.items() if s.value != facts.value(n)}
        changed, done, unclear = apply_changes(
            facts,
            shown,
            without_repeats(
                [Change(c.action, c.target, c.text, c.heading, c.source) for c in output.changes],
                [s.value or "" for s in given.values()],
            ),
            message=message,
            document=document,
            order=order,
            passages=passages,
        )
        decided = {
            open_rules[name].key: value == _USE
            for name, value in answers
            if name in open_rules and value in (_USE, _LEAVE)
        }
        if not given and not done and not directions and not decided:
            self._session.commit()
            if not (output.rule_not_found or unclear):
                return None
            view = self._view(row, facts)
            return DraftReply(view, [], [], unclear, output.rule_not_found)
        before, facts = facts, changed.with_fields(given)
        if directions:
            facts = replace(facts, directions=directions)
        facts = self._settled(_without_empty(facts), decided, module) if decided else facts
        facts = _without_empty(facts)
        facts, picked = self._rules_for_told(before, facts, module)
        facts = facts.with_fields(module.derived_defaults(facts))
        self._save(row, row.revision, facts)
        self._record(owner_id, row.id, *picked)
        self._session.commit()
        logger.info(
            "draft_changed_in_chat",
            extra={
                "ctx": {
                    "draft_id": str(draft_id),
                    "facts": len(given),
                    "proposed": len(output.changes),
                    "changed": len(done),
                }
            },
        )
        view = self.get(owner_id=owner_id, draft_id=draft_id)
        return DraftReply(
            view,
            [f for f in view.fields if f.name in given],
            [
                *done,
                *(["put in the court\u2019s direction"] if directions else []),
                *_rules_said(decided),
            ],
            unclear,
            output.rule_not_found,
        )

    def _settle_rules(
        self, row: DraftRow, facts: Facts, answers: Mapping[str, bool], module: Any
    ) -> DraftReply:
        self._save(row, row.revision, self._settled(facts, answers, module))
        self._session.commit()
        view = self.get(owner_id=row.owner_id, draft_id=row.id)
        return DraftReply(view, [], _rules_said(answers), [], False)

    def export(self, *, owner_id: str, draft_id: uuid.UUID) -> tuple[str, bytes]:
        row = self._drafts.get(owner_id=owner_id, draft_id=draft_id)
        module = _template(row.template)
        facts = Facts.from_json(row.facts)
        if blocking(self._issues(facts, module, self._age_recorded(owner_id))):
            raise DraftHasIssues()
        today = self._today()
        content = to_docx(module.render(facts, today=today), module.PAGE_STYLE)
        self._drafts.mark_exported(owner_id=owner_id, draft_id=draft_id)
        self._session.commit()
        logger.info("draft_exported", extra={"ctx": {"draft_id": str(draft_id)}})
        return module.file_name(facts), content

    def delete(self, *, owner_id: str, draft_id: uuid.UUID) -> None:
        self._drafts.delete(owner_id=owner_id, draft_id=draft_id)
        self._session.commit()

    # --- internals ----------------------------------------------------------------------------

    def source(
        self, *, owner_id: str, document_id: uuid.UUID, first: int | None = None
    ) -> list[PageText]:
        """The PDF's pages, or only the `first` few; empty for a built-in book or a PDF read before
        pages were kept."""
        pages = self._pages.pages(owner_id=owner_id, document_id=document_id, first=first)
        return [PageText(number, text) for number, text in pages]

    def _source(self, owner_id: str, document_id: uuid.UUID) -> list[PageText]:
        pages = self.source(owner_id=owner_id, document_id=document_id)
        if not pages:
            raise DocumentNeedsReprocessing()
        return pages

    def _extract(
        self, pages: list[PageText]
    ) -> tuple[dict[str, FieldState], list[Direction], int, dict[str, Any]]:
        read: list[PageText] = []
        used = 0
        for page in pages:
            if read and used + len(page.text) > self._max_chars:
                break
            read.append(page)
            used += len(page.text)
        prompt = build_draft_extract_messages([(p.number, p.text) for p in read])
        messages = [LLMMessage(role=m.role, content=m.content) for m in prompt]  # type: ignore[arg-type]
        started = time.perf_counter()
        response = self._llm.generate_structured(
            messages=messages, schema=DraftExtraction, temperature=self._temperature
        )
        latency = (time.perf_counter() - started) * 1000
        output = response.parsed
        fields = accept_facts(
            EXTRACT_SPECS,
            [Proposal(f.field, f.value, f.page, f.quote) for f in output.facts],
            read,
        )
        directions = accept_directions([(d.page, d.text) for d in output.directions], read)
        record = generation_record(
            kind="draft_extract",
            prompt_version=DRAFT_EXTRACT_PROMPT_VERSION,
            messages=messages,
            schema=DraftExtraction,
            response=response,
            temperature=self._temperature,
            latency_ms=latency,
        ).as_row()
        return fields, directions, len(read), record

    def _record(self, owner_id: str, draft_id: uuid.UUID, *records: dict[str, Any]) -> None:
        GenerationRepository(self._session).add_many(
            owner_id=owner_id,
            conversation_id=None,
            message_id=None,
            records=list(records),
            draft_id=draft_id,
        )

    def _save(
        self,
        row: DraftRow,
        revision: int,
        facts: Facts,
        template: tuple[str, int] | None = None,
    ) -> None:
        try:
            self._drafts.save(
                owner_id=row.owner_id,
                draft_id=row.id,
                revision=revision,
                facts=facts.to_json(),
                template=template,
            )
        except DraftConflict:
            self._session.rollback()
            raise DraftChanged() from None

    def _age_recorded(self, owner_id: str) -> date | None:
        """When the officer's age was saved with their details: it goes out of date."""
        recorded = self.profile(owner_id).age_recorded_on
        return date.fromisoformat(recorded) if recorded else None

    def _issues(self, facts: Facts, module: Any, age_recorded: date | None) -> list[Issue]:
        result: list[Issue] = module.check(
            facts, today=self._today(), profile_age_recorded=age_recorded
        )
        result = [*check_rules(facts), *result]
        return [*result, *check_edits(facts, affidavit="deponent_name" in module.SPECS)]

    def _view(self, row: DraftRow, facts: Facts) -> DraftView:
        module = _template(row.template)
        issues = self._issues(facts, module, self._age_recorded(row.owner_id))
        document = module.render(facts, today=self._today())
        wording = {p.key: p.text for p in document.parts if editable(p, facts)}
        return DraftView(
            id=row.id,
            document_id=row.document_id,
            template=row.template,
            title=module.TITLE,
            revision=row.revision,
            fields=[
                FieldView(
                    name=spec.name,
                    label=spec.label,
                    group=spec.group,
                    kind=spec.kind,
                    required=spec.required,
                    options=list(spec.options),
                    help=spec.help,
                    profile=spec.profile,
                    value=state.value if state else None,
                    status=state.status if state else None,
                    page=state.page if state else None,
                    quote=state.quote if state else None,
                    only_if_field=spec.only_if[0] if spec.only_if else None,
                    only_if_values=list(spec.only_if[1]) if spec.only_if else [],
                )
                for spec in module.FIELDS
                for state in [facts.fields.get(spec.name)]
            ],
            directions=[
                DirectionView(text=d.text, page=d.page, status=d.status) for d in facts.directions
            ],
            edits=[
                EditView(
                    key=e.key,
                    action=e.action,
                    heading=e.heading,
                    text=e.text,
                    was=e.was,
                    confirmed=e.status == "entered",
                )
                for e in facts.edits
            ],
            rules=[RuleView(**rule.to_json(), key=rule.key) for rule in facts.rules],
            issues=[
                IssueView(
                    code=i.code, severity=i.severity, message=i.message, fields=list(i.fields)
                )
                for i in issues
            ],
            can_export=not blocking(issues),
            preview=[
                PreviewBlock(
                    **block,
                    edit=EditableView(key=key, text=wording[key]) if key in wording else None,
                )
                for block in document.to_json()
                for key in [block.pop("key", None)]
            ],
            pages_read=facts.pages_read,
            pages_total=facts.pages_total,
            created_at=row.created_at,
            updated_at=row.updated_at,
            exported_at=row.exported_at,
        )


_USE, _LEAVE = "use", "leave out"


def _rule_line(name: str, rule: Rule) -> str:
    return (
        f"{name} (choice: {_USE} | {_LEAVE}): {rule.key} of the {rule.law_name} says that "
        f"{rule.states}. The officer was asked: {rule.question} \u201c{_USE}\u201d when the answer "
        f"shows that the rule applies, \u201c{_LEAVE}\u201d when it does not"
    )


def _rule_clicked(message: str, rules: Sequence[Rule]) -> dict[str, bool]:
    return next(
        (
            {r.key: message == USE_RULE + r.key}
            for r in rules
            if message in (USE_RULE + r.key, LEAVE_RULE + r.key)
        ),
        {},
    )


def _rules_said(answers: Mapping[str, bool]) -> list[str]:
    return [
        f"{'put in' if use else 'left out'} {key} of the manual" for key, use in answers.items()
    ]


def _entered(before: Facts | None) -> dict[str, FieldState]:
    fields = before.fields if before else {}
    return {n: s for n, s in fields.items() if s.status == "entered" and s.value}


def _compared(found: FieldState, entered: FieldState | None) -> FieldState:
    """The order's value beside what the officer had typed: the same is settled, another one is
    shown with its page for them to check."""
    if entered is None or entered.value == found.value or not found.value:
        return found if entered is None or found.value else entered
    return replace(found, status="check")


def _without_empty(facts: Facts) -> Facts:
    return replace(facts, fields={n: s for n, s in facts.fields.items() if s.value is not None})


def _proposed(module: Any, rules: Sequence[Rule]) -> dict[str, FieldState]:
    """Usual wording and rules the officer must confirm for this case; they block the download."""
    return {name: FieldState(value, "check") for name, value in module.proposed(rules).items()}


def _template(template: str) -> Any:
    module = TEMPLATES.get(template)
    if module is None:
        raise ValidationFailed(f"Unknown template: {template}.")
    return module


def _clean(name: str, raw: str | None, specs: Mapping[str, Any]) -> str | None:
    spec = specs.get(name)
    if spec is None:
        raise ValidationFailed(f"Unknown field: {name}.")
    try:
        return clean_value(spec, raw)
    except InvalidValue as exc:
        raise DetailRefused(exc.message) from None
