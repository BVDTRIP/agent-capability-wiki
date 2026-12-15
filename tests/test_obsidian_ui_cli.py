import json
from pathlib import Path
from starlette.testclient import TestClient

from capwiki.cli.main import main as cli_main
from capwiki.config.paths import InstancePaths
from capwiki.obsidian.backup import create_backup, restore_backup, verify_backup
from capwiki.obsidian.lint import lint_vault
from capwiki.obsidian.vault import init_obsidian_vault
from capwiki.ui_server.app import create_app


def test_obsidian_vault_lint_and_backup_restore(tmp_path: Path) -> None:
    paths = InstancePaths.resolve(tmp_path / "inst")
    paths.ensure_dirs()
    init_obsidian_vault(paths)

    assert (paths.root / ".obsidian/app.json").is_file()
    assert (paths.root / ".obsidian/core-plugins.json").is_file()
    assert (paths.wiki_dir / "capability-catalog.base").is_file()
    assert (paths.wiki_dir / ".templates/capability.md").is_file()
    assert (paths.wiki_dir / "index.md").is_file()
    assert (paths.wiki_dir / "log.md").is_file()

    # Add a page with a broken wikilink
    (paths.capabilities_dir / "bad.md").write_text("# Bad\nSee [[nonexistent-target]].\n", encoding="utf-8")
    report = lint_vault(paths)
    assert report["broken_links_count"] == 1
    assert report["broken_links"][0]["target"] == "nonexistent-target"

    # Backup + SHA-256 verify + restore into a fresh dir
    zip_path = create_backup(paths)
    assert zip_path.is_file()
    assert verify_backup(zip_path) is True

    restored = tmp_path / "restored"
    restore_backup(zip_path, restored)
    assert (restored / "wiki/index.md").is_file()
    assert (restored / "wiki/entities/capabilities/bad.md").is_file()


def test_ui_server_security_and_endpoints(tmp_path: Path) -> None:
    paths = InstancePaths.resolve(tmp_path / "inst")
    paths.ensure_dirs()
    init_obsidian_vault(paths)
    (paths.capabilities_dir / "demo-skill.md").write_text("# Demo Skill\nUseful capability.\n", encoding="utf-8")

    app, token = create_app(paths)
    client = TestClient(app)

    # HTML dashboard loads without API token (token is injected in-page for local JS)
    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "CapWiki" in r_home.text

    # API endpoints reject missing/invalid token
    assert client.get("/api/status").status_code == 401
    assert client.post("/api/search", json={"query": "demo"}).status_code == 401

    headers = {"X-CapWiki-Token": token}
    r_status = client.get("/api/status", headers=headers)
    assert r_status.status_code == 200
    assert r_status.json()["instance_root"] == str(paths.root)

    # Path traversal blocked on /api/wiki/{slug}
    r_trav = client.get("/api/wiki/..%2F..%2Fetc%2Fpasswd", headers=headers)
    assert r_trav.status_code in (400, 404)

    r_wiki = client.get("/api/wiki/demo-skill", headers=headers)
    assert r_wiki.status_code == 200
    assert "Demo Skill" in r_wiki.json()["content"]


def test_cli_init_doctor_backup_end_to_end(tmp_path: Path, capsys) -> None:
    inst = tmp_path / "cli-inst"
    fake_home = tmp_path / "fake-home"
    (fake_home / ".codex/skills/sample").mkdir(parents=True)
    (fake_home / ".codex/skills/sample/SKILL.md").write_text("---\nname: sample\ndescription: sample skill\n---\n", encoding="utf-8")

    assert cli_main(["--instance", str(inst), "init", "--yes", "--home", str(fake_home)]) == 0
    out_init = capsys.readouterr().out
    assert "CapWiki initialized" in out_init

    assert cli_main(["--instance", str(inst), "doctor"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["status"] == "ok"

    assert cli_main(["--instance", str(inst), "backup"]) == 0
    b_out = capsys.readouterr().out.strip()
    assert Path(b_out).is_file()


def test_backup_restores_original_feedback_ledger(tmp_path):
    from capwiki.core.feedback import STAGE_FILES, record_usage_event, record_raw_feedback
    from capwiki.memory.store import SkillMemoryStore

    paths = InstancePaths.resolve(tmp_path / "instance")
    paths.ensure_dirs()
    record_usage_event(paths.root, "skill::reef", "recommended", task="reef survey")
    record_raw_feedback(paths.root, "diagnostic", "reef", "synthetic note")
    SkillMemoryStore.for_instance(paths).record("skill::reef", event="outcome_positive", query="reef survey", content_sha256="revision")
    archive = create_backup(paths)
    restored = tmp_path / "restored"
    restore_backup(archive, restored)
    for stage in ("USAGE", "RAW"):
        rel = STAGE_FILES[stage]
        assert (restored / rel).read_bytes() == (paths.root / rel).read_bytes()
