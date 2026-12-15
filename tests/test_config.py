from pathlib import Path
from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot


def test_instance_paths_env_override(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "my-instance"
    monkeypatch.setenv("CAPWIKI_INSTANCE", str(target))
    paths = InstancePaths.resolve()
    assert paths.root == target.resolve()
    assert paths.inventory_db == target.resolve() / "data" / "inventory.sqlite"
    assert paths.retrieval_db == target.resolve() / "data" / "retrieval.sqlite"
    assert paths.usage_log == target.resolve() / "memory" / "feedback-usage.jsonl"
    assert paths.wiki_dir == target.resolve() / "wiki"
    paths.ensure_dirs()
    assert paths.data_dir.is_dir()
    assert paths.memory_dir.is_dir()
    assert paths.wiki_dir.is_dir()
    assert paths.backups_dir.is_dir()


def test_capwiki_config_roundtrip(tmp_path: Path) -> None:
    cfg = CapWikiConfig(
        language="en",
        sources=[SourceRoot(name="local", path=str(tmp_path / "skills"), tier="hot")],
        exclusions=["**/node_modules/**"],
    )
    assert cfg.semantic.provider == "lexical_only"
    assert cfg.language == "en"
    assert len(cfg.sources) == 1
