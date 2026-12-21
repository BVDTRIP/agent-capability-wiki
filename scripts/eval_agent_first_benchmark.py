#!/usr/bin/env python3
"""Deterministic synthetic benchmark comparing catalog-only vs CapWiki wiki-enriched routing.

Compares:
  - A1_catalog_only: route_structured(reg, None, payload, limit=5)
  - B_capwiki_wiki:  route_structured(reg, wiki_dir, payload, limit=5)
    where wiki_dir = <tmp>/wiki/entities/capabilities containing curated *.md pages
    using the exact YAML frontmatter contract validated by capwiki.core.retrieval.knowledge().
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from capwiki.core.registry import Registry
from capwiki.core.retrieval import route_structured

FIXTURE_PATH = REPO_ROOT / "tests" / "fixtures" / "agent_first_40_intents.json"
CATEGORIES = ("simple", "no_match", "near_duplicate", "multi_domain", "exclusion_ambiguity")
BODY_MARKER_PREFIX = "CAPWIKI_SYNTH_BODY_SECRET__"


def _norm(name: str) -> str:
    return (name or "").strip().casefold()


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[idx]


def _rate(hits: int, total: int) -> float | None:
    if total <= 0:
        return None
    return round(hits / total, 4)


def _body_marker(skill_name: str) -> str:
    return f"{BODY_MARKER_PREFIX}{skill_name.upper().replace('-', '_')}"


def load_fixture(path: Path = FIXTURE_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _build_synthetic_env(tmp_root: Path, catalog: dict[str, dict[str, Any]]) -> tuple[Registry, Path, list[str]]:
    skills_root = tmp_root / "skills"
    wiki_dir = tmp_root / "wiki" / "entities" / "capabilities"
    skills_root.mkdir(parents=True)
    wiki_dir.mkdir(parents=True)

    markers: list[str] = []
    for name, spec in catalog.items():
        marker = _body_marker(name)
        markers.append(marker)
        skill_dir = skills_root / name
        skill_dir.mkdir(parents=True)
        frontmatter = yaml.safe_dump(
            {"name": name, "description": spec["description"]},
            allow_unicode=True,
            sort_keys=False,
        ).strip()
        body = (
            f"# {name}\n\n"
            f"Internal secret body marker: {marker}\n"
            f"This body must never appear in discovery responses.\n"
        )
        (skill_dir / "SKILL.md").write_text(f"---\n{frontmatter}\n---\n{body}", encoding="utf-8")

    reg = Registry(":memory:")
    reg.scan([("warm", skills_root)])

    for name, spec in catalog.items():
        resolved = reg.resolve([name])[0]
        if resolved["status"] != "FOUND" or len(resolved["matches"]) != 1:
            raise RuntimeError(f"Synthetic skill failed unique resolution: {name} -> {resolved}")
        record = resolved["matches"][0]
        page_fm = yaml.safe_dump(
            {
                "capability": name,
                "registry_id": record["identity"],
                "source_revision": record["digest"],
                "summary": spec["wiki_summary"],
                "aliases": list(spec.get("aliases") or []),
            },
            allow_unicode=True,
            sort_keys=False,
        ).strip()
        page_body = (
            f"# {name}\n\n"
            f"{spec['wiki_summary']}\n"
        )
        (wiki_dir / f"{name}.md").write_text(f"---\n{page_fm}\n---\n{page_body}", encoding="utf-8")

    return reg, wiki_dir, markers


def _evaluate_config(
    config_name: str,
    reg: Registry,
    wiki_dir: Path | None,
    intents: list[dict[str, Any]],
    markers: list[str],
    limit: int = 5,
) -> dict[str, Any]:
    # Untimed warmup so SQLite/module cold paths do not bias latency percentiles.
    route_structured(
        reg,
        wiki_dir,
        {"task": "warmup query sql database", "context": "", "requested": [], "excluded": [], "discover_additional": True},
        limit=limit,
    )

    rows: list[dict[str, Any]] = []
    latencies_ms: list[float] = []
    byte_sizes: list[int] = []
    body_leak_count = 0
    diagnostics_total = 0

    for intent in intents:
        payload = {
            "task": intent["query"],
            "context": intent.get("context", ""),
            "requested": [],
            "excluded": list(intent.get("excluded") or []),
            "discover_additional": True,
        }
        t0 = time.perf_counter_ns()
        res = route_structured(reg, wiki_dir, payload, limit=limit)
        elapsed_ms = (time.perf_counter_ns() - t0) / 1e6

        serialized = json.dumps(res, ensure_ascii=False)
        disc_bytes = len(serialized.encode("utf-8"))
        leaked = any(m in serialized for m in markers)
        if leaked:
            body_leak_count += 1

        diagnostics = res.get("diagnostics") or []
        diagnostics_total += len(diagnostics)

        returned = [r["name"] for r in (res.get("recommendations") or [])[:limit]]
        returned_norm = [_norm(n) for n in returned]
        expected_norm = {_norm(n) for n in intent.get("expected") or []}
        acceptable_norm = expected_norm | {_norm(n) for n in intent.get("acceptable") or []}
        excluded_norm = {_norm(n) for n in intent.get("excluded") or []}

        cat = intent["category"]
        if expected_norm:
            hit1 = bool(returned_norm) and returned_norm[0] in acceptable_norm
            hit3 = any(n in acceptable_norm for n in returned_norm[:3])
            hit5 = any(n in acceptable_norm for n in returned_norm[:5])
            abstained = None
        else:
            hit1 = None
            hit3 = None
            hit5 = None
            abstained = len(returned_norm) == 0

        if excluded_norm:
            excl_ok = not any(n in excluded_norm for n in returned_norm[:limit])
        else:
            excl_ok = None

        if cat == "multi_domain" and expected_norm:
            multi_recall = round(len(expected_norm & set(returned_norm[:limit])) / len(expected_norm), 4)
            multi_full = expected_norm.issubset(set(returned_norm[:limit]))
        else:
            multi_recall = None
            multi_full = None

        assertions = {
            "top1_hit": hit1,
            "top3_hit": hit3,
            "abstained_ok": abstained,
            "exclusion_ok": excl_ok,
            "no_body_leak": not leaked,
        }
        assertions["passed"] = all(v for v in assertions.values() if v is not None)

        latencies_ms.append(elapsed_ms)
        byte_sizes.append(disc_bytes)

        rows.append(
            {
                "id": intent["id"],
                "split": intent["split"],
                "category": cat,
                "lang": intent["lang"],
                "expected": list(intent.get("expected") or []),
                "acceptable": list(intent.get("acceptable") or []),
                "excluded": list(intent.get("excluded") or []),
                "returned": returned,
                "hit_at_1": hit1,
                "hit_at_3": hit3,
                "hit_at_5": hit5,
                "abstained": abstained,
                "exclusion_respected": excl_ok,
                "multi_recall_at_5": multi_recall,
                "multi_full_at_5": multi_full,
                "discovery_bytes": disc_bytes,
                "latency_ms": round(elapsed_ms, 3),
                "body_leaked": leaked,
                "assertions": assertions,
                "diagnostics": diagnostics,
            }
        )

    pos_rows = [r for r in rows if r["expected"]]
    neg_rows = [r for r in rows if r["category"] == "no_match"]
    excl_rows = [r for r in rows if r["category"] == "exclusion_ambiguity"]
    multi_rows = [r for r in rows if r["category"] == "multi_domain"]

    by_category: dict[str, dict[str, Any]] = {}
    for cat in CATEGORIES:
        c_rows = [r for r in rows if r["category"] == cat]
        if not c_rows:
            continue
        c_pos = [r for r in c_rows if r["expected"]]
        entry: dict[str, Any] = {
            "n": len(c_rows),
            "hit_at_1": _rate(sum(1 for r in c_pos if r["hit_at_1"]), len(c_pos)),
            "hit_at_3": _rate(sum(1 for r in c_pos if r["hit_at_3"]), len(c_pos)),
            "hit_at_5": _rate(sum(1 for r in c_pos if r["hit_at_5"]), len(c_pos)),
            "pass_rate": _rate(sum(1 for r in c_rows if r["assertions"]["passed"]), len(c_rows)),
            "discovery_bytes_avg": round(statistics.mean(r["discovery_bytes"] for r in c_rows), 1),
        }
        if cat == "no_match":
            entry["abstention_rate"] = _rate(sum(1 for r in c_rows if r["abstained"]), len(c_rows))
        if cat == "exclusion_ambiguity":
            entry["exclusion_respected_rate"] = _rate(
                sum(1 for r in c_rows if r["exclusion_respected"]), len(c_rows)
            )
        if cat == "multi_domain":
            entry["multi_recall_at_5"] = round(
                statistics.mean(r["multi_recall_at_5"] for r in c_rows if r["multi_recall_at_5"] is not None), 4
            )
            entry["multi_full_at_5"] = _rate(sum(1 for r in c_rows if r["multi_full_at_5"]), len(c_rows))
        by_category[cat] = entry

    return {
        "config": config_name,
        "uses_wiki": wiki_dir is not None,
        "n_intents": len(rows),
        "n_positive": len(pos_rows),
        "n_no_match": len(neg_rows),
        "n_exclusion": len(excl_rows),
        "n_multi_domain": len(multi_rows),
        "hit_at_1": _rate(sum(1 for r in pos_rows if r["hit_at_1"]), len(pos_rows)),
        "hit_at_3": _rate(sum(1 for r in pos_rows if r["hit_at_3"]), len(pos_rows)),
        "hit_at_5": _rate(sum(1 for r in pos_rows if r["hit_at_5"]), len(pos_rows)),
        "abstention_rate": _rate(sum(1 for r in neg_rows if r["abstained"]), len(neg_rows)),
        "exclusion_respected_rate": _rate(
            sum(1 for r in excl_rows if r["exclusion_respected"]), len(excl_rows)
        ),
        "multi_recall_at_5": (
            round(statistics.mean(r["multi_recall_at_5"] for r in multi_rows if r["multi_recall_at_5"] is not None), 4)
            if multi_rows
            else None
        ),
        "multi_full_at_5": _rate(sum(1 for r in multi_rows if r["multi_full_at_5"]), len(multi_rows)),
        "discovery_bytes_avg": round(statistics.mean(byte_sizes), 1) if byte_sizes else 0.0,
        "latency_p50_ms": round(statistics.median(latencies_ms), 3) if latencies_ms else 0.0,
        "latency_p95_ms": round(_percentile(latencies_ms, 95), 3) if latencies_ms else 0.0,
        "body_leak_count": body_leak_count,
        "wiki_diagnostics_count": diagnostics_total,
        "by_category": by_category,
        "rows": rows,
    }


def run_benchmark(split: str = "verify", fixture_path: Path = FIXTURE_PATH) -> dict[str, Any]:
    if split not in {"dev", "verify", "all"}:
        raise ValueError(f"Unsupported split: {split!r}; expected 'dev', 'verify', or 'all'")
    data = load_fixture(fixture_path)
    catalog = data["catalog"]
    intents = [
        item for item in data["intents"]
        if split == "all" or item["split"] == split
    ]

    with tempfile.TemporaryDirectory(prefix="capwiki_agent_first_") as tmp:
        reg, wiki_dir, markers = _build_synthetic_env(Path(tmp), catalog)
        try:
            a1 = _evaluate_config("A1_catalog_only", reg, None, intents, markers)
            b_wiki = _evaluate_config("B_capwiki_wiki", reg, wiki_dir, intents, markers)
        finally:
            reg.close()

    return {
        "schema_version": data.get("schema_version", "agent-first-eval-v1"),
        "split": split,
        "catalog_size": len(catalog),
        "intent_count": len(intents),
        "configs": {
            "A1_catalog_only": a1,
            "B_capwiki_wiki": b_wiki,
        },
    }


GATE_RATE_METRICS = ("hit_at_1", "abstention_rate", "exclusion_respected_rate")
REPORT_DELTA_METRICS = (
    "hit_at_1",
    "hit_at_3",
    "hit_at_5",
    "abstention_rate",
    "exclusion_respected_rate",
    "multi_recall_at_5",
    "multi_full_at_5",
    "discovery_bytes_avg",
    "body_leak_count",
)


def compare_with_baseline(current: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    """Compare current benchmark report against a baseline report and return regression gate verdict."""
    cur_configs = current.get("configs") or {}
    base_configs = baseline.get("configs") or {}
    configs_report: dict[str, Any] = {}
    failures: list[str] = []

    for cfg_name in ("A1_catalog_only", "B_capwiki_wiki"):
        cur = cur_configs.get(cfg_name)
        base = base_configs.get(cfg_name)
        if cur is None:
            failures.append(f"{cfg_name}: missing in current report")
            configs_report[cfg_name] = {"deltas": {}, "regressions": ["missing_current"]}
            continue

        deltas: dict[str, float | int | None] = {}
        regressions: list[str] = []
        for metric in REPORT_DELTA_METRICS:
            cur_val = cur.get(metric)
            base_val = base.get(metric) if base is not None else None
            if cur_val is not None and base_val is not None:
                deltas[metric] = round(cur_val - base_val, 4)
            else:
                deltas[metric] = None

        if base is not None:
            for metric in GATE_RATE_METRICS:
                cur_val = cur.get(metric)
                base_val = base.get(metric)
                if cur_val is not None and base_val is not None and cur_val < base_val:
                    regressions.append(f"{metric}: {cur_val} < {base_val}")
                    failures.append(f"{cfg_name}.{metric} regressed ({cur_val} < {base_val})")

        body_leaks = cur.get("body_leak_count", 0) or 0
        if body_leaks > 0:
            regressions.append(f"body_leak_count: {body_leaks} > 0")
            failures.append(f"{cfg_name}.body_leak_count > 0 ({body_leaks})")

        configs_report[cfg_name] = {
            "deltas": deltas,
            "regressions": regressions,
        }

    return {
        "gate_passed": not failures,
        "failures": failures,
        "configs": configs_report,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run isolated synthetic CapWiki benchmark (A1_catalog_only vs B_capwiki_wiki)."
    )
    parser.add_argument("--split", choices=["dev", "verify", "all"], default="verify")
    parser.add_argument("--output", type=Path, default=None, help="Write formatted JSON report to path.")
    parser.add_argument("--baseline", type=Path, default=None, help="Compare against baseline JSON report.")
    args = parser.parse_args(argv)
    report = run_benchmark(split=args.split)
    exit_code = 0
    if args.baseline is not None:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        gate = compare_with_baseline(report, baseline)
        report["baseline_gate"] = gate
        if not gate["gate_passed"]:
            exit_code = 1
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
