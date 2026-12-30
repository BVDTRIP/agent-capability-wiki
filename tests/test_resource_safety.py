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


def _extract_declared_playbook_path(wrapper_text: str) -> str:
    for line in wrapper_text.splitlines():
        if line.startswith("playbook: "):
            return line.split("playbook: ", 1)[1].strip()
    raise AssertionError("Wrapper did not declare a playbook path")


def test_skill_bundle_required_reference_and_cold_banner(tmp_path: Path) -> None:
    from unittest.mock import patch
    import capwiki.mcp.server as mcp_server

    skill_dir = tmp_path / "cold-skills" / "design-kit"
    (skill_dir / "references" / "playbooks").mkdir(parents=True)
    wrapper_text = (
        "---\nname: design-kit\ndescription: UI review bundle\n---\n"
        "playbook: references/playbooks/review.md\n"
    )
    (skill_dir / "SKILL.md").write_text(wrapper_text, encoding="utf-8")
    (skill_dir / "references" / "playbooks" / "review.md").write_text(
        "# Review Playbook\nChecklist: contrast >= 4.5:1.\nplaybook: references/playbooks/checklist.md\n",
        encoding="utf-8",
    )
    (skill_dir / "references" / "playbooks" / "checklist.md").write_text(
        "# Contrast Checklist\nVerify AA contrast on primary surfaces.\n",
        encoding="utf-8",
    )

    canonical_id = "skill::cold/design-kit"
    fake_match = {
        "name": "design-kit",
        "path": str(skill_dir / "SKILL.md"),
        "source": "cold",
    }
    rel_path = _extract_declared_playbook_path(wrapper_text)

    with patch.object(mcp_server, "_resolve_skill_entry", return_value=(fake_match, canonical_id, None)):
        res = mcp_server.read_skill_resource(canonical_id, rel_path)
        assert res.is_error is False, res.content[0].text
        text = res.content[0].text
        assert canonical_id in text
        assert "[TRUST: untrusted_cold]" in text
        assert "Checklist: contrast >= 4.5:1." in text

        nested_rel = _extract_declared_playbook_path(text)
        res_nested = mcp_server.read_skill_resource(canonical_id, nested_rel)
        assert res_nested.is_error is False, res_nested.content[0].text
        assert "Verify AA contrast on primary surfaces." in res_nested.content[0].text
        assert "[TRUST: untrusted_cold]" in res_nested.content[0].text


def test_skill_bundle_no_neighbor_escape_and_truncation(tmp_path: Path) -> None:
    import subprocess
    from unittest.mock import patch
    import capwiki.mcp.server as mcp_server

    allowed_root = tmp_path / "cold-skills"
    skill_dir = allowed_root / "design-kit"
    (skill_dir / "references").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: design-kit\ndescription: UI review bundle\n---\nSee private.md\n",
        encoding="utf-8",
    )
    (skill_dir / "private.md").write_text("PRIVATE_NEIGHBOR_CONTENT", encoding="utf-8")
    (skill_dir / "references" / ".env").write_text("API_KEY=SUPER_SECRET", encoding="utf-8")
    (skill_dir / "references" / "large.md").write_text("A" * 512, encoding="utf-8")
    outside_file = allowed_root / "outside.md"
    outside_file.write_text("OUTSIDE_SECRET_CONTENT", encoding="utf-8")

    blocked_cases = [
        ("private.md", "PRIVATE_NEIGHBOR_CONTENT"),
        ("../outside.md", "OUTSIDE_SECRET_CONTENT"),
        ("references/.env", "SUPER_SECRET"),
    ]
    escape_link = skill_dir / "references" / "escape.md"
    try:
        escape_link.symlink_to(outside_file)
        blocked_cases.append(("references/escape.md", "OUTSIDE_SECRET_CONTENT"))
    except OSError:
        ext_dir = tmp_path / "external_dir"
        ext_dir.mkdir()
        (ext_dir / "leak.md").write_text("EXTERNAL_JUNCTION_SECRET", encoding="utf-8")
        junc_dir = skill_dir / "references" / "ext_junc"
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junc_dir), str(ext_dir)],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            blocked_cases.append(("references/ext_junc/leak.md", "EXTERNAL_JUNCTION_SECRET"))

    canonical_id = "skill::cold/design-kit"
    fake_match = {
        "name": "design-kit",
        "path": str(skill_dir / "SKILL.md"),
        "source": "cold",
    }

    with patch.object(mcp_server, "_resolve_skill_entry", return_value=(fake_match, canonical_id, None)):
        for rel, forbidden_marker in blocked_cases:
            res = mcp_server.read_skill_resource(canonical_id, rel)
            assert res.is_error is True, f"Expected block for {rel}, got: {res.content[0].text}"
            assert forbidden_marker not in res.content[0].text

        missing = mcp_server.read_skill_resource(canonical_id, "references/missing.md")
        assert missing.is_error is True

        with patch.object(mcp_server, "MAX_SKILL_BYTES", 64):
            trunc = mcp_server.read_skill_resource(canonical_id, "references/large.md")
        assert trunc.is_error is False
        assert "[TRUNCATED:" in trunc.content[0].text
        assert "[TRUST: untrusted_cold]" in trunc.content[0].text

