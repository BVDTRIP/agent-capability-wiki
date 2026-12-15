"""Preserves and integrates Graphify + Gemini Carbon semantic enrichments into Capability Wiki Engine."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from capwiki.core.registry import Registry, normalized

GRAPHIFY_RUNTIME = Path.home() / ".graphify/runtime"
VAULT = Path(__file__).resolve().parents[1]


def _safe_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", name.strip().casefold()).strip("-") or "unnamed"


def _load_json(path: Path):
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8", errors="replace"))


def migrate_carbon_and_graphify(
    registry: Registry,
    vault: Path = VAULT,
    runtime_dir: Path = GRAPHIFY_RUNTIME,
    *,
    write_wiki_pages: bool = True,
    max_new_wiki_pages: int = 80,
) -> dict:
    """Audit Graphify/Carbon artifacts, build derived semantic index, and incrementally enrich Wiki."""
    active_overlay = _load_json(runtime_dir / "semantic-router-v2/ACTIVE_SKILL_SEMANTIC_OVERLAY.json") or {}
    cold_index = _load_json(runtime_dir / "semantic-router-v2/COLD_SKILL_SEMANTIC_INDEX.json") or {}
    ontology = _load_json(runtime_dir / "semantic-router-v2/CAPABILITY_ONTOLOGY_V2.json") or []
    arch_overlay = _load_json(runtime_dir / "semantic-router-v2/SEMANTIC_ARCHITECTURE_OVERLAY.json") or {}
    graph_data = _load_json(runtime_dir / "skill-graph/graphify-out/graph.json") or {}
    overlay_cache = _load_json(runtime_dir / "cache/overlay_carbon_cache.json") or {}
    cold_cache = _load_json(runtime_dir / "cache/cold_index_carbon_cache.json") or {}

    wiki_dir = vault / "wiki/entities/capabilities"
    wiki_dir.mkdir(parents=True, exist_ok=True)
    existing_wiki_ids: set[str] = set()
    existing_wiki_names: set[str] = set()
    for p in wiki_dir.glob("*.md"):
        txt = p.read_text(encoding="utf-8-sig", errors="replace")
        m_id = re.search(r"^registry_id:\s*(.+)$", txt, re.MULTILINE)
        m_cap = re.search(r"^capability:\s*(.+)$", txt, re.MULTILINE)
        if m_id:
            existing_wiki_ids.add(m_id.group(1).strip().strip("'\""))
        if m_cap:
            existing_wiki_names.add(normalized(m_cap.group(1).strip().strip("'\"")))

    matrix = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_artifacts": {
            "active_overlay_skills": len(active_overlay.get("skills", [])),
            "cold_semantic_skills": len(cold_index.get("skills", [])),
            "ontology_domains": len(ontology) if isinstance(ontology, list) else 0,
            "architecture_nodes": len(arch_overlay.get("nodes", [])),
            "architecture_links": len(arch_overlay.get("links", [])),
            "graph_nodes": len(graph_data.get("nodes", [])),
            "graph_links": len(graph_data.get("links", [])),
            "overlay_carbon_cache_entries": len(overlay_cache),
            "cold_index_carbon_cache_entries": len(cold_cache),
        },
        "counts": {
            "recovered": 0,
            "integrated": 0,
            "already_present": 0,
            "obsolete": 0,
            "needs_validation": 0,
            "excluded": 0,
            "pending_enrichment": 0,
        },
        "samples": {
            "integrated": [],
            "already_present": [],
            "obsolete": [],
            "excluded": [],
        },
    }

    derived_index: dict[str, dict] = {}
    new_wiki_written = 0

    def _process_entry(entry: dict, source_tag: str, allow_wiki: bool) -> None:
        nonlocal new_wiki_written
        name = (entry.get("name") or entry.get("canonical_skill_id") or "").strip()
        if not name:
            matrix["counts"]["excluded"] += 1
            if len(matrix["samples"]["excluded"]) < 10:
                matrix["samples"]["excluded"].append({"name": "<empty>", "reason": "missing_name"})
            return
        res = registry.resolve([name])[0]
        if res["status"] not in {"FOUND", "AMBIGUOUS"} or not res["matches"]:
            matrix["counts"]["obsolete"] += 1
            if len(matrix["samples"]["obsolete"]) < 15:
                matrix["samples"]["obsolete"].append({"name": name, "source": source_tag, "status": res["status"]})
            return

        match = res["matches"][0]
        norm = normalized(match["name"])
        domains = [str(x) for x in (entry.get("domains") or []) if x]
        caps = [str(x) for x in (entry.get("capabilities") or []) if x]
        aliases = [str(x) for x in (entry.get("aliases") or []) if x]
        intents = [str(x) for x in (entry.get("intents") or []) if x]
        neighbors = [str(x) for x in (entry.get("graph_neighbors") or []) if x]
        when_to_use = [str(x) for x in (entry.get("when_to_use") or []) if x]

        if not (domains or caps or aliases or intents):
            matrix["counts"]["needs_validation"] += 1
            return

        matrix["counts"]["recovered"] += 1
        existing = derived_index.get(norm)
        if existing is None or source_tag == "active_overlay":
            derived_index[norm] = {
                "name": match["name"],
                "registry_id": match["identity"],
                "source_revision": match["digest"],
                "original_source_revision": entry.get("source_revision") or entry.get("digest"),
                "provenance": source_tag,
                "carbon_enriched": bool(entry.get("carbon_enriched", source_tag == "active_overlay")),
                "domains": domains[:10],
                "capabilities": caps[:8],
                "intents": intents[:8],
                "aliases": aliases[:12],
                "when_to_use": when_to_use[:6],
                "graph_community": entry.get("graph_community_name") or "",
                "graph_neighbors": neighbors[:8],
            }

        if match["identity"] in existing_wiki_ids or norm in existing_wiki_names:
            matrix["counts"]["already_present"] += 1
            if len(matrix["samples"]["already_present"]) < 15:
                matrix["samples"]["already_present"].append(match["name"])
            return

        matrix["counts"]["integrated"] += 1
        if len(matrix["samples"]["integrated"]) < 15:
            matrix["samples"]["integrated"].append(match["name"])

        if write_wiki_pages and allow_wiki and new_wiki_written < max_new_wiki_pages:
            slug = _safe_slug(match["name"])
            page_path = wiki_dir / f"{slug}.md"
            if not page_path.exists():
                summary_parts = []
                if caps:
                    summary_parts.append("; ".join(caps[:3]))
                elif match.get("description"):
                    summary_parts.append(match["description"][:220])
                if domains:
                    summary_parts.append(f"Domains: {', '.join(domains[:5])}")
                summary = " | ".join(summary_parts).replace("\n", " ").replace('"', "'")[:320]
                if not summary:
                    summary = match["name"]
                safe_aliases = [a for a in dict.fromkeys(aliases) if a and normalized(a) != norm][:8]
                alias_yaml = "\n".join(f'  - "{a.replace(chr(34), chr(39))}"' for a in safe_aliases)
                alias_block = f"aliases:\n{alias_yaml}\n" if alias_yaml else "aliases: []\n"
                content = (
                    "---\n"
                    f'capability: "{match["name"]}"\n'
                    f'registry_id: "{match["identity"]}"\n'
                    f'source_revision: "{match["digest"]}"\n'
                    f'summary: "{summary}"\n'
                    f'provenance: "{source_tag}"\n'
                    f'carbon_enriched: {str(bool(entry.get("carbon_enriched", True))).lower()}\n'
                    f"{alias_block}"
                    "---\n\n"
                    f"# {match['name']}\n\n"
                    f"- **Provenance:** `{source_tag}` (Carbon/Graphify migration)\n"
                    f"- **Source Path:** `{match['path']}`\n"
                    f"- **Domains:** {', '.join(domains[:6]) or 'n/a'}\n"
                    f"- **Graph Community:** {entry.get('graph_community_name') or 'n/a'}\n"
                    f"- **Graph Neighbors:** {', '.join(neighbors[:6]) or 'n/a'}\n"
                )
                page_path.write_text(content, encoding="utf-8")
                existing_wiki_ids.add(match["identity"])
                existing_wiki_names.add(norm)
                new_wiki_written += 1

    for entry in active_overlay.get("skills", []):
        if isinstance(entry, dict):
            _process_entry(entry, "active_overlay", allow_wiki=True)

    for entry in cold_index.get("skills", []):
        if isinstance(entry, dict):
            _process_entry(entry, "cold_semantic_index", allow_wiki=False)

    # Also incorporate cold_index_carbon_cache descriptions for any live skills not yet in derived_index
    for slug, cval in cold_cache.items():
        if not isinstance(cval, dict) or not cval.get("desc"):
            continue
        norm = normalized(slug)
        if norm in derived_index:
            continue
        res = registry.resolve([slug])[0]
        if res["status"] in {"FOUND", "AMBIGUOUS"} and res["matches"]:
            match = res["matches"][0]
            derived_index[normalized(match["name"])] = {
                "name": match["name"],
                "registry_id": match["identity"],
                "source_revision": match["digest"],
                "provenance": "cold_index_carbon_cache",
                "carbon_enriched": True,
                "domains": [],
                "capabilities": [str(cval["desc"])[:260]],
                "intents": [],
                "aliases": [slug] if normalized(slug) != normalized(match["name"]) else [],
                "when_to_use": [],
                "graph_community": "",
                "graph_neighbors": [],
            }
            matrix["counts"]["recovered"] += 1
            matrix["counts"]["integrated"] += 1

    total_distinct = registry.db.execute("SELECT COUNT(DISTINCT key) FROM skills").fetchone()[0]
    matrix["counts"]["pending_enrichment"] = max(0, total_distinct - len(derived_index))
    matrix["new_wiki_pages_written"] = new_wiki_written
    matrix["derived_index_entries"] = len(derived_index)

    output_dir = vault / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "carbon-semantic-index.json").write_text(
        json.dumps(derived_index, ensure_ascii=True, indent=2), encoding="utf-8"
    )
    (output_dir / "semantic-migration-matrix.json").write_text(
        json.dumps(matrix, ensure_ascii=True, indent=2), encoding="utf-8"
    )

    # Update wiki/index.md and wiki/log.md
    if write_wiki_pages:
        wiki_pages = sorted(wiki_dir.glob("*.md"))
        index_lines = [
            "# Agent Capability Wiki — Index",
            "",
            f"Updated: {matrix['generated_at']} | Curated & Migrated Capability Pages: {len(wiki_pages)}",
            "",
        ]
        for wp in wiki_pages:
            index_lines.append(f"- [[entities/capabilities/{wp.stem}|{wp.stem}]]")
        (vault / "wiki/index.md").write_text("\n".join(index_lines) + "\n", encoding="utf-8")
        log_path = vault / "wiki/log.md"
        log_line = (
            f"- {matrix['generated_at']}: Carbon/Graphify semantic migration — "
            f"recovered={matrix['counts']['recovered']}, integrated={matrix['counts']['integrated']}, "
            f"already_present={matrix['counts']['already_present']}, new_wiki_pages={new_wiki_written}, "
            f"derived_index={len(derived_index)}\n"
        )
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(log_line)

    return matrix


if __name__ == "__main__":
    reg = Registry(VAULT / "output/inventory.sqlite")
    try:
        res = migrate_carbon_and_graphify(reg, VAULT)
        print(json.dumps(res, indent=2))
    finally:
        reg.close()
