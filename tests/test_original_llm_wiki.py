import json
import os
import subprocess
import sys
from pathlib import Path

from capwiki.cli.main import main
from capwiki.config.paths import InstancePaths
from capwiki.obsidian.vault import init_obsidian_vault


def test_native_wiki_search_runs_without_installed_home_skill(tmp_path, monkeypatch):
    empty_home = tmp_path / "empty-home"
    empty_home.mkdir()
    monkeypatch.setenv("HOME", str(empty_home))
    monkeypatch.setenv("USERPROFILE", str(empty_home))
    vault = tmp_path / "vault"
    page = vault / "wiki/concepts/deterministic-routing.md"
    page.parent.mkdir(parents=True)
    page.write_text("# Deterministic routing\n\nCanonical identities and routing protocols.\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-c", "import json,sys; from pathlib import Path; from capwiki.core.native_retrieval import search; print(json.dumps(search(Path(sys.argv[1]), 'canonical routing', 5)))", str(vault)],
        capture_output=True, text=True, encoding="utf-8", env=os.environ.copy(),
    )
    assert result.returncode == 0, result.stderr
    result = json.loads(result.stdout)
    assert result["hits"][0]["path"] == "concepts/deterministic-routing.md"


def test_original_schema_bootstrap_preserves_existing_user_files(tmp_path):
    paths = InstancePaths.resolve(tmp_path / "instance")
    paths.ensure_dirs()
    agents = paths.root / "AGENTS.md"
    agents.write_bytes(b"existing user instructions")
    log = paths.wiki_dir / "log.md"
    log.write_bytes(b"existing knowledge log")
    init_obsidian_vault(paths)
    assert agents.read_bytes() == b"existing user instructions"
    assert log.read_bytes() == b"existing knowledge log"
    assert (paths.root / "CLAUDE.md").is_file()
    assert "raw/" in (paths.root / "CLAUDE.md").read_text(encoding="utf-8")
    assert (paths.wiki_dir / ".templates/source-summary.md").is_file()
    assert (paths.wiki_dir / ".templates/entity.md").is_file()
    assert (paths.wiki_dir / "comparisons").is_dir()
    assert (paths.wiki_dir / "synthesis").is_dir()
    assert (paths.wiki_dir / "capability-catalog.base").is_file()
    init_obsidian_vault(paths)
    assert agents.read_bytes() == b"existing user instructions"
    assert log.read_bytes() == b"existing knowledge log"


def test_native_cli_prepares_raw_source_and_queries_original_wiki(tmp_path, capsys):
    paths = InstancePaths.resolve(tmp_path / "instance")
    init_obsidian_vault(paths)
    source = paths.raw_dir / "routing.txt"
    source.write_text("Canonical identity and routing protocol.", encoding="utf-8")
    assert main(["--instance", str(paths.root), "wiki", "prepare", str(source)]) == 0
    brief = json.loads(capsys.readouterr().out)
    assert brief["word_count"] == 5
    assert brief["suggested_summary_path"] == "wiki/sources/routing.md"
    assert "Canonical identity" in brief["preview"]
    outside = tmp_path / "unapproved.txt"
    outside.write_text("unapproved", encoding="utf-8")
    assert main(["--instance", str(paths.root), "wiki", "prepare", str(outside)]) != 0
    capsys.readouterr()
    page = paths.wiki_dir / "concepts" / "routing.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text("# Routing\nCanonical identity and routing protocol.\n", encoding="utf-8")
    assert main(["--instance", str(paths.root), "wiki", "query", "canonical routing"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["hits"][0]["path"] == "concepts/routing.md"
