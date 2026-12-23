"""Court-document drafts: read the attached order, let the officer check and complete the facts,
render the department's format and export it to Word.

The model is used for one thing only, proposing facts from the order with page and quote
(prompt `draft-extract-v2`); app.drafting checks each against the PDF text. The document's
wording comes from the template the officer chose. Nothing is exported while a check blocks it.
"""

import logging
import time
import uuid
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import (
    DocumentNeedsReprocessing,
    DocumentNotReady,
    DraftChanged,
    DraftHasIssues,
    ValidationFailed,
)
from app.drafting.checks import Issue, blocking
from app.drafting.evidence import PageText, find_quote, tidy
from app.drafting.fields import (
    Direction,
    Facts,
    FieldState,
    InvalidValue,
    clean_value,
)
from app.drafting.intake import Proposal, accept_directions, accept_facts, facts_in_request
from app.drafting.templates import EXTRACT_SPECS, PROFILE_SPECS, TEMPLATES
from app.drafting.word import to_docx
from app.llm.base import LLMClient, LLMMessage
from app.prompt import (
    DRAFT_EXTRACT_PROMPT_VERSION,
    DraftExtraction,
    build_draft_extract_messages,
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
    FieldView,
    IssueView,
    PreviewBlock,
    ProfileView,
    TemplateView,
)
from app.services.turn import generation_record

logger = logging.getLogger("app.drafting")

IST = timezone(timedelta(hours=5, minutes=30))
# How much of the PDF the model reads. A court order is a few pages; a longer upload is read
# from the start, and the draft says how much was read.
MAX_SOURCE_CHARS = 80_000


def today_in_india() -> date:
    return datetime.now(IST).date()


class DraftingService:
    def __init__(
        self,
        *,
        session: Session,
        llm: LLMClient,
        temperature: float,
        today: Callable[[], date] = today_in_india,
        max_source_chars: int = MAX_SOURCE_CHARS,
    ) -> None:
        self._session = session
        self._llm = llm
        self._temperature = temperature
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
        self, *, owner_id: str, document_id: uuid.UUID, template: str, request: str = ""
    ) -> DraftView:
        """`request` is what the officer asked for in the chat, which may name the appeal."""
        module = _template(template)
        document = DocumentRepository(self._session).get(owner_id=owner_id, document_id=document_id)
        if document.status != "ready":
            raise DocumentNotReady()
        pages = self._source(owner_id, document_id)

        start = self._start(owner_id, module)
        extracted, directions, read, record = self._extract(pages)
        facts = Facts(
            fields={**start, **extracted, **facts_in_request(request)},
            directions=directions,
            pages_read=read,
            pages_total=len(pages),
        )
        facts = facts.with_fields(module.derived_defaults(facts))
        row = self._drafts.add(
            owner_id=owner_id,
            document_id=document_id,
            template=module.TEMPLATE_ID,
            template_version=module.TEMPLATE_VERSION,
            facts=facts.to_json(),
        )
        self._record(owner_id, row.id, record)
        self._session.commit()
        logger.info(
            "draft_created",
            extra={
                "ctx": {
                    "draft_id": str(row.id),
                    "template": module.TEMPLATE_ID,
                    "found": sum(s.status == "found" for s in extracted.values()),
                    "to_check": sum(s.status == "check" for s in extracted.values()),
                }
            },
        )
        return self._view(row, facts)

    def _start(self, owner_id: str, module: Any) -> dict[str, FieldState]:
        """What a draft knows before the order is read: the usual wording and the officer."""
        return {
            **{name: FieldState(value, "default") for name, value in module.DEFAULTS.items()},
            # Usual wording the officer must confirm for this case; it blocks the download.
            **{name: FieldState(value, "check") for name, value in module.PROPOSED.items()},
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
        facts = Facts(
            fields={**self._start(owner_id, module), **kept},
            directions=facts.directions,
            pages_read=facts.pages_read,
            pages_total=facts.pages_total,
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
        pages = self._source(owner_id, row.document_id)
        extracted, directions, read, record = self._extract(pages)
        kept = {n: s for n, s in facts.fields.items() if s.status in ("entered", "profile")}
        dropped = {
            n: FieldState(None, "check")
            for n, s in facts.fields.items()
            if s.status in ("found", "check") and n not in extracted and n not in module.PROPOSED
        }
        officer_directions = any(d.status == "entered" for d in facts.directions)
        facts = Facts(
            fields={**facts.fields, **dropped, **extracted, **kept},
            directions=facts.directions if officer_directions else directions,
            pages_read=read,
            pages_total=len(pages),
        )
        facts = Facts(
            fields={n: s for n, s in facts.fields.items() if s.value is not None},
            directions=facts.directions,
            pages_read=facts.pages_read,
            pages_total=facts.pages_total,
        )
        facts = facts.with_fields(module.derived_defaults(facts))
        self._save(row, revision, facts)
        self._record(owner_id, row.id, record)
        self._session.commit()
        return self.get(owner_id=owner_id, draft_id=draft_id)

    def get(self, *, owner_id: str, draft_id: uuid.UUID) -> DraftView:
        row = self._drafts.get(owner_id=owner_id, draft_id=draft_id)
        return self._view(row, Facts.from_json(row.facts))

    def list_for_document(self, *, owner_id: str, document_id: uuid.UUID) -> list[DraftSummary]:
        return [
            DraftSummary(
                id=row.id,
                template=row.template,
                title=_template(row.template).TITLE,
                created_at=row.created_at,
                updated_at=row.updated_at,
                exported_at=row.exported_at,
            )
            for row in self._drafts.list_for_document(owner_id=owner_id, document_id=document_id)
        ]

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
            if name == "directions":
                continue
            old = facts.fields.get(name)
            if name not in module.SPECS:
                raise ValidationFailed(f"Unknown field: {name}.")
            if old is not None and old.value and name not in updates:
                updates[name] = FieldState(old.value, "entered", old.page, old.quote)
        facts = facts.with_fields(updates)
        facts = Facts(
            fields={n: s for n, s in facts.fields.items() if s.value is not None},
            directions=facts.directions,
            pages_read=facts.pages_read,
            pages_total=facts.pages_total,
        )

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
            facts = Facts(
                fields=facts.fields,
                directions=new_directions,
                pages_read=facts.pages_read,
                pages_total=facts.pages_total,
            )
        elif "directions" in confirm:
            facts = Facts(
                fields=facts.fields,
                directions=[
                    Direction(d.text, d.page, "found" if d.status == "found" else "entered")
                    for d in facts.directions
                ],
                pages_read=facts.pages_read,
                pages_total=facts.pages_total,
            )
        facts = facts.with_fields(module.derived_defaults(facts))
        self._save(row, revision, facts)
        if save_profile:
            self._store_profile(
                owner_id,
                {s.name: facts.value(s.name) for s in module.FIELDS if s.profile},
            )
        self._session.commit()
        return self.get(owner_id=owner_id, draft_id=draft_id)

    def export(self, *, owner_id: str, draft_id: uuid.UUID) -> tuple[str, bytes]:
        row = self._drafts.get(owner_id=owner_id, draft_id=draft_id)
        module = _template(row.template)
        facts = Facts.from_json(row.facts)
        if blocking(self._issues(owner_id, facts, module)):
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

    def source(self, *, owner_id: str, document_id: uuid.UUID) -> list[PageText]:
        """The PDF's pages; empty for a built-in book or a PDF read before pages were kept."""
        return [
            PageText(number, text)
            for number, text in self._pages.pages(owner_id=owner_id, document_id=document_id)
        ]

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

    def _record(self, owner_id: str, draft_id: uuid.UUID, record: dict[str, Any]) -> None:
        GenerationRepository(self._session).add_many(
            owner_id=owner_id,
            conversation_id=None,
            message_id=None,
            records=[record],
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

    def _issues(self, owner_id: str, facts: Facts, module: Any) -> list[Issue]:
        recorded = self.profile(owner_id).age_recorded_on
        result: list[Issue] = module.check(
            facts,
            today=self._today(),
            profile_age_recorded=date.fromisoformat(recorded) if recorded else None,
        )
        return result

    def _view(self, row: DraftRow, facts: Facts) -> DraftView:
        module = _template(row.template)
        issues = self._issues(row.owner_id, facts, module)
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
            issues=[
                IssueView(
                    code=i.code, severity=i.severity, message=i.message, fields=list(i.fields)
                )
                for i in issues
            ],
            can_export=not blocking(issues),
            preview=[
                PreviewBlock.model_validate(b)
                for b in module.render(facts, today=self._today()).to_json()
            ],
            pages_read=facts.pages_read,
            pages_total=facts.pages_total,
            created_at=row.created_at,
            updated_at=row.updated_at,
            exported_at=row.exported_at,
        )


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
        raise ValidationFailed(exc.message) from None
