"""Persistence for drafts, officer profiles and documents' page text. Every query is scoped
to the owner, as everywhere else in the app."""

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.db.models import Document, DocumentPage, Draft, Job, OfficerProfile

# The row type services see, so they need not import the database layer.
DraftRow = Draft


class DraftConflict(Exception):
    """The draft was saved by someone else (another tab) since it was read."""


class DraftRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(
        self,
        *,
        owner_id: str,
        document_id: uuid.UUID,
        template: str,
        template_version: int,
        facts: dict[str, Any],
    ) -> Draft:
        row = Draft(
            owner_id=owner_id,
            document_id=document_id,
            template=template,
            template_version=template_version,
            facts=facts,
            revision=1,
        )
        self._session.add(row)
        self._session.flush()
        return row

    def get(self, *, owner_id: str, draft_id: uuid.UUID) -> Draft:
        row = self._session.scalar(
            select(Draft).where(Draft.id == draft_id, Draft.owner_id == owner_id)
        )
        if row is None:
            raise NotFoundError("Draft not found.")
        return row

    def list_saved(
        self, *, owner_id: str, document_id: uuid.UUID | None, limit: int
    ) -> list[tuple[Draft, str | None]]:
        """The drafts saved last, of one document or of all, each with the file name of the court
        order it was made from; None for one made in the chat of a built-in book."""
        drafts = (
            select(Draft, Document)
            .join(Document, Document.id == Draft.document_id)
            .where(Draft.owner_id == owner_id)
            .order_by(Draft.updated_at.desc())
            .limit(limit)
        )
        if document_id is not None:
            drafts = drafts.where(Draft.document_id == document_id)
        return [
            (draft, None if document.built_in else document.filename)
            for draft, document in self._session.execute(drafts)
        ]

    def save(
        self,
        *,
        owner_id: str,
        draft_id: uuid.UUID,
        revision: int,
        facts: dict[str, Any],
        template: tuple[str, int] | None = None,
    ) -> int:
        """Store new facts (and a new template and version, if given) if the draft is still at
        `revision`; returns the new revision."""
        values: dict[str, Any] = {"facts": facts}
        if template is not None:
            values["template"], values["template_version"] = template
        result = self._session.execute(
            update(Draft)
            .where(Draft.id == draft_id, Draft.owner_id == owner_id, Draft.revision == revision)
            .values(**values, revision=Draft.revision + 1, updated_at=func.now())
        )
        if not result.rowcount:  # type: ignore[attr-defined]
            self.get(owner_id=owner_id, draft_id=draft_id)  # 404 if it is gone
            raise DraftConflict()
        return revision + 1

    def mark_exported(self, *, owner_id: str, draft_id: uuid.UUID) -> None:
        self._session.execute(
            update(Draft)
            .where(Draft.id == draft_id, Draft.owner_id == owner_id)
            .values(exported_at=func.now(), export_count=Draft.export_count + 1)
        )

    def delete(self, *, owner_id: str, draft_id: uuid.UUID) -> None:
        result = self._session.execute(
            delete(Draft).where(Draft.id == draft_id, Draft.owner_id == owner_id)
        )
        if not result.rowcount:  # type: ignore[attr-defined]
            raise NotFoundError("Draft not found.")


class OfficerProfileRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, *, owner_id: str) -> OfficerProfile | None:
        return self._session.get(OfficerProfile, owner_id)

    def put(self, *, owner_id: str, data: dict[str, Any]) -> None:
        self._session.execute(
            insert(OfficerProfile)
            .values(owner_id=owner_id, data=data)
            .on_conflict_do_update(
                index_elements=[OfficerProfile.owner_id],
                set_={"data": data, "updated_at": func.now()},
            )
        )


class DocumentPageRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def replace_for_document(
        self, *, document_id: uuid.UUID, pages: Sequence[tuple[int, str]]
    ) -> None:
        self._session.execute(delete(DocumentPage).where(DocumentPage.document_id == document_id))
        if pages:
            self._session.execute(
                insert(DocumentPage),
                [{"document_id": document_id, "page_number": n, "text": t} for n, t in pages],
            )

    def pages(
        self, *, owner_id: str, document_id: uuid.UUID, first: int | None = None
    ) -> list[tuple[int, str]]:
        """The document's pages in order, or only the `first` few; empty if it was processed
        before pages were kept."""
        rows = self._session.execute(
            select(DocumentPage.page_number, DocumentPage.text)
            .join(Document, Document.id == DocumentPage.document_id)
            .where(DocumentPage.document_id == document_id, Document.owner_id == owner_id)
            .order_by(DocumentPage.page_number)
            .limit(first)
        ).all()
        return [(n, t) for n, t in rows]

    def documents_without_pages(self) -> list[uuid.UUID]:
        """Ready documents processed before page text was kept, with no job already under way
        (for `python -m app.cli documents reprocess`)."""
        has_pages = select(DocumentPage.document_id).distinct()
        busy = select(Job.document_id).where(Job.status.in_(["queued", "running"]))
        return list(
            self._session.scalars(
                select(Document.id)
                .where(
                    Document.status == "ready",
                    Document.id.not_in(has_pages),
                    Document.id.not_in(busy),
                )
                .order_by(Document.created_at)
            )
        )
