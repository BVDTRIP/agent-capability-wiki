"""Contract tests for the synthetic agent-first 40-intent benchmark."""

from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from copy import deepcopy

from scripts.eval_agent_first_benchmark import (
    CATEGORIES,
    FIXTURE_PATH,
    compare_with_baseline,
    load_fixture,
    run_benchmark,
)


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().casefold())


def test_agent_first_fixture_contract():
    data = load_fixture(FIXTURE_PATH)
    catalog = data["catalog"]
    intents = data["intents"]

    assert len(catalog) == 36
    assert len(intents) == 40

    splits = Counter(item["split"] for item in intents)
    assert splits == {"dev": 10, "verify": 30}

    cats = {item["category"] for item in intents}
    assert cats == set(CATEGORIES)

    ids = [item["id"] for item in intents]
    assert len(ids) == len(set(ids))

    dev_queries = {_norm_text(item["query"]) for item in intents if item["split"] == "dev"}
    verify_queries = {_norm_text(item["query"]) for item in intents if item["split"] == "verify"}
    assert dev_queries.isdisjoint(verify_queries)

    catalog_names = set(catalog.keys())
    for item in intents:
        assert item["lang"] in {"it", "en"}
        assert isinstance(item["context"], str)
        assert isinstance(item["expected"], list)
        assert isinstance(item["acceptable"], list)
        assert isinstance(item["excluded"], list)

        if item["category"] == "no_match":
            assert item["expected"] == []
        elif item["category"] == "multi_domain":
            assert len(item["expected"]) == 2
        elif item["category"] == "exclusion_ambiguity":
            assert len(item["excluded"]) >= 1
            assert len(item["expected"]) >= 1
            assert set(item["expected"]).isdisjoint(set(item["excluded"]))
        else:
            assert len(item["expected"]) >= 1

        referenced = set(item["expected"]) | set(item["acceptable"]) | set(item["excluded"])
        assert referenced <= catalog_names, f"Unknown skill(s) in {item['id']}: {referenced - catalog_names}"


def test_agent_first_benchmark_dev_split_runs_cleanly():
    report = run_benchmark(split="dev")
    assert report["split"] == "dev"
    assert report["catalog_size"] == 36
    assert report["intent_count"] == 10

    assert set(report["configs"].keys()) == {"A1_catalog_only", "B_capwiki_wiki"}
    for cfg_name, cfg in report["configs"].items():
        assert cfg["config"] == cfg_name
        assert cfg["n_intents"] == 10
        assert len(cfg["rows"]) == 10
        assert set(cfg["by_category"].keys()) == set(CATEGORIES)
        assert cfg["body_leak_count"] == 0, f"Body leak detected in {cfg_name}"
        assert cfg["wiki_diagnostics_count"] == 0, f"Unexpected diagnostics in {cfg_name}"
        assert all(not row["body_leaked"] for row in cfg["rows"])
        assert isinstance(cfg["discovery_bytes_avg"], (int, float))
        assert cfg["latency_p50_ms"] >= 0.0
        assert cfg["latency_p95_ms"] >= cfg["latency_p50_ms"]
        assert cfg["hit_at_1"] is not None
        assert cfg["hit_at_3"] is not None
        assert cfg["hit_at_5"] is not None
        assert cfg["abstention_rate"] is not None
        assert cfg["exclusion_respected_rate"] is not None


def test_wiki_abstention_recovered_on_verify_split():
    report = run_benchmark(split="verify")
    assert report["split"] == "verify"
    assert report["intent_count"] == 30

    b_cfg = report["configs"]["B_capwiki_wiki"]
    assert b_cfg["abstention_rate"] >= 0.8333
    assert b_cfg["hit_at_1"] == 1.0
    assert b_cfg["exclusion_respected_rate"] == 1.0
    assert b_cfg["body_leak_count"] == 0

    expected_assertion_keys = {
        "top1_hit",
        "top3_hit",
        "abstained_ok",
        "exclusion_ok",
        "no_body_leak",
        "passed",
    }
    for row in b_cfg["rows"]:
        assertions = row["assertions"]
        assert set(assertions.keys()) == expected_assertion_keys
        assert isinstance(assertions["passed"], bool)
    for cat_entry in b_cfg["by_category"].values():
        assert isinstance(cat_entry["pass_rate"], float)


def test_baseline_regression_gate_detects_regression():
    sample = {
        "configs": {
            "A1_catalog_only": {
                "hit_at_1": 1.0,
                "hit_at_3": 1.0,
                "hit_at_5": 1.0,
                "abstention_rate": 0.8333,
                "exclusion_respected_rate": 1.0,
                "multi_recall_at_5": 1.0,
                "multi_full_at_5": 1.0,
                "discovery_bytes_avg": 420.0,
                "body_leak_count": 0,
            },
            "B_capwiki_wiki": {
                "hit_at_1": 1.0,
                "hit_at_3": 1.0,
                "hit_at_5": 1.0,
                "abstention_rate": 0.8333,
                "exclusion_respected_rate": 1.0,
                "multi_recall_at_5": 1.0,
                "multi_full_at_5": 1.0,
                "discovery_bytes_avg": 1100.0,
                "body_leak_count": 0,
            },
        }
    }

    identical = compare_with_baseline(sample, deepcopy(sample))
    assert identical["gate_passed"] is True
    assert identical["failures"] == []

    # Regression on abstention_rate
    higher_abs = deepcopy(sample)
    higher_abs["configs"]["B_capwiki_wiki"]["abstention_rate"] = 1.0
    res_abs = compare_with_baseline(sample, higher_abs)
    assert res_abs["gate_passed"] is False
    assert res_abs["configs"]["B_capwiki_wiki"]["deltas"]["abstention_rate"] == -0.1667

    # Regression on hit_at_1
    higher_hit = deepcopy(sample)
    higher_hit["configs"]["A1_catalog_only"]["hit_at_1"] = 1.0
    lower_cur = deepcopy(sample)
    lower_cur["configs"]["A1_catalog_only"]["hit_at_1"] = 0.9
    res_hit = compare_with_baseline(lower_cur, higher_hit)
    assert res_hit["gate_passed"] is False
    assert res_hit["configs"]["A1_catalog_only"]["deltas"]["hit_at_1"] == -0.1

    # Body leak > 0 fails gate even when identical to baseline
    leaked = deepcopy(sample)
    leaked["configs"]["B_capwiki_wiki"]["body_leak_count"] = 1
    res_leak = compare_with_baseline(leaked, deepcopy(leaked))
    assert res_leak["gate_passed"] is False
