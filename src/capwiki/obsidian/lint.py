from __future__ import annotations

import re
from pathlib import Path

from capwiki.config.paths import InstancePaths

_WIKILINK_RE = re.compile(r"\[\[([^\[\]|#]+)(?:[|#][^\[\]]*)?\]\]")


def lint_vault(paths: InstancePaths) -> dict:
    """Validate [[wikilinks]] across wiki/ and raw/ without false positives on cross-folder links."""
    known_stems: set[str] = set()
    known_rels: set[str] = set()
    md_files: list[Path] = []
    for folder in (paths.wiki_dir, paths.raw_dir):
        if not folder.is_dir():
            continue
        for md in folder.rglob("*.md"):
            if ".templates" in md.parts:
                continue
            md_files.append(md)
            known_stems.add(md.stem.casefold())
            known_rels.add(md.relative_to(paths.root).with_suffix("").as_posix().casefold())

    broken: list[dict] = []
    for md in md_files:
        text = md.read_text(encoding="utf-8", errors="replace")
        for match in _WIKILINK_RE.finditer(text):
            target = match.group(1).strip()
            norm = target.replace("\\", "/").casefold()
            if norm not in known_stems and norm not in known_rels and Path(norm).name not in known_stems:
                broken.append({"source": str(md.relative_to(paths.root)), "target": target})

    return {
        "files_checked": len(md_files),
        "broken_links_count": len(broken),
        "broken_links": broken,
    }
