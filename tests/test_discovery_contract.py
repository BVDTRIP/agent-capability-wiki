import re
from unittest.mock import Mock

import pytest

from capwiki.core import retrieval
from capwiki.mcp import server


def test_same_name():
    a = {"canonical_id": "skill::a/x", "name": "x"}
    b = {"canonical_id": "skill::b/x", "name": "x"}
    assert server.group_candidates([[a], [a, b]], [1, 1]) == [[a], [b]]


def test_repeat_id():
    a = {"canonical_id": "skill::a/x", "name": "x"}
    assert server.group_candidates([[a], [a]], [1, 1]) == [[a], []]


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    def resolve(names):
        name = "b" if names[0] == "alias" else names[0]
        match = dict(name=name, key=name, identity=name, source="test", canonical_id=name, path=name)
        return [dict(requested=names[0], matches=[match], status="FOUND")]

    reg_mock = Mock(resolve=Mock(side_effect=resolve))
    monkeypatch.setattr(server, "VAULT", tmp_path)
    for attr in ("ensure_fresh_inventory", "_safe_log_usage"):
        monkeypatch.setattr(server, attr, Mock())
    monkeypatch.setattr(server, "Registry", Mock(return_value=reg_mock))
    monkeypatch.setattr(server, "open_inventory", Mock(return_value=reg_mock))
    monkeypatch.setattr(server, "load_codex_catalog", lambda _: {"client": "codex"})
    monkeypatch.setattr(server, "recall_memory_skills", Mock(return_value=[]))
    monkeypatch.setattr(retrieval, "knowledge", Mock(return_value=({}, [])))
    monkeypatch.setattr(retrieval, "recommendations", Mock(return_value=[]))


def test_batch_constraints(isolated):
    server.recall_memory_skills.return_value = [dict(name="b", canonical_id="b")]
    opts = dict(requested=["a", "b"], excluded=["alias"], limit=1, client="codex")
    single = server.search_skills(query="python", **opts)
    batch = server.search_skills(queries=[{"query": " "}, {"query": "python"}], **opts)
    for result in (single, batch):
        run = result.structured_content["run"]
        assert {it["name"]: it["status"] for it in run["items"]} == {"a": "FOUND", "b": "CONFLICT"}
        assert "workflow" not in run
        assert "CONFLICT" in result.content[0].text
        markdown_ids = re.findall(r"\(`([^`]+)`", result.content[0].text)
        assert markdown_ids == [it["canonicalId"] or it["name"] for it in run["items"]] == ["a", "b"]
        assert all(call.args[0] != "b" for call in server._safe_log_usage.call_args_list)


def test_backend_error(isolated, monkeypatch):
    monkeypatch.setattr(server, "route_structured", Mock(side_effect=RuntimeError("offline")))
    with pytest.raises(RuntimeError, match="offline"):
        server.search_skills(queries=[{"query": "python"}], client="codex")


def test_plan_variants(isolated, monkeypatch):
    workflow = {"pattern": "pair", "ordered_steps": [{"role": "first", "skill_name": "x"}]}
    recs = [dict(name="x", canonical_id=f"skill::{src}/x") for src in ("one", "two")]
    monkeypatch.setattr(
        server,
        "route_structured",
        Mock(return_value=dict(recommendations=recs, workflow=workflow)),
    )
    result = server.search_skills(queries=[{"query": "python"}], scope="plan", client="codex")
    run = result.structured_content["run"]
    assert run["workflow"]["pattern"] == "pair"
    assert [it["canonicalId"] for it in run["items"]] == [rec["canonical_id"] for rec in recs]
    for rec in recs:
        assert rec["canonical_id"] in result.content[0].text


def test_backend_limit(isolated, monkeypatch):
    def route(reg, wiki, payload, *, limit, client_catalog, dedup=False, wiki_index=None):
        recs = [dict(name="x", canonical_id=cid) for cid in ("a", "b")]
        return dict(recommendations=recs[:limit])

    monkeypatch.setattr(server, "route_structured", route)
    result = server.search_skills(queries=[{"query": "one"}, {"query": "two"}], limit=1, client="codex")
    groups = result.structured_content["run"]["groups"]
    assert [[i["canonicalId"] for i in g["items"]] for g in groups] == [["a"], ["b"]]


@pytest.mark.parametrize("status", ["CONFLICT", "NOT_FOUND"])
def test_no_success(isolated, monkeypatch, status):
    raw = dict(requested=[dict(requested="x", status=status)])
    monkeypatch.setattr(server, "route_structured", Mock(return_value=raw))
    for opts in (dict(query="test"), dict(queries=[{"query": "test"}])):
        result = server.search_skills(client="codex", requested=["x"], **opts)
        assert result.structured_content["run"]["state"] != "found"


def test_memory_variant(isolated):
    reg = Mock()
    reg.resolve.return_value = [dict(matches=[dict(name="x", canonical_id="skill::one/x")])]
    blocked = server._memory_exclusions(reg, ["skill::one/x"])
    items = [dict(name="x", canonical_id=f"skill::{src}/x") for src in ("one", "two")]
    assert server._allowed_memory(items, blocked) == items[1:]


@pytest.mark.parametrize("opts", [{"query": "python"}, {"queries": [{"query": "python"}]}])
@pytest.mark.parametrize("excluded", [["alias"], ["skill::one/x"], []])
def test_name_only_recall(isolated, monkeypatch, opts, excluded):
    match = dict(name="x", source="one", canonical_id="skill::one/x")
    server.open_inventory.return_value.resolve.return_value = [dict(matches=[match])]
    server.open_inventory.return_value.resolve.side_effect = None
    server.recall_memory_skills.return_value = [dict(name="x", tier="MEM", reason="recent")]
    recs = ([match] if not excluded else []) + [dict(name="y", canonical_id="skill::two/y")]
    monkeypatch.setattr(server, "route_structured", Mock(return_value=dict(recommendations=recs)))
    result = server.search_skills(client="codex", limit=2, excluded=excluded, **opts)
    items = result.structured_content["run"]["items"]
    assert [it["name"] for it in items] == (["y"] if excluded else ["x", "y"])


def test_ambiguous_recall(isolated, monkeypatch):
    variants = [dict(name="x", source=source) for source in ("one", "two")]
    server.open_inventory.return_value.resolve.side_effect = None
    server.open_inventory.return_value.resolve.return_value = [dict(matches=variants)]
    server.recall_memory_skills.return_value = [dict(name="x", tier="MEM", reason="recent")]
    recs = [dict(name="x", canonical_id="skill::two/x")]
    monkeypatch.setattr(server, "route_structured", Mock(return_value=dict(recommendations=recs)))
    result = server.search_skills(query="python", client="codex", excluded=["skill::one/x"])
    assert [it["canonicalId"] for it in result.structured_content["run"]["items"]] == ["skill::two/x"]


def test_unqualified_memory_hint(isolated, monkeypatch):
    reg = server.open_inventory.return_value
    reg.resolve.side_effect = None
    reg.resolve.return_value = [
        dict(matches=[dict(name="x", source="one"), dict(name="x", source="two")])
    ]
    server.recall_memory_skills.return_value = [dict(name="x", tier="MEM", reason="recent")]
    route = Mock(return_value=dict(recommendations=[]))
    monkeypatch.setattr(server, "route_structured", route)
    items = server.search_skills(query="python", client="codex").structured_content["run"]["items"]
    assert [(it["name"], it["canonicalId"]) for it in items] == [("x", "")]
    route.return_value = dict(
        recommendations=[
            dict(
                name="x",
                canonical_id="skill::one/x",
                kind="skill",
                resolution={"status": "FOUND", "matches": [{"digest": "a" * 64}]},
            )
        ]
    )
    result = server.search_skills(query="python", client="codex")
    (item,) = result.structured_content["run"]["items"]
    # Public invariant: ambiguous possible_ids from Registry must NOT be attributed to a router variant.
    assert item["canonicalId"] == "skill::one/x"
    assert "canonicalSource" not in item
    assert (item["provenance"], item["state"]) == ("CORE", "candidate")
    route.return_value["recommendations"].append(dict(name="x", canonical_id="skill::two/x"))
    items = server.search_skills(query="python", client="codex").structured_content["run"]["items"]
    assert [it["canonicalId"] for it in items] == ["skill::one/x", "skill::two/x"]


def test_no_cross_group_promotion():
    hint = dict(name="x", source="memory")
    rec = dict(name="x", source="router", canonical_id="skill::one/x")
    groups = server.group_candidates([[hint], [rec]], [1, 1])
    assert groups == [[], [rec]]


def test_shadow_default_keeps_single_and_batch_legacy_result(isolated, monkeypatch):
    from copy import deepcopy

    raw = dict(recommendations=[dict(name="router", canonical_id="skill::one/router")])
    monkeypatch.setattr(server, "route_structured", Mock(return_value=deepcopy(raw)))
    preview = Mock(
        return_value={
            "scores": [{"canonical_id": "skill::mem/extra", "memory_score": 0.9}],
            "candidates": [{"name": "extra", "canonical_id": "skill::mem/extra"}],
        }
    )
    monkeypatch.setattr(server, "_adaptive_preview", preview)
    writer = Mock()
    monkeypatch.setattr(server, "_write_adaptive_shadow", writer)

    def stable(result):
        sc = deepcopy(result.structured_content)
        sc["run"].pop("id", None)
        sc["run"].pop("latencyMs", None)
        return sc

    for opts in (dict(query="python asyncio"), dict(queries=[dict(query="python asyncio")])):
        monkeypatch.setenv("ACW_MEMORY_MODE", "legacy")
        base = stable(server.search_skills(client="codex", **opts))
        monkeypatch.delenv("ACW_MEMORY_MODE")
        assert server._memory_mode() == "shadow"
        shadow = stable(server.search_skills(client="codex", **opts))
        assert shadow == base
        assert all(it["name"] != "extra" for it in shadow["run"]["items"])
    assert preview.call_count == 2
    assert writer.call_count == 2


def test_shadow_failure_never_changes_legacy(isolated, monkeypatch):
    monkeypatch.delenv("ACW_MEMORY_MODE", raising=False)
    monkeypatch.setattr(server, "_adaptive_preview", Mock(side_effect=RuntimeError("boom")))
    result = server.search_skills(query="python", client="codex")
    assert result.structured_content["run"]["state"] == "empty"


def test_shadow_telemetry_disabled_has_no_file(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "VAULT", tmp_path)
    monkeypatch.setenv("CAPABILITY_WIKI_NO_TELEMETRY", "1")
    server._write_adaptive_shadow("secret task", "secret context", {"scores": [], "candidates": []}, [])
    assert not (tmp_path / "output" / "adaptive-memory-shadow.jsonl").exists()
    monkeypatch.delenv("CAPABILITY_WIKI_NO_TELEMETRY")
    server._write_adaptive_shadow("secret task", "secret context", {"scores": [], "candidates": []}, [])
    log = (tmp_path / "output" / "adaptive-memory-shadow.jsonl").read_text(encoding="utf-8")
    assert "secret task" not in log and "secret context" not in log
    assert "query_hash" in log


def test_protected_merge_reserves_all_router_slots_before_memory():
    from capwiki.mcp.activity_presenter import protected_memory_merge

    def router(name, **extra):
        return dict(name=name, canonical_id="skill::r/" + name, source="router", **extra)

    a, b, c, d, e = map(router, ["a", "b", "c", "d", "e"])
    explicit = router("missing", status="NOT_FOUND")
    base = [[explicit, a, b], [c, d, e]]
    mem = [
        [dict(c), dict(name="missing", canonical_id="skill::m/missing"), dict(name="new", canonical_id="skill::m/new")],
        [dict(a), dict(name="new", canonical_id="skill::m/new"), dict(name="other", canonical_id="skill::m/other")],
    ]
    result = protected_memory_merge(base, mem, [1, 1])
    assert [g[: len(baseline)] for g, baseline in zip(result, base)] == base
    assert [i["name"] for i in result[0]] == ["missing", "a", "b", "new"]
    assert [i["name"] for i in result[1]] == ["c", "d", "e", "other"]
    assert all(g[-1]["source"] == "memory" and g[-1]["tier"] == "MEM" for g in result)


def test_protected_memory_additive_cap_and_router_homonym():
    from capwiki.mcp.activity_presenter import protected_memory_merge

    base = [
        [
            dict(name="a", canonical_id="skill::r/a", source="router"),
            dict(name="b", canonical_id="skill::r/b", source="router"),
            dict(name="c", canonical_id="skill::r/c", source="router"),
        ]
    ]
    mem = [
        [
            dict(name="a", canonical_id="skill::m/a"),
            dict(name="x", canonical_id="skill::m/x"),
            dict(name="y", canonical_id="skill::m/y"),
        ]
    ]
    result = protected_memory_merge(base, mem, [2])
    assert result[0][:3] == base[0]
    assert [r["name"] for r in result[0][3:]] == ["x", "y"]


def test_shadow_records_protected_projection_not_legacy_displacement(isolated, monkeypatch):
    raw = dict(recommendations=[dict(name=n, canonical_id="skill::r/" + n) for n in ("a", "b", "c")])
    monkeypatch.setattr(server, "route_structured", Mock(return_value=raw))
    server.recall_memory_skills.return_value = [dict(name="old", canonical_id="skill::m/old", tier="MEM")]
    monkeypatch.setattr(
        server,
        "_adaptive_preview",
        Mock(
            return_value={
                "scores": [],
                "candidates": [dict(name="new", canonical_id="skill::m/new", memory_score=0.9)],
            }
        ),
    )
    writer = Mock()
    monkeypatch.setattr(server, "_write_adaptive_shadow", writer)
    monkeypatch.delenv("ACW_MEMORY_MODE", raising=False)
    result = server.search_skills(query="python", client="codex", limit=3)
    assert [i["name"] for i in result.structured_content["run"]["items"]] == ["old", "a", "b"]
    preview = writer.call_args.args[2]
    assert preview["router_only_ids"] == ["skill::r/a", "skill::r/b", "skill::r/c"]
    assert preview["projected_ids"] == ["skill::r/a", "skill::r/b", "skill::r/c", "skill::m/new"]
    assert preview["router_projection_preserved"] is True


def test_adaptive_branch_is_only_explicit_fixture_simulation(isolated, monkeypatch):
    raw = dict(recommendations=[dict(name=n, canonical_id="skill::r/" + n) for n in ("a", "b", "c")])
    monkeypatch.setattr(server, "route_structured", Mock(return_value=raw))
    monkeypatch.setattr(
        server,
        "_adaptive_preview",
        Mock(
            return_value={
                "scores": [],
                "candidates": [dict(name="new", canonical_id="skill::m/new", memory_score=0.9)],
            }
        ),
    )
    monkeypatch.setenv("ACW_MEMORY_MODE", "adaptive")
    result = server.search_skills(query="python", client="codex", limit=3)
    assert [i["name"] for i in result.structured_content["run"]["items"]] == ["a", "b", "c", "new"]
