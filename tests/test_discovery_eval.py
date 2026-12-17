"""Synthetic route_structured benchmark. Run with python -m engine.tests.test_discovery_eval."""
import json
import math
import tempfile
from collections import Counter
from pathlib import Path
from statistics import mean
from time import perf_counter_ns
from unittest.mock import patch

from capwiki.core import retrieval
from capwiki.core.registry import Registry


def test_metrics():
    rows = [{"expected": ["a", "b"], "ranked": ["a"]},
            {"expected": [], "ranked": []}]
    assert metrics(rows, 3) == {"recall": 0.5, "abstention": 1.0}
    rows.extend([{"expected": ["b"], "ranked": ["a", "b"]},
                 {"expected": [], "ranked": ["a"]}])
    assert metrics(rows, 1) == {"recall": 0.25, "abstention": 0.5}


def metrics(rows: list[dict], k: int) -> dict[str, float]:
    positives, negatives = [], []
    for row in rows:
        wanted = set(row["expected"])
        hits = row["ranked"][:k]
        if wanted:
            positives.append(len(wanted.intersection(hits)) / len(wanted))
        else:
            negatives.append(int(not hits))
    return {"recall": mean(positives), "abstention": mean(negatives)}


DATA = json.loads(Path(__file__).with_name("fixtures").joinpath(
    "discovery_cases.json").read_text(encoding="utf-8"))


def test_fixture():
    cases = DATA["cases"]
    assert Counter((c["split"], len(c["expected"])) for c in cases) == {
        (split, size): 10 for split in ("dev", "held") for size in range(3)}
    for lang in ("it", "en"):
        assert len({c[lang] for c in cases if c[lang]}) == 60
    for case in cases:
        assert len(set(case["expected"])) == len(case["expected"])
        assert set(case["expected"]) <= {"skill::" + name for name in DATA["catalog"]}


def measure(reg, split, lang, limit):
    rows, durations = [], []
    for i, case in enumerate(DATA["cases"]):
        if case["split"] != split:
            continue
        payload = {"task": case[lang], "requested": [], "excluded": []}

        def run():
            result = retrieval.route_structured(reg, None, payload, limit=limit)
            assert not result["requested"]
            return ["skill::" + r["name"] for r in result["recommendations"]]

        pool = set()

        def trace(ctx, candidates):
            pool.update("skill::" + item["name"] for item in candidates)
            return rerank(ctx, candidates)

        rerank = retrieval.rerank_candidates
        with patch.object(retrieval, "rerank_candidates", trace):
            ranked = run()  # untimed warmup
        for _ in range(5):
            start = perf_counter_ns()
            result = run()
            durations.append((perf_counter_ns() - start) / 1e6)
            assert result == ranked
        rows.append(dict(intent=i, expected=case["expected"], ranked=ranked,
                         missing=sorted(set(case["expected"]) - pool)))
    return dict(split=split, lang=lang, scope="task" if limit == 3 else "plan",
                n=len(rows), fp=sum(bool(r["ranked"]) for r in rows if not r["expected"]),
                missing=sum(bool(r["missing"]) for r in rows),
                p95_ms=sorted(durations)[math.ceil(.95 * len(durations)) - 1],
                rows=rows, **metrics(rows, limit))


def benchmark(root):
    for name, description in DATA["catalog"].items():
        folder = root / name
        folder.mkdir()
        (folder / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {description}\n---\n{name}\n", encoding="utf-8")
    reg = Registry(":memory:")
    try:
        reg.scan([("warm", root)])
        assert reg.db.execute("SELECT COUNT(*) FROM skills").fetchone()[0] == len(DATA["catalog"])
        start = perf_counter_ns()
        retrieval.route_structured(reg, None, {"task": "SQL indexes"}, limit=3)
        cold = (perf_counter_ns() - start) / 1e6
        return {"first_route_ms": cold, "groups": [
            measure(reg, split, lang, k) for split in ("dev", "held")
            for lang in ("it", "en") for k in (3, 5)]}
    finally:
        reg.close()


def test_benchmark():
    with tempfile.TemporaryDirectory() as directory:
        groups = benchmark(Path(directory))["groups"]
    for group in groups:
        assert any(row["ranked"] for row in group["rows"] if row["expected"])
        assert all(len(row["ranked"]) <= (3 if group["scope"] == "task" else 5)
                   for row in group["rows"])


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        print(json.dumps(benchmark(Path(directory))))
