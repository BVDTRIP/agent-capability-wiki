import asyncio
import json
import os
import time

from capwiki.core import inventory, router as router_mod
from capwiki.core.client_adapters import SUPPORTED_CLIENTS
from capwiki.core.client_inventory import load_claude_code_catalog, load_opencode_catalog
from capwiki.core.feedback import ALLOWED_CLIENTS, list_stage
from capwiki.core.registry import Registry, SOURCE_PRIORITY
from capwiki.core.retrieval import (
    DEFAULT_WORKFLOWS_PATH,
    _match_tier,
    load_workflows,
    route_structured,
    suggest_workflow,
)
from capwiki.core.subrouter_builder import _NS_PRIORITY
from capwiki.core.wiki_index import WikiIndex
from capwiki.mcp import server as mcp_server


def test_supported_clients_and_default_client_normalization(monkeypatch):
    assert SUPPORTED_CLIENTS == {
        "antigravity",
        "codex",
        "opencode",
        "claude-code",
        "locally-uncensored",
    }
    monkeypatch.delenv("ACW_CLIENT", raising=False)
    assert mcp_server._default_client(None) == "generic"
    assert mcp_server._default_client("antigravity") == "antigravity"
    assert mcp_server._default_client("codex") == "codex"
    assert mcp_server._default_client("opencode") == "opencode"
    assert mcp_server._default_client("claude-code") == "claude-code"
    assert mcp_server._default_client("claude_code") == "claude-code"
    assert mcp_server._default_client("CLAUDE_CODE") == "claude-code"
    assert mcp_server._default_client("locally-uncensored") == "locally-uncensored"
    assert mcp_server._default_client("unknown-client") == "generic"


def test_inventory_other_runtimes_helper_and_claude_root():
    root_labels = [label for label, _ in inventory.ROOTS]
    assert "claude_code_warm" in root_labels

    other_labels = [label for label, _ in inventory.OTHER_RUNTIME_ROOTS]
    assert "codex_warm" in other_labels
    assert "opencode_warm" in other_labels
    assert "claude_code_warm" in other_labels
    assert "plugin_cache" in other_labels

    assert inventory.should_include_other_runtimes("codex") is True
    assert inventory.should_include_other_runtimes("opencode") is True
    assert inventory.should_include_other_runtimes("claude-code") is True
    assert inventory.should_include_other_runtimes("claude_code") is True
    assert inventory.should_include_other_runtimes("locally-uncensored") is True
    assert inventory.should_include_other_runtimes("antigravity") is False
    assert inventory.should_include_other_runtimes(None) is False
    assert inventory.should_include_other_runtimes("unknown") is False


def test_load_opencode_catalog_missing_valid_and_corrupt(tmp_path):
    missing = load_opencode_catalog(tmp_path / "absent", cli_names=())
    assert missing["status"] == "MISSING"
    assert missing["client"] == "opencode"
    assert set(missing.keys()) == {
        "status", "client", "plugins", "mcp_servers", "cli", "agents", "workflows", "manifests"
    }

    cfg_dir = tmp_path / "opencode"
    (cfg_dir / "agents").mkdir(parents=True)
    (cfg_dir / "commands").mkdir(parents=True)
    (cfg_dir / "workflows").mkdir(parents=True)
    (cfg_dir / "plugins" / "demo-plugin").mkdir(parents=True)
    (cfg_dir / "agents" / "architect.md").write_text("# Architect", encoding="utf-8")
    (cfg_dir / "commands" / "ship.md").write_text("# Ship", encoding="utf-8")
    (cfg_dir / "workflows" / "audit.md").write_text("# Audit", encoding="utf-8")
    (cfg_dir / "plugins" / "demo-plugin" / "plugin.json").write_text('{"name":"demo"}', encoding="utf-8")
    (cfg_dir / "opencode.json").write_text(
        json.dumps({
            "mcp": {
                "capwiki": {"enabled": True},
                "disabled-srv": {"enabled": False},
                "plain-srv": {"command": "node"},
            }
        }),
        encoding="utf-8",
    )

    valid = load_opencode_catalog(cfg_dir, cli_names=())
    assert valid["status"] == "CONFIGURED"
    assert valid["client"] == "opencode"
    assert valid["mcp_servers"] == {
        "capwiki": "ENABLED",
        "disabled-srv": "DISABLED",
        "plain-srv": "CONFIGURED",
    }
    assert valid["agents"] == {"architect": "INSTALLED"}
    assert valid["workflows"] == {"ship": "INSTALLED", "audit": "INSTALLED"}
    assert valid["manifests"] == {"demo-plugin": "INSTALLED"}
    assert valid["plugins"] == {"demo-plugin": "INSTALLED"}

    corrupt_dir = tmp_path / "opencode_corrupt"
    corrupt_dir.mkdir()
    (corrupt_dir / "opencode.json").write_text("{not valid json", encoding="utf-8")
    corrupt = load_opencode_catalog(corrupt_dir, cli_names=())
    assert corrupt["status"] == "UNREADABLE"
    assert corrupt["client"] == "opencode"


def test_load_claude_code_catalog_missing_valid_and_corrupt(tmp_path):
    missing = load_claude_code_catalog(tmp_path / "absent", cli_names=())
    assert missing["status"] == "MISSING"
    assert missing["client"] == "claude-code"
    assert set(missing.keys()) == {
        "status", "client", "plugins", "mcp_servers", "cli", "agents", "workflows", "manifests"
    }

    cfg_dir = tmp_path / "claude"
    (cfg_dir / "agents").mkdir(parents=True)
    (cfg_dir / "commands").mkdir(parents=True)
    (cfg_dir / "plugins" / "cc-plug" / ".claude-plugin").mkdir(parents=True)
    (cfg_dir / "agents" / "reviewer.md").write_text("# Reviewer", encoding="utf-8")
    (cfg_dir / "commands" / "release.md").write_text("# Release", encoding="utf-8")
    (cfg_dir / "plugins" / "cc-plug" / ".claude-plugin" / "plugin.json").write_text(
        '{"name":"cc-plug"}', encoding="utf-8"
    )
    (cfg_dir / "settings.json").write_text(
        json.dumps({"mcpServers": {"github": {"disabled": True}}}),
        encoding="utf-8",
    )
    (cfg_dir / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"capwiki": {"command": "python"}}}),
        encoding="utf-8",
    )

    valid = load_claude_code_catalog(cfg_dir, cli_names=())
    assert valid["status"] == "CONFIGURED"
    assert valid["client"] == "claude-code"
    assert valid["mcp_servers"] == {"github": "DISABLED", "capwiki": "CONFIGURED"}
    assert valid["agents"] == {"reviewer": "INSTALLED"}
    assert valid["workflows"] == {"release": "INSTALLED"}
    assert valid["manifests"] == {"cc-plug": "INSTALLED"}
    assert valid["plugins"]["cc-plug"] == "INSTALLED"

    corrupt_dir = tmp_path / "claude_corrupt"
    corrupt_dir.mkdir()
    (corrupt_dir / "settings.json").write_text("[broken", encoding="utf-8")
    corrupt = load_claude_code_catalog(corrupt_dir, cli_names=())
    assert corrupt["status"] == "UNREADABLE"
    assert corrupt["client"] == "claude-code"


def test_load_client_catalog_dispatches_opencode_and_claude_code(monkeypatch):
    sentinel_oc = {"status": "CONFIGURED", "client": "opencode"}
    sentinel_cc = {"status": "CONFIGURED", "client": "claude-code"}
    monkeypatch.setattr(mcp_server, "load_opencode_catalog", lambda: sentinel_oc)
    monkeypatch.setattr(mcp_server, "load_claude_code_catalog", lambda: sentinel_cc)

    assert mcp_server._load_client_catalog("opencode") is sentinel_oc
    assert mcp_server._load_client_catalog("claude-code") is sentinel_cc


def test_match_tier_for_opencode_and_claude_code():
    assert _match_tier({"source": "opencode_warm", "path": "/home/u/.config/opencode/skills/a/SKILL.md"}, "opencode") == 0
    assert _match_tier({"source": "shared_warm", "path": "/home/u/.agents/skills/a/SKILL.md"}, "opencode") == 1
    assert _match_tier({"source": "plugin_cache", "path": "/home/u/.codex/plugins/a/SKILL.md", "plugin": "p"}, "opencode") == 2
    assert _match_tier({"source": "antigravity_active", "path": "/home/u/.gemini/antigravity/skills/a/SKILL.md"}, "opencode") == 3
    assert _match_tier({"source": "cold", "path": "/home/u/.agents/cold-skills/a/SKILL.md"}, "opencode") == 5

    assert _match_tier({"source": "claude_code_warm", "path": "/home/u/.claude/skills/a/SKILL.md"}, "claude-code") == 0
    assert _match_tier({"source": "custom", "path": "/home/u/.claude/skills/a/SKILL.md"}, "claude-code") == 0
    assert _match_tier({"source": "shared_warm", "path": "/home/u/.agents/skills/a/SKILL.md"}, "claude-code") == 1
    assert _match_tier({"source": "antigravity_plugins", "path": "/home/u/.gemini/config/plugins/p/SKILL.md"}, "claude-code") == 2
    assert _match_tier({"source": "codex_warm", "path": "/home/u/.codex/skills/a/SKILL.md"}, "claude-code") == 3
    assert _match_tier({"source": "cold", "path": "/home/u/.agents/cold-skills/a/SKILL.md"}, "claude-code") == 5


def test_record_skill_feedback_respects_explicit_client(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "VAULT", tmp_path)
    monkeypatch.delenv("CAPABILITY_WIKI_NO_TELEMETRY", raising=False)

    assert {"antigravity", "codex", "opencode", "claude-code", "locally-uncensored"} <= ALLOWED_CLIENTS

    cases = [
        ("codex", "codex"),
        ("antigravity", "antigravity"),
        ("opencode", "opencode"),
        ("claude-code", "claude-code"),
        ("claude_code", "claude-code"),
        ("locally-uncensored", "locally-uncensored"),
    ]
    for raw_client, expected_client in cases:
        res = mcp_server.record_skill_feedback(
            f"demo-skill-{expected_client}",
            outcome="useful",
            tier=f"{expected_client}_warm",
            query="test task",
            client=raw_client,
        )
        assert res["client"] == expected_client

    events = list_stage(tmp_path, "USAGE")
    assert [e["client"] for e in events] == [exp for _, exp in cases]


def test_wiki_index_client_tier_and_namespace_priorities():
    assert "claude_code_warm" in SOURCE_PRIORITY
    assert "claude_code_warm" in _NS_PRIORITY
    assert _NS_PRIORITY["claude_code_warm"] < _NS_PRIORITY["cold"]

    assert WikiIndex._client_tier("skill::opencode_warm/a", "opencode", "/home/u/.config/opencode/skills/a/SKILL.md") == 0
    assert WikiIndex._client_tier("skill::shared_warm/a", "opencode", "/home/u/.agents/skills/a/SKILL.md") == 1
    assert WikiIndex._client_tier("skill::plugin_cache/p/a", "opencode", "/home/u/.codex/plugins/p/SKILL.md") == 2
    assert WikiIndex._client_tier("skill::cold/a", "opencode", "/home/u/.agents/cold-skills/a/SKILL.md") == 5
    assert WikiIndex._client_tier("skill::antigravity_active/a", "opencode", "/home/u/.gemini/config/skills/a/SKILL.md") == 7
    assert WikiIndex._client_tier("skill::claude_code_warm/a", "opencode", "/home/u/.claude/skills/a/SKILL.md") == 7

    assert WikiIndex._client_tier("skill::claude_code_warm/a", "claude-code", "/home/u/.claude/skills/a/SKILL.md") == 0
    assert WikiIndex._client_tier("skill::shared_warm/a", "claude-code", "/home/u/.agents/skills/a/SKILL.md") == 1
    assert WikiIndex._client_tier("skill::antigravity_plugins/p/a", "claude-code", "/home/u/.gemini/config/plugins/p/SKILL.md") == 2
    assert WikiIndex._client_tier("skill::cold/a", "claude-code", "/home/u/.agents/cold-skills/a/SKILL.md") == 5
    assert WikiIndex._client_tier("skill::codex_warm/a", "claude-code", "/home/u/.codex/skills/a/SKILL.md") == 7
    assert WikiIndex._client_tier("skill::opencode_warm/a", "claude-code", "/home/u/.config/opencode/skills/a/SKILL.md") == 7

    assert WikiIndex._client_tier("skill::claude_code_warm/a", "antigravity", "/home/u/.claude/skills/a/SKILL.md") == 7
    assert WikiIndex._client_tier("skill::claude_code_warm/a", "codex", "/home/u/.claude/skills/a/SKILL.md") == 6


def test_router_cli_multiclient_catalog_dispatch_and_client_forwarding(tmp_path, monkeypatch, capsys):
    sentinel_oc = {"status": "CONFIGURED", "client": "opencode"}
    sentinel_cc = {"status": "CONFIGURED", "client": "claude-code"}
    monkeypatch.setattr(router_mod, "load_opencode_catalog", lambda: sentinel_oc)
    monkeypatch.setattr(router_mod, "load_claude_code_catalog", lambda: sentinel_cc)

    assert router_mod._load_catalog_for_client("opencode") is sentinel_oc
    assert router_mod._load_catalog_for_client("claude-code") is sentinel_cc
    assert router_mod._load_catalog_for_client("claude_code") is sentinel_cc

    inv_dir = tmp_path / "output"
    inv_dir.mkdir()
    reg = Registry(inv_dir / "inventory.sqlite")
    reg.close()

    captured = {}

    def fake_ensure(vault, **kwargs):
        captured["ensure"] = kwargs
        return {"refreshed": False}

    def fake_route(registry, wiki, query, explicit, limit, **kwargs):
        captured["route"] = kwargs
        return {"requested": [], "recommendations": []}

    monkeypatch.setattr(router_mod, "VAULT", tmp_path)
    monkeypatch.setattr(router_mod, "ensure_fresh_inventory", fake_ensure)
    monkeypatch.setattr(router_mod, "route", fake_route)
    monkeypatch.setattr("sys.argv", ["router.py", "demo query", "--client", "claude_code"])

    router_mod.main()
    out = json.loads(capsys.readouterr().out)
    assert out == {"requested": [], "recommendations": []}
    assert captured["route"]["client"] == "claude-code"
    assert captured["route"]["client_catalog"] is sentinel_cc
    assert captured["route"]["vault"] == tmp_path


def test_all_mcp_tools_expose_tool_annotations():
    tools = asyncio.run(mcp_server.mcp.list_tools())
    by_name = {t.name: t for t in tools}
    expected_readonly = {
        "search_skills",
        "read_skill",
        "read_skill_resource",
    }
    assert set(by_name.keys()) == expected_readonly | {"record_skill_feedback"}

    for name in expected_readonly:
        ann = by_name[name].annotations
        assert ann is not None, f"{name} missing annotations"
        assert ann.read_only_hint is True, f"{name} should be readOnlyHint=True"
        assert ann.destructive_hint is False
        assert ann.idempotent_hint is True
        assert ann.open_world_hint is False

    fb_ann = by_name["record_skill_feedback"].annotations
    assert fb_ann is not None
    assert fb_ann.read_only_hint is False
    assert fb_ann.destructive_hint is False
    assert fb_ann.idempotent_hint is False
    assert fb_ann.open_world_hint is False


def test_workflows_v3_bilingual_and_word_boundary():
    raw = json.loads(DEFAULT_WORKFLOWS_PATH.read_text(encoding="utf-8-sig"))
    assert raw["version"] == 3

    wf_arch = suggest_workflow([], [], set(), query="please explore codebase and build dependency graph")
    assert wf_arch is not None and wf_arch["pattern"] == "codebase-architecture-audit"

    wf_vid = suggest_workflow([], [], set(), query="help with video editing and color grading")
    assert wf_vid is not None and wf_vid["pattern"] == "video-production-pipeline"

    wf_obs = suggest_workflow([], [], set(), query="organize my obsidian vault and mind map")
    assert wf_obs is not None and wf_obs["pattern"] == "obsidian-knowledge-workflow"

    wf_pr = suggest_workflow([], [], set(), query="optimize prompt for human writing and simplify")
    assert wf_pr is not None and wf_pr["pattern"] == "prompt-and-writing-refinement"

    wf_it = suggest_workflow([], [], set(), query="analizza architettura e mappa il grafo delle dipendenze")
    assert wf_it is not None and wf_it["pattern"] == "codebase-architecture-audit"

    assert suggest_workflow([], [], set(), query="il fotografo ha scattato una foto") is None
    assert suggest_workflow([], [], set(), query="playing a videogame tonight") is None
    assert suggest_workflow([], [], set(), query="athletic polevault jump") is None


def test_workflows_local_override_runtime_scope_max_per_step_and_optional_fields(tmp_path):
    base_wf = tmp_path / "workflows.base.json"
    base_wf.write_text(
        json.dumps({
            "version": 3,
            "workflows": [
                {
                    "id": "wf-base",
                    "trigger_keywords": ["alpha"],
                    "max_skills_per_step": 1,
                    "steps": [{"role": "step1", "skill_name": "skill-a"}],
                }
            ],
        }),
        encoding="utf-8",
    )

    out_dir = tmp_path / "output"
    out_dir.mkdir()
    local_wf = out_dir / "workflows.local.json"
    local_wf.write_text(
        json.dumps({
            "version": 3,
            "workflows": [
                {
                    "id": "wf-base",
                    "trigger_keywords": ["alpha"],
                    "runtime_scope": ["opencode", "claude-code"],
                    "max_skills_per_step": 2,
                    "steps": [
                        {
                            "role": "plan",
                            "skill_name": "skill-a",
                            "canonical_id": "skill::core/skill-a",
                            "fallback_skill": "skill-fallback",
                        },
                        {"role": "plan", "skill_name": "skill-b"},
                        {"role": "plan", "skill_name": "skill-c-over-limit"},
                        {"role": "verify", "skill_name": "skill-v"},
                    ],
                },
                {
                    "id": "wf-extra",
                    "trigger_keywords": ["zebra"],
                    "max_skills_per_step": 1,
                    "steps": [{"role": "run", "skill_name": "skill-z"}],
                },
            ],
        }),
        encoding="utf-8",
    )

    loaded = load_workflows(base_wf, vault=tmp_path)
    assert [w["id"] for w in loaded] == ["wf-base", "wf-extra"]

    assert suggest_workflow([], [], set(), query="run alpha", workflows_path=base_wf, vault=tmp_path, client="antigravity") is None

    matched = suggest_workflow([], [], set(), query="run alpha", workflows_path=base_wf, vault=tmp_path, client="claude-code")
    assert matched is not None
    assert matched["pattern"] == "wf-base"
    assert [s["skill_name"] for s in matched["ordered_steps"]] == ["skill-a", "skill-b", "skill-v"]
    assert matched["ordered_steps"][0]["canonical_id"] == "skill::core/skill-a"
    assert matched["ordered_steps"][0]["fallback_skill"] == "skill-fallback"
    assert "canonical_id" not in matched["ordered_steps"][1]
    assert "fallback_skill" not in matched["ordered_steps"][1]

    extra = suggest_workflow([], [], set(), query="run zebra", workflows_path=base_wf, vault=tmp_path, client="antigravity")
    assert extra is not None and extra["pattern"] == "wf-extra"

    time.sleep(0.02)
    local_wf.write_text(
        json.dumps({
            "version": 3,
            "workflows": [
                {
                    "id": "wf-extra",
                    "trigger_keywords": ["quokka"],
                    "max_skills_per_step": 1,
                    "steps": [{"role": "run", "skill_name": "skill-q"}],
                }
            ],
        }),
        encoding="utf-8",
    )
    os.utime(local_wf, (time.time() + 2, time.time() + 2))
    updated = suggest_workflow([], [], set(), query="run quokka", workflows_path=base_wf, vault=tmp_path)
    assert updated is not None and updated["pattern"] == "wf-extra"
    assert updated["ordered_steps"] == [{"role": "run", "skill_name": "skill-q"}]


def test_route_structured_forwards_vault_and_client_to_suggest_workflow(tmp_path):
    out_dir = tmp_path / "output"
    out_dir.mkdir()
    (out_dir / "workflows.local.json").write_text(
        json.dumps({
            "version": 3,
            "workflows": [
                {
                    "id": "wf-codex-only",
                    "trigger_keywords": ["hyperflux"],
                    "runtime_scope": ["codex"],
                    "max_skills_per_step": 1,
                    "steps": [{"role": "exec", "skill_name": "skill-codex"}],
                }
            ],
        }),
        encoding="utf-8",
    )

    reg = Registry()
    try:
        res_codex = route_structured(
            reg,
            None,
            {"task": "run hyperflux now"},
            client_catalog={"status": "CONFIGURED", "client": "codex"},
            vault=tmp_path,
        )
        assert res_codex.get("workflow", {}).get("pattern") == "wf-codex-only"

        res_agy = route_structured(
            reg,
            None,
            {"task": "run hyperflux now"},
            client_catalog={"status": "CONFIGURED", "client": "antigravity"},
            vault=tmp_path,
        )
        assert "workflow" not in res_agy
    finally:
        reg.close()


def test_workflows_corrupt_base_and_malformed_local_entries_do_not_crash(tmp_path):
    corrupt_base = tmp_path / "workflows.corrupt.json"
    corrupt_base.write_text("{broken json", encoding="utf-8")
    assert load_workflows(corrupt_base) == []

    out_dir = tmp_path / "output"
    out_dir.mkdir()
    (out_dir / "workflows.local.json").write_text(
        json.dumps({
            "version": 3,
            "workflows": [
                {
                    "id": "wf-malformed",
                    "trigger_keywords": ["resilient", 123, None],
                    "max_skills_per_step": "not-an-int",
                    "steps": [
                        "not-a-dict",
                        {"skill_name": "missing-role"},
                        {"role": "missing-skill"},
                        {"role": "valid-role", "skill_name": "skill-ok"},
                    ],
                },
                {
                    "id": "wf-nonpositive-max",
                    "trigger_keywords": ["nonpos"],
                    "max_skills_per_step": 0,
                    "steps": [
                        {"role": "r1", "skill_name": "skill-1"},
                        {"role": "r1", "skill_name": "skill-2"},
                    ],
                },
            ],
        }),
        encoding="utf-8",
    )

    wf = suggest_workflow([], [], set(), query="run resilient test", workflows_path=corrupt_base, vault=tmp_path)
    assert wf is not None
    assert wf["pattern"] == "wf-malformed"
    assert wf["max_skills_per_step"] == 1
    assert wf["ordered_steps"] == [{"role": "valid-role", "skill_name": "skill-ok"}]

    wf_np = suggest_workflow([], [], set(), query="run nonpos test", workflows_path=corrupt_base, vault=tmp_path)
    assert wf_np is not None
    assert wf_np["max_skills_per_step"] == 1
    assert wf_np["ordered_steps"] == [{"role": "r1", "skill_name": "skill-1"}]


def test_workflows_deduplicate_identical_role_skill_and_deepcopy_cache(tmp_path):
    wf_file = tmp_path / "workflows.dup.json"
    wf_file.write_text(
        json.dumps({
            "version": 3,
            "workflows": [
                {
                    "id": "wf-dedup",
                    "trigger_keywords": ["dedupcheck"],
                    "max_skills_per_step": 2,
                    "steps": [
                        {"role": "plan", "skill_name": "Skill-A"},
                        {"role": "plan", "skill_name": "skill-a"},
                        {"role": "plan", "skill_name": "skill-b"},
                        {"role": "plan", "skill_name": "skill-c-over-cap"},
                    ],
                }
            ],
        }),
        encoding="utf-8",
    )

    wf = suggest_workflow([], [], set(), query="dedupcheck", workflows_path=wf_file)
    assert wf is not None
    assert [s["skill_name"] for s in wf["ordered_steps"]] == ["Skill-A", "skill-b"]

    first = load_workflows(wf_file)
    first[0]["steps"].append({"role": "mutated", "skill_name": "bad"})
    first.clear()
    second = load_workflows(wf_file)
    assert len(second) == 1
    assert len(second[0]["steps"]) == 4


def test_workflows_unhashable_id_and_role_case_normalization(tmp_path):
    base_wf = tmp_path / "workflows.unhashable.json"
    base_wf.write_text(
        json.dumps({
            "version": 3,
            "workflows": [
                {"id": ["bad-list-id"], "trigger_keywords": ["bad"], "steps": []},
                {"id": "wf-good", "trigger_keywords": ["goodkw"], "max_skills_per_step": 2, "steps": [
                    {"role": "Plan", "skill_name": "skill-a"},
                    {"role": "plan", "skill_name": "skill-a"},
                    {"role": "PLAN", "skill_name": "skill-b"},
                ]},
            ],
        }),
        encoding="utf-8",
    )
    out_dir = tmp_path / "output"
    out_dir.mkdir()
    (out_dir / "workflows.local.json").write_text(
        json.dumps({
            "version": 3,
            "workflows": [
                {"id": ["bad-local"], "trigger_keywords": ["badlocal"], "steps": []},
                {"id": {"nested": "bad"}, "trigger_keywords": ["badlocal2"], "steps": []},
            ],
        }),
        encoding="utf-8",
    )

    loaded = load_workflows(base_wf, vault=tmp_path)
    assert [w["id"] for w in loaded] == ["wf-good"]

    wf = suggest_workflow([], [], set(), query="run goodkw", workflows_path=base_wf, vault=tmp_path)
    assert wf is not None
    assert [s["skill_name"] for s in wf["ordered_steps"]] == ["skill-a", "skill-b"]
