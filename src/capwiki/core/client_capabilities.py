"""Client capability negotiation and MCP provider circuit-breaker FSM."""
from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Any, Callable, Literal

FormatMode = Literal["rich_ui", "compact_structured", "plain_text"]
CircuitState = Literal["idle", "connected", "degraded", "transient_failure", "failed"]


@dataclass(frozen=True)
class ClientProfile:
    """Negotiated response capabilities and discovery budget for an MCP client."""

    client: str
    supports_ui_resource: bool
    supports_structured_content: bool
    max_discovery_chars: int
    format_mode: FormatMode


_CLIENT_PROFILES: dict[str, ClientProfile] = {
    "antigravity": ClientProfile(
        client="antigravity",
        supports_ui_resource=True,
        supports_structured_content=True,
        max_discovery_chars=4000,
        format_mode="rich_ui",
    ),
    "codex": ClientProfile(
        client="codex",
        supports_ui_resource=False,
        supports_structured_content=True,
        max_discovery_chars=3200,
        format_mode="compact_structured",
    ),
    "claude_code": ClientProfile(
        client="claude_code",
        supports_ui_resource=False,
        supports_structured_content=True,
        max_discovery_chars=3200,
        format_mode="compact_structured",
    ),
    "cursor": ClientProfile(
        client="cursor",
        supports_ui_resource=False,
        supports_structured_content=True,
        max_discovery_chars=3200,
        format_mode="compact_structured",
    ),
    "zed": ClientProfile(
        client="zed",
        supports_ui_resource=False,
        supports_structured_content=True,
        max_discovery_chars=2800,
        format_mode="compact_structured",
    ),
    "generic": ClientProfile(
        client="generic",
        supports_ui_resource=False,
        supports_structured_content=False,
        max_discovery_chars=2400,
        format_mode="plain_text",
    ),
}


def negotiate_client_profile(client: str | None) -> ClientProfile:
    """Resolve an MCP client identifier to its immutable capability profile."""
    if not isinstance(client, str):
        return _CLIENT_PROFILES["generic"]
    normalized = client.strip().lower()
    return _CLIENT_PROFILES.get(normalized, _CLIENT_PROFILES["generic"])


def _clamp_int(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def _clamp_float(value: float, low: float, high: float) -> float:
    num = float(value)
    if math.isnan(num):
        return low
    if math.isinf(num):
        return high if num > 0 else low
    return max(low, min(high, num))


class ProviderCircuitBreaker:
    """Deterministic circuit-breaker FSM for local/remote MCP providers."""

    def __init__(
        self,
        failure_threshold: int = 3,
        base_backoff_s: float = 30.0,
        max_backoff_s: float = 300.0,
        jitter_s: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
        jitter_fn: Callable[[float], float] = lambda j: 0.0,
    ) -> None:
        self.failure_threshold = _clamp_int(failure_threshold, 1, 20)
        self.base_backoff_s = _clamp_float(base_backoff_s, 1.0, 3600.0)
        self.max_backoff_s = _clamp_float(max_backoff_s, self.base_backoff_s, 3600.0)
        self.jitter_s = _clamp_float(jitter_s, 0.0, 60.0)
        self._clock = clock
        self._jitter_fn = jitter_fn

        self._state: CircuitState = "idle"
        self._failures: int = 0
        self._next_probe_at: float | None = None
        self._last_error_transient: bool | None = None

    @property
    def state(self) -> CircuitState:
        return self._state

    def allow_request(self) -> bool:
        """Return whether a request may proceed; transition expired backoffs to degraded probe."""
        if self._state in ("idle", "connected", "degraded"):
            return True
        now = float(self._clock())
        if self._next_probe_at is not None and now < self._next_probe_at:
            return False
        self._state = "degraded"
        self._next_probe_at = None
        return True

    def record_success(self) -> None:
        """Reset failure tracking and transition to connected."""
        self._failures = 0
        self._next_probe_at = None
        self._last_error_transient = None
        self._state = "connected"

    def record_failure(self, *, transient: bool = True) -> None:
        """Record a provider failure and advance the FSM with exponential backoff."""
        self._failures += 1
        self._last_error_transient = bool(transient)

        if self._failures < self.failure_threshold:
            self._next_probe_at = None
            self._state = "degraded" if transient else "transient_failure"
            return

        exponent = min(self._failures - self.failure_threshold, 60)
        backoff = min(self.max_backoff_s, self.base_backoff_s * (2**exponent))
        jitter = float(self._jitter_fn(self.jitter_s))
        delay = max(0.0, backoff + jitter)
        self._next_probe_at = float(self._clock()) + delay

        if not transient or self._failures >= self.failure_threshold * 2:
            self._state = "failed"
        else:
            self._state = "transient_failure"

    def snapshot(self) -> dict[str, Any]:
        """Return a serializable snapshot of the circuit breaker state."""
        return {
            "state": self._state,
            "failures": self._failures,
            "next_probe_at": self._next_probe_at,
            "last_error_transient": self._last_error_transient,
        }
