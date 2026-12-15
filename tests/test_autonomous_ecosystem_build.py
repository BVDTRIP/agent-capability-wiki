import json
from pathlib import Path

from capwiki.cli.main import main as cli_main
from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SemanticConfig, SourceRoot
from capwiki.core.engine import CapWikiEngine
from capwiki.integrations.manager import IntegrationManager
from capwiki.semantic.overlay import build_semantic_overlay
from capwiki.semantic.providers import LocalHashEmbedProvider


def _write_novel_skill(root: Path, name: str, desc: str, body: str) -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    p = d / "SKILL.md"
    p.write_text(f"---\nname: {name}\ndescription: {desc}\ncategory: release validation\n---\n\n# {name}\n\n{body}\n", encoding="utf-8")
    return p


def test_zero_to_ecosystem_autonomous_build_and_incremental_updates(tmp_path: Path) -> None:
    # 1. Completely empty home + novel synthetic skills unrelated to any personal environment
    home = tmp_path / "fresh-home"
    skills_dir = home / ".codex/skills"
    s_rust = _write_novel_skill(
        skills_dir,
        "rust-cargo-audit",
        "Audit Cargo.lock dependencies for Rust security advisories",
        "## Usage\nRun `cargo audit` before release. See @graphql-schema.\n",
    )
    _write_novel_skill(
        skills_dir,
        "terraform-vpc",
        "Provision AWS VPC subnets and NAT gateways with Terraform",
        "## Usage\nRun `terraform plan` and `terraform apply`.\n",
    )
    _write_novel_skill(
        skills_dir,
        "graphql-schema",
        "Design type-safe GraphQL schemas and resolvers",
        "## Usage\nValidate with `graphql-inspector`.\n",
    )
    (home / ".codex/config.toml").write_text('[mcp_servers.preexisting]\ncommand = "echo"\n', encoding="utf-8")
    (home / ".gemini/config/skills").mkdir(parents=True)
    (home / ".gemini/config/mcp_config.json").write_text(
        json.dumps({"mcpServers": {"preexisting": {"command": "echo"}}}),
        encoding="utf-8",
    )
    (home / ".gemini/config/hooks.json").write_text(
        json.dumps({"hooks": {"PreInvocation": [{"name": "user-hook", "command": "echo"}]}}),
        encoding="utf-8",
    )

    inst = tmp_path / "fresh-instance"
    paths = InstancePaths.resolve(inst)
    cfg = CapWikiConfig(
        sources=[SourceRoot(name="novel", path=str(skills_dir), tier="hot", client="codex")],
    )
    cfg.save(paths.config_file)

    engine = CapWikiEngine(paths, config=cfg, provider=LocalHashEmbedProvider(dim=64))
    summary = engine.scan_and_sync()

    # Assert all ecosystem artifacts were built autonomously
    assert summary["skills_indexed"] == 3
    assert summary["overlay_skills"] == 3
    assert summary["graph_nodes"] >= 4
    assert summary["graph_edges"] >= 3
    assert paths.overlay_file.is_file()
    assert paths.overlay_cache_file.is_file()
    assert paths.skill_graph_file.is_file()
    initial_graph = json.loads(paths.skill_graph_file.read_text(encoding="utf-8"))
    assert any(
        edge["source"] == "skill::rust-cargo-audit"
        and edge["target"] == "skill::graphql-schema"
        and edge["relation"] == "references"
        and edge["confidence"] == "EXTRACTED"
        and edge["weight"] == 1.5
        for edge in initial_graph["edges"]
    )
    assert paths.graph_report_file.is_file()
    assert paths.retrieval_db.is_file()
    assert paths.vectors_db.is_file()
    assert (paths.wiki_dir / "index.md").is_file()
    assert (paths.wiki_dir / "capability-catalog.base").is_file()
    assert (paths.capabilities_dir / "rust-cargo-audit.md").is_file()

    # Search works immediately on newly built ecosystem
    res = engine.search("rust security advisories cargo", client="codex")
    assert res["abstained"] is False
    assert res["items"][0]["name"] == "rust-cargo-audit"

    # 2. Incremental ADD, MODIFY, REMOVE updates overlay, graph, and retrieval autonomously
    _write_novel_skill(
        skills_dir,
        "k8s-helm-lint",
        "Lint Kubernetes Helm charts for best practices",
        "## Usage\nRun `helm lint`.\n",
    )
    s_rust.write_text(
        "---\nname: rust-cargo-audit\ndescription: Updated Rust Cargo.lock CVE and license audit\n---\n# rust-cargo-audit\n",
        encoding="utf-8",
    )
    (skills_dir / "terraform-vpc" / "SKILL.md").unlink()
    (skills_dir / "terraform-vpc").rmdir()

    summary2 = engine.scan_and_sync()
    assert summary2["skills_indexed"] == 3
    overlay_data = json.loads(paths.overlay_file.read_text(encoding="utf-8"))
    names_in_overlay = {s["name"] for s in overlay_data["skills"]}
    assert names_in_overlay == {"rust-cargo-audit", "graphql-schema", "k8s-helm-lint"}
    graph_data = json.loads(paths.skill_graph_file.read_text(encoding="utf-8"))
    node_ids = {n["id"] for n in graph_data["nodes"]}
    assert "skill::k8s-helm-lint" in node_ids
    assert "skill::terraform-vpc" not in node_ids
    assert engine.search("helm kubernetes chart")["items"][0]["name"] == "k8s-helm-lint"

    # 3. Remote enrichment (including Carbon/OpenAI-compat) degrades safely to Level 1 without consent
    ov_no_consent = build_semantic_overlay(
        [{"canonical_id": "skill::x", "name": "x", "description": "test", "body": "", "sha256": "abc"}],
        overlay_path=tmp_path / "ov_nc.json",
        cache_path=tmp_path / "ov_nc_cache.json",
        enrich_provider="vertex_carbon",
        remote_consent_granted=False,
    )
    assert ov_no_consent["skills"][0]["enrichment_level"] == "deterministic_l1"

    # 4. Native Hook + Skill + MCP installation and non-destructive uninstall
    mgr = IntegrationManager(paths.backups_dir)
    res_ag = mgr.install("antigravity", home=home, command=["capwiki-mcp"], env={"CAPWIKI_INSTANCE": str(inst)}, dry_run=False)
    assert Path(res_ag["hook_path"]).is_file()
    hooks_after = json.loads((home / ".gemini/config/hooks.json").read_text(encoding="utf-8"))
    assert hooks_after["hooks"]["PreInvocation"] == [{"name": "user-hook", "command": "echo"}]
    assert hooks_after["capwiki-router-trigger"]["PreInvocation"][0]["type"] == "command"

    un_ag = mgr.uninstall("antigravity", home=home, dry_run=False)
    assert un_ag["hook_removed"] is True
    assert un_ag["hook_script_removed"] is True
    hooks_restored = json.loads((home / ".gemini/config/hooks.json").read_text(encoding="utf-8"))
    assert [h["name"] for h in hooks_restored["hooks"]["PreInvocation"]] == ["user-hook"]
    assert "capwiki-router-trigger" not in hooks_restored
    assert "preexisting" in json.loads((home / ".gemini/config/mcp_config.json").read_text(encoding="utf-8"))["mcpServers"]

def test_enrichment_cache_tracks_effective_configuration(tmp_path, monkeypatch):
    calls = []

    def aliases(skill, **options):
        calls.append(options)
        if options["remote_consent_granted"] and options["model"] != "unavailable":
            return {"aliases": ["index aquatic namespace lattice"], "domains": ["aquatic ontology"]}
        return None

    monkeypatch.setattr("capwiki.semantic.overlay._level2_llm_metadata", aliases)
    skill = {"canonical_id": "skill::aquatic-namespace", "name": "aquatic-namespace", "sha256": "a"}

    def scan(**changed):
        options = {
            "enrich_provider": "openai_compat",
            "model": "semantic",
            "endpoint": "https://example.invalid/v1",
            "remote_consent_granted": True,
        } | changed
        return build_semantic_overlay(
            [skill], overlay_path=tmp_path / "overlay.json", cache_path=tmp_path / "cache.json", **options
        )

    assert scan()["cache_misses"] == 1
    assert scan()["cache_hits"] == 1
    assert len(calls) == 1
    assert scan(remote_consent_granted=False)["skills"][0]["enrichment_level"] == "deterministic_l1"
    assert scan()["cache_misses"] == 1
    assert scan(endpoint="https://other.invalid/v1")["cache_misses"] == 1
    for _ in range(2):
        assert scan(model="unavailable")["cache_misses"] == 1
    assert scan(enrich_provider="deterministic")["skills"][0]["enrichment_level"] == "deterministic_l1"


def test_hook_scripts_handle_original_runtime_payloads(tmp_path):
    import subprocess
    import sys

    from capwiki.integrations.hooks import render_hook_script

    def execute(runtime, payload):
        script = tmp_path / (runtime + ".py")
        script.write_text(render_hook_script(runtime), encoding="utf-8")
        ran = subprocess.run(
            [sys.executable, "-B", str(script)], input=json.dumps(payload),
            capture_output=True, text=True, check=True, timeout=10,
        )
        return json.loads(ran.stdout or "{}")

    activated = execute("antigravity", {"lastUserInput": "/graphify-router", "invocationNum": 1})
    assert "ANTIGRAVITY" in activated["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert execute("antigravity", {"lastUserInput": "/graphify-router", "invocationNum": 2}) == {}
    activated = execute("codex", {"user_prompt": "/graphify-router"})
    assert activated["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert "CODEX" in activated["hookSpecificOutput"]["additionalContext"]
    assert execute("codex", {"user_prompt": "mention graphify-router"}) == {}

def test_graphify_navigation_uses_the_authorized_snapshot(tmp_path, capfd):
    import sys

    home = tmp_path / "resources"
    for name in ("crane-map", "stork-path"):
        _write_novel_skill(home, name, f"Navigate a synthetic wetland graph for {name}", "See @stork-path.")
    paths = InstancePaths.resolve(tmp_path / "instance")
    config = CapWikiConfig(sources=[SourceRoot(name="sample", path=str(home))])
    config.save(paths.config_file)
    assert CapWikiEngine(paths).scan_and_sync()["scan_complete"]
    extraction = json.loads(paths.skill_graph_file.read_text(encoding="utf-8"))
    if not ((3, 11, 5) <= sys.version_info[:3] < (3, 15, 0)):
        assert extraction["navigation"] == "unavailable"
        return
    assert extraction["navigation"] == "graphify"
    graph = json.loads(paths.graphify_file.read_text(encoding="utf-8"))
    assert any(node["id"] == "skill::crane-map" for node in graph["nodes"])
    assert paths.graphify_file.with_name(".graphify_labels.json").is_file()
    prefix = ["--instance", str(paths.root), "graph"]
    assert cli_main(prefix + ["path", "crane-map", "stork-path"]) == 0
    assert "stork-path" in capfd.readouterr().out
    native_bytes = paths.graphify_file.read_bytes()
    paths.graphify_file.write_text("{}", encoding="utf-8")
    assert cli_main(prefix + ["query", "wetland"]) == 1
    assert "source snapshot differ" in capfd.readouterr().err
    paths.graphify_file.write_bytes(native_bytes)
    config.sources[0].enabled = False
    config.save(paths.config_file)
    assert cli_main(prefix + ["query", "wetland"]) == 1
    assert "authorization or revision changed" in capfd.readouterr().err


def test_native_graph_path_optimization_preserves_graph_and_extraction(tmp_path, monkeypatch):
    import copy
    import sys
    import pytest

    if not ((3, 11, 5) <= sys.version_info[:3] < (3, 15, 0)):
        pytest.skip("Graphify dependency unavailable on this Python version")
    from graphify import build
    from networkx.utils import graphs_equal
    from capwiki.core.skill_graph import _build_native_graph, build_extraction

    root = tmp_path / "instance"
    root.mkdir()
    overlay = root / "data/active-skill-semantic-overlay.json"
    overlay.parent.mkdir()
    overlay.write_text("{}", encoding="utf-8")
    original_build = build.build_from_json
    calls = []

    def observe(payload, **kwargs):
        calls.append(kwargs.get("root"))
        return original_build(payload, **kwargs)

    for internal in (False, True):
        skills = []
        for name, folder in (("tidal", root if internal else tmp_path / "external"), ("marsh", tmp_path / "external")):
            path = folder / name / "SKILL.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("synthetic", encoding="utf-8")
            skills.append({"node_id": f"skill::{name}", "name": name, "slug": name,
                           "source_file": str(path), "tier": "hot", "domains": ["wetland", "survey"],
                           "capabilities": ["survey"], "raw_text_lower": "see @marsh"})
        raw = build_extraction(skills, overlay)
        source_files = {skill["node_id"]: skill["source_file"] for skill in skills}
        raw["edges"] = [{**edge, "source_file": source_files[edge["source"]]} for edge in raw["edges"]]
        baseline, optimized = copy.deepcopy(raw), copy.deepcopy(raw)
        expected = original_build(baseline, root=str(root), directed=False)
        calls.clear()
        monkeypatch.setattr(build, "build_from_json", observe)
        actual = _build_native_graph(optimized, root)
        assert graphs_equal(expected, actual)
        assert baseline == optimized
        assert (calls[-1] is not None) == internal
