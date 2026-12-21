"""Read-only differential replay of existing routing cases, plus isolated synthetic memory probes.

Run only from an explicitly selected non-production vault with telemetry disabled.
The historical ranking oracle remains eval_router.py; no expected labels enter the ledger.
"""
import argparse
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from capwiki.mcp import server
from capwiki.core.context_reranker import classify_task_context
from capwiki.core.feedback import score_adaptive_memory
from capwiki.mcp.activity_presenter import protected_memory_merge

DATASETS = ("eval_queries", "eval_holdout", "eval_contextual_domains")
CLIENTS = ("codex", "antigravity")


def p95(values):
    return round(sorted(values)[round(0.95 * (len(values) - 1))], 2) if values else None


def comparable(result):
    structured = copy.deepcopy(result.structured_content)
    run = structured["run"]
    run.pop("id", None)
    run.pop("latencyMs", None)
    markdown = [
        re.sub(r"(?<= · )\d+ ms(?=\*\*)", "<time>", item.text, count=1)
        for item in result.content
        if item.type == "text"
    ]
    # The first line is the only timing field; normalize it without dropping text.
    markdown = [re.sub(r"\d+(?:\.\d+)? ms(?=\*\*)", "<time>", s, count=1) for s in markdown]
    return structured, markdown


def replay():
    datasets = {}
    original = server.route_structured
    for client in CLIENTS:
        for name in DATASETS:
            dataset_path = ROOT / "eval" / f"{name}.json"
            if not dataset_path.is_file():
                dataset_path = ROOT / "tests" / "fixtures" / f"{name}.json"
            cases = json.loads(dataset_path.read_text(encoding="utf-8"))
            times, core, mismatches, projections, errors, memory_candidates = [], [], [], [], [], []

            def timed_route(*a, **kw):
                start = time.perf_counter()
                try:
                    return original(*a, **kw)
                finally:
                    core.append((time.perf_counter() - start) * 1000)

            def observe(query, context, preview, baseline):
                projections.append(preview.get("router_projection_preserved"))
                memory_candidates.append(len(preview.get("candidates", [])))
                if preview.get("error"):
                    errors.append(preview["error"])

            args = lambda entry: dict(
                query=entry["task"],
                context=entry.get("context", ""),
                requested=entry.get("requested", []),
                excluded=entry.get("excluded", []),
                client=client,
                scope="plan",
                limit=5,
            )
            with patch.object(server, "_write_adaptive_shadow", observe):
                # Warm-up excluded from timing.
                with patch.dict(os.environ, {"ACW_MEMORY_MODE": "legacy"}):
                    server.search_skills(**args(cases[0]))
                for entry in cases:
                    results = []
                    pair = []
                    for mode in ("legacy", "shadow"):
                        with (
                            patch.dict(os.environ, {"ACW_MEMORY_MODE": mode}),
                            patch.object(server, "route_structured", timed_route),
                        ):
                            start = time.perf_counter()
                            result = server.search_skills(**args(entry))
                            pair.append((time.perf_counter() - start) * 1000)
                        results.append(comparable(result))
                    times.append(pair)
                    if results[0] != results[1]:
                        mismatches.append(entry["id"])
            key = f"{client}/{name}"
            datasets[key] = {
                "cases": len(cases),
                "mismatches": mismatches,
                "projection_violations": sum(x is not True for x in projections),
                "shadow_errors": errors,
                "memory_candidates": sum(memory_candidates),
                "legacy_mcp_p95_ms": p95([x[0] for x in times]),
                "shadow_mcp_p95_ms": p95([x[1] for x in times]),
                "legacy_route_p95_ms": p95(core[::2]),
                "shadow_route_p95_ms": p95(core[1::2]),
            }
            print(key, datasets[key], flush=True, file=sys.stderr)
    return datasets


def probes():
    now = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
    a, b, c = "skill::fixture/asyncio", "skill::fixture/hyperframes", "skill::fixture/postgresql"
    rev = {a: "sha256:" + "a" * 64, b: "sha256:" + "b" * 64, c: "sha256:" + "c" * 64}
    # Independent synthetic examples; do not read/use eval_* expected labels.
    training = [
        (a, "python asyncio regression debugging", "useful"),
        (b, "HyperFrames HTML animation", "useful"),
        (c, "postgresql schema migration", "not_useful"),
    ]
    events = [
        dict(
            stage="USAGE",
            schema_version=2,
            event="selected",
            client="codex",
            signal_origin="agent_explicit",
            outcome=outcome,
            canonical_id=cid,
            source_revision=rev[cid],
            task_id=str(i),
            event_id=str(i),
            skill=cid.rsplit("/", 1)[1],
            task=task,
            context="",
            recorded_at=now.isoformat(),
        )
        for i, (cid, task, outcome) in enumerate(training)
    ]
    tests = [
        ("Diagnosi regressione asyncio in Python", {a}, rev),
        ("Creare animazioni HyperFrames", {b}, rev),
        ("postgresql schema migration review", set(), rev),
        ("generico aiuto progetto", set(), rev),
        ("diagnosticare una regressione asyncio", set(), {**rev, a: "sha256:" + "d" * 64}),
    ]
    rows = []
    for query, expected, revisions in tests:
        scores = score_adaptive_memory(events, classify_task_context(query), revisions, now=now)
        positive = {r["canonical_id"] for r in scores if r["memory_score"] > 0}
        router = [[{"name": "router-skill", "canonical_id": "skill::router/one", "source": "router"}]]
        projected = protected_memory_merge(router, [[r for r in scores if r["memory_score"] > 0]], [1])
        rows.append(
            dict(
                query=query,
                expected=sorted(expected),
                positive=sorted(positive),
                pass_=positive == expected,
                projection_preserved=projected[0][: len(router[0])] == router[0],
            )
        )
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("ACW_VAULT") or server.VAULT != ROOT.resolve():
        raise SystemExit("Require explicit isolated repository vault")
    if os.environ.get("CAPABILITY_WIKI_NO_TELEMETRY") != "1":
        raise SystemExit("Require disabled telemetry")
    if server._memory_mode() != "shadow":
        raise SystemExit("Require default shadow")
    if not args.out.resolve().is_relative_to(ROOT):
        raise SystemExit("Output must remain inside isolated repository")
    result = {"replay": replay(), "independent_synthetic_probes": probes()}
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return int(
        any(
            x["mismatches"] or x["projection_violations"] or x["shadow_errors"]
            for x in result["replay"].values()
        )
        or not all(x["pass_"] and x["projection_preserved"] for x in result["independent_synthetic_probes"])
    )


if __name__ == "__main__":
    raise SystemExit(main())
