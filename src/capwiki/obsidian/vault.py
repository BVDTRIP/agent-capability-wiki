from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from capwiki.config.paths import InstancePaths

_BASE_VIEW = """views:
  - type: table
    name: Capability Catalog
    filters:
      and:
        - file.inFolder("wiki/entities/capabilities")
    order:
      - file.name
      - kind
      - client
      - provenance
      - status
"""

_CAPABILITY_TEMPLATE = """---
canonical_id: "{{canonical_id}}"
kind: capability
provenance: extracted
content_sha256: ""
status: active
---

# {{title}}

## Summary
- Extracted metadata only.
"""


def _bootstrap_original_vault(root: Path) -> None:
    """Seed missing files using the original initializer without its overwrite mode."""
    from capwiki.core.native_retrieval import NATIVE

    assets = NATIVE.parent.parent / "assets"
    directories = ("raw/assets", "wiki/entities", "wiki/concepts", "wiki/sources",
                   "wiki/comparisons", "wiki/synthesis", "wiki/.templates")
    files = ("AGENTS.md", "CLAUDE.md", ".cursorrules", ".gitignore",
             "wiki/index.md", "wiki/log.md", *(
                 f"wiki/.templates/{p.name}" for p in (assets / "page-templates").glob("*.md")
             ))
    # Reject redirected output paths before creating anything in those subtrees.
    from capwiki.core.source_policy import is_reparse_point
    for rel in (*directories, *files):
        dest = root / rel
        for parent in (dest, *dest.parents):
            if parent == root:
                break
            if parent.is_symlink() or (parent.exists() and is_reparse_point(parent)):
                raise ValueError(f"Redirected vault path: {parent}")
        if not dest.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"Vault path outside instance: {dest}")
    for rel in directories:
        (root / rel).mkdir(parents=True, exist_ok=True)
    missing = [rel for rel in files if not (root / rel).exists()]
    if not missing:
        return
    with tempfile.TemporaryDirectory() as tmp:
        seed = Path(tmp) / root.name
        subprocess.run(
            [sys.executable, "-B", str(NATIVE.with_name("init_vault.py")),
             "--path", str(seed), "--topic", "Agent capability discovery and verified routing",
             "--tool", "all", "--json"],
            check=True, capture_output=True, encoding="utf-8", timeout=30,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        for rel in missing:
            content = (seed / rel).read_bytes()
            try:
                with (root / rel).open("xb") as stream:
                    stream.write(content)
            except FileExistsError:
                pass


def init_obsidian_vault(paths: InstancePaths) -> None:
    """Initialize Obsidian vault structure, core plugins, Bases view, templates, index, and log."""
    paths.ensure_dirs()
    _bootstrap_original_vault(paths.root)
    obs = paths.root / ".obsidian"
    obs.mkdir(parents=True, exist_ok=True)
    if not (obs / "app.json").exists():
        (obs / "app.json").write_text("{}\n", encoding="utf-8")
    if not (obs / "core-plugins.json").exists():
        (obs / "core-plugins.json").write_text(
            json.dumps(
                {
                    "graph": True,
                    "backlink": True,
                    "bases": True,
                    "properties": True,
                    "templates": True,
                    "file-recovery": True,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    tpl_dir = paths.wiki_dir / ".templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    if not (tpl_dir / "capability.md").exists():
        (tpl_dir / "capability.md").write_text(_CAPABILITY_TEMPLATE, encoding="utf-8")
    if not (paths.wiki_dir / "capability-catalog.base").exists():
        (paths.wiki_dir / "capability-catalog.base").write_text(_BASE_VIEW, encoding="utf-8")
    if not (paths.wiki_dir / "index.md").exists():
        (paths.wiki_dir / "index.md").write_text("# CapWiki — Index\n\n- [[log]]\n", encoding="utf-8")
    if not (paths.wiki_dir / "log.md").exists():
        (paths.wiki_dir / "log.md").write_text("# CapWiki — Log\n", encoding="utf-8")
