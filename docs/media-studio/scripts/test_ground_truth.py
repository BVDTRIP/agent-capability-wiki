"""Verification tests for the isolated CapWiki synthetic sandbox and ground-truth traces."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from build_synthetic_sandbox import build_sandbox, sanitize_display_text
from capture_ground_truth import capture_all_traces

PII_PATTERNS = [
    re.compile(r"(?i)(?:[A-Z]:[\\/]+Users[\\/]+|(?<![A-Za-z0-9_~./-])/home/|(?<![A-Za-z0-9_~./-])/Users/)[^\\/\s]+"),
    re.compile(r"(?i)[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}"),
]


def assert_zero_pii(payload: object, label: str) -> None:
    text = json.dumps(payload, ensure_ascii=False) if not isinstance(payload, str) else payload
    for pattern in PII_PATTERNS:
        match = pattern.search(text)
        assert match is None, f"PII leak detected in {label}: {match.group(0)!r}"


def run_tests() -> None:
    sandbox_root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("media-build/sandbox")
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("media-build/ground-truth")

    manifest = build_sandbox(sandbox_root)
    assert manifest["skills_created"] == 1042, f"Expected 1042 skills, got {manifest['skills_created']}"
    assert manifest["skills_indexed"] == 1042, f"Expected 1042 indexed skills, got {manifest['skills_indexed']}"
    assert manifest["doctor_ok"] is True, f"Sandbox doctor failed: {manifest}"

    traces = capture_all_traces(sandbox_root, out_dir)
    required_keys = [
        "setup_plan",
        "init_doctor",
        "search_react_a11y",
        "search_postgres_exclusion",
        "search_abstain",
        "mcp_astryx_run",
        "read_skill_a11y",
        "memory_feedback",
        "graph_testing",
        "wiki_ingest_lint",
        "assist_hook_matrix",
        "dashboard_endpoints",
    ]
    for key in required_keys:
        assert key in traces, f"Missing trace {key}"
        trace_file = out_dir / f"{key}.json"
        assert trace_file.is_file(), f"Missing written trace file {trace_file}"
        assert_zero_pii(traces[key], key)

    assert traces["dashboard_endpoints"]["endpoints"]["inventory"]["count"] == 1042
    assert traces["dashboard_endpoints"]["endpoints"]["status"]["wiki_pages"] == 1042

    # Verify authentic routing precision on real engine
    a11y_items = traces["search_react_a11y"]["parsed"]["items"]
    assert len(a11y_items) >= 1, "Expected at least 1 match for React accessibility query"
    assert a11y_items[0]["name"] == "a11y-aria-audit", f"Unexpected top-1: {a11y_items[0]}"

    # Verify exclusion honored
    pg_names = [item["name"] for item in traces["search_postgres_exclusion"]["parsed"]["items"]]
    assert "mysql-schema-ops" not in pg_names, f"Excluded skill appeared: {pg_names}"
    assert "postgres-migration-safety" in pg_names, f"Expected postgres skill in {pg_names}"

    # Verify clean abstention on out-of-scope query
    assert traces["search_abstain"]["parsed"]["items"] == [], "Out-of-scope query should abstain"

    # Verify on-demand read_skill returns actual body & digest
    read_text = traces["read_skill_a11y"]["text"]
    assert "WCAG 2.2 AA" in read_text, "read_skill did not return authentic synthetic SKILL.md body"

    # Verify revision-bound memory recorded usage
    assert traces["memory_feedback"]["stats"]["events"] >= 1, "Expected recorded memory events"

    # Verify Assist hook matrix (technical activates, small talk & opt-out stay silent)
    hook_rows = traces["assist_hook_matrix"]["cases"]
    assert hook_rows["technical"]["activated"] is True
    assert hook_rows["small_talk"]["activated"] is False
    assert hook_rows["opt_out"]["activated"] is False

    # Verify sanitizer strips real host path
    cleaned = sanitize_display_text(f"Path: {sandbox_root}\\instance\\wiki", sandbox_root)
    assert "capwiki-media-build" not in cleaned and "~/capwiki-demo/instance/wiki" in cleaned

    print("ALL GROUND-TRUTH & ZERO-PII TESTS PASSED (1042 synthetic skills, 12 traces verified).")


if __name__ == "__main__":
    run_tests()
