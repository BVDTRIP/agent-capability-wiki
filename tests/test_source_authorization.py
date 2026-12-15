from pathlib import Path
import os

from capwiki.cli.main import main
from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot
from capwiki.core.engine import CapWikiEngine
from capwiki.semantic.providers import LocalHashEmbedProvider, OllamaProvider


def skill(root, name, description):
    p = root / name / "SKILL.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"---\nname: {name}\ndescription: {description}\n---\n", encoding="utf-8")
    return p


def test_exclusions_and_disabled_subroot_apply_before_indexing(tmp_path):
    root = tmp_path / "source"
    skill(root, "safe", "public allowed topic")
    skill(root / "node_modules", "private", "private excluded topic")
    blocked = root / "disabled"
    skill(blocked, "disabled", "disabled secret topic")
    cfg = CapWikiConfig(sources=[SourceRoot(name="root", path=str(root)),
                                 SourceRoot(name="deny", path=str(blocked), enabled=False)],
                        exclusions=["**/node_modules/**"])
    engine = CapWikiEngine(InstancePaths.resolve(tmp_path / "instance"), config=cfg)
    assert engine.scan_and_sync()["skills_indexed"] == 1
    assert {item["name"] for item in engine.search("topic")["items"]} == {"safe"}


def test_revocation_is_effective_even_when_other_source_is_offline(tmp_path):
    root_a, root_b = tmp_path / "a", tmp_path / "b"
    skill(root_a, "keep", "offline audit")
    skill(root_b, "revoke", "revoked secret")
    paths = InstancePaths.resolve(tmp_path / "instance")
    cfg = CapWikiConfig(sources=[SourceRoot(name="a", path=str(root_a)),
                                 SourceRoot(name="b", path=str(root_b))])
    cfg.save(paths.config_file)
    engine = CapWikiEngine(paths, provider=LocalHashEmbedProvider(dim=32))
    engine.scan_and_sync()
    root_a.rename(tmp_path / "offline")
    cfg.sources[1].enabled = False
    cfg.save(paths.config_file)
    # Revocation must apply before a scan and when the next scan cannot complete.
    assert not engine.search("revoked secret", requested=["skill::revoke"])["items"]
    assert engine.scan_and_sync()["scan_complete"] is False
    assert not engine.search("revoked secret", requested=["skill::revoke"])["items"]
    result = engine.search("offline audit")
    assert result["items"][0]["name"] == "keep"
    assert result["items"][0]["availability"] == "unavailable"
    assert result["items"][0]["usable"] is False
    assert (paths.capabilities_dir / "revoke.md").is_file()


def test_explicit_empty_config_never_rediscovers_without_consent(tmp_path):
    home = tmp_path / "home"
    skill(home / ".codex/skills", "auto-skill", "automatic discovery")
    paths = InstancePaths.resolve(tmp_path / "instance")
    CapWikiConfig(sources=[]).save(paths.config_file)
    engine = CapWikiEngine(paths)
    assert engine.scan_and_sync(home=home)["skills_indexed"] == 0
    assert main(["--instance", str(paths.root), "init", "--yes", "--home", str(home)]) == 0
    assert CapWikiConfig.load(paths.config_file).sources == []


def test_changed_exclusion_blocks_stale_vector_and_explicit_request(tmp_path):
    root = tmp_path / "source"
    skill(root, "private", "private secret")
    paths = InstancePaths.resolve(tmp_path / "instance")
    cfg = CapWikiConfig(sources=[SourceRoot(name="root", path=str(root))])
    cfg.save(paths.config_file)
    engine = CapWikiEngine(paths, provider=LocalHashEmbedProvider(dim=32))
    engine.scan_and_sync()
    cfg.exclusions = ["**/private/**"]
    cfg.save(paths.config_file)
    assert engine.search("private secret", requested=["skill::private"])["items"] == []


def test_remote_ollama_requires_explicit_consent(monkeypatch):
    attempted = []
    def unexpected(*args, **kwargs):
        attempted.append(True)
        raise AssertionError("network must not be accessed")
    monkeypatch.setattr("urllib.request.urlopen", unexpected)
    provider = OllamaProvider(endpoint="https://example.invalid")
    assert provider.is_available() is False
    import pytest
    with pytest.raises(PermissionError):
        provider.embed(["private"])
    assert attempted == []


def test_symlink_root_is_not_implicitly_authorized(tmp_path):
    import pytest
    outside = tmp_path / "outside"
    skill(outside, "private", "external source")
    link = tmp_path / "link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            pytest.skip("symlink creation unavailable on this host")
        import subprocess
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True)
    engine = CapWikiEngine(InstancePaths.resolve(tmp_path / "instance"),
                           config=CapWikiConfig(sources=[SourceRoot(name="link", path=str(link))]))
    assert engine.scan_and_sync()["skills_indexed"] == 0
    assert not engine.search("external source")["items"]


def test_denied_metadata_access_does_not_publish_incomplete_snapshot(tmp_path, monkeypatch):
    root = tmp_path / "source"
    source = skill(root, "safe", "preserved audit")
    engine = CapWikiEngine(InstancePaths.resolve(tmp_path / "instance"),
                           config=CapWikiConfig(sources=[SourceRoot(name="root", path=str(root))]))
    engine.scan_and_sync()
    original = Path.lstat
    def denied(path, *args, **kwargs):
        if path == source:
            raise PermissionError("fixture metadata access denied")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "lstat", denied)
    report = engine.scan_and_sync()
    assert report["scan_complete"] is False
    assert engine.search("preserved audit")["items"][0]["availability"] == "unavailable"


def test_excluded_directory_name_also_blocks_descendant_snapshot(tmp_path):
    root = tmp_path / "source"
    skill(root, "private", "private topic")
    paths = InstancePaths.resolve(tmp_path / "instance")
    cfg = CapWikiConfig(sources=[SourceRoot(name="root", path=str(root))])
    cfg.save(paths.config_file)
    engine = CapWikiEngine(paths)
    engine.scan_and_sync()
    cfg.exclusions = ["private"]
    cfg.save(paths.config_file)
    assert engine.search("private topic")["items"] == []


def test_injected_remote_provider_does_not_override_persisted_consent(tmp_path, monkeypatch):
    from capwiki.semantic.providers import OpenAICompatProvider
    root = tmp_path / "source"
    skill(root, "safe", "private document")
    paths = InstancePaths.resolve(tmp_path / "instance")
    cfg = CapWikiConfig(sources=[SourceRoot(name="root", path=str(root))])
    cfg.save(paths.config_file)
    provider = OpenAICompatProvider(endpoint="https://example.invalid", model="test", remote_consent_granted=True)
    calls = []
    monkeypatch.setattr(provider, "is_available", lambda: True)
    def embed(texts):
        calls.extend(texts)
        return [[1.0, 0.0] for _ in texts]
    monkeypatch.setattr(provider, "embed", embed)
    engine = CapWikiEngine(paths, provider=provider)
    engine.scan_and_sync()
    assert engine.search("private document")["items"]
    assert calls == []
