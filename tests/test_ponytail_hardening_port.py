"""Regression tests for P0/P1/P2 hardening ported from operational CapWiki."""
from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import patch

from capwiki.core.context_reranker import build_semantic_profile, classify_task_context, score_candidate
from capwiki.core.phase0_batch import prune_removed_cards
from capwiki.core.resource_safety import safe_read_resource
from capwiki.core.subrouter_index import load_subrouters
from capwiki.core.unified_store import _atomic_replace_windows_safe


def test_atomic_replace_preserves_sqlite_wal_consistency_with_active_reader(tmp_path: Path):
    dst = tmp_path / "capwiki.sqlite"
    src = tmp_path / "new.sqlite"

    c_dst = sqlite3.connect(str(dst))
    c_dst.execute("PRAGMA journal_mode=WAL")
    c_dst.execute("CREATE TABLE t (v TEXT)")
    c_dst.execute("INSERT INTO t VALUES ('old')")
    c_dst.commit()

    reader = sqlite3.connect(str(dst))
    assert reader.execute("SELECT v FROM t").fetchall() == [("old",)]

    c_src = sqlite3.connect(str(src))
    c_src.execute("CREATE TABLE t (v TEXT)")
    c_src.execute("INSERT INTO t VALUES ('new')")
    c_src.commit()
    c_src.close()

    try:
        _atomic_replace_windows_safe(src, dst)
        verify = sqlite3.connect(str(dst))
        try:
            assert verify.execute("SELECT v FROM t").fetchall() == [("new",)]
        finally:
            verify.close()
    finally:
        reader.close()
        c_dst.close()


def test_safe_read_resource_blocks_nul_byte_past_8192(tmp_path: Path):
    refs = tmp_path / "references"
    refs.mkdir()
    f = refs / "sneaky.txt"
    f.write_bytes(b"a" * 9000 + b"\x00" + b"tail")
    res = safe_read_resource(tmp_path, "references/sneaky.txt", max_bytes=32768)
    assert not res.ok
    assert res.is_binary


def test_prune_removed_cards_avoids_overwriting_same_day_archive(tmp_path: Path):
    entities = tmp_path / "wiki" / "entities"
    entities.mkdir(parents=True)
    archive = tmp_path / "backups" / "reconcile-removed" / "2026-12-29"

    card = entities / "ghost.md"
    card.write_text("v1", encoding="utf-8")
    with patch("capwiki.core.phase0_batch.find_ghost_removed_cards", return_value=[card]):
        r1 = prune_removed_cards(tmp_path, archive_dir=archive)

    card.write_text("v2", encoding="utf-8")
    with patch("capwiki.core.phase0_batch.find_ghost_removed_cards", return_value=[card]):
        r2 = prune_removed_cards(tmp_path, archive_dir=archive)

    p1 = Path(r1["archived_paths"][0])
    p2 = Path(r2["archived_paths"][0])
    assert p1 != p2
    assert p1.read_text(encoding="utf-8") == "v1"
    assert p2.read_text(encoding="utf-8") == "v2"


def test_load_subrouters_handles_null_subrouters_without_type_error(tmp_path: Path):
    p = tmp_path / "subrouters.json"
    p.write_text('{"version": 1, "subrouters": null}', encoding="utf-8")
    assert load_subrouters(p, {}) == []


def test_slug_boundary_does_not_false_boost_substring_or_unicode():
    profile = build_semantic_profile("plan", "General planning helper")
    item = {"name": "plan", "score": 0.0, "semantic_profile": profile}
    ctx_sub = classify_task_context("planet", "")
    ctx_uni = classify_task_context("planéta", "")
    ctx_exact = classify_task_context("create a plan", "")
    s_sub, _, _ = score_candidate(ctx_sub, item)
    s_uni, _, _ = score_candidate(ctx_uni, item)
    s_exact, _, _ = score_candidate(ctx_exact, item)
    assert s_exact >= s_sub + 9.0
    assert s_exact >= s_uni + 9.0
