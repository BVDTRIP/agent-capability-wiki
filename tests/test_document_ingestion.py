from pathlib import Path
import os

import pytest

from capwiki.config.paths import InstancePaths
from capwiki.core.engine import CapWikiEngine
from capwiki.obsidian.backup import create_backup, restore_backup


def make_document(tmp_path, folder, name, content):
    path = tmp_path / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_homonyms_and_legacy_files_are_preserved(tmp_path):
    engine = CapWikiEngine(InstancePaths.resolve(tmp_path / "instance"))
    first = make_document(tmp_path, "one", "notes.md", b"alpha")
    second = make_document(tmp_path, "two", "notes.md", b"beta")
    legacy = engine.paths.raw_dir / "notes.md"
    legacy.write_bytes(b"legacy raw")
    legacy_card = engine.paths.wiki_dir / "sources" / "notes.md"
    legacy_card.parent.mkdir()
    legacy_card.write_bytes(b"curated legacy card")
    a = engine.ingest_document(first)
    b = engine.ingest_document(second)
    assert legacy.read_bytes() == b"legacy raw"
    assert legacy_card.read_bytes() == b"curated legacy card"
    assert Path(a["raw_path"]).read_bytes() == b"alpha"
    assert Path(b["raw_path"]).read_bytes() == b"beta"
    assert a["source_id"] != b["source_id"]
    assert a["wiki_card"] != b["wiki_card"]


def test_reimport_deduplicates_content_without_losing_provenance(tmp_path):
    engine = CapWikiEngine(InstancePaths.resolve(tmp_path / "instance"))
    first = make_document(tmp_path, "one", "notes.md", b"same content")
    second = make_document(tmp_path, "two", "another.txt", b"same content")
    a = engine.ingest_document(first)
    b = engine.ingest_document(first)
    c = engine.ingest_document(second)
    assert a["source_id"] == b["source_id"] != c["source_id"]
    assert a["version"] == b["version"] == c["version"] == 1
    assert a["raw_path"] == b["raw_path"] == c["raw_path"]
    assert a["wiki_card"] == b["wiki_card"] != c["wiki_card"]
    assert engine.ingestion_status()["ready_versions"] == 2


def test_update_preserves_prior_version_and_manual_edits(tmp_path):
    engine = CapWikiEngine(InstancePaths.resolve(tmp_path / "instance"))
    source = make_document(tmp_path, "one", "notes.md", b"first")
    a = engine.ingest_document(source)
    card = Path(a["wiki_card"])
    card.write_bytes(b"manually curated notes")
    assert engine.ingest_document(source)["wiki_card"] == str(card)
    assert card.read_bytes() == b"manually curated notes"
    source.write_bytes(b"second")
    b = engine.ingest_document(source)
    assert a["source_id"] == b["source_id"]
    assert b["version"] == 2
    assert b["wiki_card"] != a["wiki_card"]
    assert Path(a["raw_path"]).read_bytes() == b"first"
    assert Path(b["raw_path"]).read_bytes() == b"second"
    assert card.read_bytes() == b"manually curated notes"
    assert engine.ingestion_status()["ready_versions"] == 2


def test_interrupted_ingestion_reconciles_from_raw_after_restart(tmp_path, monkeypatch):
    paths = InstancePaths.resolve(tmp_path / "instance")
    engine = CapWikiEngine(paths)
    source = make_document(tmp_path, "one", "notes.md", b"preserve after crash")
    original_link = os.link

    def fail_card_publish(src, dest, *args, **kwargs):
        if Path(dest).suffix == ".md":
            raise OSError("injected card publication failure")
        return original_link(src, dest, *args, **kwargs)

    monkeypatch.setattr(os, "link", fail_card_publish)
    with pytest.raises(OSError, match="injected"):
        engine.ingest_document(source)
    assert engine.ingestion_status()["pending_versions"] == 1
    source.unlink()
    monkeypatch.undo()
    restarted = CapWikiEngine(paths)
    assert restarted.reconcile_ingestion()["pending_versions"] == 0
    assert restarted.ingestion_status()["ready_versions"] == 1
    cards = list((paths.wiki_dir / "sources").glob("*.md"))
    assert len(cards) == 1
    assert "preserve after crash" in cards[0].read_text(encoding="utf-8")


def test_ingestion_manifest_survives_backup_restore(tmp_path):
    paths = InstancePaths.resolve(tmp_path / "instance")
    source = make_document(tmp_path, "one", "notes.md", b"persistent")
    a = CapWikiEngine(paths).ingest_document(source)
    restored = InstancePaths.resolve(tmp_path / "restored")
    restore_backup(create_backup(paths), restored.root)
    engine = CapWikiEngine(restored)
    b = engine.ingest_document(source)
    assert a["source_id"] == b["source_id"]
    assert a["version"] == b["version"] == 1
    assert Path(b["raw_path"]).is_relative_to(restored.root)
    assert Path(b["wiki_card"]).is_relative_to(restored.root)
    assert engine.ingestion_status()["ready_versions"] == 1


def test_pending_without_raw_is_reported_and_reimport_repairs(tmp_path, monkeypatch):
    paths = InstancePaths.resolve(tmp_path / "instance")
    engine = CapWikiEngine(paths)
    source = make_document(tmp_path, "one", "notes.md", b"retry raw")
    def fail_link(*args, **kwargs):
        raise OSError("raw write failure")
    monkeypatch.setattr(os, "link", fail_link)
    with pytest.raises(OSError, match="raw write failure"):
        engine.ingest_document(source)
    monkeypatch.undo()
    report = CapWikiEngine(paths).reconcile_ingestion()
    assert report["pending_versions"] == 1
    assert report["errors"][0]["error"] == "FileNotFoundError"
    result = engine.ingest_document(source)
    assert result["version"] == 1
    assert engine.ingestion_status()["pending_versions"] == 0


def test_concurrent_reimport_has_one_version_and_log_entry(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    paths = InstancePaths.resolve(tmp_path / "instance")
    source = make_document(tmp_path, "one", "notes.md", b"concurrent")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: CapWikiEngine(paths).ingest_document(source), range(4)))
    assert all(result == results[0] for result in results)
    assert CapWikiEngine(paths).ingestion_status()["ready_versions"] == 1
    assert (paths.wiki_dir / "log.md").read_text(encoding="utf-8").count("capwiki-ingest:") == 1


def test_pending_collision_and_second_interruption_are_idempotent(tmp_path, monkeypatch):
    import sqlite3
    paths = InstancePaths.resolve(tmp_path / "instance")
    engine = CapWikiEngine(paths)
    source = make_document(tmp_path, "one", "notes.md", b"collision")
    original_link = os.link
    def fail_card(src, dest, *args, **kwargs):
        if Path(dest).suffix == ".md":
            raise OSError("card failure")
        return original_link(src, dest, *args, **kwargs)
    monkeypatch.setattr(os, "link", fail_card)
    with pytest.raises(OSError, match="card failure"):
        engine.ingest_document(source)
    monkeypatch.undo()
    with sqlite3.connect(paths.data_dir / "document-ingestion.sqlite") as db:
        rel = db.execute("SELECT card_relpath FROM document_versions").fetchone()[0]
    foreign = paths.root / rel
    foreign.write_bytes(b"foreign card")
    original_open = Path.open
    def fail_log(path, *args, **kwargs):
        if path.name == "log.md" and args and args[0] == "a":
            raise OSError("log failure")
        return original_open(path, *args, **kwargs)
    monkeypatch.setattr(Path, "open", fail_log)
    report = engine.reconcile_ingestion()
    assert report["pending_versions"] == 1
    monkeypatch.undo()
    assert engine.reconcile_ingestion()["pending_versions"] == 0
    assert foreign.read_bytes() == b"foreign card"
    assert len(list(foreign.parent.glob("*.md"))) == 2
