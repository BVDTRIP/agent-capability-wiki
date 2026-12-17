"""Capture 100% authentic ground-truth JSON/CLI/MCP/Dashboard traces from the isolated sandbox."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from build_synthetic_sandbox import _run_capwiki, sanitize_display_text


def _sanitize_obj(obj: object, sandbox_root: Path) -> object:
    if isinstance(obj, str):
        out = sanitize_display_text(obj, sandbox_root)
        for raw in (sys.executable, sys.executable.replace("\\", "/")):
            for n in (1, 2, 4, 8):
                out = out.replace(raw.replace("\\", "\\" * n), "python")
        return out
    if isinstance(obj, list):
        return [_sanitize_obj(v, sandbox_root) for v in obj]
    if isinstance(obj, dict):
        return {k: _sanitize_obj(v, sandbox_root) for k, v in obj.items()}
    return obj


def _write_trace(out_dir: Path, name: str, payload: dict) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{name}.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return payload


def capture_all_traces(sandbox_root: Path, out_dir: Path) -> dict[str, dict]:
    sandbox_root = sandbox_root.resolve()
    home_dir = sandbox_root / "home"
    instance_dir = sandbox_root / "instance"
    out_dir.mkdir(parents=True, exist_ok=True)
    traces: dict[str, dict] = {}

    # 1. Quick Start: setup --plan --client codex --json
    t0 = time.perf_counter()
    p_setup = _run_capwiki(
        ["setup", "--plan", "--client", "codex", "--home", str(home_dir), "--json"],
        instance_dir=instance_dir,
        home_dir=home_dir,
    )
    setup_ms = round((time.perf_counter() - t0) * 1000, 1)
    traces["setup_plan"] = _write_trace(
        out_dir,
        "setup_plan",
        _sanitize_obj(
            {
                "command": "capwiki setup --plan --client codex --json",
                "returncode": p_setup.returncode,
                "duration_ms": setup_ms,
                "parsed": json.loads(p_setup.stdout) if p_setup.stdout.strip().startswith("{") else {},
                "stdout": p_setup.stdout.strip(),
            },
            sandbox_root,
        ),
    )

    # 2. Init & Doctor
    p_doc = _run_capwiki(["doctor", "--home", str(home_dir)], instance_dir=instance_dir, home_dir=home_dir)
    traces["init_doctor"] = _write_trace(
        out_dir,
        "init_doctor",
        _sanitize_obj(
            {
                "command": "capwiki doctor",
                "returncode": p_doc.returncode,
                "parsed": json.loads(p_doc.stdout) if p_doc.stdout.strip().startswith("{") else {},
                "stdout": p_doc.stdout.strip(),
            },
            sandbox_root,
        ),
    )

    # 3. Hero Discovery: React Accessibility
    t0 = time.perf_counter()
    p_a11y = _run_capwiki(
        ["search", "accessibility aria keyboard contrast", "--context", "React TypeScript", "--client", "codex", "--json"],
        instance_dir=instance_dir,
        home_dir=home_dir,
    )
    a11y_ms = round((time.perf_counter() - t0) * 1000, 1)
    a11y_parsed = json.loads(p_a11y.stdout)
    traces["search_react_a11y"] = _write_trace(
        out_dir,
        "search_react_a11y",
        _sanitize_obj(
            {
                "command": 'capwiki search "accessibility aria keyboard contrast" --context "React TypeScript" --client codex',
                "returncode": p_a11y.returncode,
                "duration_ms": a11y_ms,
                "parsed": a11y_parsed,
            },
            sandbox_root,
        ),
    )

    # 4. Context Disambiguation & Exclusion: Postgres vs MySQL
    p_pg = _run_capwiki(
        [
            "search",
            "database schema migration rollback",
            "--context",
            "Python SQLAlchemy PostgreSQL",
            "--excluded",
            "mysql-schema-ops",
            "--client",
            "codex",
            "--json",
        ],
        instance_dir=instance_dir,
        home_dir=home_dir,
    )
    traces["search_postgres_exclusion"] = _write_trace(
        out_dir,
        "search_postgres_exclusion",
        _sanitize_obj(
            {
                "command": 'capwiki search "database schema migration rollback" --context "Python SQLAlchemy PostgreSQL" --excluded mysql-schema-ops',
                "returncode": p_pg.returncode,
                "parsed": json.loads(p_pg.stdout),
            },
            sandbox_root,
        ),
    )

    # 5. Clean Abstention: Out-of-scope query
    p_abs = _run_capwiki(
        ["search", "quantum fpga verilog synthesis bitstream", "--client", "codex", "--json"],
        instance_dir=instance_dir,
        home_dir=home_dir,
    )
    traces["search_abstain"] = _write_trace(
        out_dir,
        "search_abstain",
        _sanitize_obj(
            {
                "command": 'capwiki search "quantum fpga verilog synthesis bitstream" --client codex',
                "returncode": p_abs.returncode,
                "parsed": json.loads(p_abs.stdout),
            },
            sandbox_root,
        ),
    )

    # 6 & 7. Real MCP server search_skills + read_skill + record_skill_feedback (in-process on sandbox instance)
    from capwiki.mcp import server as mcp_server

    orig_vault = mcp_server.VAULT
    try:
        mcp_server.VAULT = instance_dir
        search_res = mcp_server.search_skills(
            query="accessibility aria keyboard contrast",
            context="React TypeScript",
            scope="task",
            client="codex",
        )
        search_dump = search_res.model_dump(by_alias=True)
        run_data = (search_dump.get("structuredContent") or {}).get("run") or {}
        top_item = (run_data.get("items") or [{}])[0]
        canonical_id = top_item.get("canonicalId") or top_item.get("name") or "a11y-aria-audit"

        read_res = mcp_server.read_skill(canonical_id, client="codex")
        read_dump = read_res.model_dump(by_alias=True)
        read_text = "\n".join(c.get("text", "") for c in read_dump.get("content", []) if isinstance(c, dict))
        read_sc = read_dump.get("structuredContent") or {}
        sha256 = read_sc.get("content_sha256") or top_item.get("contentSha256") or ""

        fb_dump = mcp_server.record_skill_feedback(
            skill=canonical_id,
            outcome="used",
            query="accessibility aria keyboard contrast",
            content_sha256=sha256,
        )
    finally:
        mcp_server.VAULT = orig_vault

    traces["mcp_astryx_run"] = _write_trace(
        out_dir,
        "mcp_astryx_run",
        _sanitize_obj(
            {
                "tool": "search_skills",
                "arguments": {
                    "query": "accessibility aria keyboard contrast",
                    "context": "React TypeScript",
                    "scope": "task",
                    "client": "codex",
                },
                "result": search_dump,
            },
            sandbox_root,
        ),
    )

    traces["read_skill_a11y"] = _write_trace(
        out_dir,
        "read_skill_a11y",
        _sanitize_obj(
            {
                "tool": "read_skill",
                "identifier": canonical_id,
                "content_sha256": sha256,
                "text": read_text,
                "structuredContent": read_sc,
            },
            sandbox_root,
        ),
    )

    # 8. Memory stats --suggest-promotions
    p_mem = _run_capwiki(["memory", "stats", "--suggest-promotions"], instance_dir=instance_dir, home_dir=home_dir)
    traces["memory_feedback"] = _write_trace(
        out_dir,
        "memory_feedback",
        _sanitize_obj(
            {
                "command": "capwiki memory stats --suggest-promotions",
                "feedback_result": fb_dump,
                "stats": json.loads(p_mem.stdout) if p_mem.stdout.strip().startswith("{") else {},
            },
            sandbox_root,
        ),
    )

    # 9. Graph Navigation (capwiki graph query / path)
    p_gq = _run_capwiki(["graph", "query", "testing"], instance_dir=instance_dir, home_dir=home_dir)
    skill_graph_path = instance_dir / "data" / "skill-graph.json"
    graph_snapshot = json.loads(skill_graph_path.read_text(encoding="utf-8")) if skill_graph_path.is_file() else {}
    traces["graph_testing"] = _write_trace(
        out_dir,
        "graph_testing",
        _sanitize_obj(
            {
                "command": 'capwiki graph query "testing"',
                "returncode": p_gq.returncode,
                "stdout": p_gq.stdout.strip(),
                "stderr": p_gq.stderr.strip(),
                "navigation_mode": graph_snapshot.get("navigation", "unknown"),
                "node_count": len(graph_snapshot.get("nodes", [])),
                "edge_count": len(graph_snapshot.get("edges", [])),
                "sample_edges": graph_snapshot.get("edges", [])[:12],
            },
            sandbox_root,
        ),
    )

    # 10. Capability Wiki ingest + lint + generated card sample
    adr_file = sandbox_root / "docs" / "adr-routing-notes.md"
    p_ing = _run_capwiki(["wiki", "ingest", str(adr_file)], instance_dir=instance_dir, home_dir=home_dir)
    p_lint = _run_capwiki(["lint"], instance_dir=instance_dir, home_dir=home_dir)
    sample_card_path = instance_dir / "wiki" / "entities" / "capabilities" / "a11y-aria-audit.md"
    if not sample_card_path.is_file():
        cards = sorted((instance_dir / "wiki" / "entities" / "capabilities").glob("*.md"))
        sample_card_path = cards[0]
    traces["wiki_ingest_lint"] = _write_trace(
        out_dir,
        "wiki_ingest_lint",
        _sanitize_obj(
            {
                "ingest_command": "capwiki wiki ingest docs/adr-routing-notes.md",
                "ingest_result": json.loads(p_ing.stdout) if p_ing.stdout.strip().startswith("{") else {"raw": p_ing.stdout},
                "lint_command": "capwiki lint",
                "lint_result": json.loads(p_lint.stdout) if p_lint.stdout.strip().startswith("{") else {"raw": p_lint.stdout},
                "sample_card_name": sample_card_path.name,
                "sample_card_markdown": sample_card_path.read_text(encoding="utf-8", errors="replace"),
            },
            sandbox_root,
        ),
    )

    # 11. Discovery Assist Hook Matrix (opt-in experimental)
    from capwiki.integrations.hooks import decide_discovery, hook_output

    hook_prompts = {
        "technical": "Audit keyboard navigation, ARIA roles, and focus traps in our React modal component",
        "small_talk": "hello",
        "opt_out": "Refactor the auth middleware without skills",
    }
    cases = {}
    for label, prompt_text in hook_prompts.items():
        dec = decide_discovery(prompt_text, mode="assist", runtime="codex")
        out = hook_output(
            "codex",
            {"prompt": prompt_text, "session_id": f"demo-session-{label}", "turn_id": "turn-1"},
            mode="assist",
            instance=instance_dir,
        )
        cases[label] = {
            "prompt": prompt_text,
            "activated": dec.activate,
            "reason": dec.reason,
            "scope": dec.scope,
            "hook_output": out,
        }
    traces["assist_hook_matrix"] = _write_trace(
        out_dir,
        "assist_hook_matrix",
        _sanitize_obj({"runtime": "codex", "mode": "assist", "experimental": True, "cases": cases}, sandbox_root),
    )

    # 12. Dashboard Starlette API endpoints (via in-process ASGI test client, zero network exposure)
    from starlette.testclient import TestClient
    from capwiki.config.paths import InstancePaths
    from capwiki.ui_server.app import create_app

    app, tok = create_app(InstancePaths.resolve(str(instance_dir)), token="demo-session-token")
    client = TestClient(app)
    headers = {"X-CapWiki-Token": tok}
    dash_data = {
        "status": client.get("/api/status", headers=headers).json(),
        "inventory": client.get("/api/inventory", headers=headers).json(),
        "memory": client.get("/api/memory", headers=headers).json(),
        "doctor": client.get("/api/doctor", headers=headers).json(),
        "search": client.post(
            "/api/search",
            headers=headers,
            json={"query": "accessibility aria keyboard contrast", "context": "React TypeScript"},
        ).json(),
    }
    traces["dashboard_endpoints"] = _write_trace(
        out_dir,
        "dashboard_endpoints",
        _sanitize_obj({"url": "http://127.0.0.1:8765", "endpoints": dash_data}, sandbox_root),
    )

    return traces


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("media-build/sandbox")
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("media-build/ground-truth")
    res = capture_all_traces(root, out)
    print(f"Captured {len(res)} ground-truth trace bundles to {out}")
