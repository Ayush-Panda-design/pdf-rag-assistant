"""PR B: the circuit breaker fails fast while the provider keeps failing, and recovers."""

import pytest

from app.container import build_llm
from app.core.breaker import CircuitBreaker
from app.core.errors import ProviderBusy, ProviderError, ProviderUnavailable
from app.core.provider_errors import is_retryable
from tests.conftest import make_settings


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def failing() -> None:
    raise ProviderBusy()


def ok() -> str:
    return "ok"


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def breaker(clock: Clock) -> CircuitBreaker:
    return CircuitBreaker(failure_threshold=3, reset_seconds=30, clock=clock)


def fail_times(breaker: CircuitBreaker, n: int) -> None:
    for _ in range(n):
        with pytest.raises(ProviderBusy):
            breaker.call(failing, counts=is_retryable)


def test_it_opens_after_consecutive_failures_and_then_fails_fast(breaker: CircuitBreaker) -> None:
    fail_times(breaker, 3)
    assert breaker.state == "open"
    called: list[bool] = []
    with pytest.raises(ProviderUnavailable):
        breaker.call(lambda: called.append(True), counts=is_retryable)
    assert called == []  # the provider was not called at all


def test_a_success_resets_the_count(breaker: CircuitBreaker) -> None:
    fail_times(breaker, 2)
    assert breaker.call(ok, counts=is_retryable) == "ok"
    fail_times(breaker, 2)
    assert breaker.state == "closed"


def test_errors_that_are_not_outages_do_not_open_it(breaker: CircuitBreaker) -> None:
    def refused() -> None:
        raise ProviderError("bad request")

    for _ in range(5):
        with pytest.raises(ProviderError):
            breaker.call(refused, counts=is_retryable)
    assert breaker.state == "closed"


def test_after_the_reset_time_one_trial_success_closes_it(
    breaker: CircuitBreaker, clock: Clock
) -> None:
    fail_times(breaker, 3)
    clock.now = 31
    assert breaker.state == "half_open"
    assert breaker.call(ok, counts=is_retryable) == "ok"
    assert breaker.state == "closed"


def test_a_failed_trial_opens_it_again_for_a_full_period(
    breaker: CircuitBreaker, clock: Clock
) -> None:
    fail_times(breaker, 3)
    clock.now = 31
    fail_times(breaker, 1)
    assert breaker.state == "open"
    clock.now = 60  # 29 seconds after the trial failed
    with pytest.raises(ProviderUnavailable):
        breaker.call(ok, counts=is_retryable)
    clock.now = 62
    assert breaker.call(ok, counts=is_retryable) == "ok"


def test_only_one_trial_runs_at_a_time(breaker: CircuitBreaker, clock: Clock) -> None:
    fail_times(breaker, 3)
    clock.now = 31

    def trial() -> str:
        with pytest.raises(ProviderUnavailable):  # a second caller during the trial
            breaker.call(ok, counts=is_retryable)
        return "trial done"

    assert breaker.call(trial, counts=is_retryable) == "trial done"
    assert breaker.state == "closed"


def test_unavailable_is_shown_like_busy() -> None:
    error = ProviderUnavailable()
    assert isinstance(error, ProviderBusy)
    assert (error.status_code, error.code) == (503, "LLM_BUSY")


def test_the_gemini_client_is_built_with_a_breaker() -> None:
    llm = build_llm(make_settings(llm_breaker_failures=4, llm_breaker_reset_seconds=12))
    breaker = llm._breaker  # type: ignore[attr-defined]
    assert isinstance(breaker, CircuitBreaker)
    assert (breaker._threshold, breaker._reset) == (4, 12)
