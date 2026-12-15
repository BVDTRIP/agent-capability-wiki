from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _normalize_key(value: str) -> str:
    return value.strip().lower().replace("_", "-")


def _file_sha256(path_str: str, cache: dict[str, str | None]) -> str | None:
    if not path_str:
        return None
    if path_str in cache:
        return cache[path_str]
    p = Path(path_str)
    if not p.exists() or not p.is_file():
        cache[path_str] = None
        return None
    try:
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        digest = None
    cache[path_str] = digest
    return digest


def _extract_summary(entry: dict[str, Any]) -> str:
    summary = str(entry.get("summary") or "").strip()
    if summary:
        return summary
    capabilities = entry.get("capabilities")
    if isinstance(capabilities, list) and capabilities:
        return str(capabilities[0]).strip()
    return ""


def _resolve_neighbor_ids(
    raw_neighbors: list[Any],
    by_canonical_id: dict[str, dict[str, Any]],
    by_norm_key: dict[str, list[dict[str, Any]]],
    source_canonical_id: str,
) -> list[str]:
    resolved: list[str] = []
    seen: set[str] = set()
    for raw in raw_neighbors:
        if not isinstance(raw, str) or not raw.strip():
            continue
        token = raw.strip()
        targets: list[str] = []
        if token in by_canonical_id:
            targets = [token]
        else:
            norm = _normalize_key(token)
            candidates = by_norm_key.get(norm, [])
            if len(candidates) == 1:
                targets = [candidates[0]["canonical_id"]]
        for target_id in targets:
            if target_id == source_canonical_id or target_id in seen:
                continue
            seen.add(target_id)
            resolved.append(target_id)
    return resolved


def reconcile_carbon_graphify(vault: Path, inventory: dict[str, Any]) -> dict[str, Any]:
    vault = Path(vault)
    items: list[dict[str, Any]] = list(inventory.get("items") or [])

    carbon_path = vault / "output" / "carbon-semantic-index.json"
    carbon_index: dict[str, Any] = {}
    if carbon_path.exists():
        carbon_index = json.loads(carbon_path.read_text(encoding="utf-8"))

    matrix_path = vault / "output" / "semantic-migration-matrix.json"
    migration_matrix: dict[str, Any] = {}
    if matrix_path.exists():
        migration_matrix = json.loads(matrix_path.read_text(encoding="utf-8"))

    by_canonical_id: dict[str, dict[str, Any]] = {}
    by_norm_key: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        cid = item["canonical_id"]
        by_canonical_id[cid] = item
        for field in ("key", "name"):
            raw_val = item.get(field)
            if isinstance(raw_val, str) and raw_val.strip():
                norm = _normalize_key(raw_val)
                bucket = by_norm_key.setdefault(norm, [])
                if item not in bucket:
                    bucket.append(item)

    sha_cache: dict[str, str | None] = {}
    matched_valid: dict[str, dict[str, Any]] = {}
    contradictions: list[dict[str, Any]] = []
    obsolete_not_found: list[dict[str, Any]] = []
    obsolete_seen: set[str] = set()
    contradiction_cids: set[str] = set()
    verified_relations: list[dict[str, Any]] = []
    relation_seen: set[tuple[str, str, str]] = set()

    for carbon_key, entry in carbon_index.items():
        if not isinstance(entry, dict):
            continue
        entry_name = str(entry.get("name") or carbon_key).strip()
        provenance = str(entry.get("provenance") or "carbon_semantic_index")
        carbon_rev = str(entry.get("source_revision") or "").strip()

        candidates = (
            by_norm_key.get(_normalize_key(carbon_key))
            or by_norm_key.get(_normalize_key(entry_name))
            or []
        )

        if not candidates:
            norm_name = _normalize_key(entry_name)
            if norm_name not in obsolete_seen:
                obsolete_seen.add(norm_name)
                obsolete_not_found.append(
                    {
                        "carbon_key": carbon_key,
                        "name": entry_name,
                        "status": "NOT_FOUND",
                        "provenance": provenance,
                        "reason": "Carbon entry not present in canonical inventory",
                    }
                )
            continue

        # Evaluate live file existence and digests for candidate inventory items
        live_candidates: list[tuple[dict[str, Any], str | None]] = []
        for cand in candidates:
            path_str = str(cand.get("resolved_path") or cand.get("source_path") or "")
            live_digest = _file_sha256(path_str, sha_cache)
            if live_digest is not None:
                live_candidates.append((cand, live_digest))

        if not live_candidates:
            norm_name = _normalize_key(entry_name)
            if norm_name not in obsolete_seen:
                obsolete_seen.add(norm_name)
                obsolete_not_found.append(
                    {
                        "carbon_key": carbon_key,
                        "name": entry_name,
                        "status": "NOT_FOUND",
                        "provenance": provenance,
                        "reason": "Source file missing on disk",
                    }
                )
            continue

        digest_matches = [(cand, digest) for cand, digest in live_candidates
                          if carbon_rev and carbon_rev == digest]
        if len(digest_matches) > 1:
            obsolete_not_found.append({
                "carbon_key": carbon_key, "status": "AMBIGUOUS_SOURCE",
                "candidate_ids": sorted(cand["canonical_id"] for cand, _ in digest_matches),
            })
            continue

        if digest_matches:
            matched_cand = digest_matches[0]
            cand, live_digest = matched_cand
            cid = cand["canonical_id"]
            raw_neighbors = entry.get("graph_neighbors") or []
            verified_neighbors = _resolve_neighbor_ids(
                raw_neighbors if isinstance(raw_neighbors, list) else [],
                by_canonical_id,
                by_norm_key,
                cid,
            )
            matched_valid[cid] = {
                "canonical_id": cid,
                "carbon_key": carbon_key,
                "name": entry_name,
                "summary": _extract_summary(entry),
                "aliases": list(entry.get("aliases") or []),
                "domains": list(entry.get("domains") or []),
                "capabilities": list(entry.get("capabilities") or []),
                "when_to_use": list(entry.get("when_to_use") or []),
                "graph_community": str(entry.get("graph_community") or ""),
                "graph_neighbors": verified_neighbors,
                "provenance": provenance,
                "source_revision": carbon_rev,
                "index_revision": carbon_rev,
                "extraction_revision": entry.get("original_source_revision"),
                "semantic_review": "NOT_VERIFIED",
                "live_digest": live_digest,
                "validation_status": "VERIFIED_MATCH",
            }
            for target_id in verified_neighbors:
                rel_key = (cid, target_id, "graph_neighbor")
                if rel_key not in relation_seen:
                    relation_seen.add(rel_key)
                    verified_relations.append(
                        {
                            "source": cid,
                            "target": target_id,
                            "relation_type": "graph_neighbor",
                            "provenance": provenance,
                        }
                    )
        else:
            for cand, live_digest in live_candidates:
                cid = cand["canonical_id"]
                contradiction_cids.add(cid)
                contradictions.append(
                    {
                        "canonical_id": cid,
                        "carbon_key": carbon_key,
                        "name": entry_name,
                        "provenance": provenance,
                        "carbon_revision": carbon_rev,
                        "live_digest": live_digest,
                        "inventory_digest": str(cand.get("digest") or ""),
                        "reason": "SOURCE_DIGEST_DIVERGED",
                        "inline_warning": (
                            f"> ⚠️ Contradiction: Carbon source_revision ({carbon_rev[:12]}) "
                            f"diverges from live source digest ({(live_digest or '')[:12]})."
                        ),
                    }
                )

    # Incorporate obsolete entries from semantic-migration-matrix.json without creating ghosts
    matrix_obsolete = (migration_matrix.get("samples") or {}).get("obsolete") or []
    for obs in matrix_obsolete:
        if not isinstance(obs, dict):
            continue
        obs_name = str(obs.get("name") or "").strip()
        if not obs_name:
            continue
        norm_name = _normalize_key(obs_name)
        if norm_name in obsolete_seen or norm_name in by_norm_key:
            continue
        obsolete_seen.add(norm_name)
        obsolete_not_found.append(
            {
                "carbon_key": obs_name,
                "name": obs_name,
                "status": str(obs.get("status") or "NOT_FOUND"),
                "provenance": str(obs.get("source") or "semantic_migration_matrix"),
                "reason": "Marked NOT_FOUND in semantic-migration-matrix",
            }
        )

    unmatched_needs_fresh_extraction: list[dict[str, Any]] = []
    for item in items:
        cid = item["canonical_id"]
        if cid in matched_valid:
            continue
        reason = (
            "contradiction_needs_live_extraction"
            if cid in contradiction_cids
            else "no_carbon_entry"
        )
        unmatched_needs_fresh_extraction.append(
            {
                "canonical_id": cid,
                "kind": item.get("kind", ""),
                "name": item.get("name", ""),
                "namespace": item.get("namespace", ""),
                "source_path": item.get("source_path", ""),
                "digest": item.get("digest", ""),
                "reason": reason,
            }
        )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "vault": str(vault),
        "counts": {
            "total_inventory_items": len(items),
            "carbon_entries_processed": len(carbon_index),
            "matched_valid": len(matched_valid),
            "contradictions": len(contradictions),
            "obsolete_not_found": len(obsolete_not_found),
            "unmatched_needs_fresh_extraction": len(unmatched_needs_fresh_extraction),
            "verified_relations": len(verified_relations),
        },
        "matched_valid": matched_valid,
        "contradictions": contradictions,
        "obsolete_not_found": obsolete_not_found,
        "unmatched_needs_fresh_extraction": unmatched_needs_fresh_extraction,
        "verified_relations": verified_relations,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reconcile Carbon & Graphify semantic index against canonical inventory."
    )
    parser.add_argument(
        "--vault",
        type=Path,
        default=Path(r"D:\Agent Capability Wiki"),
        help="Path to the Agent Capability Wiki vault",
    )
    args = parser.parse_args(argv)
    vault = args.vault.resolve()

    inv_path = vault / "output" / "phase0-canonical-inventory.json"
    inventory = json.loads(inv_path.read_text(encoding="utf-8"))
    result = reconcile_carbon_graphify(vault, inventory)

    out_path = vault / "output" / "phase0-carbon-reconciliation.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

    print(json.dumps(result["counts"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
