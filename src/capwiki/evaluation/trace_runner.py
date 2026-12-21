"""Offline trace persistence, deterministic replay, and namespaced eval cache.

Derives trace envelope integrity and approval-replay CLI semantics from
Causign ``0.3.0`` and namespaced disk caching (with repeat isolation, error
non-caching, and TTL expiry) from Promptfoo ``0.127.0``.
"""

from __future__ import annotations

import argparse
import hmac
import json
import math
import os
import re
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .contracts import (
    AssertionResult,
    ScenarioReport,
    TraceEvent,
    TraceSession,
    evaluate_scenario,
    expect_approved_before_execution,
    expect_budget,
    expect_sequence,
    expect_tool,
    fingerprint_dict,
    suite_exit_code,
)

TRACE_SCHEMA_VERSION = "1"
DEFAULT_CACHE_TTL_SECONDS = 1209600.0

Assertion = Callable[[TraceSession, Sequence[TraceEvent]], AssertionResult]

_REPEAT_PREFIX_RE = re.compile(r"^(.+):repeat[1-9][0-9]*::")


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(
        payload,
        indent=2,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    )
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp_path.write_text(serialized, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def save_trace(trace: TraceSession, path: Path | str) -> Path:
    """Persist *trace* as a fingerprinted schema-v1 JSON envelope."""
    target = Path(path)
    payload = trace.to_dict()
    envelope = {
        "schema_version": TRACE_SCHEMA_VERSION,
        "fingerprint": fingerprint_dict(payload),
        "trace": payload,
    }
    _atomic_write_json(target, envelope)
    return target


def load_trace(path: Path | str) -> TraceSession:
    """Load and integrity-verify a schema-v1 trace envelope."""
    source = Path(path)
    raw = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ValueError("Trace envelope must be a JSON object.")
    schema_version = raw.get("schema_version")
    if schema_version != TRACE_SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported trace schema_version: {schema_version!r} "
            f"(expected {TRACE_SCHEMA_VERSION!r})."
        )
    recorded_fp = raw.get("fingerprint")
    payload = raw.get("trace")
    if not isinstance(recorded_fp, str) or not recorded_fp:
        raise ValueError("Trace envelope missing string 'fingerprint'.")
    if not isinstance(payload, Mapping):
        raise ValueError("Trace envelope 'trace' must be a JSON object.")

    computed_fp = fingerprint_dict(payload)
    if not hmac.compare_digest(computed_fp, recorded_fp):
        raise ValueError(
            f"Trace fingerprint mismatch (tampered trace): "
            f"expected {recorded_fp}, computed {computed_fp}."
        )
    return TraceSession.from_dict(payload)


def replay_trace(
    trace_path: Path | str,
    assertions: Sequence[Assertion],
    *,
    scenario_id: str = "replay",
    required_capabilities: AbstractSet[str] = frozenset({"observe.tools"}),
) -> ScenarioReport:
    """Evaluate *assertions* offline against a persisted trace envelope."""
    trace = load_trace(trace_path)
    return evaluate_scenario(
        trace,
        assertions,
        scenario_id=scenario_id,
        required_capabilities=frozenset(required_capabilities),
    )


def _is_error_result(value: Any) -> bool:
    return isinstance(value, Mapping) and (
        value.get("error") is not None
        or value.get("isError") is True
        or value.get("is_error") is True
    )


class NamespacedEvalCache:
    """Promptfoo-derived namespaced JSON disk cache with TTL and error exclusion."""

    def __init__(
        self,
        cache_path: Path | str,
        *,
        ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
        enabled: bool = True,
    ) -> None:
        if isinstance(ttl_seconds, bool) or not math.isfinite(ttl_seconds) or ttl_seconds < 0:
            raise ValueError(f"ttl_seconds must be a finite non-negative number, got {ttl_seconds!r}.")
        self.cache_path = Path(cache_path)
        self.ttl_seconds = float(ttl_seconds)
        self.enabled = bool(enabled)

    @staticmethod
    def build_key(namespace: str, key: str, *, repeat_index: int = 0) -> str:
        """Build a namespaced cache key with optional ``:repeat<N>`` suffix."""
        if not isinstance(namespace, str) or not namespace:
            raise ValueError("namespace must be a non-empty string.")
        if not isinstance(key, str):
            raise ValueError("key must be a string.")
        if isinstance(repeat_index, bool) or not isinstance(repeat_index, int) or repeat_index < 0:
            raise ValueError(
                f"repeat_index must be a non-negative int, got {repeat_index!r}."
            )
        scoped_ns = f"{namespace}:repeat{repeat_index}" if repeat_index > 0 else namespace
        return f"{scoped_ns}::{key}"

    def _read_store(self) -> dict[str, Any]:
        if not self.cache_path.exists():
            return {}
        data = json.loads(self.cache_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        return data

    def _write_store(self, store: Mapping[str, Any]) -> None:
        _atomic_write_json(self.cache_path, dict(store))

    def _is_expired(self, entry: Mapping[str, Any], now: float) -> bool:
        created_at = entry.get("created_at")
        if (
            isinstance(created_at, bool)
            or not isinstance(created_at, (int, float))
        ):
            return True
        return (now - float(created_at)) >= self.ttl_seconds

    def get(
        self,
        namespace: str,
        key: str,
        *,
        repeat_index: int = 0,
        default: Any = None,
    ) -> Any:
        """Return cached value for ``(namespace, key, repeat_index)`` or *default*."""
        if not self.enabled:
            return default
        compound = self.build_key(namespace, key, repeat_index=repeat_index)
        store = self._read_store()
        entry = store.get(compound)
        if not isinstance(entry, Mapping):
            return default
        now = time.time()
        if self._is_expired(entry, now):
            store.pop(compound, None)
            self._write_store(store)
            return default
        return entry.get("value", default)

    def set(
        self,
        namespace: str,
        key: str,
        value: Any,
        *,
        repeat_index: int = 0,
    ) -> bool:
        """Store *value* unless disabled or *value* represents an error result."""
        if not self.enabled:
            return False
        if _is_error_result(value):
            return False
        compound = self.build_key(namespace, key, repeat_index=repeat_index)
        store = self._read_store()
        store[compound] = {
            "namespace": namespace,
            "repeat_index": repeat_index,
            "created_at": time.time(),
            "value": value,
        }
        self._write_store(store)
        return True

    def clear(self, namespace: str | None = None) -> int:
        """Clear entries matching *namespace* prefix, or the entire cache if ``None``."""
        if not self.cache_path.exists():
            return 0
        store = self._read_store()
        if namespace is None:
            removed = len(store)
            if removed:
                self._write_store({})
            return removed

        kept: dict[str, Any] = {}
        removed = 0
        exact_prefix = f"{namespace}::"
        for compound, entry in store.items():
            entry_ns = entry.get("namespace") if isinstance(entry, Mapping) else None
            if entry_ns == namespace:
                removed += 1
                continue
            if entry_ns is None:
                if compound.startswith(exact_prefix):
                    removed += 1
                    continue
                m = _REPEAT_PREFIX_RE.match(compound)
                if m is not None and m.group(1) == namespace:
                    removed += 1
                    continue
            kept[compound] = entry
        if removed:
            self._write_store(kept)
        return removed


def _parse_assertion(spec: Any) -> Assertion:
    if not isinstance(spec, Mapping):
        raise ValueError(f"Assertion spec must be an object, got {spec!r}.")
    kind = spec.get("type")
    assertion_id = spec.get("assertion_id") or spec.get("id")

    if kind == "tool":
        name = spec.get("name")
        if not isinstance(name, str) or not name:
            raise ValueError("Tool assertion requires non-empty string 'name'.")
        raw_times = spec.get("times")
        if isinstance(raw_times, list) and len(raw_times) == 2:
            times: int | tuple[int, int | None] | None = (raw_times[0], raw_times[1])
        else:
            times = raw_times
        return expect_tool(
            name,
            status=spec.get("status", "completed"),
            input=spec.get("input"),
            exact=bool(spec.get("exact", False)),
            times=times,
            every=bool(spec.get("every", False)),
            negated=bool(spec.get("negated", False)),
            assertion_id=assertion_id,
        )

    if kind == "sequence":
        steps = spec.get("steps")
        if not isinstance(steps, list):
            raise ValueError("Sequence assertion requires list 'steps'.")
        return expect_sequence(steps, assertion_id=assertion_id)

    if kind == "budget":
        return expect_budget(
            max_reads=spec.get("max_reads"),
            max_bytes=spec.get("max_bytes"),
            max_latency_ms=spec.get("max_latency_ms"),
            assertion_id=assertion_id,
        )

    if kind == "approved_before_execution":
        tool_name = spec.get("tool_name") or spec.get("tool") or spec.get("name")
        if not isinstance(tool_name, str) or not tool_name:
            raise ValueError(
                "approved_before_execution assertion requires non-empty 'tool_name'."
            )
        return expect_approved_before_execution(tool_name, assertion_id=assertion_id)

    raise ValueError(f"Unsupported assertion type: {kind!r}.")


def _load_scenario_file(
    scenario_path: Path,
) -> tuple[str, list[Assertion], frozenset[str]]:
    data = json.loads(scenario_path.read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        raise ValueError("Scenario file must contain a JSON object.")
    scenario_id = data.get("scenario_id")
    if scenario_id is None:
        scenario_id = scenario_path.stem or "replay"
    if not isinstance(scenario_id, str):
        raise ValueError("Scenario 'scenario_id' must be a string.")

    raw_assertions = data.get("assertions")
    if not isinstance(raw_assertions, list):
        raise ValueError("Scenario requires list field 'assertions'.")
    assertions = [_parse_assertion(item) for item in raw_assertions]

    raw_caps = data.get("required_capabilities")
    if raw_caps is None:
        required_caps = frozenset({"observe.tools"})
    elif isinstance(raw_caps, list) and all(isinstance(c, str) for c in raw_caps):
        required_caps = frozenset(raw_caps)
    else:
        raise ValueError("Scenario 'required_capabilities' must be a list of strings.")

    return scenario_id, assertions, required_caps


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for offline trace replay with Causign exit codes."""
    parser = argparse.ArgumentParser(
        prog="capwiki-trace-runner",
        description="Replay a fingerprinted CapWiki trace against declarative assertions.",
    )
    parser.add_argument("--trace", required=True, help="Path to saved trace JSON envelope.")
    parser.add_argument(
        "--scenario",
        required=True,
        help="Path to declarative scenario JSON file.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        scenario_id, assertions, required_caps = _load_scenario_file(Path(args.scenario))
        report = replay_trace(
            args.trace,
            assertions,
            scenario_id=scenario_id,
            required_capabilities=required_caps,
        )
    except Exception as exc:
        error_payload = {
            "scenario_id": "replay",
            "run_id": "",
            "status": "ERROR",
            "assertions": [],
            "missing_capabilities": [],
            "error": f"{type(exc).__name__}: {exc}",
        }
        print(json.dumps(error_payload, indent=2, sort_keys=True, ensure_ascii=False))
        return 2

    print(json.dumps(asdict(report), indent=2, sort_keys=True, ensure_ascii=False))
    return suite_exit_code([report])


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "TRACE_SCHEMA_VERSION",
    "DEFAULT_CACHE_TTL_SECONDS",
    "Assertion",
    "save_trace",
    "load_trace",
    "replay_trace",
    "NamespacedEvalCache",
    "main",
]
