from pathlib import Path

from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot
from capwiki.core.engine import CapWikiEngine


def setup_engine(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    skill = root / "SKILL.md"
    skill.write_text("---\nname: audit\ndescription: unique audit task\n---\n", encoding="utf-8")
    engine = CapWikiEngine(InstancePaths.resolve(tmp_path / "instance"),
                           config=CapWikiConfig(sources=[SourceRoot(name="local", path=str(root))]))
    return engine, root, skill


def test_preexisting_and_curated_cards_survive(tmp_path):
    engine, _, skill = setup_engine(tmp_path)
    cards = engine.paths.capabilities_dir
    imported = cards / "imported.md"
    imported.write_bytes(b"imported knowledge")
    collision = cards / "audit.md"
    collision.write_bytes(b"manual notes")
    engine.scan_and_sync()
    assert imported.read_bytes() == b"imported knowledge"
    assert collision.read_bytes() == b"manual notes"
    skill.unlink()
    engine.scan_and_sync()
    assert imported.read_bytes() == b"imported knowledge"
    assert collision.read_bytes() == b"manual notes"


def test_generated_card_survives_source_outage(tmp_path):
    engine, root, _ = setup_engine(tmp_path)
    engine.scan_and_sync()
    card = engine.paths.capabilities_dir / "audit.md"
    before = card.read_bytes()
    root.rename(tmp_path / "offline")
    engine.scan_and_sync()
    assert card.read_bytes() == before
    assert engine.search("unique audit")["items"]


def test_user_edits_to_generated_card_are_not_overwritten(tmp_path):
    engine, _, skill = setup_engine(tmp_path)
    engine.scan_and_sync()
    card = engine.paths.capabilities_dir / "audit.md"
    card.write_bytes(card.read_bytes() + b"\nCurated notes\n")
    before = card.read_bytes()
    skill.write_text("---\nname: audit\ndescription: changed\n---\n", encoding="utf-8")
    engine.scan_and_sync()
    assert card.read_bytes() == before


def test_unreadable_skill_preserves_last_snapshot(tmp_path, monkeypatch):
    engine, _, skill = setup_engine(tmp_path)
    engine.scan_and_sync()
    before = (engine.paths.capabilities_dir / "audit.md").read_bytes()
    original = Path.read_bytes

    def denied(path):
        if path == skill:
            raise PermissionError("fixture access denied")
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", denied)
    report = engine.scan_and_sync()
    assert report["scan_complete"] is False
    assert (engine.paths.capabilities_dir / "audit.md").read_bytes() == before
    assert engine.search("unique audit")["items"]


def test_cli_incomplete_scan_reports_failure(tmp_path, capsys):
    from capwiki.cli.main import main

    engine, root, _ = setup_engine(tmp_path)
    engine.config.save(engine.paths.config_file)
    engine.scan_and_sync()
    root.rename(tmp_path / "offline")
    result = main(["--instance", str(engine.paths.root), "scan"])
    assert result != 0
    assert '"scan_complete": false' in capsys.readouterr().out
    assert engine.search("unique audit")["items"]


def test_dashboard_incomplete_scan_reports_failure(tmp_path):
    from starlette.testclient import TestClient
    from capwiki.ui_server.app import create_app

    engine, root, _ = setup_engine(tmp_path)
    engine.config.save(engine.paths.config_file)
    engine.scan_and_sync()
    root.rename(tmp_path / "offline")
    app, token = create_app(engine.paths)
    response = TestClient(app).post("/api/sync", headers={"X-CapWiki-Token": token})
    assert response.status_code == 503
    assert response.json()["scan_complete"] is False
    assert engine.search("unique audit")["items"]
