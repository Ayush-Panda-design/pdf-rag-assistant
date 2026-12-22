"""PR B: the outbox delivers at least once, and consumers apply each event once."""

import io
import uuid
from collections.abc import Callable, Iterator

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.cli import run as cli
from app.repositories.outbox import OutboxRepository
from app.services.outbox_relay import OutboxRelay, retry_delay
from app.workflow.events import Event


class Crash(BaseException):
    """Stands in for the relay's process dying mid-delivery."""


class Recorder:
    """A consumer whose effect is a row in test_effects, written in the relay's transaction."""

    def __init__(self, name: str, kinds: frozenset[str] = frozenset({"thing_done"})) -> None:
        self.name = name
        self.kinds = kinds
        self.fail_with: Callable[[], BaseException] | None = None
        self.calls = 0

    def handle(self, session: Session, event: Event) -> None:
        self.calls += 1
        if self.fail_with is not None:
            raise self.fail_with()
        session.execute(
            text("INSERT INTO test_effects (consumer, event_id) VALUES (:c, :e)"),
            {"c": self.name, "e": event.event_id},
        )


@pytest.fixture
def factory(engine: Engine) -> Iterator[sessionmaker[Session]]:
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE outbox, outbox_consumed"))
        conn.execute(text("DROP TABLE IF EXISTS test_effects"))
        conn.execute(text("CREATE TABLE test_effects (consumer text, event_id uuid)"))
    yield sessionmaker(bind=engine, expire_on_commit=False)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS test_effects"))


def emit(factory: sessionmaker[Session], kind: str = "thing_done") -> uuid.UUID:
    with factory() as session:
        event_id = OutboxRepository(session).emit(
            kind=kind, aggregate_type="thing", aggregate_id="t-1", payload={"n": 1}
        )
        session.commit()
    return event_id


def effects(engine: Engine) -> list[tuple[str, uuid.UUID]]:
    with engine.connect() as conn:
        return [
            (r.consumer, r.event_id)
            for r in conn.execute(text("SELECT consumer, event_id FROM test_effects ORDER BY 1"))
        ]


def row(engine: Engine, event_id: uuid.UUID) -> dict[str, object]:
    with engine.connect() as conn:
        found = conn.execute(
            text(
                "SELECT attempts, delivered_at, dead_at, last_error, "
                "available_at > now() AS later FROM outbox WHERE event_id = :e"
            ),
            {"e": event_id},
        ).one()
    return dict(found._mapping)


def make_due(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("UPDATE outbox SET available_at = now() - interval '1 second'"))


def test_an_event_reaches_each_consumer_once_and_is_marked_delivered(
    engine: Engine, factory: sessionmaker[Session]
) -> None:
    a, b, other = Recorder("a"), Recorder("b"), Recorder("other", frozenset({"something_else"}))
    relay = OutboxRelay(session_factory=factory, consumers=[a, b, other], max_attempts=3)
    event_id = emit(factory)

    assert relay.run_once() == 1
    assert effects(engine) == [("a", event_id), ("b", event_id)]
    assert other.calls == 0
    assert row(engine, event_id)["delivered_at"] is not None
    assert relay.run_once() == 0  # nothing left to deliver


def test_an_event_without_consumers_is_simply_delivered(
    engine: Engine, factory: sessionmaker[Session]
) -> None:
    event_id = emit(factory)
    OutboxRelay(session_factory=factory, max_attempts=3).run_once()
    assert row(engine, event_id)["delivered_at"] is not None


def test_redelivery_after_a_crash_does_not_apply_an_effect_twice(
    engine: Engine, factory: sessionmaker[Session]
) -> None:
    a, b = Recorder("a"), Recorder("b")
    b.fail_with = Crash  # a has applied the event and committed; then the process dies
    relay = OutboxRelay(session_factory=factory, consumers=[a, b], max_attempts=3)
    event_id = emit(factory)

    with pytest.raises(Crash):
        relay.run_once()
    assert row(engine, event_id)["delivered_at"] is None
    assert relay.run_once() == 0  # leased: not delivered again until the lease runs out

    make_due(engine)  # the lease ran out
    b.fail_with = None
    assert relay.run_once() == 1
    assert effects(engine) == [("a", event_id), ("b", event_id)]
    assert a.calls == 1  # a skipped the repeat: its dedup record was already there
    assert row(engine, event_id)["delivered_at"] is not None


def test_a_failing_consumer_backs_off_then_the_event_is_dead_lettered(
    engine: Engine, factory: sessionmaker[Session]
) -> None:
    broken = Recorder("broken")
    broken.fail_with = lambda: RuntimeError("downstream is down")
    relay = OutboxRelay(session_factory=factory, consumers=[broken], max_attempts=2)
    event_id = emit(factory)

    relay.run_once()
    first = row(engine, event_id)
    assert first["attempts"] == 1 and first["later"] and first["dead_at"] is None
    assert "downstream is down" in str(first["last_error"])

    make_due(engine)
    relay.run_once()
    assert row(engine, event_id)["dead_at"] is not None
    make_due(engine)
    assert relay.run_once() == 0  # dead events are not retried


def test_dead_events_are_listed_and_requeued_from_the_command_line(
    engine: Engine, factory: sessionmaker[Session]
) -> None:
    broken = Recorder("broken")
    broken.fail_with = lambda: RuntimeError("boom")
    relay = OutboxRelay(session_factory=factory, consumers=[broken], max_attempts=1)
    event_id = emit(factory)
    relay.run_once()

    out = io.StringIO()
    with factory() as session:
        assert cli(["outbox", "dead"], session, out) == 0
    assert str(event_id) in out.getvalue() and "1 dead event(s)" in out.getvalue()

    with factory() as session:
        assert cli(["outbox", "requeue", str(event_id)], session, io.StringIO()) == 0
    assert row(engine, event_id)["dead_at"] is None

    broken.fail_with = None
    relay.run_once()
    assert row(engine, event_id)["delivered_at"] is not None
    assert effects(engine) == [("broken", event_id)]


def test_requeueing_an_unknown_event_reports_failure(factory: sessionmaker[Session]) -> None:
    with factory() as session:
        assert cli(["outbox", "requeue", str(uuid.uuid4())], session, io.StringIO()) == 1


def test_purging_keeps_dedup_records_of_events_that_can_still_come_back(
    engine: Engine, factory: sessionmaker[Session]
) -> None:
    a = Recorder("a")
    delivered = emit(factory)
    OutboxRelay(session_factory=factory, consumers=[a], max_attempts=3).run_once()
    kept = emit(factory)  # consumed by a, then dead-lettered by another consumer
    with factory() as session:
        OutboxRepository(session).mark_consumed(consumer="a", event_id=kept)
        session.execute(text("UPDATE outbox SET dead_at = now() WHERE event_id = :e"), {"e": kept})
        session.commit()
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE outbox SET delivered_at = now() - interval '30 days' "
                "WHERE delivered_at IS NOT NULL"
            )
        )
        conn.execute(text("UPDATE outbox_consumed SET consumed_at = now() - interval '30 days'"))

    with factory() as session:
        assert OutboxRepository(session).purge(older_than_days=7) == 1
        session.commit()
    with engine.connect() as conn:
        left = {r.event_id for r in conn.execute(text("SELECT event_id FROM outbox_consumed"))}
    assert left == {kept}
    assert delivered not in left


def test_retry_delay_grows_and_is_capped() -> None:
    assert [retry_delay(n) for n in (1, 2, 3)] == [5.0, 10.0, 20.0]
    assert retry_delay(30) == 600.0
