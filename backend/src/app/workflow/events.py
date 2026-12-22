"""Outbox events and the contract for their consumers.

Delivery is at least once: a relay can hand an event to a consumer and die before recording
that it did, so the event comes again. Consumers therefore deduplicate (the relay records
`(consumer, event_id)` in the consumer's own transaction) or are naturally idempotent. Consumers
must not assume a global order; one that needs order per aggregate compares `aggregate_seq`.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from sqlalchemy.orm import Session

# Event kinds. A kind is part of the contract with consumers: rename one only with a migration.
DOCUMENT_READY = "document_ready"
# A document was deleted; payload {"storage_key": ...}. Its file is removed by a consumer, so a
# store that is down when the document is deleted does not leave the file behind for good.
DOCUMENT_DELETED = "document_deleted"


@dataclass(frozen=True)
class Event:
    event_id: uuid.UUID
    kind: str
    aggregate_type: str
    aggregate_id: str
    aggregate_seq: int
    payload: dict[str, Any] = field(default_factory=dict)
    attempts: int = 0


class Consumer(Protocol):
    """Reacts to some event kinds. `handle` runs inside a transaction the relay commits together
    with the dedup record, so a database effect is applied exactly once per event."""

    name: str
    kinds: frozenset[str]

    def handle(self, session: Session, event: Event) -> None: ...
