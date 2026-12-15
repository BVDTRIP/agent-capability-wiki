from __future__ import annotations

import json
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


def init_obsidian_vault(paths: InstancePaths) -> None:
    """Initialize Obsidian vault structure, core plugins, Bases view, templates, index, and log."""
    paths.ensure_dirs()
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
