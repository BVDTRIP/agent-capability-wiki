from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from capwiki.core.client_capabilities import (
    ClientProfile,
    ProviderCircuitBreaker,
    negotiate_client_profile,
)


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.mark.parametrize(
    ("raw_client", "expected"),
    [
        (
            "antigravity",
            ClientProfile("antigravity", True, True, 4000, "rich_ui"),
        ),
        (
            "codex",
            ClientProfile("codex", False, True, 3200, "compact_structured"),
        ),
        (
            "claude_code",
            ClientProfile("claude_code", False, True, 3200, "compact_structured"),
        ),
        (
            "cursor",
            ClientProfile("cursor", False, True, 3200, "compact_structured"),
        ),
        (
            "zed",
            ClientProfile("zed", False, True, 2800, "compact_structured"),
        ),
        (
            "generic",
            ClientProfile("generic", False, False, 2400, "plain_text"),
        ),
    ],
)
def test_negotiate_all_known_client_profiles(raw_client: str, expected: ClientProfile) -> None:
    profile = negotiate_client_profile(raw_client)
    assert profile == expected
    with pytest.raises(FrozenInstanceError):
        profile.max_discovery_chars = 9999  # type: ignore[misc]


@pytest.mark.parametrize(
    ("raw_client", "expected_client"),
    [
        ("  Antigravity  ", "antigravity"),
        ("CODEX\n", "codex"),
        ("\tClaude_Code", "claude_code"),
        ("CURSOR", "cursor"),
        (" Zed ", "zed"),
        ("unknown-editor", "generic"),
        ("", "generic"),
        ("   ", "generic"),
        (None, "generic"),
    ],
)
def test_negotiate_normalization_and_fallback(raw_client: str | None, expected_client: str) -> None:
    profile = negotiate_client_profile(raw_client)
    assert profile.client == expected_client


def test_circuit_breaker_idle_to_connected() -> None:
    clock = FakeClock()
    cb = ProviderCircuitBreaker(clock=clock)

    assert cb.state == "idle"
    assert cb.allow_request() is True
    assert cb.snapshot() == {
        "state": "idle",
        "failures": 0,
        "next_probe_at": None,
        "last_error_transient": None,
    }

    cb.record_success()
    assert cb.state == "connected"
    assert cb.allow_request() is True
    assert cb.snapshot() == {
        "state": "connected",
        "failures": 0,
        "next_probe_at": None,
        "last_error_transient": None,
    }


def test_single_transient_failure_enters_degraded() -> None:
    clock = FakeClock()
    cb = ProviderCircuitBreaker(failure_threshold=3, clock=clock)

    cb.record_failure(transient=True)
    assert cb.state == "degraded"
    assert cb.allow_request() is True
    assert cb.snapshot() == {
        "state": "degraded",
        "failures": 1,
        "next_probe_at": None,
        "last_error_transient": True,
    }


def test_single_nontransient_failure_before_threshold() -> None:
    clock = FakeClock()
    cb = ProviderCircuitBreaker(failure_threshold=3, clock=clock)

    cb.record_failure(transient=False)
    assert cb.state == "transient_failure"
    assert cb.snapshot() == {
        "state": "transient_failure",
        "failures": 1,
        "next_probe_at": None,
        "last_error_transient": False,
    }
    # Without a backoff deadline, allow_request transitions to degraded probe rather than deadlocking.
    assert cb.allow_request() is True
    assert cb.state == "degraded"


def test_threshold_transient_failure_blocks_then_probes_and_recovers() -> None:
    clock = FakeClock(start=50.0)
    cb = ProviderCircuitBreaker(
        failure_threshold=3,
        base_backoff_s=30.0,
        max_backoff_s=300.0,
        jitter_s=5.0,
        clock=clock,
    )

    cb.record_failure(transient=True)
    cb.record_failure(transient=True)
    assert cb.state == "degraded"
    assert cb.allow_request() is True

    cb.record_failure(transient=True)
    assert cb.state == "transient_failure"
    assert cb.snapshot() == {
        "state": "transient_failure",
        "failures": 3,
        "next_probe_at": 80.0,
        "last_error_transient": True,
    }
    assert cb.allow_request() is False

    clock.advance(29.9)
    assert cb.allow_request() is False
    assert cb.state == "transient_failure"

    clock.advance(0.1)
    assert cb.allow_request() is True
    assert cb.state == "degraded"
    assert cb.snapshot()["next_probe_at"] is None

    cb.record_success()
    assert cb.state == "connected"
    assert cb.snapshot() == {
        "state": "connected",
        "failures": 0,
        "next_probe_at": None,
        "last_error_transient": None,
    }


def test_exponential_backoff_and_sustained_failures_transition_to_failed() -> None:
    clock = FakeClock(start=0.0)
    cb = ProviderCircuitBreaker(
        failure_threshold=3,
        base_backoff_s=30.0,
        max_backoff_s=100.0,
        clock=clock,
    )

    expected = [
        (1, "degraded", None),
        (2, "degraded", None),
        (3, "transient_failure", 30.0),
        (4, "transient_failure", 60.0),
        (5, "transient_failure", 100.0),  # capped at max_backoff_s (30 * 4 = 120 -> 100)
        (6, "failed", 100.0),  # 6 >= threshold * 2
    ]
    for count, exp_state, exp_deadline in expected:
        cb.record_failure(transient=True)
        snap = cb.snapshot()
        assert snap["failures"] == count
        assert snap["state"] == exp_state
        assert snap["next_probe_at"] == exp_deadline

    assert cb.allow_request() is False
    clock.advance(100.0)
    assert cb.allow_request() is True
    assert cb.state == "degraded"


def test_nontransient_failure_at_threshold_enters_failed() -> None:
    clock = FakeClock(start=10.0)
    cb = ProviderCircuitBreaker(failure_threshold=2, base_backoff_s=15.0, clock=clock)

    cb.record_failure(transient=True)
    assert cb.state == "degraded"
    cb.record_failure(transient=False)
    assert cb.state == "failed"
    assert cb.snapshot() == {
        "state": "failed",
        "failures": 2,
        "next_probe_at": 25.0,
        "last_error_transient": False,
    }
    assert cb.allow_request() is False


def test_jitter_injection_is_deterministic() -> None:
    clock = FakeClock(start=200.0)
    received_jitter_bounds: list[float] = []

    def fake_jitter(bound: float) -> float:
        received_jitter_bounds.append(bound)
        return bound * 0.5

    cb = ProviderCircuitBreaker(
        failure_threshold=1,
        base_backoff_s=20.0,
        max_backoff_s=120.0,
        jitter_s=8.0,
        clock=clock,
        jitter_fn=fake_jitter,
    )

    cb.record_failure(transient=True)
    assert received_jitter_bounds == [8.0]
    assert cb.snapshot()["next_probe_at"] == 224.0
    assert cb.allow_request() is False

    clock.advance(23.5)
    assert cb.allow_request() is False
    clock.advance(0.5)
    assert cb.allow_request() is True
    assert cb.state == "degraded"


def test_timer_clamping_bounds() -> None:
    cb_low = ProviderCircuitBreaker(
        failure_threshold=0,
        base_backoff_s=0.1,
        max_backoff_s=0.01,
        jitter_s=-5.0,
    )
    assert cb_low.failure_threshold == 1
    assert cb_low.base_backoff_s == 1.0
    assert cb_low.max_backoff_s == 1.0  # clamped to >= clamped base_backoff_s
    assert cb_low.jitter_s == 0.0

    cb_high = ProviderCircuitBreaker(
        failure_threshold=99,
        base_backoff_s=5000.0,
        max_backoff_s=9999.0,
        jitter_s=120.0,
    )
    assert cb_high.failure_threshold == 20
    assert cb_high.base_backoff_s == 3600.0
    assert cb_high.max_backoff_s == 3600.0
    assert cb_high.jitter_s == 60.0

    cb_relative_max = ProviderCircuitBreaker(
        base_backoff_s=120.0,
        max_backoff_s=60.0,
    )
    assert cb_relative_max.base_backoff_s == 120.0
    assert cb_relative_max.max_backoff_s == 120.0

    cb_nonfinite = ProviderCircuitBreaker(
        base_backoff_s=float("nan"),
        max_backoff_s=float("inf"),
        jitter_s=float("-inf"),
    )
    assert cb_nonfinite.base_backoff_s == 1.0
    assert cb_nonfinite.max_backoff_s == 3600.0
    assert cb_nonfinite.jitter_s == 0.0


def test_huge_failure_count_does_not_overflow_backoff() -> None:
    clock = FakeClock(start=0.0)
    cb = ProviderCircuitBreaker(
        failure_threshold=1,
        base_backoff_s=10.0,
        max_backoff_s=60.0,
        clock=clock,
    )
    cb._failures = 5000
    cb.record_failure(transient=True)
    assert cb.state == "failed"
    assert cb.snapshot()["next_probe_at"] == 60.0
