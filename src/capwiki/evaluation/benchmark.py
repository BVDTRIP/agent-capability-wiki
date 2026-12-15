import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from capwiki.core.registry import Registry, normalized
from capwiki.core.retrieval import route
from capwiki.core.router import VAULT

HOME = Path.home()
LEGACY = HOME / ".graphify/runtime/scripts/agent_skill_router.py"
NATIVE = HOME / ".agents/cold-skills/engineering/llm-wiki/skills/llm-wiki/scripts/wiki_search.py"


def measure(operation):
    start = time.perf_counter()
    result = operation()
    return {"seconds": time.perf_counter() - start, "result": result}


def command(path, *args):
    process = subprocess.run(
        [sys.executable, "-B", str(path), *args],
        capture_output=True, encoding="utf-8", timeout=45,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    try:
        output = json.loads(process.stdout)
    except ValueError:
        output = process.stdout
    return {"exit_code": process.returncode, "output": output, "stderr": process.stderr}



def ranking_metrics(names, expected):
    expected = {normalized(name) for name in expected}
    ranked = list(dict.fromkeys(normalized(name) for name in names))[:5]
    ranks = [rank for rank, name in enumerate(ranked, 1) if name in expected]
    return {
        "precision_at_5": len(ranks) / 5,
        "recall_at_5": len(ranks) / len(expected) if expected else None,
        "reciprocal_rank": 1 / min(ranks) if ranks else 0,
        "abstained": not ranked,
    }


def ranked_names(mode, result):
    if mode in {"catalog", "wiki", "native_blend", "graph_augmented"}:
        return [item["name"] for item in result["recommendations"]]
    data = result["output"]
    if result["exit_code"] or not isinstance(data, dict):
        return None
    if mode == "graph":
        return [item["skill_id"].split("::")[-1] for item in data["selected_skills"]]
    if mode == "lookup":
        return [item["name"].rsplit("/", 1)[-1] for item in data["tier1_local"]]
    return [
        Path(item["path"]).stem for item in data["hits"]
        if item["path"].replace("\\", "/").startswith("entities/capabilities/")
    ]



def augment_with_graph(registry, baseline, graph, limit=5):
    """Test one reserved recommendation slot for a verified Graphify selection."""
    if limit <= 0 or graph["exit_code"] or not isinstance(graph["output"], dict):
        return baseline
    ranked = baseline["recommendations"][:limit]
    existing = {normalized(item["name"]) for item in ranked}
    for item in graph["output"].get("selected_skills", []):
        path = item.get("skill_md_path")
        if item.get("confidence") not in {"HIGH", "MEDIUM"} or not path:
            continue
        row = registry.db.execute("SELECT name, key FROM skills WHERE path = ? COLLATE NOCASE", (path,)).fetchone()
        if row is None or row["key"] in existing or not Path(path).is_file():
            continue
        candidate = {"name": row["name"], "graphify_path": path, "graphify_confidence": item["confidence"]}
        return {**baseline, "recommendations": [*ranked[:limit - 1], candidate]}
    return baseline

def evaluate(row):
    case = row["case"]
    for mode in ("catalog", "wiki", "graph", "lookup", "native_wiki", "native_blend", "graph_augmented"):
        result = row[mode]["result"]
        names = ranked_names(mode, result)
        if names is not None and "relevant" in case:
            row[mode]["metrics"] = ranking_metrics(names, case["relevant"])
        if mode not in {"catalog", "wiki", "native_blend", "graph_augmented"} or "explicit" not in case:
            continue
        target = case["explicit"]
        available = case.get("available", [True] * len(target))
        requested = result["requested"]
        by_name = {item["requested"]: bool(item["matches"]) for item in requested}
        row[mode]["explicit_metrics"] = {
            "exact_order": [item["requested"] for item in requested] == target,
            "available_found": sum(by_name.get(name, False) for name, present in zip(target, available, strict=True) if present),
            "available_expected": sum(available),
            "missing_correct": sum(by_name.get(name) is False for name, present in zip(target, available, strict=True) if not present),
            "unexpected": [item["requested"] for item in requested if item["requested"] not in target],
        }

def main():
    parser = argparse.ArgumentParser(description="Compare retrieval providers on the same fixtures")
    parser.add_argument("--output", type=Path, default=VAULT / "output/pilot-benchmark.json")
    args = parser.parse_args()
    cases = Path(__file__).with_name("cases.jsonl").read_text(encoding="utf-8-sig").splitlines()
    registry = Registry(VAULT / "output/inventory.sqlite")
    wiki = VAULT / "wiki/entities/capabilities"
    reports = []
    try:
        for line in filter(str.strip, cases):
            case = json.loads(line)
            query = case["query"]
            row = {
                "case": case,
                "catalog": measure(lambda: route(registry, None, query)),
                "wiki": measure(lambda: route(registry, wiki, query)),
            }
            for mode in ("graph", "lookup"):
                row[mode] = measure(lambda: command(LEGACY, mode, "--client", "codex", "--task", query, "--format", "json"))
            row["native_wiki"] = measure(lambda: command(NATIVE, "--vault", str(VAULT), "--query", query, "--json"))
            row["native_blend"] = measure(
                lambda: route(registry, wiki, query, native_vault=VAULT)
            )
            row["graph_augmented"] = measure(
                lambda: augment_with_graph(registry, row["native_blend"]["result"], row["graph"]["result"])
            )
            row["graph_augmented"]["seconds"] += row["native_blend"]["seconds"] + row["graph"]["seconds"]
            evaluate(row)
            reports.append(row)
    finally:
        registry.close()
    target = args.output
    target.write_text(json.dumps(reports, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{len(reports)} cases: {target}")


if __name__ == "__main__":
    main()

