import json

from capwiki.cli.main import main
from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot
from capwiki.core.engine import CapWikiEngine


def test_query_library_preserves_original_scores_and_catalog_boundaries(tmp_path, capsys):
    skill_root = tmp_path / "resources"
    skill = skill_root / "wetland" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text(
        "---\nname: wetland\ndescription: Wetland map\n---\n# Workflow\nRead a synthetic graph.",
        encoding="utf-8",
    )
    outside = tmp_path / "outside" / "SKILL.md"
    outside.parent.mkdir()
    outside.write_text("---\nname: private-wetland\ndescription: Private sentinel\n---\n", encoding="utf-8")
    index = tmp_path / "INDEX.md"
    index.write_text(
        f"| wetland | {skill} | water | wetland map |\n"
        f"| private-wetland | {outside} | wetland | wetland map |\n",
        encoding="utf-8",
    )
    awesome = tmp_path / "AWESOME_INDEX.md"
    awesome.write_text("| wetland-atlas | remote-reference | water | wetland map |\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "instance")
    config = CapWikiConfig(sources=[
        SourceRoot(name="sample", path=str(skill_root)),
        SourceRoot(name="cold_index", path=str(index), tier="catalog"),
        SourceRoot(name="awesome_index", path=str(awesome), tier="catalog"),
    ])
    config.save(paths.config_file)
    assert CapWikiEngine(paths).scan_and_sync()["scan_complete"]
    capsys.readouterr()
    assert main(["--instance", str(paths.root), "query-library", "wetland", "--json", "--carbon"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [(item["name"], item["score"]) for item in data["tier1_local"]] == [("wetland", 7.6)]
    assert [item["name"] for item in data["tier2_awesome"]] == ["wetland-atlas"]
    assert data["tier2_awesome"][0]["path"] == ""
    assert data["carbon_rerank"]["status"] == "unavailable"
    config.sources[1].enabled = False
    config.save(paths.config_file)
    assert main(["--instance", str(paths.root), "query-library", "wetland", "--json"]) == 0
    assert not json.loads(capsys.readouterr().out)["tier1_local"]

    replacement = tmp_path / "replacement.md"
    replacement.write_text("| pond-guide | remote-reference | water | pond |\n", encoding="utf-8")
    config.sources[2].path = str(replacement)
    config.save(paths.config_file)
    assert main(["--instance", str(paths.root), "query-library", "wetland", "--json"]) == 0
    assert not json.loads(capsys.readouterr().out)["tier2_awesome"]
