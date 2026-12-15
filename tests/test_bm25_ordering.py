import pytest
from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot
from capwiki.core.engine import CapWikiEngine


@pytest.mark.parametrize("best_last", [False, True])
def test_top_bm25_candidate_is_not_discarded_by_scan_order(tmp_path, best_last):
    sources = []
    for i in range(60):
        root = tmp_path / f"source-{i:02d}"
        root.mkdir()
        (root / "SKILL.md").write_text(
            f"---\nname: generic-{i:02d}\ndescription: needle unrelated background\n---\n", encoding="utf-8")
        sources.append(SourceRoot(name=f"weak-{i}", path=str(root)))
    best = tmp_path / "exact"
    best.mkdir()
    (best / "SKILL.md").write_text("---\nname: needle\ndescription: needle needle needle precise\n---\n", encoding="utf-8")
    sources.insert(len(sources) if best_last else 0, SourceRoot(name="best", path=str(best)))
    engine = CapWikiEngine(InstancePaths.resolve(tmp_path / "instance"), config=CapWikiConfig(sources=sources))
    assert engine.scan_and_sync()["skills_indexed"] == 61
    results = engine.search("needle", top_k=3)["items"]
    assert results[0]["name"] == "needle"
    assert results[0]["score"] > results[1]["score"]
    # Original router recognizes a bare exact name as an explicit request.
    # Exercise BM25 itself as well, without implicit explicit-name promotion.
    ranked = engine.search("needle", requested=[], top_k=3)["items"]
    assert ranked[0]["name"] == "needle"
    assert ranked[0]["score"] > ranked[1]["score"]
