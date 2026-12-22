"""Shares embedding requests between Gemini keys that belong to different Google projects.

Google applies quotas to a project (and model), not to a key, so all state here is per project:
keys of one project share its pace and its cooldowns, and a second one adds no quota. One manager
serves one embedding model. State is in memory: after a restart each project is simply tried
again, and Google's answer decides.
"""

import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from app.core.errors import AppError, ProviderBusy, ProviderQuotaExhausted
from app.core.pacing import MinutePacer
from app.core.provider_errors import ProviderCredentialRejected

logger = logging.getLogger("app.embedding")

# Per-minute limits reset within a minute, so this wait always reaches the next one.
_MINUTE_RESET_SECONDS = 61.0
_LONGEST_MINUTE_WAIT_SECONDS = 120.0
# A refused key is tried again now and then: the fix is often made in Google's console.
_REJECTED_KEY_SECONDS = 600.0


def limit_reset(exc: ProviderBusy) -> float:
    """How long to wait after a per-minute refusal: what Google asks for, or a whole minute."""
    if exc.retry_after is None:
        return _MINUTE_RESET_SECONDS
    return min(_LONGEST_MINUTE_WAIT_SECONDS, exc.retry_after + 1)


@dataclass(frozen=True)
class GeminiCredential:
    name: str  # which setting it came from; safe to log
    project: str
    api_key: str = field(repr=False)


@dataclass(frozen=True)
class Lease:
    """Permission to send one request with one credential."""

    credential: GeminiCredential
    started: float


@dataclass
class ProjectUsage:
    requests: int = 0
    succeeded: int = 0
    failed: int = 0
    quota_refusals: int = 0


class _Project:
    def __init__(self, name: str, pacer: MinutePacer) -> None:
        self.name = name
        self.pacer = pacer
        self.credentials: list[GeminiCredential] = []
        self.rejected_until: dict[str, float] = {}
        self.cooling_until = 0.0
        self.cooling_since = 0.0
        self.daily = False
        self.usage = ProjectUsage()

    def credential(self, now: float) -> GeminiCredential | None:
        return next(
            (c for c in self.credentials if self.rejected_until.get(c.name, 0) <= now), None
        )

    def cool(self, now: float, seconds: float, *, daily: bool) -> None:
        # Requests already on their way can be refused later; the longest wait wins.
        if now + seconds >= self.cooling_until:
            self.cooling_until, self.cooling_since, self.daily = now + seconds, now, daily

    def state(self, now: float) -> str:
        if self.credential(now) is None:
            return "rejected"
        if self.cooling_until > now:
            return "day" if self.daily else "minute"
        return "ready"


class GeminiKeyManager:
    """Thread-safe. `lease` hands out a credential, round-robin over the projects that can take
    the request; the caller reports back with `succeeded`, `failed` or `refused`."""

    def __init__(
        self,
        credentials: Sequence[GeminiCredential],
        *,
        texts_per_minute: int,
        daily_cooldown_seconds: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not credentials:
            raise ValueError("At least one Gemini credential is required")
        self.credentials = tuple(credentials)
        self._daily_cooldown = daily_cooldown_seconds
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._projects: dict[str, _Project] = {}
        for credential in credentials:
            if credential.project not in self._projects:
                pacer = MinutePacer(texts_per_minute, clock=clock, sleep=sleep)
                self._projects[credential.project] = _Project(credential.project, pacer)
            self._projects[credential.project].credentials.append(credential)
        self._order = list(self._projects.values())
        self._next = 0

    def lease(self, texts: int, *, urgent: bool = False) -> Lease:
        """The next project's credential, waiting while every project is at its per-minute limit.
        Raises ProviderQuotaExhausted when only daily limits are left to wait for.

        An urgent request (someone is waiting for an answer) never waits here: it is not paced,
        and if every project is cooling down it tries the one due back first."""
        while True:
            with self._lock:
                now = self._clock()
                credential, wait = self._pick(texts, now, urgent)
                if credential is not None:
                    self._projects[credential.project].usage.requests += 1
                    return Lease(credential, now)
            self._sleep(wait)

    def _pick(self, texts: int, now: float, urgent: bool) -> tuple[GeminiCredential | None, float]:
        waits: list[float] = []
        for offset in range(len(self._order)):
            index = (self._next + offset) % len(self._order)
            project = self._order[index]
            state = project.state(now)
            if state == "minute":
                waits.append(project.cooling_until - now)
            if state != "ready":
                continue
            wait = 0.0 if urgent else project.pacer.try_acquire(texts)
            if wait > 0:
                waits.append(wait)
                continue
            self._next = index + 1
            return project.credential(now), 0.0
        if urgent:
            soonest = min(self._order, key=lambda p: (p.state(now) == "rejected", p.cooling_until))
            return soonest.credential(now) or soonest.credentials[0], 0.0
        if waits:
            return None, max(0.05, min(waits))  # never a wait too small to pass
        if any(p.state(now) == "day" for p in self._order):
            raise ProviderQuotaExhausted(
                reason="the daily quota of every project is spent", project_quota=True
            )
        raise ProviderCredentialRejected(reason="Google refused every configured Gemini key")

    def succeeded(self, lease: Lease) -> ProjectUsage:
        with self._lock:
            project = self._projects[lease.credential.project]
            project.usage.succeeded += 1
            # Google took a request sent after the cooldown began, so the limit has reset.
            if lease.started > project.cooling_since:
                project.cooling_until = 0.0
            project.rejected_until.pop(lease.credential.name, None)
            return ProjectUsage(**vars(project.usage))

    def failed(self, lease: Lease) -> None:
        """A failure that says nothing about the project: an outage, a timeout, a bad request."""
        with self._lock:
            self._projects[lease.credential.project].usage.failed += 1

    def refused(self, lease: Lease, exc: AppError) -> AppError | None:
        """Record that Google refused this project or key. Returns None when another one can take
        the request now, otherwise the error that says what waiting would help."""
        with self._lock:
            now = self._clock()
            project = self._projects[lease.credential.project]
            project.usage.failed += 1
            if isinstance(exc, ProviderCredentialRejected):
                project.rejected_until[lease.credential.name] = now + _REJECTED_KEY_SECONDS
                seconds = _REJECTED_KEY_SECONDS
            else:
                daily = isinstance(exc, ProviderQuotaExhausted)
                seconds = self._daily_cooldown
                if isinstance(exc, ProviderBusy):
                    seconds = limit_reset(exc)
                project.usage.quota_refusals += 1
                project.cool(now, seconds, daily=daily)
            states = [p.state(now) for p in self._order]
            refusals = project.usage.quota_refusals
        context = {
            "project": lease.credential.project,
            "key": lease.credential.name,
            "seconds": round(seconds, 1),
            "reason": exc.reason,
            "projects_ready": states.count("ready"),
        }
        if isinstance(exc, ProviderCredentialRejected):
            logger.error("embedding_key_rejected", extra={"ctx": context})
        else:
            quota = "day" if isinstance(exc, ProviderQuotaExhausted) else "minute"
            logger.warning(
                "embedding_project_cooldown",
                extra={"ctx": {**context, "quota": quota, "project_quota_refusals": refusals}},
            )
        if "ready" in states:
            return None
        if "minute" in states and not isinstance(exc, ProviderBusy):
            return ProviderBusy(reason=exc.reason, project_quota=True)
        if "day" in states and isinstance(exc, ProviderCredentialRejected):
            return ProviderQuotaExhausted(reason=exc.reason, project_quota=True)
        return exc
