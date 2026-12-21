"""Unit and CLI contract tests for scripts/eval_live_agent_ab.py."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
for _path in (REPO_ROOT, SRC_ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from capwiki.evaluation.contracts import DEFAULT_CAPABILITIES, TraceEvent, TraceSession
from scripts import eval_live_agent_ab as ab


def _sample_trace(run_id: str = "run-1") -> TraceSession:
    return TraceSession(
        run_id=run_id,
        events=[
            TraceEvent(
                run_id=run_id,
                operation_id="op-1",
                tool="search_skills",
                status="completed",
                input={"query": "debug trace"},
                output={"matches": ["gitnexus-debugging"]},
                bytes_read=250,
                source_revision="rev-42",
                source="agent",
            ),
            TraceEvent(
                run_id=run_id,
                operation_id="op-2",
                tool="read_skill",
                status="blocked",
                input={"skill": "secret"},
                output={"error": "denied"},
                source="agent",
            ),
        ],
        complete=True,
        capabilities=DEFAULT_CAPABILITIES,
        declared_tools=frozenset({"search_skills", "read_skill"}),
    )


def test_export_otel_spans_schema():
    trace = _sample_trace("otel-run")
    spans = ab.export_otel_spans(trace)
    assert len(spans) == 2

    first, second = spans
    assert first["name"] == "gen_ai.tool.call search_skills"
    assert first["kind"] == "INTERNAL"
    assert first["status"]["code"] == "OK"
    assert first["trace_id"] == second["trace_id"]
    assert first["span_id"] != second["span_id"]
    attrs = first["attributes"]
    assert attrs["gen_ai.operation.name"] == "execute_tool"
    assert attrs["gen_ai.tool.name"] == "search_skills"
    assert attrs["capwiki.run_id"] == "otel-run"
    assert attrs["capwiki.operation_id"] == "op-1"
    assert attrs["capwiki.tool.status"] == "completed"
    assert attrs["capwiki.bytes_read"] == 250
    assert attrs["capwiki.source_revision"] == "rev-42"

    assert second["name"] == "gen_ai.tool.call read_skill"
    assert second["status"]["code"] == "ERROR"
    assert second["attributes"]["capwiki.tool.status"] == "blocked"
    assert "capwiki.bytes_read" not in second["attributes"]


def test_reconcile_outcomes_all_four_states():
    records = [
        {"skill": "alpha", "decision": "used"},
        {"skill": "alpha", "decision": "useful"},
        {"skill": "beta", "decision": "useful"},
        {"skill": "beta", "decision": "ignored"},
        {"skill": "gamma", "decision": "ignored"},
        {"skill": "gamma", "decision": "not_useful"},
        {"skill": "delta", "decision": "used"},
    ]
    result = ab.reconcile_outcomes(records)

    assert result["alpha"]["state"] == "confirmed_useful"
    assert result["alpha"]["positive_count"] == 2
    assert result["alpha"]["negative_count"] == 0
    assert result["alpha"]["useful_ratio"] == 1.0

    assert result["beta"]["state"] == "contested"
    assert result["beta"]["positive_count"] == 1
    assert result["beta"]["negative_count"] == 1
    assert result["beta"]["useful_ratio"] == 0.5

    assert result["gamma"]["state"] == "disconfirmed"
    assert result["gamma"]["positive_count"] == 0
    assert result["gamma"]["negative_count"] == 2
    assert result["gamma"]["useful_ratio"] == 0.0

    assert result["delta"]["state"] == "insufficient_evidence"
    assert result["delta"]["total_evidence"] == 1


def test_run_ab_experiment_caches_and_aggregates(tmp_path: Path):
    cache_file = tmp_path / "ab_cache.json"
    calls = {"a": 0, "b": 0}

    def runner_a(case: dict[str, Any]) -> tuple[dict[str, Any], TraceSession]:
        calls["a"] += 1
        return ab._mock_arm_a(case)

    def runner_b(case: dict[str, Any]) -> tuple[dict[str, Any], TraceSession]:
        calls["b"] += 1
        return ab._mock_arm_b(case)

    first = ab.run_ab_experiment(
        ab.DEFAULT_MOCK_CASES,
        arm_a_runner=runner_a,
        arm_b_runner=runner_b,
        cache_path=cache_file,
        repeat=1,
    )
    assert cache_file.exists()
    assert calls == {"a": len(ab.DEFAULT_MOCK_CASES), "b": len(ab.DEFAULT_MOCK_CASES)}
    assert first["exit_code"] == 0
    assert len(first["raw_runs"]) == 2 * len(ab.DEFAULT_MOCK_CASES)
    assert first["arms"][ab.ARM_A]["cache_hits"] == 0
    assert first["arms"][ab.ARM_B]["cache_hits"] == 0
    assert first["arms"][ab.ARM_A]["pass_rate"] == 1.0
    assert first["arms"][ab.ARM_B]["pass_rate"] == 1.0
    assert first["arms"][ab.ARM_A]["oracle_pass_rate"] == 1.0
    assert first["arms"][ab.ARM_B]["oracle_pass_rate"] == 1.0
    assert first["arms"][ab.ARM_B]["bytes_avg"] < first["arms"][ab.ARM_A]["bytes_avg"]
    assert first["arms"][ab.ARM_B]["reads_avg"] < first["arms"][ab.ARM_A]["reads_avg"]
    assert set(first["by_category"].keys()) == {
        "simple",
        "near_duplicate",
        "multi_domain",
        "no_match",
    }
    assert all(v["state"] == "confirmed_useful" for v in first["reconciliation"].values())

    # Second run must hit NamespacedEvalCache for every arm+case without invoking runners.
    second = ab.run_ab_experiment(
        ab.DEFAULT_MOCK_CASES,
        arm_a_runner=runner_a,
        arm_b_runner=runner_b,
        cache_path=cache_file,
        repeat=1,
    )
    assert calls == {"a": len(ab.DEFAULT_MOCK_CASES), "b": len(ab.DEFAULT_MOCK_CASES)}
    assert second["arms"][ab.ARM_A]["cache_hits"] == len(ab.DEFAULT_MOCK_CASES)
    assert second["arms"][ab.ARM_B]["cache_hits"] == len(ab.DEFAULT_MOCK_CASES)
    assert second["exit_code"] == 0

    # Ensure full report is strictly JSON-serializable.
    json.dumps(second, allow_nan=False)


def test_run_ab_experiment_reports_fail_exit_code_and_oracle_rate():
    cases = [
        {
            "id": "case-fail-01",
            "category": "simple",
            "skill": "demo-skill",
            "expect_sequence": ["search_skills", "read_skill"],
            "oracle": lambda out: out.get("ok") is True,
        }
    ]

    def bad_arm_a(case: dict[str, Any]) -> tuple[dict[str, Any], TraceSession]:
        trace = TraceSession(run_id=f"{ab.ARM_A}:{case['id']}", events=[], complete=True)
        return {"ok": False}, trace

    def good_arm_b(case: dict[str, Any]) -> tuple[dict[str, Any], TraceSession]:
        run_id = f"{ab.ARM_B}:{case['id']}"
        trace = TraceSession(
            run_id=run_id,
            events=[
                TraceEvent(run_id=run_id, operation_id="1", tool="search_skills", status="completed"),
                TraceEvent(run_id=run_id, operation_id="2", tool="read_skill", status="completed"),
            ],
            complete=True,
        )
        return {"ok": True}, trace

    report = ab.run_ab_experiment(cases, arm_a_runner=bad_arm_a, arm_b_runner=good_arm_b)
    assert report["arms"][ab.ARM_A]["pass_rate"] == 0.0
    assert report["arms"][ab.ARM_A]["oracle_pass_rate"] == 0.0
    assert report["arms"][ab.ARM_A]["exit_code"] == 1
    assert report["arms"][ab.ARM_B]["pass_rate"] == 1.0
    assert report["arms"][ab.ARM_B]["oracle_pass_rate"] == 1.0
    assert report["arms"][ab.ARM_B]["exit_code"] == 0
    assert report["reconciliation"]["demo-skill"]["state"] == "contested"
    assert report["exit_code"] == 1


def test_cli_mock_mode_returns_zero_and_valid_json(capsys: Any, tmp_path: Path):
    out_file = tmp_path / "report.json"
    code = ab.main(["--mode", "mock", "--output", str(out_file)])
    assert code == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["exit_code"] == 0
    assert set(payload["arms"].keys()) == {ab.ARM_A, ab.ARM_B}
    assert out_file.exists()
    assert json.loads(out_file.read_text(encoding="utf-8")) == payload


def test_cli_openai_compat_refuses_remote_without_flag(capsys: Any, monkeypatch: Any):
    def _no_network(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Network access must not occur when remote endpoint is refused.")

    monkeypatch.setattr(ab.urllib.request, "urlopen", _no_network)
    code = ab.main(
        ["--mode", "openai_compat", "--endpoint", "https://api.example.com/v1"]
    )
    assert code != 0
    payload = json.loads(capsys.readouterr().out)
    assert "allow-remote" in payload["error"].lower()
