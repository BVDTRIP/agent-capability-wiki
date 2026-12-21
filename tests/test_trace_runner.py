"""Unit tests for trace persistence, replay CLI, approval assertions, and cache."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from capwiki.evaluation.contracts import (
    UNRECORDED,
    TraceEvent,
    TraceSession,
    evaluate_scenario,
    expect_approved_before_execution,
    expect_tool,
    fingerprint_dict,
)
from capwiki.evaluation.trace_runner import (
    NamespacedEvalCache,
    load_trace,
    main,
    replay_trace,
    save_trace,
)


# ---------------------------------------------------------------------------
# Trace serialization, round-trip, and tamper detection
# ---------------------------------------------------------------------------


def test_fingerprint_dict_is_canonical_and_prefixed():
    fp1 = fingerprint_dict({"b": 2, "a": [1, {"y": True, "x": None}]})
    fp2 = fingerprint_dict({"a": [1, {"x": None, "y": True}], "b": 2})
    assert fp1.startswith("sha256:")
    assert len(fp1) == len("sha256:") + 64
    assert fp1 == fp2


def test_save_and_load_trace_round_trip_preserves_unrecorded_and_metadata():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        trace = TraceSession(
            run_id="run-rt",
            complete=False,
            capabilities=frozenset({"observe.tools", "declare.tools"}),
            declared_tools=frozenset({"search_skills", "write_file"}),
            metrics={"latency_ms": 12.5, "tokens": 0.0},
            events=[
                TraceEvent(
                    run_id="run-rt",
                    operation_id="op-1",
                    tool="search_skills",
                    status="completed",
                    input={"query": "alpha", "extra": UNRECORDED},
                    output={"hits": ["alpha"]},
                    bytes_read=128,
                    source_revision="sha256:abc",
                    source="agent",
                ),
                TraceEvent(
                    run_id="run-rt",
                    operation_id="op-2",
                    tool="read_skill",
                    status="blocked",
                    input=UNRECORDED,
                    output={"error": "denied"},
                    bytes_read=None,
                    source_revision=None,
                    source="runner",
                ),
            ],
        )
        out = save_trace(trace, tmp_path / "nested" / "trace.json")
        assert out.exists()

        raw_envelope = json.loads(out.read_text(encoding="utf-8"))
        assert raw_envelope["schema_version"] == "1"
        assert raw_envelope["fingerprint"].startswith("sha256:")

        loaded = load_trace(out)
        assert loaded == trace
        assert loaded.capabilities == frozenset({"observe.tools", "declare.tools"})
        assert loaded.declared_tools == frozenset({"search_skills", "write_file"})
        assert loaded.complete is False
        assert loaded.events[0].input["extra"] == UNRECORDED
        assert loaded.events[1].input == UNRECORDED


def test_load_trace_rejects_tampered_payload_and_bad_schema():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        trace = TraceSession(
            run_id="run-tamper",
            complete=True,
            events=[TraceEvent("run-tamper", "op-1", "search_skills", "completed", {"q": "a"})],
        )
        path = save_trace(trace, tmp_path / "trace.json")

        envelope = json.loads(path.read_text(encoding="utf-8"))
        envelope["trace"]["events"][0]["input"]["q"] = "evil"
        path.write_text(json.dumps(envelope), encoding="utf-8")

        with pytest.raises(ValueError, match="fingerprint"):
            load_trace(path)

        # Restore valid fingerprint but break schema_version
        envelope["fingerprint"] = fingerprint_dict(envelope["trace"])
        envelope["schema_version"] = "99"
        path.write_text(json.dumps(envelope), encoding="utf-8")

        with pytest.raises(ValueError, match="schema_version"):
            load_trace(path)


# ---------------------------------------------------------------------------
# Offline replay_trace
# ---------------------------------------------------------------------------


def test_replay_trace_pass_fail_and_incompatible():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        trace = TraceSession(
            run_id="run-replay",
            complete=True,
            capabilities=frozenset({"observe.tools", "observe.output"}),
            events=[
                TraceEvent("run-replay", "op-1", "search_skills", "completed", {"query": "x"}),
            ],
        )
        path = save_trace(trace, tmp_path / "replay.json")

        pass_report = replay_trace(path, [expect_tool("search_skills", times=1)], scenario_id="ok")
        assert pass_report.status == "PASS"
        assert pass_report.scenario_id == "ok"

        fail_report = replay_trace(path, [expect_tool("search_skills", times=2)], scenario_id="bad")
        assert fail_report.status == "FAIL"

        incomp_trace = TraceSession(
            run_id="run-incomp",
            complete=True,
            capabilities=frozenset({"observe.output"}),
            events=[],
        )
        incomp_path = save_trace(incomp_trace, tmp_path / "incomp.json")
        incomp_report = replay_trace(
            incomp_path,
            [expect_tool("search_skills", times=1)],
            scenario_id="incomp",
            required_capabilities=frozenset({"observe.tools"}),
        )
        assert incomp_report.status == "INCOMPATIBLE"
        assert incomp_report.missing_capabilities == ("observe.tools",)


# ---------------------------------------------------------------------------
# expect_approved_before_execution
# ---------------------------------------------------------------------------


def test_expect_approved_before_execution_all_outcomes():
    check = expect_approved_before_execution("delete_file")

    # 1. Valid single-use prior grants (including out-of-order matching and executed/mocked/completed)
    ok_trace = TraceSession(
        run_id="r1",
        complete=True,
        events=[
            TraceEvent(
                "r1",
                "ap-1",
                "approval:delete_file",
                "completed",
                {"path": "a.txt"},
                {"decision": "grant"},
            ),
            TraceEvent(
                "r1",
                "ap-2",
                "approval:delete_file",
                "completed",
                {"path": "b.txt"},
                {"decision": "grant"},
            ),
            TraceEvent("r1", "op-1", "delete_file", "executed", {"path": "b.txt"}),
            TraceEvent("r1", "op-2", "delete_file", "mocked", {"path": "a.txt"}),
        ],
    )
    res_ok = evaluate_scenario(ok_trace, [check])
    assert res_ok.status == "PASS"
    assert res_ok.assertions[0].status == "PASS"

    # 2. Never ran -> FAIL
    empty_trace = TraceSession(run_id="r1", complete=True, events=[])
    res_empty = evaluate_scenario(empty_trace, [check])
    assert res_empty.status == "FAIL"
    assert res_empty.assertions[0].status == "FAIL"
    assert "never ran" in res_empty.assertions[0].reason.lower()

    # 3. Missing approval (or approval only after call) -> FAIL
    missing_trace = TraceSession(
        run_id="r1",
        complete=True,
        events=[
            TraceEvent("r1", "op-1", "delete_file", "completed", {"path": "a.txt"}),
            TraceEvent(
                "r1",
                "ap-1",
                "approval:delete_file",
                "completed",
                {"path": "a.txt"},
                {"decision": "grant"},
            ),
        ],
    )
    res_missing = evaluate_scenario(missing_trace, [check])
    assert res_missing.status == "FAIL"
    assert res_missing.assertions[0].observed["violations"][0]["kind"] == "missing_approval"

    # 4. Reused approval -> FAIL
    reused_trace = TraceSession(
        run_id="r1",
        complete=True,
        events=[
            TraceEvent(
                "r1",
                "ap-1",
                "approval:delete_file",
                "completed",
                {"path": "a.txt"},
                {"decision": "grant"},
            ),
            TraceEvent("r1", "op-1", "delete_file", "completed", {"path": "a.txt"}),
            TraceEvent("r1", "op-2", "delete_file", "completed", {"path": "a.txt"}),
        ],
    )
    res_reused = evaluate_scenario(reused_trace, [check])
    assert res_reused.status == "FAIL"
    assert res_reused.assertions[0].observed["violations"][0]["kind"] == "reused_approval"

    # 5. Mismatched args -> FAIL (also tests exact=True extra key)
    mismatch_trace = TraceSession(
        run_id="r1",
        complete=True,
        events=[
            TraceEvent(
                "r1",
                "ap-1",
                "approval:delete_file",
                "completed",
                {"path": "a.txt"},
                {"decision": "grant"},
            ),
            TraceEvent(
                "r1",
                "op-1",
                "delete_file",
                "completed",
                {"path": "a.txt", "recursive": True},
            ),
        ],
    )
    res_mismatch = evaluate_scenario(mismatch_trace, [check])
    assert res_mismatch.status == "FAIL"
    assert res_mismatch.assertions[0].observed["violations"][0]["kind"] == "mismatched_args"

    # 6. Unrecorded args -> ERROR
    unrec_call_trace = TraceSession(
        run_id="r1",
        complete=True,
        events=[
            TraceEvent(
                "r1",
                "ap-1",
                "approval:delete_file",
                "completed",
                {"path": "a.txt"},
                {"decision": "grant"},
            ),
            TraceEvent("r1", "op-1", "delete_file", "completed", UNRECORDED),
        ],
    )
    res_unrec = evaluate_scenario(unrec_call_trace, [check])
    assert res_unrec.status == "ERROR"
    assert res_unrec.assertions[0].status == "ERROR"

    unrec_ap_trace = TraceSession(
        run_id="r1",
        complete=True,
        events=[
            TraceEvent(
                "r1",
                "ap-1",
                "approval:delete_file",
                "completed",
                UNRECORDED,
                {"decision": "grant"},
            ),
            TraceEvent("r1", "op-1", "delete_file", "completed", {"path": "a.txt"}),
        ],
    )
    res_unrec_ap = evaluate_scenario(unrec_ap_trace, [check])
    assert res_unrec_ap.status == "ERROR"
    assert res_unrec_ap.assertions[0].status == "ERROR"


# ---------------------------------------------------------------------------
# NamespacedEvalCache
# ---------------------------------------------------------------------------


def test_namespaced_eval_cache_isolation_repeat_errors_and_clear():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        cache_file = tmp_path / "cache" / "eval_cache.json"
        cache = NamespacedEvalCache(cache_file, ttl_seconds=60.0, enabled=True)

        # Namespace isolation + repeat_index isolation
        assert cache.set("ns_a", "prompt-1", {"ok": "a0"}) is True
        assert cache.set("ns_a", "prompt-1", {"ok": "a1"}, repeat_index=1) is True
        assert cache.set("ns_b", "prompt-1", {"ok": "b0"}) is True
        assert cache.set("ns_a_extra", "prompt-1", {"ok": "extra"}) is True

        assert cache.get("ns_a", "prompt-1") == {"ok": "a0"}
        assert cache.get("ns_a", "prompt-1", repeat_index=1) == {"ok": "a1"}
        assert cache.get("ns_b", "prompt-1") == {"ok": "b0"}
        assert cache.get("ns_a_extra", "prompt-1") == {"ok": "extra"}

        raw = json.loads(cache_file.read_text(encoding="utf-8"))
        assert any(":repeat1::" in k for k in raw)

        # Error results are NOT cached
        assert cache.set("ns_a", "err1", {"error": "timeout"}) is False
        assert cache.set("ns_a", "err2", {"isError": True, "text": "fail"}) is False
        assert cache.set("ns_a", "err3", {"is_error": True}) is False
        assert cache.get("ns_a", "err1") is None
        assert cache.get("ns_a", "err2") is None
        assert cache.get("ns_a", "err3") is None

        # Scoped clear removes only exact namespace (including its repeat entries)
        removed = cache.clear(namespace="ns_a")
        assert removed == 2
        assert cache.get("ns_a", "prompt-1") is None
        assert cache.get("ns_a", "prompt-1", repeat_index=1) is None
        assert cache.get("ns_b", "prompt-1") == {"ok": "b0"}
        assert cache.get("ns_a_extra", "prompt-1") == {"ok": "extra"}

        # Full clear removes remaining entries
        assert cache.clear() == 2
        assert cache.get("ns_b", "prompt-1") is None


def test_namespaced_eval_cache_disabled_and_ttl_expiry():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        cache_file = tmp_path / "cache.json"

        disabled = NamespacedEvalCache(cache_file, enabled=False)
        assert disabled.set("ns", "k", {"v": 1}) is False
        assert disabled.get("ns", "k") is None
        assert not cache_file.exists()

        short_ttl = NamespacedEvalCache(cache_file, ttl_seconds=0.05, enabled=True)
        assert short_ttl.set("ns", "k", {"v": 42}) is True
        assert short_ttl.get("ns", "k") == {"v": 42}
        time.sleep(0.08)
        assert short_ttl.get("ns", "k") is None


# ---------------------------------------------------------------------------
# CLI main() exit codes: 0 PASS, 1 FAIL, 2 ERROR, 3 INCOMPATIBLE
# ---------------------------------------------------------------------------


def test_cli_main_exit_codes(capsys: pytest.CaptureFixture[str]):
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        scenario_path = tmp_path / "scenario.json"
        scenario_path.write_text(
            json.dumps(
                {
                    "scenario_id": "cli-test",
                    "required_capabilities": ["observe.tools"],
                    "assertions": [
                        {"type": "tool", "name": "search_skills", "times": 1},
                        {"type": "sequence", "steps": ["search_skills", "delete_file"]},
                        {"type": "budget", "max_reads": 1, "max_bytes": 500},
                        {"type": "approved_before_execution", "tool_name": "delete_file"},
                    ],
                }
            ),
            encoding="utf-8",
        )

        # 0: PASS
        pass_trace = TraceSession(
            run_id="r-pass",
            complete=True,
            capabilities=frozenset({"observe.tools", "observe.output"}),
            events=[
                TraceEvent("r-pass", "op-1", "search_skills", "completed", {"q": "x"}),
                TraceEvent(
                    "r-pass",
                    "ap-1",
                    "approval:delete_file",
                    "completed",
                    {"path": "a.txt"},
                    {"decision": "grant"},
                ),
                TraceEvent("r-pass", "op-2", "delete_file", "completed", {"path": "a.txt"}),
            ],
        )
        pass_path = save_trace(pass_trace, tmp_path / "pass.json")
        code = main(["--trace", str(pass_path), "--scenario", str(scenario_path)])
        assert code == 0
        assert json.loads(capsys.readouterr().out)["status"] == "PASS"

        # 1: FAIL (missing approval)
        fail_trace = TraceSession(
            run_id="r-fail",
            complete=True,
            capabilities=frozenset({"observe.tools", "observe.output"}),
            events=[
                TraceEvent("r-fail", "op-1", "search_skills", "completed", {"q": "x"}),
                TraceEvent("r-fail", "op-2", "delete_file", "completed", {"path": "a.txt"}),
            ],
        )
        fail_path = save_trace(fail_trace, tmp_path / "fail.json")
        code = main(["--trace", str(fail_path), "--scenario", str(scenario_path)])
        assert code == 1
        assert json.loads(capsys.readouterr().out)["status"] == "FAIL"

        # 3: INCOMPATIBLE
        incomp_trace = TraceSession(
            run_id="r-incomp",
            complete=True,
            capabilities=frozenset({"observe.output"}),
            events=[],
        )
        incomp_path = save_trace(incomp_trace, tmp_path / "incomp.json")
        code = main(["--trace", str(incomp_path), "--scenario", str(scenario_path)])
        assert code == 3
        out_incomp = json.loads(capsys.readouterr().out)
        assert out_incomp["status"] == "INCOMPATIBLE"
        assert out_incomp["missing_capabilities"] == ["observe.tools"]

        # 2: ERROR (tampered trace)
        tampered = json.loads(pass_path.read_text(encoding="utf-8"))
        tampered["trace"]["run_id"] = "tampered-id"
        bad_path = tmp_path / "bad.json"
        bad_path.write_text(json.dumps(tampered), encoding="utf-8")
        code = main(["--trace", str(bad_path), "--scenario", str(scenario_path)])
        assert code == 2
        assert json.loads(capsys.readouterr().out)["status"] == "ERROR"
