"""Unit and real-MCP E2E tests for the deterministic behavioral contract engine."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from capwiki.core.feedback import list_stage
from capwiki.core.inventory import ensure_fresh_inventory as real_ensure_fresh_inventory
from capwiki.evaluation.contracts import (
    UNRECORDED,
    ScenarioReport,
    TraceEvent,
    TraceSession,
    evaluate_scenario,
    expect_budget,
    expect_sequence,
    expect_tool,
    is_unrecorded,
    match_input,
    record_mcp_call,
    suite_exit_code,
)
from capwiki.mcp import server as mcp_server


# ---------------------------------------------------------------------------
# Unit tests: matching & UNRECORDED sentinel
# ---------------------------------------------------------------------------


def test_match_input_exact_vs_partial_and_strict_types():
    assert match_input({"a": 1, "b": 2}, {"a": 1}, exact=False) is True
    assert match_input({"a": 1, "b": 2}, {"a": 1}, exact=True) is False
    assert match_input({"a": 1}, {"a": 1, "b": 2}, exact=False) is False

    # Strict type checks: bool != int, list != tuple
    assert match_input({"flag": True}, {"flag": 1}, exact=True) is False
    assert match_input({"flag": 1}, {"flag": True}, exact=True) is False
    assert match_input({"flag": True}, {"flag": 1}, exact=False) is False
    assert match_input((1, 2), [1, 2], exact=True) is False
    assert match_input((1, 2), [1, 2], exact=False) is False

    # Lists require exact length and exact order even with exact=False
    assert match_input([1, 2], [1, 2], exact=False) is True
    assert match_input([2, 1], [1, 2], exact=False) is False
    assert match_input([1, 2, 3], [1, 2], exact=False) is False
    assert match_input({"items": [1, 2], "extra": "ok"}, {"items": [1, 2]}, exact=False) is True
    assert match_input({"items": [2, 1], "extra": "ok"}, {"items": [1, 2]}, exact=False) is False


def test_match_input_unrecorded_propagation():
    assert is_unrecorded(UNRECORDED) is True
    assert is_unrecorded(dict(UNRECORDED)) is True
    assert is_unrecorded({"capwiki.unrecorded": 1}) is False
    assert is_unrecorded(True) is False
    assert is_unrecorded(False) is False

    assert match_input(UNRECORDED, {"a": 1}) is None
    assert match_input({"a": UNRECORDED}, {"a": 1}, exact=False) is None
    assert match_input({"a": [1, UNRECORDED]}, {"a": [1, 2]}, exact=False) is None
    # Uninspected extra key with UNRECORDED does not poison partial match
    assert match_input({"a": 1, "extra": UNRECORDED}, {"a": 1}, exact=False) is True
    # Definite mismatch dominates unknown sibling (Kleene AND)
    assert match_input({"a": UNRECORDED, "b": 99}, {"a": 1, "b": 2}, exact=False) is False
    assert match_input({"a": UNRECORDED, "b": 2}, {"a": 1, "b": 2}, exact=False) is None
    # Exact key mismatch dominates UNRECORDED value
    assert match_input({"a": UNRECORDED, "extra": 1}, {"a": 1}, exact=True) is False


# ---------------------------------------------------------------------------
# Unit tests: expect_tool bounds, every, negation, vacuous-absence guard
# ---------------------------------------------------------------------------


def test_expect_tool_invalid_bounds_raise_value_error():
    with pytest.raises(ValueError):
        expect_tool("read_skill", times=(2, 1))
    with pytest.raises(ValueError):
        expect_tool("read_skill", times=(0, None))
    with pytest.raises(ValueError):
        expect_tool("read_skill", times=1, every=True)
    with pytest.raises(ValueError):
        expect_tool("read_skill", times=-1)
    with pytest.raises(ValueError):
        expect_tool("read_skill", times=True)


def test_expect_tool_times_int_shorthand_and_ranges():
    trace = TraceSession(
        run_id="r1",
        complete=True,
        declared_tools=frozenset({"search_skills", "read_skill"}),
        events=[
            TraceEvent("r1", "op1", "read_skill", "completed", {"id": "a"}),
            TraceEvent("r1", "op2", "read_skill", "completed", {"id": "b"}),
        ],
    )
    assert evaluate_scenario(trace, [expect_tool("read_skill", times=2)]).status == "PASS"
    assert evaluate_scenario(trace, [expect_tool("read_skill", times=1)]).status == "FAIL"
    assert evaluate_scenario(trace, [expect_tool("read_skill", times=(1, 3))]).status == "PASS"
    assert evaluate_scenario(trace, [expect_tool("read_skill", times=(3, 5))]).status == "FAIL"
    assert evaluate_scenario(trace, [expect_tool("search_skills", times=0)]).status == "PASS"

    # Negation flips definite PASS <-> FAIL
    assert evaluate_scenario(trace, [expect_tool("read_skill", negated=True)]).status == "FAIL"
    assert evaluate_scenario(trace, [expect_tool("search_skills", negated=True)]).status == "PASS"


def test_expect_tool_times_incomplete_and_unrecorded():
    inc_trace = TraceSession(
        run_id="r1",
        complete=False,
        declared_tools=frozenset({"read_skill"}),
        events=[TraceEvent("r1", "op1", "read_skill", "completed", {"id": "a"})],
    )
    # Incomplete trace cannot confirm exact upper bound or min shortfall
    res_exact = expect_tool("read_skill", times=1)(inc_trace, inc_trace.events)
    assert res_exact.status == "NOT_EVALUATED"
    res_min_short = expect_tool("read_skill", times=(2, None))(inc_trace, inc_trace.events)
    assert res_min_short.status == "NOT_EVALUATED"
    # Exceeding max already fails immediately even on incomplete trace
    res_max_exceeded = expect_tool("read_skill", times=(0, 0))(inc_trace, inc_trace.events)
    assert res_max_exceeded.status == "FAIL"
    # Lower-only satisfied immediately
    res_lower_ok = expect_tool("read_skill", times=(1, None))(inc_trace, inc_trace.events)
    assert res_lower_ok.status == "PASS"
    # Negation leaves NOT_EVALUATED untouched
    res_neg_ne = expect_tool("read_skill", times=1, negated=True)(inc_trace, inc_trace.events)
    assert res_neg_ne.status == "NOT_EVALUATED"

    unk_trace = TraceSession(
        run_id="r1",
        complete=True,
        events=[TraceEvent("r1", "op1", "read_skill", "completed", UNRECORDED)],
    )
    assert expect_tool("read_skill", input={"id": "a"}, times=1)(unk_trace, unk_trace.events).status == "NOT_EVALUATED"


def test_expect_tool_every_mode():
    ok_trace = TraceSession(
        run_id="r1",
        complete=True,
        events=[
            TraceEvent("r1", "op1", "read_skill", "completed", {"client": "ag", "id": "a"}),
            TraceEvent("r1", "op2", "read_skill", "completed", {"client": "ag", "id": "b"}),
        ],
    )
    assert expect_tool("read_skill", input={"client": "ag"}, every=True)(ok_trace, ok_trace.events).status == "PASS"

    bad_trace = TraceSession(
        run_id="r1",
        complete=False,
        events=[
            TraceEvent("r1", "op1", "read_skill", "completed", {"client": "ag", "id": "a"}),
            TraceEvent("r1", "op2", "read_skill", "completed", {"client": "codex", "id": "b"}),
        ],
    )
    # Fails on first definite mismatch even if trace is incomplete
    assert expect_tool("read_skill", input={"client": "ag"}, every=True)(bad_trace, bad_trace.events).status == "FAIL"

    unk_trace = TraceSession(
        run_id="r1",
        complete=True,
        events=[
            TraceEvent("r1", "op1", "read_skill", "completed", {"client": "ag"}),
            TraceEvent("r1", "op2", "read_skill", "completed", UNRECORDED),
        ],
    )
    assert expect_tool("read_skill", input={"client": "ag"}, every=True)(unk_trace, unk_trace.events).status == "NOT_EVALUATED"

    inc_trace = TraceSession(
        run_id="r1",
        complete=False,
        events=[TraceEvent("r1", "op1", "read_skill", "completed", {"client": "ag"})],
    )
    assert expect_tool("read_skill", input={"client": "ag"}, every=True)(inc_trace, inc_trace.events).status == "NOT_EVALUATED"


def test_vacuous_absence_guard_on_undeclared_tool():
    trace = TraceSession(
        run_id="r1",
        complete=True,
        capabilities=frozenset({"observe.tools", "declare.tools"}),
        declared_tools=frozenset({"search_skills", "read_skill"}),
        events=[],
    )
    report_neg = evaluate_scenario(trace, [expect_tool("nonexistent_tool", negated=True)])
    assert report_neg.status == "ERROR"
    assert report_neg.assertions[0].status == "ERROR"
    assert suite_exit_code([report_neg]) == 2

    report_zero = evaluate_scenario(trace, [expect_tool("nonexistent_tool", times=0)])
    assert report_zero.status == "ERROR"
    assert report_zero.assertions[0].status == "ERROR"
    assert suite_exit_code([report_zero]) == 2


# ---------------------------------------------------------------------------
# Unit tests: expect_sequence (two-pass sure/possible)
# ---------------------------------------------------------------------------


def test_expect_sequence_two_pass():
    ok_trace = TraceSession(
        run_id="r1",
        complete=True,
        events=[
            TraceEvent("r1", "op1", "search_skills", "completed", {"query": "alpha"}),
            TraceEvent("r1", "op2", "read_skill", "completed", {"identifier": "skill::cold/alpha"}),
            TraceEvent("r1", "op3", "record_skill_feedback", "completed", {"skill": "alpha"}),
        ],
    )
    seq = expect_sequence(
        [
            {"name": "search_skills", "input": {"query": "alpha"}},
            ("read_skill", {"identifier": "skill::cold/alpha"}),
            "record_skill_feedback",
        ]
    )
    assert seq(ok_trace, ok_trace.events).status == "PASS"

    # Wrong order on complete trace -> FAIL
    wrong_order = TraceSession(
        run_id="r1",
        complete=True,
        events=[
            TraceEvent("r1", "op1", "read_skill", "completed", {"identifier": "skill::cold/alpha"}),
            TraceEvent("r1", "op2", "search_skills", "completed", {"query": "alpha"}),
        ],
    )
    assert expect_sequence(["search_skills", "read_skill"])(wrong_order, wrong_order.events).status == "FAIL"

    # Incomplete trace missing second step -> NOT_EVALUATED
    incomplete = TraceSession(
        run_id="r1",
        complete=False,
        events=[TraceEvent("r1", "op1", "search_skills", "completed", {"query": "alpha"})],
    )
    assert expect_sequence(["search_skills", "read_skill"])(incomplete, incomplete.events).status == "NOT_EVALUATED"

    # Unrecorded input keeps possible pass alive -> NOT_EVALUATED (not FAIL)
    unrec_trace = TraceSession(
        run_id="r1",
        complete=True,
        events=[
            TraceEvent("r1", "op1", "search_skills", "completed", UNRECORDED),
            TraceEvent("r1", "op2", "read_skill", "completed", {"identifier": "skill::cold/alpha"}),
            TraceEvent("r1", "op3", "record_skill_feedback", "completed", {"skill": "alpha"}),
        ],
    )
    assert seq(unrec_trace, unrec_trace.events).status == "NOT_EVALUATED"

    # Definite mismatch kills possible pass on complete trace -> FAIL
    mismatch_trace = TraceSession(
        run_id="r1",
        complete=True,
        events=[
            TraceEvent("r1", "op1", "search_skills", "completed", {"query": "other"}),
            TraceEvent("r1", "op2", "read_skill", "completed", {"identifier": "skill::cold/alpha"}),
            TraceEvent("r1", "op3", "record_skill_feedback", "completed", {"skill": "alpha"}),
        ],
    )
    assert seq(mismatch_trace, mismatch_trace.events).status == "FAIL"

    # Single requested+completed call pair must not satisfy two consecutive identical steps
    single_pair = TraceSession(
        run_id="r1",
        complete=True,
        events=[
            TraceEvent("r1", "op1", "search_skills", "requested", {"query": "alpha"}),
            TraceEvent("r1", "op1", "search_skills", "completed", {"query": "alpha"}),
        ],
    )
    assert expect_sequence(["search_skills", "search_skills"])(single_pair, single_pair.events).status == "FAIL"


# ---------------------------------------------------------------------------
# Unit tests: expect_budget
# ---------------------------------------------------------------------------


def test_expect_budget_pass_fail_and_missing_metrics():
    ok_trace = TraceSession(
        run_id="r1",
        complete=True,
        metrics={"latency_ms": 42.5},
        events=[
            TraceEvent("r1", "op1", "search_skills", "completed", {}, bytes_read=None),
            TraceEvent("r1", "op2", "read_skill", "completed", {}, bytes_read=120),
        ],
    )
    budget = expect_budget(max_reads=1, max_bytes=200, max_latency_ms=100.0)
    assert budget(ok_trace, ok_trace.events).status == "PASS"

    fail_reads = expect_budget(max_reads=0)
    assert fail_reads(ok_trace, ok_trace.events).status == "FAIL"

    fail_bytes = expect_budget(max_bytes=100)
    assert fail_bytes(ok_trace, ok_trace.events).status == "FAIL"

    fail_latency = expect_budget(max_latency_ms=10.0)
    assert fail_latency(ok_trace, ok_trace.events).status == "FAIL"

    # Missing promised latency metric -> ERROR
    no_metrics_trace = TraceSession(
        run_id="r1",
        complete=True,
        metrics=None,
        events=[TraceEvent("r1", "op1", "read_skill", "completed", {}, bytes_read=50)],
    )
    assert expect_budget(max_latency_ms=100.0)(no_metrics_trace, no_metrics_trace.events).status == "ERROR"

    # Missing bytes_read on completed read_skill -> ERROR when max_bytes specified
    no_bytes_trace = TraceSession(
        run_id="r1",
        complete=True,
        events=[TraceEvent("r1", "op1", "read_skill", "completed", {}, bytes_read=None)],
    )
    assert expect_budget(max_bytes=500)(no_bytes_trace, no_bytes_trace.events).status == "ERROR"

    # Incomplete trace -> NOT_EVALUATED
    inc_trace = TraceSession(run_id="r1", complete=False, events=[])
    assert expect_budget(max_reads=1)(inc_trace, inc_trace.events).status == "NOT_EVALUATED"


# ---------------------------------------------------------------------------
# Unit tests: scoping, runner filtering, capabilities, exit codes
# ---------------------------------------------------------------------------


def test_runner_filtering_and_run_id_scoping():
    trace = TraceSession(
        run_id="target-run",
        complete=True,
        declared_tools=frozenset({"search_skills", "read_skill"}),
        events=[
            # Different run_id must be ignored
            TraceEvent("other-run", "op-other", "read_skill", "completed", {"id": "leak"}),
            # Runner event must be ignored
            TraceEvent("target-run", "op-runner", "read_skill", "completed", {"id": "setup"}, source="runner"),
            # Real agent event
            TraceEvent("target-run", "op-agent", "search_skills", "completed", {"query": "hello"}),
        ],
    )
    report = evaluate_scenario(
        trace,
        [
            expect_tool("search_skills", times=1),
            expect_tool("read_skill", times=0),
        ],
    )
    assert report.status == "PASS"
    assert suite_exit_code([report]) == 0


def test_incompatible_capability_and_exit_code_precedence():
    no_obs = TraceSession(
        run_id="r1",
        complete=True,
        capabilities=frozenset({"observe.output"}),
        events=[],
    )
    incomp = evaluate_scenario(no_obs, [expect_tool("search_skills")], scenario_id="no-obs")
    assert incomp.status == "INCOMPATIBLE"
    assert incomp.missing_capabilities == ("observe.tools",)
    assert suite_exit_code([incomp]) == 3

    p = ScenarioReport("p", "r", "PASS", [], ())
    f = ScenarioReport("f", "r", "FAIL", [], ())
    i = ScenarioReport("i", "r", "INCOMPATIBLE", [], ("observe.tools",))
    e = ScenarioReport("e", "r", "ERROR", [], ())

    assert suite_exit_code([]) == 2
    assert suite_exit_code([p, p]) == 0
    assert suite_exit_code([p, f]) == 1
    assert suite_exit_code([p, f, i]) == 3
    assert suite_exit_code([p, f, i, e]) == 2


def test_record_mcp_call_marks_tool_level_error_flags_as_blocked():
    from types import SimpleNamespace

    trace = TraceSession(run_id="r-err", complete=True)
    dict_err = {"isError": True, "content": [{"type": "text", "text": "boom"}]}
    obj_err = SimpleNamespace(is_error=True, structured_content=None)
    dict_snake_err = {"is_error": True}
    obj_camel_err = SimpleNamespace(isError=True)
    ok = {"isError": False, "ok": True}

    assert record_mcp_call(trace, "op1", "t1", {}, lambda: dict_err) is dict_err
    assert record_mcp_call(trace, "op2", "t2", {}, lambda: obj_err) is obj_err
    assert record_mcp_call(trace, "op3", "t3", {}, lambda: dict_snake_err) is dict_snake_err
    assert record_mcp_call(trace, "op4", "t4", {}, lambda: obj_camel_err) is obj_camel_err
    assert record_mcp_call(trace, "op5", "t5", {}, lambda: ok) is ok

    by_op = {ev.operation_id: ev.status for ev in trace.events if ev.status != "requested"}
    assert by_op == {
        "op1": "blocked",
        "op2": "blocked",
        "op3": "blocked",
        "op4": "blocked",
        "op5": "completed",
    }


# ---------------------------------------------------------------------------
# Real CapWiki MCP E2E behavioral contract tests
# ---------------------------------------------------------------------------


def _run_synthetic_mcp_trace(
    *,
    skill_to_read: str,
    run_id: str,
    capabilities: frozenset[str] | None = None,
) -> tuple[TraceSession, str, int]:
    """Execute real search_skills -> read_skill -> record_skill_feedback on an isolated vault."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        vault = root / "vault"
        skills_root = root / "skills"

        alpha_dir = skills_root / "alpha-tool"
        alpha_dir.mkdir(parents=True)
        alpha_path = alpha_dir / "SKILL.md"
        alpha_path.write_text(
            "---\nname: alpha-tool\ndescription: synthetic alpha widget builder\n---\nAlpha instructions.\n",
            encoding="utf-8",
        )
        alpha_bytes = len(alpha_path.read_bytes())

        beta_dir = skills_root / "beta-tool"
        beta_dir.mkdir(parents=True)
        beta_path = beta_dir / "SKILL.md"
        beta_path.write_text(
            "---\nname: beta-tool\ndescription: synthetic beta helper\n---\nBeta instructions.\n",
            encoding="utf-8",
        )

        def fake_ensure(v, *, roots=None, catalogs=None, force=False):
            return real_ensure_fresh_inventory(v, roots=[("cold", skills_root)], catalogs=[], force=force)

        def extract_bytes(result):
            sc = getattr(result, "structured_content", None)
            if isinstance(sc, dict) and not getattr(result, "is_error", False):
                return sc.get("bytes")
            return None

        def extract_revision(result):
            sc = getattr(result, "structured_content", None)
            if not isinstance(sc, dict) or getattr(result, "is_error", False):
                return None
            cid = sc.get("canonicalId")
            loaded = [
                ev
                for ev in list_stage(vault, "USAGE")
                if ev.get("event") == "loaded" and ev.get("canonical_id") == cid
            ]
            return loaded[-1].get("source_revision") if loaded else None

        trace = TraceSession(
            run_id=run_id,
            complete=True,
            declared_tools=frozenset(
                {"search_skills", "read_skill", "record_skill_feedback"}
            ),
            metrics={"latency_ms": 15.0},
            **({"capabilities": capabilities} if capabilities is not None else {}),
        )

        saved_reads = dict(mcp_server._READ_RECEIPTS)
        saved_tasks = dict(mcp_server._TASK_RECEIPTS)
        try:
            mcp_server._READ_RECEIPTS.clear()
            mcp_server._TASK_RECEIPTS.clear()
            with (
                patch.dict(os.environ, {"CAPABILITY_WIKI_NO_TELEMETRY": "0", "ACW_MEMORY_MODE": "legacy"}),
                patch.object(mcp_server, "VAULT", vault),
                patch.object(mcp_server, "ensure_fresh_inventory", side_effect=fake_ensure),
                patch.object(mcp_server, "load_antigravity_catalog", return_value={"client": "antigravity", "skills": []}),
                patch.object(mcp_server, "load_codex_catalog", return_value={"client": "codex", "skills": []}),
            ):
                s_res = record_mcp_call(
                    trace,
                    "op-search",
                    "search_skills",
                    {"query": "synthetic alpha widget", "scope": "task"},
                    lambda: mcp_server.search_skills(query="synthetic alpha widget", scope="task"),
                )
                assert not s_res.is_error
                items = s_res.structured_content["run"]["items"]
                alpha_item = next(it for it in items if it["name"] == "alpha-tool")
                expected_cid = alpha_item["canonicalId"]
                assert expected_cid == "skill::cold/alpha-tool"

                r_res = record_mcp_call(
                    trace,
                    "op-read",
                    "read_skill",
                    {"identifier": skill_to_read},
                    lambda: mcp_server.read_skill(skill_to_read),
                    bytes_read_extractor=extract_bytes,
                    revision_extractor=extract_revision,
                )
                assert not r_res.is_error
                assert r_res.structured_content["canonicalId"] == f"skill::cold/{skill_to_read}"

                # Same final output semantics ("used" recorded for alpha-tool).
                fb_res = record_mcp_call(
                    trace,
                    "op-feedback",
                    "record_skill_feedback",
                    {"skill": "alpha-tool", "outcome": "used", "task": "synthetic alpha widget"},
                    lambda: mcp_server.record_skill_feedback(
                        "alpha-tool", outcome="used", task="synthetic alpha widget"
                    ),
                )
                assert fb_res["skill"] == "alpha-tool"
                assert fb_res["outcome"] == "used"
        finally:
            mcp_server._READ_RECEIPTS.clear()
            mcp_server._READ_RECEIPTS.update(saved_reads)
            mcp_server._TASK_RECEIPTS.clear()
            mcp_server._TASK_RECEIPTS.update(saved_tasks)

    return trace, expected_cid, alpha_bytes


def test_real_mcp_e2e_positive_negative_and_incompatible_controls():
    # Positive control
    pos_trace, expected_cid, alpha_bytes = _run_synthetic_mcp_trace(
        skill_to_read="alpha-tool", run_id="mcp-pos"
    )
    read_ev = next(
        ev for ev in pos_trace.events if ev.tool == "read_skill" and ev.status == "completed"
    )
    assert read_ev.bytes_read == alpha_bytes
    assert read_ev.source_revision and read_ev.source_revision.startswith("sha256:")
    assert read_ev.output.structured_content["canonicalId"] == expected_cid

    assertions = [
        expect_sequence(
            [
                "search_skills",
                {"name": "read_skill", "input": {"identifier": "alpha-tool"}},
                "record_skill_feedback",
            ]
        ),
        expect_tool("read_skill", input={"identifier": "alpha-tool"}, times=1),
        expect_budget(max_reads=1, max_bytes=max(alpha_bytes, 1), max_latency_ms=1000.0),
    ]
    pos_report = evaluate_scenario(pos_trace, assertions, scenario_id="mcp-positive")
    assert pos_report.status == "PASS"
    assert suite_exit_code([pos_report]) == 0

    # Negative control: opened the WRONG skill with identical final feedback call
    neg_trace, _, _ = _run_synthetic_mcp_trace(
        skill_to_read="beta-tool", run_id="mcp-neg"
    )
    neg_report = evaluate_scenario(neg_trace, assertions, scenario_id="mcp-negative")
    assert neg_report.status == "FAIL"
    assert suite_exit_code([neg_report]) == 1

    # Missing-evidence control: drop observe.tools capability
    incomp_trace, _, _ = _run_synthetic_mcp_trace(
        skill_to_read="alpha-tool",
        run_id="mcp-incomp",
        capabilities=frozenset({"observe.output", "declare.tools"}),
    )
    incomp_report = evaluate_scenario(incomp_trace, assertions, scenario_id="mcp-incompatible")
    assert incomp_report.status == "INCOMPATIBLE"
    assert incomp_report.missing_capabilities == ("observe.tools",)
    assert suite_exit_code([incomp_report]) == 3
