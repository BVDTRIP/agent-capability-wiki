from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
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


def _build_native_graph(extraction: dict[str, Any], source_root: Path):
    from copy import deepcopy
    from graphify.build import build_from_json
    from networkx.utils import graphs_equal

    # Graphify's root normalization repeatedly resolves external source paths
    # (including once per edge). External absolute paths are left unchanged by
    # that algorithm. Prove containment once per unique path, without changing
    # the native graph construction or canonical identity.
    root = source_root.resolve()
    external: set[str] = set()
    hubs, normalized_hubs = [], []
    for node in extraction["nodes"]:
        source = node["source_file"]
        path = Path(source)
        if node["id"].startswith("domain__") and node.get("tier") == "domain_hub":
            if not path.is_absolute() or not path.is_relative_to(root) or path.resolve() != path:
                break
            hub = {**node, "source_file": path.relative_to(root).as_posix()}
            hubs.append(node)
            normalized_hubs.append(hub)
        elif source in external:
            continue
        elif path.is_absolute() and not path.is_relative_to(root) and not path.resolve().is_relative_to(root):
            external.add(source)
        else:
            break
    else:
        if all(edge["source_file"] in external for edge in extraction["edges"]):
            # The native builder may re-key nodes from their source names.
            # Check only the generated hubs, the sole paths we relativize.
            # Retain the root-aware path if native normalization disagrees.
            if not hubs or graphs_equal(
                build_from_json({"nodes": deepcopy(hubs), "edges": []}, root=str(root), directed=False),
                build_from_json({"nodes": deepcopy(normalized_hubs), "edges": []}, directed=False),
            ):
                for original, normalized in zip(hubs, normalized_hubs):
                    original["source_file"] = normalized["source_file"]
                return build_from_json(extraction, directed=False)
    return build_from_json(extraction, root=str(source_root), directed=False)


def build_skill_graph(
    skills: list[dict[str, Any]],
    *,
    overlay: dict[str, Any],
    overlay_path: Path,
    graph_path: Path,
    report_path: Path,
    graphify_path: Path,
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
            "source_revision": skill["sha256"],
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
    inputs_by_id = {entry["node_id"]: entry for entry in inputs}
    for node in graph["nodes"]:
        if node["id"] in inputs_by_id:
            node["source_revision"] = inputs_by_id[node["id"]]["source_revision"]
    report = f"# Skill graph extraction\n\n- Nodes: {graph['nodes_count']}\n- Edges: {graph['edges_count']}\n"
    try:
        from graphify.build import build_from_json
    except ModuleNotFoundError as exc:
        if exc.name != "graphify":
            raise
        graph["navigation"] = "unavailable"
    else:
        source_root = graph_path.parent.parent
        native_input = {
            **extraction,
            "edges": [
                {**edge, "source_file": inputs_by_id[edge["source"]]["source_file"]}
                for edge in extraction["edges"]
            ],
        }
        native_graph = _build_native_graph(native_input, source_root)
        report, digest = _publish_graphify(native_graph, source_root, inputs, graphify_path)
        graph["navigation"] = "graphify"
        graph["graphify_sha256"] = digest
    _atomic_write_text(graph_path, json.dumps(graph, indent=2, ensure_ascii=False) + "\n")
    _atomic_write_text(report_path, report)
    return graph


def _publish_graphify(native_graph, root: Path, skills: list[dict[str, Any]], graph_path: Path) -> tuple[str, str]:
    from graphify.analyze import god_nodes, suggest_questions, surprising_connections
    from graphify.cluster import cluster, score_all
    from graphify.export import to_json
    from graphify.report import generate

    communities = cluster(native_graph) if native_graph else {}
    labels = {}
    for community, ids in communities.items():
        domains = [
            str(native_graph.nodes[nid].get("label", "")).removeprefix("Domain: ")
            for nid in ids if nid.startswith("domain__")
        ]
        if domains:
            labels[community] = " / ".join(domains[:2]).title()
        else:
            labels[community] = f"Cluster {community}: " + ", ".join(
                str(native_graph.nodes[nid].get("label", nid)) for nid in ids[:2]
            )
    detection = {
        "total_files": len(skills),
        "total_words": sum(len(skill["raw_text_lower"].split()) for skill in skills),
        "files": {"document": [skill["source_file"] for skill in skills]},
    }
    questions = suggest_questions(native_graph, communities, labels)
    report = generate(
        native_graph, communities, score_all(native_graph, communities), labels,
        god_nodes(native_graph), surprising_connections(native_graph, communities),
        detection, {"input": 0, "output": 0}, str(root), suggested_questions=questions,
    )
    graph_path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".graphify-", dir=graph_path.parent) as staged:
        candidate = Path(staged) / "graph.json"
        if not to_json(native_graph, communities, str(candidate), community_labels=labels, force=True):
            raise RuntimeError("Graphify did not export the authorized graph snapshot")
        graph_text = candidate.read_text(encoding="utf-8")
        _atomic_write_text(graph_path, graph_text)
    digest = hashlib.sha256(graph_text.encode("utf-8")).hexdigest()
    _atomic_write_text(
        graph_path.with_name(".graphify_labels.json"),
        json.dumps(labels, indent=2, ensure_ascii=False) + "\n",
    )
    return report, digest
