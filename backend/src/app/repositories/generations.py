"""Persistence for model-call records (generations) and the prompt registry."""

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import Generation, PromptRegistry


class GenerationRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add_many(
        self,
        *,
        owner_id: str,
        conversation_id: uuid.UUID | None,
        message_id: uuid.UUID | None,
        records: Sequence[Mapping[str, Any]],
        draft_id: uuid.UUID | None = None,
    ) -> None:
        """Save one row per model call and register each prompt the first time it is seen.
        A call belongs to a conversation (chat) or to a draft."""
        for record in records:
            self._session.add(
                Generation(
                    owner_id=owner_id,
                    conversation_id=conversation_id,
                    message_id=message_id,
                    draft_id=draft_id,
                    **record,
                )
            )
            self._session.execute(
                insert(PromptRegistry)
                .values(
                    prompt_version=record["prompt_version"],
                    prompt_hash=record["prompt_hash"],
                    schema_hash=record["schema_hash"],
                )
                .on_conflict_do_nothing()
            )
        self._session.flush()
