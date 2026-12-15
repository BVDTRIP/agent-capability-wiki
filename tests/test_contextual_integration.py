from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot
from capwiki.core.engine import CapWikiEngine
from capwiki.core.feedback import recall_memory_skills
from capwiki.memory.store import SkillMemoryStore

def test_context_selects_specialist_without_overriding_explicit_or_excluded(tmp_path):
    roots = []
    for name, description in (
        ("desktop-packaging", "Packaging installer cross-platform distribution for desktop applications"),
        ("makepad-deployment", "Makepad Rust packaging installer cross-platform distribution"),
    ):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n", encoding="utf-8")
        roots.append(SourceRoot(name=name, path=str(folder), tier="cold"))
    engine = CapWikiEngine(InstancePaths.resolve(tmp_path / "instance"), config=CapWikiConfig(sources=roots))
    assert engine.scan_and_sync()["skills_indexed"] == 2
    query = "packaging installer cross-platform distribution"
    assert engine.search(query, requested=[])["items"][0]["name"] == "desktop-packaging"
    assert engine.search(query, requested=[], context="Rust Makepad desktop app")["items"][0]["name"] == "makepad-deployment"
    assert engine.search(query, requested=["desktop-packaging"], context="Makepad")["items"][0]["name"] == "desktop-packaging"
    assert all(x["name"] != "makepad-deployment" for x in engine.search(query, excluded=["makepad-deployment"], context="Makepad")["items"])

def test_memory_recall_requires_specific_overlap_and_revision(tmp_path):
    paths = InstancePaths.resolve(tmp_path / "instance")
    store = SkillMemoryStore.for_instance(paths)
    store.record("skill::album-dashboard", event="outcome_positive", query="album lyrics music dashboard", content_sha256="sha1")
    assert not recall_memory_skills(paths.root, "frontend dashboard ui design", validate=lambda cid, sha: {"canonical_id": cid})
    assert recall_memory_skills(paths.root, "album lyrics music", validate=lambda cid, sha: {"canonical_id": cid})
    assert not recall_memory_skills(paths.root, "album lyrics music", validate=lambda cid, sha: None)
    assert store.effective_score("skill::album-dashboard", query="frontend dashboard ui design", current_sha256="sha1") == 0

def test_context_mcp_and_dashboard_use_same_verified_route(tmp_path, monkeypatch):
    from capwiki.cli.main import main
    from capwiki.mcp import server
    from capwiki.ui_server.app import create_app
    from starlette.testclient import TestClient
    home = tmp_path / "home"
    for name, description in (
        ("desktop-packaging", "Packaging installer cross-platform distribution for desktop applications"),
        ("makepad-deployment", "Makepad Rust packaging installer cross-platform distribution"),
    ):
        folder = home / ".codex/skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "instance")
    assert main(["--instance", str(paths.root), "init", "--yes", "--home", str(home)]) == 0
    monkeypatch.setattr(server, "VAULT", paths.root)
    query = "packaging installer cross-platform distribution"
    context = "Rust Makepad desktop app"
    mcp = server.search_skills(query, client="codex", context=context)
    item = mcp.structured_content["run"]["items"][0]
    assert item["name"] == "makepad-deployment"
    assert item["contentSha256"]
    app, token = create_app(paths)
    ui = TestClient(app)
    result = ui.post("/api/search", headers={"X-CapWiki-Token": token},
                     json={"query": query, "client": "codex", "context": context}).json()
    assert result["items"][0]["canonical_id"] == item["canonicalId"]
    assert ui.post("/api/search", headers={"X-CapWiki-Token": token},
                   json={"query": query, "context": ["invalid"]}).status_code == 400
