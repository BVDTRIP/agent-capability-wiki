from pathlib import Path

import pytest

from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot
from capwiki.core import inventory
from capwiki.core.registry import Registry


def write_skill(root, name, description="original capability"):
    file = root / name / "SKILL.md"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f"---\nname: {name}\ndescription: {description}\n---\n", encoding="utf-8")
    return file


def names(vault):
    reg = Registry(vault / "output/inventory.sqlite")
    try:
        return {r[0] for r in reg.db.execute("SELECT name FROM skills")}
    finally:
        reg.close()


@pytest.fixture
def isolated_defaults(tmp_path, monkeypatch):
    forbidden = tmp_path / "not-authorized"
    write_skill(forbidden, "forbidden")
    monkeypatch.setattr(inventory, "ROOTS", [("cold", forbidden)])
    monkeypatch.setattr(inventory, "CATALOGS", [])
    return forbidden


def test_explicit_roots_are_used_by_original_refresh(tmp_path, isolated_defaults):
    allowed = tmp_path / "allowed"
    write_skill(allowed, "allowed")
    vault = tmp_path / "instance"
    inventory.ensure_fresh_inventory(vault, roots=[("cold", allowed)], catalogs=[], force=True)
    assert names(vault) == {"allowed"}


def test_configured_original_inventory_respects_exclusions_and_empty_policy(tmp_path, isolated_defaults):
    root = tmp_path / "allowed"
    write_skill(root, "safe")
    write_skill(root / "private", "secret")
    write_skill(root / "disabled", "disabled-secret")
    paths = InstancePaths.resolve(tmp_path / "instance")
    cfg = CapWikiConfig(sources=[
        SourceRoot(name="cold", path=str(root), tier="cold"),
        SourceRoot(name="disabled", path=str(root / "disabled"), enabled=False),
    ], exclusions=["**/private/**"])
    cfg.save(paths.config_file)
    inventory.ensure_fresh_inventory(paths.root, force=True)
    assert names(paths.root) == {"safe"}
    cfg.sources = []
    cfg.save(paths.config_file)
    inventory.ensure_fresh_inventory(paths.root, force=True)
    assert names(paths.root) == set()


def test_original_catalog_does_not_authorize_declared_external_files(tmp_path, isolated_defaults):
    root = tmp_path / "allowed"
    safe = write_skill(root, "safe")
    outside = isolated_defaults / "forbidden" / "SKILL.md"
    cat = tmp_path / "catalog" / "INDEX.md"
    cat.parent.mkdir()
    cat.write_text(
        f"| Name | Path | Category | Description |\n|---|---|---|---|\n"
        f"| safe-alias | {safe} | Test | Allowed |\n"
        f"| outside-alias | {outside} | Test | Unauthorized |\n",
        encoding="utf-8",
    )
    paths = InstancePaths.resolve(tmp_path / "instance")
    CapWikiConfig(sources=[
        SourceRoot(name="cold", path=str(root), tier="cold"),
        SourceRoot(name="cold_index", path=str(cat), tier="catalog"),
    ]).save(paths.config_file)
    inventory.ensure_fresh_inventory(paths.root, force=True)
    reg = Registry(paths.root / "output/inventory.sqlite")
    try:
        assert reg.resolve(["safe-alias"])[0]["status"] == "FOUND"
        assert reg.resolve(["outside-alias"])[0]["status"] == "OUTSIDE_BOUNDARY"
        assert reg.resolve(["forbidden"])[0]["matches"] == []
    finally:
        reg.close()


def test_original_refresh_detects_nested_content_change(tmp_path, isolated_defaults):
    root = tmp_path / "allowed"
    skill = write_skill(root, "safe", "original description")
    paths = InstancePaths.resolve(tmp_path / "instance")
    CapWikiConfig(sources=[SourceRoot(name="cold", path=str(root), tier="cold")]).save(paths.config_file)
    inventory.ensure_fresh_inventory(paths.root)
    skill.write_text("---\nname: safe\ndescription: changed longer description\n---\n", encoding="utf-8")
    inventory.ensure_fresh_inventory(paths.root)
    reg = Registry(paths.root / "output/inventory.sqlite")
    try:
        assert reg.resolve(["safe"])[0]["matches"][0]["description"] == "changed longer description"
    finally:
        reg.close()


def test_original_refresh_preserves_snapshot_after_catalog_error(tmp_path, isolated_defaults, monkeypatch):
    root = tmp_path / "allowed"
    old = write_skill(root, "old")
    cat = root / "INDEX.md"
    cat.write_text(f"| old-alias | {old} | Test | Allowed |\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "instance")
    CapWikiConfig(sources=[
        SourceRoot(name="cold", path=str(root), tier="cold"),
        SourceRoot(name="cold_index", path=str(cat), tier="catalog"),
    ]).save(paths.config_file)
    inventory.ensure_fresh_inventory(paths.root, force=True)
    assert names(paths.root) == {"old"}
    write_skill(root, "new")
    original = Path.read_text
    def fail_catalog(path, *args, **kwargs):
        if path == cat:
            raise OSError("fixture catalog read failure")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", fail_catalog)
    with pytest.raises(OSError, match="fixture catalog"):
        inventory.ensure_fresh_inventory(paths.root, force=True)
    assert names(paths.root) == {"old"}


def test_catalog_relative_path_and_revoked_alias(tmp_path, isolated_defaults):
    root = tmp_path / "allowed"
    write_skill(root, "safe")
    cat = root / "INDEX.md"
    cat.write_text("| alias | safe/SKILL.md | Test | Allowed |\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "instance")
    cfg = CapWikiConfig(sources=[
        SourceRoot(name="cold", path=str(root), tier="cold"),
        SourceRoot(name="cold_index", path=str(cat), tier="catalog"),
    ])
    cfg.save(paths.config_file)
    inventory.ensure_fresh_inventory(paths.root, force=True)
    reg = inventory.open_inventory(paths.root)
    try:
        assert reg.resolve(["alias"])[0]["status"] == "FOUND"
    finally:
        reg.close()
    cfg.exclusions = ["safe"]
    cfg.save(paths.config_file)
    # No rescan: persisted policy must override stale aliases.
    reg = inventory.open_inventory(paths.root)
    try:
        assert reg.resolve(["alias"])[0]["matches"] == []
        assert reg.resolve(["safe"])[0]["matches"] == []
    finally:
        reg.close()


def test_original_registry_preserves_authorized_links_but_not_escaped_links(tmp_path, isolated_defaults):
    import os
    import subprocess
    root = tmp_path / "allowed"
    target = tmp_path / "second-authorized"
    write_skill(target, "linked")
    root.mkdir()
    def link(dest, source):
        try:
            dest.symlink_to(source, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                pytest.skip("symlink creation unavailable")
            subprocess.run(["cmd", "/c", "mklink", "/J", str(dest), str(source)], check=True, capture_output=True)
    link(root / "authorized-link", target)
    link(root / "escaped-link", isolated_defaults)
    paths = InstancePaths.resolve(tmp_path / "instance")
    CapWikiConfig(sources=[
        SourceRoot(name="shared_warm", path=str(root)),
        SourceRoot(name="cold", path=str(target), tier="cold"),
    ]).save(paths.config_file)
    inventory.ensure_fresh_inventory(paths.root, force=True)
    reg = Registry(paths.root / "output/inventory.sqlite")
    try:
        result = reg.resolve(["linked"])[0]
        assert result["status"] == "FOUND"
        assert len(result["matches"][0]["locations"]) == 2
        assert reg.resolve(["forbidden"])[0]["matches"] == []
    finally:
        reg.close()


def test_original_registry_does_not_reuse_changed_content_with_same_stat(tmp_path):
    import os
    root = tmp_path / "source"
    source = write_skill(root, "safe", "First")
    reg = Registry(":memory:")
    try:
        reg.scan([("cold", root)])
        previous = source.stat()
        source.write_text("---\nname: safe\ndescription: Other\n---\n", encoding="utf-8")
        os.utime(source, ns=(previous.st_atime_ns, previous.st_mtime_ns))
        assert source.stat().st_size == previous.st_size
        assert source.stat().st_mtime_ns == previous.st_mtime_ns
        reg.scan([("cold", root)])
        assert reg.resolve(["safe"])[0]["matches"][0]["description"] == "Other"
    finally:
        reg.close()
