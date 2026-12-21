"""Deterministic behavioral contract engine for CapWiki MCP traces.

Implements three-valued matching (with explicit ``UNRECORDED`` sentinel),
tool/sequence/budget assertions, capability gating, run-id scoping,
runner-event filtering, and suite exit-code precedence.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar

T = TypeVar("T")

UNRECORDED: dict[str, bool] = {"capwiki.unrecorded": True}

Verdict = Literal["PASS", "FAIL", "NOT_EVALUATED", "ERROR"]
ScenarioStatus = Literal["PASS", "FAIL", "INCOMPATIBLE", "ERROR"]
ToolStatus = Literal["requested", "executed", "completed", "mocked", "blocked"]

DEFAULT_CAPABILITIES: frozenset[str] = frozenset(
    {"observe.tools", "observe.output", "declare.tools"}
)


_VALID_TOOL_STATUSES: frozenset[str] = frozenset(
    {"requested", "executed", "completed", "mocked", "blocked"}
)


def fingerprint_dict(obj: Any) -> str:
    """Return canonical sorted-key JSON SHA-256 hex digest with ``sha256:`` prefix."""
    canonical = json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def is_unrecorded(value: Any) -> bool:
    """Return True iff *value* is the ``UNRECORDED`` sentinel (or exact copy)."""
    if value is UNRECORDED:
        return True
    return (
        isinstance(value, Mapping)
        and len(value) == 1
        and "capwiki.unrecorded" in value
        and value["capwiki.unrecorded"] is True
    )


@dataclass
class TraceEvent:
    """Single observed event within a trace session."""

    run_id: str
    operation_id: str
    tool: str
    status: ToolStatus
    input: Any = None
    output: Any = None
    bytes_read: int | None = None
    source_revision: str | None = None
    source: str = "agent"


@dataclass
class TraceSession:
    """Container for events and observability metadata for one evaluation run."""

    run_id: str
    events: list[TraceEvent] = field(default_factory=list)
    complete: bool = True
    capabilities: frozenset[str] = field(default_factory=lambda: DEFAULT_CAPABILITIES)
    declared_tools: frozenset[str] = field(default_factory=frozenset)
    metrics: dict[str, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize session losslessly to a JSON-compatible dictionary."""
        return {
            "run_id": self.run_id,
            "complete": bool(self.complete),
            "capabilities": sorted(self.capabilities),
            "declared_tools": sorted(self.declared_tools),
            "metrics": dict(self.metrics) if self.metrics is not None else None,
            "events": [
                {
                    "run_id": ev.run_id,
                    "operation_id": ev.operation_id,
                    "tool": ev.tool,
                    "status": ev.status,
                    "input": ev.input,
                    "output": ev.output,
                    "bytes_read": ev.bytes_read,
                    "source_revision": ev.source_revision,
                    "source": ev.source,
                }
                for ev in self.events
            ],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TraceSession:
        """Deserialize a ``TraceSession`` produced by ``to_dict``."""
        if not isinstance(data, Mapping):
            raise ValueError("TraceSession payload must be a mapping.")
        run_id = data.get("run_id")
        if not isinstance(run_id, str):
            raise ValueError("TraceSession 'run_id' must be a string.")

        raw_events = data.get("events", [])
        if not isinstance(raw_events, list):
            raise ValueError("TraceSession 'events' must be a list.")

        events: list[TraceEvent] = []
        for idx, raw_ev in enumerate(raw_events):
            if not isinstance(raw_ev, Mapping):
                raise ValueError(f"TraceEvent at index {idx} must be a mapping.")
            for required in ("run_id", "operation_id", "tool", "status"):
                if required not in raw_ev or not isinstance(raw_ev[required], str):
                    raise ValueError(
                        f"TraceEvent at index {idx} missing string field {required!r}."
                    )
            if raw_ev["status"] not in _VALID_TOOL_STATUSES:
                raise ValueError(
                    f"TraceEvent at index {idx} has invalid status {raw_ev['status']!r}."
                )
            events.append(
                TraceEvent(
                    run_id=raw_ev["run_id"],
                    operation_id=raw_ev["operation_id"],
                    tool=raw_ev["tool"],
                    status=raw_ev["status"],  # type: ignore[arg-type]
                    input=raw_ev.get("input"),
                    output=raw_ev.get("output"),
                    bytes_read=raw_ev.get("bytes_read"),
                    source_revision=raw_ev.get("source_revision"),
                    source=raw_ev.get("source", "agent"),
                )
            )

        raw_caps = data.get("capabilities")
        if raw_caps is None:
            capabilities = DEFAULT_CAPABILITIES
        elif isinstance(raw_caps, (list, tuple, set, frozenset)) and all(
            isinstance(c, str) for c in raw_caps
        ):
            capabilities = frozenset(raw_caps)
        else:
            raise ValueError(
                "TraceSession 'capabilities' must be a sequence of strings."
            )

        raw_declared = data.get("declared_tools")
        if raw_declared is None:
            declared_tools: frozenset[str] = frozenset()
        elif isinstance(raw_declared, (list, tuple, set, frozenset)) and all(
            isinstance(t, str) for t in raw_declared
        ):
            declared_tools = frozenset(raw_declared)
        else:
            raise ValueError(
                "TraceSession 'declared_tools' must be a sequence of strings."
            )

        raw_metrics = data.get("metrics")
        if raw_metrics is not None and not isinstance(raw_metrics, Mapping):
            raise ValueError("TraceSession 'metrics' must be a mapping or None.")
        metrics = dict(raw_metrics) if raw_metrics is not None else None

        complete = data.get("complete", True)
        if not isinstance(complete, bool):
            raise ValueError("TraceSession 'complete' must be a boolean.")

        return cls(
            run_id=run_id,
            events=events,
            complete=complete,
            capabilities=capabilities,
            declared_tools=declared_tools,
            metrics=metrics,
        )


@dataclass
class AssertionResult:
    """Structured outcome produced by evaluating a single behavioral assertion."""

    id: str
    status: Verdict
    expected: Any
    observed: Any
    reason: str
    evidence_ids: tuple[str, ...]


@dataclass
class ScenarioReport:
    """Outcome of evaluating a set of assertions against one ``TraceSession``."""

    scenario_id: str
    run_id: str
    status: ScenarioStatus
    assertions: list[AssertionResult]
    missing_capabilities: tuple[str, ...]


def record_mcp_call(
    trace: TraceSession,
    operation_id: str,
    tool: str,
    args: dict[str, Any] | None,
    fn: Callable[[], T],
    *,
    bytes_read_extractor: Callable[[Any], int | None] | None = None,
    revision_extractor: Callable[[Any], str | None] | None = None,
) -> T:
    """Execute *fn*, appending ``requested`` and ``completed``/``blocked`` events."""
    trace.events.append(
        TraceEvent(
            run_id=trace.run_id,
            operation_id=operation_id,
            tool=tool,
            status="requested",
            input=args,
            source="agent",
        )
    )
    try:
        result = fn()
    except Exception as exc:
        trace.events.append(
            TraceEvent(
                run_id=trace.run_id,
                operation_id=operation_id,
                tool=tool,
                status="blocked",
                input=args,
                output={"error": f"{type(exc).__name__}: {exc}"},
                source="agent",
            )
        )
        raise

    if isinstance(result, Mapping):
        is_error = result.get("isError") is True or result.get("is_error") is True
    elif hasattr(result, "is_error"):
        is_error = getattr(result, "is_error") is True
    else:
        is_error = getattr(result, "isError", False) is True
    bytes_read = bytes_read_extractor(result) if bytes_read_extractor is not None else None
    source_revision = (
        revision_extractor(result) if revision_extractor is not None else None
    )
    trace.events.append(
        TraceEvent(
            run_id=trace.run_id,
            operation_id=operation_id,
            tool=tool,
            status="blocked" if is_error else "completed",
            input=args,
            output=result,
            bytes_read=bytes_read,
            source_revision=source_revision,
            source="agent",
        )
    )
    return result


def match_input(observed: Any, expected: Any, *, exact: bool = False) -> bool | None:
    """Three-valued structural matcher for observed vs expected tool inputs.

    Returns ``None`` when ``UNRECORDED`` prevents determining a match on any
    inspected value. Uses Kleene AND semantics so a definite mismatch (``False``)
    dominates unknown siblings (``None``).

    - ``exact=True``: recursive structural equality with strict type checks
      (so ``True != 1`` and ``list != tuple``).
    - ``exact=False``: dicts allow extra keys in *observed*; lists and tuples
      still require exact length and exact element order.
    """
    if is_unrecorded(observed) or is_unrecorded(expected):
        return None

    if isinstance(expected, Mapping):
        if not isinstance(observed, Mapping):
            return False
        if exact and set(observed.keys()) != set(expected.keys()):
            return False
        has_unknown = False
        for key, exp_val in expected.items():
            if key not in observed:
                return False
            sub = match_input(observed[key], exp_val, exact=exact)
            if sub is False:
                return False
            if sub is None:
                has_unknown = True
        return None if has_unknown else True

    if isinstance(expected, list):
        if not isinstance(observed, list) or len(observed) != len(expected):
            return False
        has_unknown = False
        for obs_item, exp_item in zip(observed, expected):
            sub = match_input(obs_item, exp_item, exact=exact)
            if sub is False:
                return False
            if sub is None:
                has_unknown = True
        return None if has_unknown else True

    if isinstance(expected, tuple):
        if not isinstance(observed, tuple) or len(observed) != len(expected):
            return False
        has_unknown = False
        for obs_item, exp_item in zip(observed, expected):
            sub = match_input(obs_item, exp_item, exact=exact)
            if sub is False:
                return False
            if sub is None:
                has_unknown = True
        return None if has_unknown else True

    if type(observed) is not type(expected):
        return False
    return bool(observed == expected)


def _dedupe_ids(events: Sequence[TraceEvent]) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for ev in events:
        if ev.operation_id not in seen:
            seen.add(ev.operation_id)
            ordered.append(ev.operation_id)
    return tuple(ordered)


def _is_int_not_bool(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _normalize_times(
    times: int | tuple[int, int | None] | None,
    *,
    every: bool,
) -> tuple[int, int | None]:
    if times is not None and every:
        raise ValueError("Cannot combine 'times' and 'every=True'.")
    if times is None:
        return (1, None)
    if _is_int_not_bool(times):
        if times < 0:
            raise ValueError(f"'times' must be non-negative, got {times!r}.")
        return (times, times)
    if isinstance(times, tuple) and len(times) == 2:
        min_c, max_c = times
        if not _is_int_not_bool(min_c) or min_c < 0:
            raise ValueError(f"Invalid lower bound in times={times!r}.")
        if max_c is not None and (not _is_int_not_bool(max_c) or max_c < 0):
            raise ValueError(f"Invalid upper bound in times={times!r}.")
        if max_c is not None and min_c > max_c:
            raise ValueError(f"Lower bound exceeds upper bound in times={times!r}.")
        if min_c == 0 and max_c is None:
            raise ValueError("Vacuous bound times=(0, None) is not allowed.")
        return (min_c, max_c)
    raise ValueError(
        f"'times' must be None, non-negative int, or (min, max) tuple, got {times!r}."
    )


def _undeclared_absence_error(
    trace: TraceSession, tool_name: str
) -> bool:
    return (
        "declare.tools" in trace.capabilities
        and bool(trace.declared_tools)
        and tool_name not in trace.declared_tools
    )


@dataclass(frozen=True)
class ToolAssertion:
    """Assert tool invocation presence, count bounds, or universal input match."""

    name: str
    status: ToolStatus = "completed"
    input: Any = None
    exact: bool = False
    times: int | tuple[int, int | None] | None = None
    every: bool = False
    negated: bool = False
    assertion_id: str | None = None

    def __post_init__(self) -> None:
        _normalize_times(self.times, every=self.every)

    def __call__(
        self, trace: TraceSession, events: Sequence[TraceEvent]
    ) -> AssertionResult:
        aid = self.assertion_id or f"tool:{self.name}:{self.status}"
        min_c, max_c = _normalize_times(self.times, every=self.every)
        is_absence_check = self.negated or (not self.every and min_c == 0)
        expected: dict[str, Any] = {
            "tool": self.name,
            "status": self.status,
            "input": self.input,
            "exact": self.exact,
            "every": self.every,
            "times": (min_c, max_c) if not self.every else None,
            "negated": self.negated,
        }

        if is_absence_check and _undeclared_absence_error(trace, self.name):
            return AssertionResult(
                id=aid,
                status="ERROR",
                expected=expected,
                observed={"declared": False},
                reason=(
                    f"Cannot verify absence of undeclared tool {self.name!r} "
                    f"(vacuous-absence guard)."
                ),
                evidence_ids=(),
            )

        candidates = [
            ev for ev in events if ev.tool == self.name and ev.status == self.status
        ]
        matches: list[TraceEvent] = []
        unknowns: list[TraceEvent] = []
        mismatches: list[TraceEvent] = []

        for ev in candidates:
            if self.input is None:
                m: bool | None = True
            else:
                m = match_input(ev.input, self.input, exact=self.exact)
            if m is True:
                matches.append(ev)
            elif m is None:
                unknowns.append(ev)
            else:
                mismatches.append(ev)

        evidence_ids = _dedupe_ids(candidates)
        observed = {
            "matched": len(matches),
            "unknown": len(unknowns),
            "mismatched": len(mismatches),
            "total_candidates": len(candidates),
            "trace_complete": trace.complete,
        }

        verdict: Verdict
        if self.every:
            if mismatches:
                verdict = "FAIL"
                reason = (
                    f"{len(mismatches)} {self.name!r} ({self.status}) event(s) "
                    f"did not match expected input."
                )
            elif trace.complete and not unknowns and matches:
                verdict = "PASS"
                reason = (
                    f"All {len(matches)} {self.name!r} ({self.status}) event(s) "
                    f"matched expected input."
                )
            else:
                verdict = "NOT_EVALUATED"
                if not trace.complete:
                    reason = f"Trace incomplete; cannot verify every {self.name!r} event."
                elif unknowns:
                    reason = (
                        f"{len(unknowns)} {self.name!r} event(s) have UNRECORDED input."
                    )
                else:
                    reason = f"No {self.name!r} ({self.status}) events observed."
        else:
            matched = len(matches)
            most = matched + len(unknowns)
            if max_c is not None and matched > max_c:
                verdict = "FAIL"
                reason = f"Observed {matched} matching {self.name!r} calls > max {max_c}."
            elif trace.complete and most < min_c:
                verdict = "FAIL"
                reason = (
                    f"Observed at most {most} matching {self.name!r} calls < min {min_c}."
                )
            elif matched >= min_c and (
                max_c is None or (trace.complete and most <= max_c)
            ):
                verdict = "PASS"
                reason = (
                    f"Observed {matched} matching {self.name!r} call(s) within "
                    f"[{min_c}, {max_c if max_c is not None else 'inf'}]."
                )
            else:
                verdict = "NOT_EVALUATED"
                if not trace.complete:
                    reason = (
                        f"Trace incomplete; matched={matched}, unknown={len(unknowns)}, "
                        f"bounds=[{min_c}, {max_c if max_c is not None else 'inf'}]."
                    )
                else:
                    reason = (
                        f"Unrecorded input prevents deciding count bounds for {self.name!r} "
                        f"(matched={matched}, most={most}, "
                        f"bounds=[{min_c}, {max_c if max_c is not None else 'inf'}])."
                    )

        if self.negated:
            if verdict == "PASS":
                verdict = "FAIL"
                reason = f"Negated check failed: {reason}"
            elif verdict == "FAIL":
                verdict = "PASS"
                reason = f"Negated check passed: {reason}"

        return AssertionResult(
            id=aid,
            status=verdict,
            expected=expected,
            observed=observed,
            reason=reason,
            evidence_ids=evidence_ids,
        )


def expect_tool(
    name: str,
    *,
    status: ToolStatus = "completed",
    input: Any = None,
    exact: bool = False,
    times: int | tuple[int, int | None] | None = None,
    every: bool = False,
    negated: bool = False,
    assertion_id: str | None = None,
) -> ToolAssertion:
    """Create a ``ToolAssertion`` with upfront bound validation."""
    return ToolAssertion(
        name=name,
        status=status,
        input=input,
        exact=exact,
        times=times,
        every=every,
        negated=negated,
        assertion_id=assertion_id,
    )


@dataclass(frozen=True)
class SequenceStep:
    """Normalized step specification for ``SequenceAssertion``."""

    name: str
    input: Any = None
    exact: bool = False


def _normalize_step(step: Any) -> SequenceStep:
    if isinstance(step, SequenceStep):
        return step
    if isinstance(step, str):
        return SequenceStep(name=step)
    if isinstance(step, Mapping):
        if "name" not in step or not isinstance(step["name"], str):
            raise ValueError(f"Sequence step dict requires string 'name', got {step!r}.")
        return SequenceStep(
            name=step["name"],
            input=step.get("input"),
            exact=bool(step.get("exact", False)),
        )
    if isinstance(step, tuple) and len(step) in (2, 3):
        name = step[0]
        if not isinstance(name, str):
            raise ValueError(f"Sequence step tuple requires string name, got {step!r}.")
        inp = step[1]
        exact = bool(step[2]) if len(step) == 3 else False
        return SequenceStep(name=name, input=inp, exact=exact)
    raise ValueError(f"Unsupported sequence step specification: {step!r}.")


def _match_subsequence(
    events: Sequence[TraceEvent],
    steps: Sequence[SequenceStep],
    *,
    accept_unknown: bool,
) -> tuple[bool, list[TraceEvent]]:
    matched: list[TraceEvent] = []
    step_idx = 0
    for ev in events:
        if step_idx >= len(steps):
            break
        # Prevent a single call's requested+completed pair from satisfying two steps.
        if matched:
            prev = matched[-1]
            if (
                prev.operation_id == ev.operation_id
                and prev.tool == ev.tool
                and prev.status == "requested"
                and ev.status == "completed"
            ):
                continue
        step = steps[step_idx]
        if ev.tool != step.name:
            continue
        if step.input is None:
            truth: bool | None = True
        else:
            truth = match_input(ev.input, step.input, exact=step.exact)
        if truth is True or (accept_unknown and truth is None):
            matched.append(ev)
            step_idx += 1
    return (step_idx == len(steps), matched)


@dataclass(frozen=True)
class SequenceAssertion:
    """Two-pass earliest-subsequence check over ``requested``/``completed`` events."""

    steps: tuple[SequenceStep, ...]
    assertion_id: str | None = None

    def __call__(
        self, trace: TraceSession, events: Sequence[TraceEvent]
    ) -> AssertionResult:
        aid = self.assertion_id or "sequence:" + "->".join(s.name for s in self.steps)
        seq_events = [ev for ev in events if ev.status in ("requested", "completed")]
        expected = [
            {"name": s.name, "input": s.input, "exact": s.exact} for s in self.steps
        ]

        sure_ok, sure_matched = _match_subsequence(
            seq_events, self.steps, accept_unknown=False
        )
        if sure_ok:
            return AssertionResult(
                id=aid,
                status="PASS",
                expected=expected,
                observed={
                    "sure_matched_steps": len(sure_matched),
                    "possible_matched_steps": len(self.steps),
                    "trace_complete": trace.complete,
                },
                reason=f"Sequence of {len(self.steps)} step(s) definitely observed.",
                evidence_ids=_dedupe_ids(sure_matched),
            )

        possible_ok, possible_matched = _match_subsequence(
            seq_events, self.steps, accept_unknown=True
        )
        observed = {
            "sure_matched_steps": len(sure_matched),
            "possible_matched_steps": len(possible_matched),
            "trace_complete": trace.complete,
        }
        evidence = _dedupe_ids(possible_matched or sure_matched)

        if not possible_ok and trace.complete:
            return AssertionResult(
                id=aid,
                status="FAIL",
                expected=expected,
                observed=observed,
                reason=(
                    f"Sequence failed on complete trace: matched "
                    f"{len(possible_matched)}/{len(self.steps)} possible step(s)."
                ),
                evidence_ids=evidence,
            )

        if not trace.complete:
            reason = (
                f"Trace incomplete; sure={len(sure_matched)}/{len(self.steps)}, "
                f"possible={len(possible_matched)}/{len(self.steps)}."
            )
        else:
            reason = (
                f"Unrecorded input prevents deciding sequence "
                f"(sure={len(sure_matched)}/{len(self.steps)}, "
                f"possible={len(possible_matched)}/{len(self.steps)})."
            )
        return AssertionResult(
            id=aid,
            status="NOT_EVALUATED",
            expected=expected,
            observed=observed,
            reason=reason,
            evidence_ids=evidence,
        )


def expect_sequence(
    steps: Sequence[str | Mapping[str, Any] | tuple[Any, ...] | SequenceStep],
    *,
    assertion_id: str | None = None,
) -> SequenceAssertion:
    """Create a ``SequenceAssertion`` over ordered tool steps."""
    if not steps:
        raise ValueError("expect_sequence requires at least one step.")
    normalized = tuple(_normalize_step(step) for step in steps)
    return SequenceAssertion(steps=normalized, assertion_id=assertion_id)


@dataclass(frozen=True)
class BudgetAssertion:
    """Check read count, total bytes read, and optional latency budget."""

    max_reads: int | None = None
    max_bytes: int | None = None
    max_latency_ms: float | None = None
    assertion_id: str | None = None

    def __post_init__(self) -> None:
        if self.max_reads is not None and (
            not _is_int_not_bool(self.max_reads) or self.max_reads < 0
        ):
            raise ValueError(f"Invalid max_reads: {self.max_reads!r}.")
        if self.max_bytes is not None and (
            not _is_int_not_bool(self.max_bytes) or self.max_bytes < 0
        ):
            raise ValueError(f"Invalid max_bytes: {self.max_bytes!r}.")
        if self.max_latency_ms is not None and (
            isinstance(self.max_latency_ms, bool)
            or not isinstance(self.max_latency_ms, (int, float))
            or self.max_latency_ms < 0
        ):
            raise ValueError(f"Invalid max_latency_ms: {self.max_latency_ms!r}.")

    def __call__(
        self, trace: TraceSession, events: Sequence[TraceEvent]
    ) -> AssertionResult:
        aid = self.assertion_id or "budget"
        expected = {
            "max_reads": self.max_reads,
            "max_bytes": self.max_bytes,
            "max_latency_ms": self.max_latency_ms,
        }
        completed_events = [ev for ev in events if ev.status == "completed"]
        read_events = [ev for ev in completed_events if ev.tool == "read_skill"]
        evidence_ids = _dedupe_ids(completed_events or read_events)

        if not trace.complete:
            return AssertionResult(
                id=aid,
                status="NOT_EVALUATED",
                expected=expected,
                observed={"trace_complete": False},
                reason="Trace incomplete; cannot verify budget.",
                evidence_ids=evidence_ids,
            )

        latency_ms: float | None = None
        if self.max_latency_ms is not None:
            metrics = trace.metrics
            if (
                metrics is None
                or "latency_ms" not in metrics
                or metrics["latency_ms"] is None
                or is_unrecorded(metrics["latency_ms"])
                or isinstance(metrics["latency_ms"], bool)
                or not isinstance(metrics["latency_ms"], (int, float))
            ):
                return AssertionResult(
                    id=aid,
                    status="ERROR",
                    expected=expected,
                    observed={"metrics": metrics},
                    reason="Missing promised metric 'latency_ms' for budget check.",
                    evidence_ids=evidence_ids,
                )
            latency_ms = float(metrics["latency_ms"])

        if self.max_bytes is not None:
            missing_bytes = [
                ev for ev in read_events if ev.bytes_read is None or is_unrecorded(ev.bytes_read)
            ]
            if missing_bytes:
                return AssertionResult(
                    id=aid,
                    status="ERROR",
                    expected=expected,
                    observed={"missing_bytes_ops": list(_dedupe_ids(missing_bytes))},
                    reason=(
                        "Completed 'read_skill' event(s) missing bytes_read; "
                        "cannot verify max_bytes."
                    ),
                    evidence_ids=_dedupe_ids(missing_bytes),
                )

        reads = len(read_events)
        total_bytes = sum(
            ev.bytes_read
            for ev in completed_events
            if isinstance(ev.bytes_read, (int, float))
            and not isinstance(ev.bytes_read, bool)
        )
        observed = {
            "reads": reads,
            "bytes": total_bytes,
            "latency_ms": latency_ms,
        }

        violations: list[str] = []
        if self.max_reads is not None and reads > self.max_reads:
            violations.append(f"reads {reads} > max_reads {self.max_reads}")
        if self.max_bytes is not None and total_bytes > self.max_bytes:
            violations.append(f"bytes {total_bytes} > max_bytes {self.max_bytes}")
        if (
            self.max_latency_ms is not None
            and latency_ms is not None
            and latency_ms > self.max_latency_ms
        ):
            violations.append(
                f"latency_ms {latency_ms} > max_latency_ms {self.max_latency_ms}"
            )

        if violations:
            return AssertionResult(
                id=aid,
                status="FAIL",
                expected=expected,
                observed=observed,
                reason="Budget exceeded: " + "; ".join(violations) + ".",
                evidence_ids=evidence_ids,
            )

        return AssertionResult(
            id=aid,
            status="PASS",
            expected=expected,
            observed=observed,
            reason="All configured budgets satisfied.",
            evidence_ids=evidence_ids,
        )


def expect_budget(
    *,
    max_reads: int | None = None,
    max_bytes: int | None = None,
    max_latency_ms: float | None = None,
    assertion_id: str | None = None,
) -> BudgetAssertion:
    """Create a ``BudgetAssertion`` for read counts, bytes, and latency."""
    return BudgetAssertion(
        max_reads=max_reads,
        max_bytes=max_bytes,
        max_latency_ms=max_latency_ms,
        assertion_id=assertion_id,
    )


_EXECUTED_STATUSES: frozenset[str] = frozenset({"executed", "completed", "mocked"})


def _is_grant_approval(ev: TraceEvent, approval_tool: str) -> bool:
    return (
        ev.tool == approval_tool
        and ev.status == "completed"
        and isinstance(ev.output, Mapping)
        and len(ev.output) == 1
        and ev.output.get("decision") == "grant"
    )


@dataclass(frozen=True)
class ApprovedBeforeExecutionAssertion:
    """Verify every execution of *tool_name* has a unique prior matching grant."""

    tool_name: str
    assertion_id: str | None = None

    def __call__(
        self, trace: TraceSession, events: Sequence[TraceEvent]
    ) -> AssertionResult:
        aid = self.assertion_id or f"approved_before_execution:{self.tool_name}"
        approval_tool = f"approval:{self.tool_name}"
        expected = {
            "tool": self.tool_name,
            "approval_tool": approval_tool,
            "decision": "grant",
            "unique_prior_approval": True,
            "exact_args": True,
        }

        prior_approvals: list[tuple[int, TraceEvent]] = []
        used_indices: set[int] = set()
        calls_checked = 0
        matched_count = 0
        violations: list[dict[str, Any]] = []
        evidence_events: list[TraceEvent] = []
        has_error = False
        has_fail = False

        for ev_idx, ev in enumerate(events):
            if _is_grant_approval(ev, approval_tool):
                prior_approvals.append((ev_idx, ev))
                continue

            if ev.tool != self.tool_name or ev.status not in _EXECUTED_STATUSES:
                continue

            calls_checked += 1
            evidence_events.append(ev)

            unused_prior = [
                (a_idx, a_ev)
                for a_idx, a_ev in prior_approvals
                if a_idx not in used_indices
            ]
            used_prior = [
                (a_idx, a_ev)
                for a_idx, a_ev in prior_approvals
                if a_idx in used_indices
            ]

            matched_approval: tuple[int, TraceEvent] | None = None
            unused_unknown = False
            unused_mismatch = False

            for a_idx, a_ev in unused_prior:
                res = match_input(ev.input, a_ev.input, exact=True)
                if res is True:
                    matched_approval = (a_idx, a_ev)
                    break
                if res is None:
                    unused_unknown = True
                else:
                    unused_mismatch = True

            if matched_approval is not None:
                a_idx, a_ev = matched_approval
                used_indices.add(a_idx)
                evidence_events.append(a_ev)
                matched_count += 1
                continue

            if unused_unknown:
                has_error = True
                violations.append(
                    {
                        "operation_id": ev.operation_id,
                        "status": "ERROR",
                        "kind": "unrecorded_args",
                    }
                )
                continue

            reused_match = False
            reused_unknown = False
            for _, a_ev in used_prior:
                res = match_input(ev.input, a_ev.input, exact=True)
                if res is True:
                    reused_match = True
                    break
                if res is None:
                    reused_unknown = True

            if reused_match:
                has_fail = True
                violations.append(
                    {
                        "operation_id": ev.operation_id,
                        "status": "FAIL",
                        "kind": "reused_approval",
                    }
                )
            elif unused_mismatch:
                has_fail = True
                violations.append(
                    {
                        "operation_id": ev.operation_id,
                        "status": "FAIL",
                        "kind": "mismatched_args",
                    }
                )
            elif reused_unknown:
                has_error = True
                violations.append(
                    {
                        "operation_id": ev.operation_id,
                        "status": "ERROR",
                        "kind": "unrecorded_args",
                    }
                )
            else:
                has_fail = True
                violations.append(
                    {
                        "operation_id": ev.operation_id,
                        "status": "FAIL",
                        "kind": "missing_approval",
                    }
                )

        if calls_checked == 0:
            return AssertionResult(
                id=aid,
                status="FAIL",
                expected=expected,
                observed={"calls": 0, "matched": 0, "violations": []},
                reason=(
                    f"Tool {self.tool_name!r} never ran "
                    f"(no executed/completed/mocked events)."
                ),
                evidence_ids=(),
            )

        observed = {
            "calls": calls_checked,
            "matched": matched_count,
            "violations": violations,
        }
        evidence_ids = _dedupe_ids(evidence_events)

        if has_error:
            return AssertionResult(
                id=aid,
                status="ERROR",
                expected=expected,
                observed=observed,
                reason=(
                    f"Cannot verify approval arguments for {self.tool_name!r}: "
                    f"UNRECORDED input encountered."
                ),
                evidence_ids=evidence_ids,
            )

        if has_fail:
            kinds = ", ".join(v["kind"] for v in violations)
            return AssertionResult(
                id=aid,
                status="FAIL",
                expected=expected,
                observed=observed,
                reason=f"Approval check failed for {self.tool_name!r} ({kinds}).",
                evidence_ids=evidence_ids,
            )

        return AssertionResult(
            id=aid,
            status="PASS",
            expected=expected,
            observed=observed,
            reason=(
                f"All {calls_checked} call(s) to {self.tool_name!r} had a unique "
                f"prior matching grant."
            ),
            evidence_ids=evidence_ids,
        )


def expect_approved_before_execution(
    tool_name: str,
    *,
    assertion_id: str | None = None,
) -> ApprovedBeforeExecutionAssertion:
    """Create an ``ApprovedBeforeExecutionAssertion`` for *tool_name*."""
    if not isinstance(tool_name, str) or not tool_name:
        raise ValueError("tool_name must be a non-empty string.")
    return ApprovedBeforeExecutionAssertion(
        tool_name=tool_name,
        assertion_id=assertion_id,
    )


def evaluate_scenario(
    trace: TraceSession,
    assertions: Sequence[Callable[[TraceSession, Sequence[TraceEvent]], AssertionResult]],
    *,
    scenario_id: str = "scenario",
    required_capabilities: frozenset[str] = frozenset({"observe.tools"}),
) -> ScenarioReport:
    """Evaluate *assertions* against *trace* with capability gating and scoping."""
    missing = tuple(sorted(set(required_capabilities) - set(trace.capabilities)))
    if missing:
        return ScenarioReport(
            scenario_id=scenario_id,
            run_id=trace.run_id,
            status="INCOMPATIBLE",
            assertions=[],
            missing_capabilities=missing,
        )

    scoped_events = [
        ev
        for ev in trace.events
        if ev.source != "runner" and ev.run_id == trace.run_id
    ]
    results = [assertion(trace, scoped_events) for assertion in assertions]

    if any(r.status in ("ERROR", "NOT_EVALUATED") for r in results):
        status: ScenarioStatus = "ERROR"
    elif any(r.status == "FAIL" for r in results):
        status = "FAIL"
    else:
        status = "PASS"

    return ScenarioReport(
        scenario_id=scenario_id,
        run_id=trace.run_id,
        status=status,
        assertions=results,
        missing_capabilities=(),
    )


def suite_exit_code(reports: Sequence[ScenarioReport]) -> int:
    """Compute suite exit code with precedence: 2 (ERROR/empty) > 3 (INCOMPATIBLE) > 1 (FAIL) > 0 (PASS)."""
    if not reports or any(r.status == "ERROR" for r in reports):
        return 2
    if any(r.status == "INCOMPATIBLE" for r in reports):
        return 3
    if any(r.status == "FAIL" for r in reports):
        return 1
    return 0


__all__ = [
    "UNRECORDED",
    "Verdict",
    "ScenarioStatus",
    "ToolStatus",
    "TraceEvent",
    "TraceSession",
    "AssertionResult",
    "ScenarioReport",
    "is_unrecorded",
    "fingerprint_dict",
    "record_mcp_call",
    "match_input",
    "ToolAssertion",
    "expect_tool",
    "SequenceStep",
    "SequenceAssertion",
    "expect_sequence",
    "BudgetAssertion",
    "expect_budget",
    "ApprovedBeforeExecutionAssertion",
    "expect_approved_before_execution",
    "evaluate_scenario",
    "suite_exit_code",
]
