from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from capwiki.adapters.runtimes import _atomic_write_text


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", name.lower().strip()).strip("_")


def build_extraction(skills: list[dict[str, Any]], overlay_path: Path) -> dict[str, Any]:
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    edge_keys: set[tuple[str, str, str]] = set()

    ids_by_slug: dict[str, list[str]] = defaultdict(list)
    for skill in skills:
        ids_by_slug[skill["slug"]].append(skill["node_id"])
    slug_to_id = {slug: ids[0] for slug, ids in ids_by_slug.items() if len(ids) == 1}
    domain_members: dict[str, list[str]] = defaultdict(list)

    for s in skills:
        nodes.append(
            {
                "id": s["node_id"],
                "label": s["name"],
                "file_type": "document",
                "source_file": s["source_file"],
                "source_location": "SKILL.md",
                "_origin": "semantic",
                "tier": s["tier"],
                "skill_slug": s["slug"],
                "domains": s["domains"],
                "capabilities": s["capabilities"][:6],
            }
        )
        for d in s["domains"]:
            domain_members[d].append(s["node_id"])

    # Domain hub nodes + BELONGS_TO_DOMAIN edges (clean bipartite structure for clustering)
    for dom, members in sorted(domain_members.items()):
        if len(members) < 2:
            continue
        dom_id = f"domain__{_slug(dom)}"
        nodes.append(
            {
                "id": dom_id,
                "label": f"Domain: {dom}",
                "file_type": "document",
                "source_file": str(overlay_path),
                "source_location": "domain",
                "_origin": "semantic",
                "tier": "domain_hub",
                "domains": [dom],
            }
        )
        for m in members:
            key = (m, dom_id, "belongs_to_domain")
            if key not in edge_keys:
                edge_keys.add(key)
                edges.append(
                    {
                        "source": m,
                        "target": dom_id,
                        "relation": "belongs_to_domain",
                        "confidence": "EXTRACTED",
                        "confidence_score": 0.9,
                        "weight": 1.0,
                        "_origin": "semantic",
                    }
                )

    # Explicit cross-references (@skill-name or /skill-name inside SKILL.md)
    ref_pat = re.compile(r"(?:@|/)([a-z0-9][a-z0-9_-]{2,40})")
    for s in skills:
        refs = set(ref_pat.findall(s["raw_text_lower"]))
        for r in sorted(refs):
            r_slug = _slug(r)
            if r_slug != s["slug"] and r_slug in slug_to_id:
                src, dst = s["node_id"], slug_to_id[r_slug]
                key = (src, dst, "references")
                if key not in edge_keys:
                    edge_keys.add(key)
                    edges.append(
                        {
                            "source": src,
                            "target": dst,
                            "relation": "references",
                            "confidence": "EXTRACTED",
                            "confidence_score": 0.95,
                            "weight": 1.5,
                            "_origin": "semantic",
                        }
                    )

    # Shared-domain direct edges among active skills (tight neighborhood for active routing)
    active_by_dom: dict[str, list[str]] = defaultdict(list)
    for s in skills:
        if s["tier"] != "cold":
            for d in s["domains"]:
                active_by_dom[d].append(s["node_id"])
    for dom, members in active_by_dom.items():
        if len(members) <= 12:
            for i in range(len(members)):
                for j in range(i + 1, len(members)):
                    a, b = sorted((members[i], members[j]))
                    key = (a, b, "shares_domain")
                    if key not in edge_keys:
                        edge_keys.add(key)
                        edges.append(
                            {
                                "source": a,
                                "target": b,
                                "relation": "shares_domain",
                                "confidence": "INFERRED",
                                "confidence_score": 0.75,
                                "weight": 0.8,
                                "_origin": "semantic",
                            }
                        )

    return {
        "nodes": nodes,
        "edges": edges,
        "hyperedges": [],
        "input_tokens": 0,
        "output_tokens": 0,
    }


def build_skill_graph(
    skills: list[dict[str, Any]],
    *,
    overlay: dict[str, Any],
    overlay_path: Path,
    graph_path: Path,
    report_path: Path,
) -> dict[str, Any]:
    """Publish Graphify extraction over the authorized canonical skill snapshot."""
    overlay_by_id = {entry["canonical_skill_id"]: entry for entry in overlay["skills"]}
    inputs = []
    for skill in sorted(skills, key=lambda skill: skill["canonical_id"]):
        canonical_id = skill["canonical_id"]
        metadata = overlay_by_id[canonical_id]
        inputs.append({
            "node_id": canonical_id,
            "name": skill["name"],
            "slug": _slug(skill["name"]),
            "source_file": skill["source_path"],
            "raw_text_lower": skill["content"].lower(),
            "tier": skill["tier"],
            "domains": metadata["domains"],
            "capabilities": metadata["capabilities"],
        })
    extraction = build_extraction(inputs, overlay_path)
    graph = {
        **extraction,
        "schema_version": 1,
        "nodes_count": len(extraction["nodes"]),
        "edges_count": len(extraction["edges"]),
    }
    _atomic_write_text(graph_path, json.dumps(graph, indent=2, ensure_ascii=False) + "\n")
    _atomic_write_text(
        report_path,
        f"# Skill graph extraction\n\n- Nodes: {graph['nodes_count']}\n- Edges: {graph['edges_count']}\n",
    )
    return graph
