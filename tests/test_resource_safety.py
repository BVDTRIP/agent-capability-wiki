from __future__ import annotations

from pathlib import Path

from capwiki.core.registry import Registry
from capwiki.core.resource_safety import check_resource_path_policy, safe_read_resource


def test_secret_files_and_windows_trailing_dot_space_blocked(tmp_path: Path) -> None:
    skill_dir = tmp_path / "demo-skill"
    refs = skill_dir / "references"
    refs.mkdir(parents=True)
    (refs / "guide.md").write_text("# Safe guide\n", encoding="utf-8")
    (refs / "token.json").write_text('{"access_token": "secret"}', encoding="utf-8")
    (refs / ".env").write_text("API_KEY=secret\n", encoding="utf-8")

    ok = safe_read_resource(skill_dir, "references/guide.md")
    assert ok.ok is True
    assert "Safe guide" in ok.text

    for blocked in (
        "references/token.json",
        "references/token.json.",
        "references/token.json ",
        "references/.env",
        "references/.env.local",
        "references/private.pem",
        "references/guide.md.",
        ".git/config",
        "../outside.txt",
    ):
        res = safe_read_resource(skill_dir, blocked)
        assert res.ok is False, f"Expected {blocked!r} to be blocked"

    assert check_resource_path_policy(("references", "token.json.")) is not None
    assert check_resource_path_policy(("references.", "guide.md")) is not None


def test_registry_enables_wal_and_busy_timeout(tmp_path: Path) -> None:
    db_path = tmp_path / "inventory.sqlite"
    reg = Registry(db_path)
    try:
        mode = reg.db.execute("PRAGMA journal_mode").fetchone()[0]
        timeout = reg.db.execute("PRAGMA busy_timeout").fetchone()[0]
        assert str(mode).lower() == "wal"
        assert int(timeout) >= 30000
    finally:
        reg.close()
