"""Tests for the advisory sub-router index and family context."""
from __future__ import annotations

import json

from capwiki.core.subrouter_index import family_context_for_skill, load_subrouters, suggest_subrouters


def test_load_requires_canonical_ids_and_present_revisions(tmp_path):
    path = tmp_path / "subrouters.json"
    path.write_text(json.dumps({"version": 1, "subrouters": [{"id": "video", "parent_id": "skill::router/video", "parent_revision": "a" * 64, "children": [{"canonical_id": "skill::video/edit", "source_revision": "b" * 64, "triggers": ["edit video"], "purpose": "video editing"}, {"canonical_id": "skill::missing", "source_revision": "c" * 64, "triggers": ["edit video"], "purpose": "video editing"}]}]}), encoding="utf-8")
    result = load_subrouters(path, {"skill::router/video": {"digest": "a" * 64}, "skill::video/edit": {"digest": "b" * 64}})
    assert [item["id"] for item in result] == ["video"]
    assert [child["canonical_id"] for child in result[0]["children"]] == ["skill::video/edit"]


def test_unique_match_is_advisory_only(tmp_path):
    path = tmp_path / "subrouters.json"
    path.write_text(json.dumps({"version": 1, "subrouters": [{"id": "video", "parent_id": "skill::router/video", "parent_revision": "a" * 64, "children": [{"canonical_id": "skill::video/edit", "source_revision": "b" * 64, "triggers": ["editing video timeline"], "purpose": "edit video timeline"}]}]}), encoding="utf-8")
    valid = {"skill::router/video": {"digest": "a" * 64}, "skill::video/edit": {"digest": "b" * 64}}
    result = suggest_subrouters(path, valid, "edit video timeline")
    assert result[0]["child"]["canonical_id"] == "skill::video/edit"
    assert result[0]["advisory_only"] is True


def test_family_context_for_skill_returns_hub_and_companions(tmp_path):
    path = tmp_path / "subrouters.json"
    path.write_text(json.dumps({"version": 1, "subrouters": [{"id": "plugin:video", "parent_id": "skill::video/hub", "parent_revision": "a" * 64, "children": [{"canonical_id": "skill::video/edit", "source_revision": "b" * 64, "triggers": ["edit video"], "purpose": "edit"}, {"canonical_id": "skill::video/color", "source_revision": "c" * 64, "triggers": ["color grade"], "purpose": "color"}]}]}), encoding="utf-8")
    valid = {"skill::video/hub": {"digest": "a" * 64}, "skill::video/edit": {"digest": "b" * 64}, "skill::video/color": {"digest": "c" * 64}}
    ctx = family_context_for_skill(path, valid, "skill::video/edit")
    assert len(ctx) == 1
    assert ctx[0]["role"] == "child"
    assert ctx[0]["parent_id"] == "skill::video/hub"
    assert [c["canonical_id"] for c in ctx[0]["companions"]] == ["skill::video/color"]
