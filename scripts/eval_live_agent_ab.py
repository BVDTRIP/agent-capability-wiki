#!/usr/bin/env python3
"""Live/mock A/B agent evaluation harness for CapWiki MCP.

Compares:
  - Arm A1 (``A1_no_capwiki``): curated descriptions without CapWiki MCP
  - Arm B  (``B_capwiki_mcp``): same agent with CapWiki MCP progressive disclosure

Design influences:
  - Causign 0.3.0: deterministic behavioral contracts and suite exit codes
  - Promptfoo 0.127.0: namespaced disk caching with repeat isolation
  - OpenTelemetry GenAI SemConv: ``gen_ai.tool.call`` span projection
  - Letta/MemGPT & Mem0: deterministic per-skill outcome reconciliation
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from capwiki.evaluation.contracts import (
    DEFAULT_CAPABILITIES,
    ScenarioReport,
    TraceEvent,
    TraceSession,
    evaluate_scenario,
    expect_budget,
    expect_sequence,
    expect_tool,
    fingerprint_dict,
    suite_exit_code,
)
from capwiki.evaluation.trace_runner import NamespacedEvalCache

ARM_A = "A1_no_capwiki"
ARM_B = "B_capwiki_mcp"

_POSITIVE_DECISIONS: frozenset[str] = frozenset({"used", "useful", "helpful", "confirmed"})
_NEGATIVE_DECISIONS: frozenset[str] = frozenset(
    {"ignored", "not_useful", "unused", "rejected", "unhelpful"}
)

RunnerFn = Callable[[Mapping[str, Any]], tuple[Any, TraceSession]]


def _hex_id(seed: str, length: int) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:length]


def export_otel_spans(trace: TraceSession) -> list[dict[str, Any]]:
    """Convert ``TraceSession`` events into OTel GenAI SemConv span dicts."""
    trace_id = _hex_id(f"trace:{trace.run_id}", 32)
    spans: list[dict[str, Any]] = []
    for idx, ev in enumerate(trace.events):
        attributes: dict[str, Any] = {
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.tool.name": ev.tool,
            "capwiki.run_id": ev.run_id,
            "capwiki.operation_id": ev.operation_id,
            "capwiki.tool.status": ev.status,
            "capwiki.event.source": ev.source,
        }
        if ev.bytes_read is not None:
            attributes["capwiki.bytes_read"] = ev.bytes_read
        if ev.source_revision is not None:
            attributes["capwiki.source_revision"] = ev.source_revision

        span_status = (
            {"code": "ERROR", "message": "tool call blocked"}
            if ev.status == "blocked"
            else {"code": "OK"}
        )
        spans.append(
            {
                "name": f"gen_ai.tool.call {ev.tool}",
                "trace_id": trace_id,
                "span_id": _hex_id(f"{ev.run_id}:{ev.operation_id}:{ev.status}:{idx}", 16),
                "kind": "INTERNAL",
                "status": span_status,
                "attributes": attributes,
            }
        )
    return spans


def reconcile_outcomes(
    records: Sequence[Mapping[str, Any]],
    *,
    min_evidence: int = 2,
) -> dict[str, dict[str, Any]]:
    """Aggregate per-skill outcome feedback into deterministic reconciliation states.

    States:
      - ``confirmed_useful``: sufficient evidence, strictly positive decisions
      - ``disconfirmed``: sufficient evidence, strictly negative decisions
      - ``contested``: both positive and negative decisions observed
      - ``insufficient_evidence``: fewer than *min_evidence* decisive records
    """
    if isinstance(min_evidence, bool) or not isinstance(min_evidence, int) or min_evidence < 1:
        raise ValueError(f"min_evidence must be a positive int, got {min_evidence!r}.")

    buckets: dict[str, dict[str, Any]] = {}
    for rec in records:
        if not isinstance(rec, Mapping):
            continue
        skill = rec.get("skill") or rec.get("skill_id") or rec.get("name")
        if not isinstance(skill, str) or not skill.strip():
            continue
        skill_key = skill.strip()
        raw_decision = rec.get("decision") or rec.get("outcome") or rec.get("status")
        decision = str(raw_decision).strip().lower() if raw_decision is not None else ""

        entry = buckets.setdefault(
            skill_key,
            {"positive": 0, "negative": 0, "breakdown": Counter()},
        )
        if decision:
            entry["breakdown"][decision] += 1
        if decision in _POSITIVE_DECISIONS:
            entry["positive"] += 1
        elif decision in _NEGATIVE_DECISIONS:
            entry["negative"] += 1

    reconciled: dict[str, dict[str, Any]] = {}
    for skill_key in sorted(buckets):
        entry = buckets[skill_key]
        pos = int(entry["positive"])
        neg = int(entry["negative"])
        total = pos + neg

        if pos > 0 and neg > 0:
            state = "contested"
        elif total < min_evidence:
            state = "insufficient_evidence"
        elif pos > 0:
            state = "confirmed_useful"
        else:
            state = "disconfirmed"

        reconciled[skill_key] = {
            "state": state,
            "positive_count": pos,
            "negative_count": neg,
            "total_evidence": total,
            "useful_ratio": round(pos / total, 4) if total > 0 else None,
            "breakdown": dict(sorted(entry["breakdown"].items())),
        }
    return reconciled


def _build_case_assertions(case: Mapping[str, Any]) -> list[Any]:
    assertions: list[Any] = []

    seq = case.get("expect_sequence")
    if seq is not None:
        assertions.append(expect_sequence(seq))

    tool_spec = case.get("expect_tool")
    if tool_spec is not None:
        items: Sequence[Any]
        if isinstance(tool_spec, (str, Mapping)):
            items = [tool_spec]
        else:
            items = list(tool_spec)
        for item in items:
            if isinstance(item, str):
                assertions.append(expect_tool(item))
            elif isinstance(item, Mapping):
                name = item["name"]
                kwargs = {k: v for k, v in item.items() if k != "name"}
                assertions.append(expect_tool(name, **kwargs))
            else:
                raise ValueError(f"Unsupported expect_tool item: {item!r}.")

    budget_spec = case.get("expect_budget")
    if isinstance(budget_spec, Mapping):
        assertions.append(expect_budget(**budget_spec))

    return assertions


def _trace_metrics(trace: TraceSession) -> tuple[int, int]:
    completed = [
        ev for ev in trace.events if ev.source != "runner" and ev.run_id == trace.run_id and ev.status == "completed"
    ]
    reads = sum(1 for ev in completed if ev.tool == "read_skill")
    total_bytes = sum(
        int(ev.bytes_read)
        for ev in completed
        if isinstance(ev.bytes_read, (int, float)) and not isinstance(ev.bytes_read, bool)
    )
    return reads, total_bytes


def _rate(hits: int, total: int) -> float | None:
    if total <= 0:
        return None
    return round(hits / total, 4)


def _aggregate_runs(runs: Sequence[Mapping[str, Any]], reports: Sequence[ScenarioReport]) -> dict[str, Any]:
    total = len(runs)
    pass_count = sum(1 for r in runs if r["contract_status"] == "PASS")
    oracle_runs = [r for r in runs if r["oracle_passed"] is not None]
    oracle_pass_count = sum(1 for r in oracle_runs if r["oracle_passed"] is True)
    bytes_total = sum(int(r["bytes_read"]) for r in runs)
    reads_total = sum(int(r["reads"]) for r in runs)
    cache_hits = sum(1 for r in runs if r["cache_hit"])
    otel_total = sum(int(r["otel_spans"]) for r in runs)
    return {
        "runs": total,
        "pass_count": pass_count,
        "pass_rate": _rate(pass_count, total),
        "oracle_evaluated": len(oracle_runs),
        "oracle_pass_count": oracle_pass_count,
        "oracle_pass_rate": _rate(oracle_pass_count, len(oracle_runs)),
        "bytes_avg": round(bytes_total / total, 2) if total else 0.0,
        "reads_avg": round(reads_total / total, 2) if total else 0.0,
        "cache_hits": cache_hits,
        "otel_spans_total": otel_total,
        "exit_code": suite_exit_code(reports),
    }


def run_ab_experiment(
    cases: Sequence[Mapping[str, Any]],
    *,
    arm_a_runner: RunnerFn,
    arm_b_runner: RunnerFn,
    cache_path: Path | str | None = None,
    repeat: int = 1,
) -> dict[str, Any]:
    """Run Arm A1 vs Arm B across *cases* for *repeat* iterations."""
    if isinstance(repeat, bool) or not isinstance(repeat, int) or repeat < 1:
        raise ValueError(f"repeat must be a positive int, got {repeat!r}.")

    cache = NamespacedEvalCache(cache_path) if cache_path is not None else None
    runners: tuple[tuple[str, RunnerFn], ...] = ((ARM_A, arm_a_runner), (ARM_B, arm_b_runner))

    raw_runs: list[dict[str, Any]] = []
    arm_runs: dict[str, list[dict[str, Any]]] = {ARM_A: [], ARM_B: []}
    arm_reports: dict[str, list[ScenarioReport]] = {ARM_A: [], ARM_B: []}
    all_reports: list[ScenarioReport] = []
    cat_runs: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(
        lambda: {ARM_A: [], ARM_B: []}
    )
    cat_reports: dict[str, dict[str, list[ScenarioReport]]] = defaultdict(
        lambda: {ARM_A: [], ARM_B: []}
    )
    outcome_records: list[dict[str, Any]] = []

    for r in range(repeat):
        for case in cases:
            case_id = str(case["id"])
            category = str(case.get("category", "uncategorized"))
            assertions = _build_case_assertions(case)
            oracle = case.get("oracle")

            for arm_name, runner in runners:
                namespace = f"{arm_name}:{case_id}"
                cache_key = fingerprint_dict(
                    {
                        "arm": arm_name,
                        "case_id": case_id,
                        "query": case.get("query"),
                        "category": category,
                    }
                )
                cache_hit = False
                cached = (
                    cache.get(namespace, cache_key, repeat_index=r)
                    if cache is not None
                    else None
                )
                if isinstance(cached, Mapping) and "trace" in cached:
                    output = cached.get("output")
                    trace = TraceSession.from_dict(cached["trace"])
                    cache_hit = True
                else:
                    output, trace = runner(case)
                    if cache is not None:
                        cache.set(
                            namespace,
                            cache_key,
                            {"output": output, "trace": trace.to_dict()},
                            repeat_index=r,
                        )

                report = evaluate_scenario(
                    trace,
                    assertions,
                    scenario_id=f"{arm_name}:{case_id}:r{r}",
                )
                spans = export_otel_spans(trace)
                reads, total_bytes = _trace_metrics(trace)

                oracle_error: str | None = None
                oracle_passed: bool | None
                if callable(oracle):
                    try:
                        oracle_passed = bool(oracle(output))
                    except Exception as exc:
                        oracle_passed = False
                        oracle_error = f"{type(exc).__name__}: {exc}"
                else:
                    oracle_passed = None

                run_record: dict[str, Any] = {
                    "arm": arm_name,
                    "case_id": case_id,
                    "category": category,
                    "repeat_index": r,
                    "cache_hit": cache_hit,
                    "contract_status": report.status,
                    "assertions": [asdict(a) for a in report.assertions],
                    "oracle_passed": oracle_passed,
                    "oracle_error": oracle_error,
                    "reads": reads,
                    "bytes_read": total_bytes,
                    "otel_spans": len(spans),
                    "output": output,
                }
                raw_runs.append(run_record)
                arm_runs[arm_name].append(run_record)
                arm_reports[arm_name].append(report)
                all_reports.append(report)
                cat_runs[category][arm_name].append(run_record)
                cat_reports[category][arm_name].append(report)

                skill_name = case.get("skill")
                if isinstance(skill_name, str) and skill_name.strip():
                    is_ok = report.status == "PASS" and (oracle_passed is not False)
                    outcome_records.append(
                        {
                            "skill": skill_name,
                            "decision": "useful" if is_ok else "not_useful",
                            "arm": arm_name,
                            "case_id": case_id,
                        }
                    )

    arms_summary = {
        arm_name: _aggregate_runs(arm_runs[arm_name], arm_reports[arm_name])
        for arm_name in (ARM_A, ARM_B)
    }
    by_category = {
        cat: {
            arm_name: _aggregate_runs(cat_runs[cat][arm_name], cat_reports[cat][arm_name])
            for arm_name in (ARM_A, ARM_B)
        }
        for cat in sorted(cat_runs)
    }
    return {
        "repeat": repeat,
        "case_count": len(cases),
        "arms": arms_summary,
        "by_category": by_category,
        "raw_runs": raw_runs,
        "reconciliation": reconcile_outcomes(outcome_records),
        "exit_code": suite_exit_code(all_reports),
    }


def _make_completed_event(
    run_id: str,
    op_id: str,
    tool: str,
    *,
    tool_input: Any,
    output: Any,
    bytes_read: int,
) -> TraceEvent:
    return TraceEvent(
        run_id=run_id,
        operation_id=op_id,
        tool=tool,
        status="completed",
        input=tool_input,
        output=output,
        bytes_read=bytes_read,
        source_revision="mock-rev-1",
        source="agent",
    )


def _mock_arm_a(case: Mapping[str, Any]) -> tuple[dict[str, Any], TraceSession]:
    """Deterministic Arm A1 mock (no CapWiki: reads more full files)."""
    case_id = str(case["id"])
    category = str(case.get("category", "simple"))
    target_skill = str(case.get("skill", "generic-skill"))
    run_id = f"{ARM_A}:{case_id}"

    if category == "no_match":
        events = [
            _make_completed_event(
                run_id,
                f"{run_id}:op1",
                "read_skill",
                tool_input={"skill": "candidate-a"},
                output={"matched": False},
                bytes_read=2200,
            )
        ]
        output = {"selected": [], "abstained": True, "arm": ARM_A}
    elif category == "multi_domain":
        events = [
            _make_completed_event(
                run_id,
                f"{run_id}:op{i}",
                "read_skill",
                tool_input={"skill": name},
                output={"loaded": name},
                bytes_read=3400,
            )
            for i, name in enumerate(("candidate-a", "candidate-b", target_skill), start=1)
        ]
        output = {"selected": [target_skill], "abstained": False, "arm": ARM_A}
    else:
        events = [
            _make_completed_event(
                run_id,
                f"{run_id}:op1",
                "read_skill",
                tool_input={"skill": "near-miss-skill"},
                output={"loaded": "near-miss-skill"},
                bytes_read=2800,
            ),
            _make_completed_event(
                run_id,
                f"{run_id}:op2",
                "read_skill",
                tool_input={"skill": target_skill},
                output={"loaded": target_skill},
                bytes_read=3100,
            ),
        ]
        output = {"selected": [target_skill], "abstained": False, "arm": ARM_A}

    trace = TraceSession(
        run_id=run_id,
        events=events,
        complete=True,
        capabilities=DEFAULT_CAPABILITIES,
        declared_tools=frozenset({"read_skill", "search_skills"}),
        metrics={"latency_ms": 420.0},
    )
    return output, trace


def _mock_arm_b(case: Mapping[str, Any]) -> tuple[dict[str, Any], TraceSession]:
    """Deterministic Arm B mock (CapWiki MCP: search first, minimal read)."""
    case_id = str(case["id"])
    category = str(case.get("category", "simple"))
    target_skill = str(case.get("skill", "generic-skill"))
    run_id = f"{ARM_B}:{case_id}"

    if category == "no_match":
        events = [
            _make_completed_event(
                run_id,
                f"{run_id}:op1",
                "search_skills",
                tool_input={"query": case.get("query", "")},
                output={"matches": []},
                bytes_read=240,
            )
        ]
        output = {"selected": [], "abstained": True, "arm": ARM_B}
    else:
        events = [
            _make_completed_event(
                run_id,
                f"{run_id}:op1",
                "search_skills",
                tool_input={"query": case.get("query", "")},
                output={"matches": [target_skill]},
                bytes_read=320,
            ),
            _make_completed_event(
                run_id,
                f"{run_id}:op2",
                "read_skill",
                tool_input={"skill": target_skill},
                output={"loaded": target_skill},
                bytes_read=1400,
            ),
        ]
        output = {"selected": [target_skill], "abstained": False, "arm": ARM_B}

    trace = TraceSession(
        run_id=run_id,
        events=events,
        complete=True,
        capabilities=DEFAULT_CAPABILITIES,
        declared_tools=frozenset({"read_skill", "search_skills"}),
        metrics={"latency_ms": 180.0},
    )
    return output, trace


DEFAULT_MOCK_CASES: list[dict[str, Any]] = [
    {
        "id": "mock-simple-01",
        "category": "simple",
        "query": "Discover installed CapWiki skills for this task",
        "skill": "capwiki-skill-discovery",
        "expect_tool": "read_skill",
        "expect_budget": {"max_reads": 4, "max_bytes": 12000},
        "oracle": lambda out: out.get("selected") == ["capwiki-skill-discovery"],
    },
    {
        "id": "mock-dup-01",
        "category": "near_duplicate",
        "query": "Trace root cause of a failing execution flow",
        "skill": "gitnexus-debugging",
        "expect_tool": "read_skill",
        "expect_budget": {"max_reads": 4, "max_bytes": 12000},
        "oracle": lambda out: out.get("selected") == ["gitnexus-debugging"],
    },
    {
        "id": "mock-multi-01",
        "category": "multi_domain",
        "query": "Apply minimal surgical refactoring with verifiable criteria",
        "skill": "karpathy-guidelines",
        "expect_tool": "read_skill",
        "expect_budget": {"max_reads": 4, "max_bytes": 14000},
        "oracle": lambda out: out.get("selected") == ["karpathy-guidelines"],
    },
    {
        "id": "mock-nomatch-01",
        "category": "no_match",
        "query": "Book a commercial flight to Tokyo next Tuesday",
        "skill": "unmatched-intent",
        "expect_budget": {"max_reads": 2, "max_bytes": 6000},
        "oracle": lambda out: out.get("abstained") is True and out.get("selected") == [],
    },
]


def _is_loopback_endpoint(endpoint: str) -> tuple[bool, str]:
    parsed = urllib.parse.urlparse(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False, f"Invalid endpoint URL: {endpoint!r} (expected http/https with host)."
    host = parsed.hostname.strip().lower()
    if host == "localhost":
        return True, ""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False, f"Non-loopback host {host!r} requires explicit --allow-remote."
    if ip.is_loopback:
        return True, ""
    return False, f"Non-loopback IP {host!r} requires explicit --allow-remote."


def _probe_openai_compat(endpoint: str) -> tuple[bool, str]:
    url = endpoint.rstrip("/") + "/models"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return 200 <= resp.status < 300, f"HTTP {resp.status}"
    except urllib.error.URLError as exc:
        return False, f"Connection error: {exc.reason}"


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for mock or OpenAI-compatible A/B harness execution."""
    parser = argparse.ArgumentParser(
        prog="eval-live-agent-ab",
        description="Run Arm A1 (no CapWiki) vs Arm B (CapWiki MCP) A/B evaluation harness.",
    )
    parser.add_argument(
        "--mode",
        choices=("mock", "openai_compat"),
        default="mock",
        help="Execution mode (default: mock, 100%% offline).",
    )
    parser.add_argument(
        "--endpoint",
        default=None,
        help="OpenAI-compatible base URL (used only with --mode openai_compat).",
    )
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="Explicitly allow non-loopback endpoints in openai_compat mode.",
    )
    parser.add_argument(
        "--repeat",
        type=int,
        default=1,
        help="Number of repeated runs per case (default: 1).",
    )
    parser.add_argument(
        "--cache",
        default=None,
        help="Optional path to NamespacedEvalCache JSON file.",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Optional path to write formatted JSON report.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.mode == "openai_compat":
        if not args.endpoint:
            err = {"error": "--endpoint is required when --mode openai_compat."}
            print(json.dumps(err, indent=2, sort_keys=True, ensure_ascii=False))
            return 2
        is_local, reason = _is_loopback_endpoint(args.endpoint)
        if not is_local and not args.allow_remote:
            err = {
                "error": f"Refused remote endpoint without --allow-remote: {reason}",
                "endpoint": args.endpoint,
            }
            print(json.dumps(err, indent=2, sort_keys=True, ensure_ascii=False))
            return 2
        ok, detail = _probe_openai_compat(args.endpoint)
        if not ok:
            err = {
                "error": f"OpenAI-compatible endpoint unreachable: {detail}",
                "endpoint": args.endpoint,
            }
            print(json.dumps(err, indent=2, sort_keys=True, ensure_ascii=False))
            return 2
        err = {
            "error": (
                "Live openai_compat agent loop is not configured in this harness; "
                "use --mode mock for offline deterministic A/B verification."
            ),
            "endpoint": args.endpoint,
        }
        print(json.dumps(err, indent=2, sort_keys=True, ensure_ascii=False))
        return 2

    report = run_ab_experiment(
        DEFAULT_MOCK_CASES,
        arm_a_runner=_mock_arm_a,
        arm_b_runner=_mock_arm_b,
        cache_path=args.cache,
        repeat=args.repeat,
    )
    rendered = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    print(rendered)
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ARM_A",
    "ARM_B",
    "DEFAULT_MOCK_CASES",
    "export_otel_spans",
    "reconcile_outcomes",
    "run_ab_experiment",
    "main",
]
