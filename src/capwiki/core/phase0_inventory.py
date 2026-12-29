"""Phase 0 Task 1: Unified canonical capability inventory, deduplication, and persistent queue."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from capwiki.core.registry import SOURCE_PRIORITY, configure_sqlite_connection
from capwiki.core.source_policy_superpowers import excluded_identifier, excluded_path, excluded_record

NON_ELABORABLE_DIAGNOSTIC_CAUSES = {
    "OUTSIDE_BOUNDARY",
    "UNREADABLE",
    "YAML_INVALID",
    "SCAN_ERROR",
    "BROKEN_LINK",
    "ROOT_UNAVAILABLE",
    "NAME_MISSING",
}


def _norm_key(value: str) -> str:
    return re.sub(r"[\s_-]+", "-", value.strip().casefold()).strip("-")


def _safe_resolve(path_str: str) -> str:
    if not path_str:
        return ""
    try:
        return str(Path(path_str).resolve())
    except OSError:
        return str(Path(path_str))


def _first_markdown_summary(text: str) -> str:
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line == "---":
            continue
        line = re.sub(r"^#+\s*", "", line).strip()
        if line:
            return line[:240]
    return ""


def _load_json_if_exists(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _skill_namespace(rec: dict) -> str:
    source = rec.get("source") or "unknown"
    plugin = rec.get("plugin") or ""
    if plugin:
        return f"{source}/{plugin}"
    return source


def _source_rank(rec: dict) -> tuple[int, str, str]:
    return (
        SOURCE_PRIORITY.get(rec.get("source") or "", 99),
        rec.get("plugin") or "",
        rec.get("path") or "",
    )


CLIENT_TABLES = {
    "plugin": "plugins", "mcp": "mcp_servers", "cli": "cli", "agent": "agents",
    "workflow": "workflows", "specialist_resource": "specialist_resources",
}


def client_revision(kind, key, clients):
    payload = json.dumps(clients, sort_keys=True)
    return hashlib.sha256(f"{kind}:{key}:{payload}".encode("utf-8")).hexdigest()


def build_canonical_inventory(vault: Path) -> dict:
    """Build unified canonical inventory from inventory.sqlite and authorized client catalogs."""
    vault = Path(vault)
    output_dir = vault / "output"
    inv_db_path = output_dir / "inventory.sqlite"

    items: list[dict] = []
    non_elaborable: list[dict] = []
    duplicates_consolidated = 0
    cold_index_total = 0
    awesome_index_total = 0
    catalog_coverage: dict[str, dict] = {}
    yaml_missing_recovered = 0

    if inv_db_path.is_file():
        db = configure_sqlite_connection(sqlite3.connect(inv_db_path, timeout=30.0))
        db.row_factory = sqlite3.Row
        try:
            skill_rows = [dict(r) for r in db.execute("SELECT * FROM skills") if not excluded_record(dict(r))]
            diag_rows = [dict(r) for r in db.execute("SELECT * FROM diagnostics") if not excluded_path(r["path"])]
            cat_rows = [dict(r) for r in db.execute("SELECT * FROM catalog_entries") if not any(
                excluded_path(r[key]) for key in ("declared_path", "resolved_path")
            )]
            alias_rows = [dict(r) for r in db.execute("SELECT * FROM aliases")]
        finally:
            db.close()

        # Index aliases and catalog memberships by target path (exact and resolved)
        aliases_by_path: dict[str, set[str]] = defaultdict(set)
        for row in alias_rows:
            tp = row.get("target_path") or ""
            ak = row.get("alias_key") or ""
            if tp and ak:
                aliases_by_path[tp.casefold()].add(ak)
                aliases_by_path[_safe_resolve(tp).casefold()].add(ak)

        catalogs_by_path: dict[str, set[str]] = defaultdict(set)
        for row in cat_rows:
            cat = row.get("catalog") or ""
            status = (row.get("status") or "UNKNOWN").upper()
            cov = catalog_coverage.setdefault(cat, {"total": 0})
            cov["total"] += 1
            cov[status.lower()] = cov.get(status.lower(), 0) + 1

            if status in {"MISSING", "BROKEN_LINK", "OUTSIDE_BOUNDARY"}:
                non_elaborable.append(
                    {
                        "kind": "skill",
                        "name": row.get("catalog_name") or row.get("short_name") or "",
                        "path": row.get("declared_path") or "",
                        "source": cat,
                        "reason": status,
                        "details": f"Catalog entry in {cat} has status {status}",
                    }
                )
            else:
                for p in (row.get("declared_path") or "", row.get("resolved_path") or ""):
                    if p:
                        catalogs_by_path[p.casefold()].add(cat)
                        catalogs_by_path[_safe_resolve(p).casefold()].add(cat)

        cold_index_total = catalog_coverage.get("cold_index", {}).get("total", 0)
        awesome_index_total = catalog_coverage.get("awesome_index", {}).get("total", 0)

        # Track resolved paths already present in skills table
        covered_resolved_paths: set[str] = set()
        for r in skill_rows:
            r["resolved_path"] = _safe_resolve(r.get("path") or "")
            covered_resolved_paths.add(r["resolved_path"].casefold())

        # Process diagnostics (deduplicating mirrors by resolved path)
        diag_by_resolved: dict[str, list[dict]] = defaultdict(list)
        for d in diag_rows:
            rp = _safe_resolve(d.get("path") or "")
            diag_by_resolved[rp.casefold()].append({**d, "resolved_path": rp})

        for rp_key, group in sorted(diag_by_resolved.items()):
            primary_diag = sorted(group, key=lambda x: x.get("path") or "")[0]
            cause = (primary_diag.get("cause") or "SCAN_ERROR").upper()
            if cause == "YAML_MISSING":
                if rp_key in covered_resolved_paths:
                    continue
                target_file = Path(primary_diag["resolved_path"])
                if target_file.is_file():
                    try:
                        content = target_file.read_bytes()
                        text = content.decode("utf-8-sig").strip()
                    except (OSError, UnicodeError) as exc:
                        non_elaborable.append(
                            {
                                "kind": "skill",
                                "name": target_file.parent.name,
                                "path": primary_diag["path"],
                                "source": "diagnostics",
                                "reason": "UNREADABLE",
                                "details": str(exc),
                            }
                        )
                        continue
                    if not text:
                        non_elaborable.append(
                            {
                                "kind": "skill",
                                "name": target_file.parent.name,
                                "path": primary_diag["path"],
                                "source": "diagnostics",
                                "reason": "UNREADABLE",
                                "details": "Empty SKILL.md without YAML frontmatter",
                            }
                        )
                        continue
                    digest = hashlib.sha256(content).hexdigest()
                    name = target_file.parent.name
                    key = _norm_key(name)
                    desc = _first_markdown_summary(text)
                    skill_rows.append(
                        {
                            "name": name,
                            "key": key,
                            "description": desc,
                            "source": "cold",
                            "plugin": "",
                            "version": "",
                            "path": str(target_file),
                            "resolved_path": str(target_file),
                            "digest": digest,
                            "modified": 0,
                            "size": len(content),
                            "compliance": "YAML_MISSING_RECOVERED",
                        }
                    )
                    covered_resolved_paths.add(rp_key)
                    yaml_missing_recovered += 1
                    duplicates_consolidated += max(0, len(group) - 1)
                else:
                    non_elaborable.append(
                        {
                            "kind": "skill",
                            "name": target_file.parent.name,
                            "path": primary_diag["path"],
                            "source": "diagnostics",
                            "reason": "MISSING",
                            "details": primary_diag.get("error") or "YAML_MISSING file not found",
                        }
                    )
            else:
                non_elaborable.append(
                    {
                        "kind": "skill",
                        "name": Path(primary_diag["path"]).parent.name if primary_diag.get("path") else "",
                        "path": primary_diag.get("path") or "",
                        "source": "diagnostics",
                        "reason": cause if cause in NON_ELABORABLE_DIAGNOSTIC_CAUSES else "SCAN_ERROR",
                        "details": primary_diag.get("error") or "",
                        "mirrors_count": len(group) - 1,
                    }
                )

        # Deduplicate exact skill mirrors by (key, digest)
        groups_by_key_digest: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for r in skill_rows:
            k = r.get("key") or _norm_key(r.get("name") or "")
            d = r.get("digest") or ""
            groups_by_key_digest[(k, d)].append(r)

        # Count distinct digests per key to detect homonyms
        digests_per_key: dict[str, set[str]] = defaultdict(set)
        for k, d in groups_by_key_digest:
            digests_per_key[k].add(d)

        previous = _load_json_if_exists(output_dir / "phase0-canonical-inventory.json")
        previous_ids: dict[tuple[str, str], set[str]] = defaultdict(set)
        for item in previous.get("items", []):
            if item.get("kind") == "skill" and item.get("source_path") and item.get("canonical_id"):
                previous_ids[(item["key"], item["source_path"].casefold())].add(item["canonical_id"])

        historical: dict[tuple[str, str], str] = {}
        for (key, digest), group in groups_by_key_digest.items():
            matching = set().union(*(previous_ids[(key, row["path"].casefold())] for row in group))
            if len(matching) == 1:
                historical[(key, digest)] = next(iter(matching))
        allocations = Counter(historical.values())
        historical = {group: cid for group, cid in historical.items() if allocations[cid] == 1}
        used_canonical_ids: set[str] = set(historical.values())
        for (k, d), group in sorted(groups_by_key_digest.items()):
            ordered = sorted(group, key=_source_rank)
            primary = ordered[0]
            mirrors = ordered[1:]
            duplicates_consolidated += len(mirrors)

            namespace = _skill_namespace(primary)
            is_homonym = len(digests_per_key[k]) > 1
            cid = historical.get((k, d))
            if cid is None:
                base = f"skill::{namespace}/{k}" if is_homonym else f"skill::{k}"
                cid = base
                suffix_len = 8
                while cid in used_canonical_ids:
                    if suffix_len > len(d):
                        raise ValueError(f"Unable to allocate a unique canonical identity for {base}")
                    cid = f"{base}@{d[:suffix_len]}"
                    suffix_len += 1
            used_canonical_ids.add(cid)

            all_aliases: set[str] = set()
            all_catalogs: set[str] = set()
            for rec in ordered:
                for p in (rec.get("path") or "", rec.get("resolved_path") or ""):
                    if p:
                        all_aliases.update(aliases_by_path.get(p.casefold(), ()))
                        all_catalogs.update(catalogs_by_path.get(p.casefold(), ()))

            items.append(
                {
                    "canonical_id": cid,
                    "kind": "skill",
                    "key": k,
                    "name": primary.get("name") or k,
                    "namespace": namespace,
                    "description": primary.get("description") or "",
                    "source": primary.get("source") or "",
                    "source_path": primary.get("path") or "",
                    "resolved_path": primary.get("resolved_path") or "",
                    "digest": d,
                    "compliance": primary.get("compliance") or "STANDARD",
                    "plugin": primary.get("plugin") or "",
                    "version": primary.get("version") or "",
                    "mirrors": [
                        {
                            "source": m.get("source") or "",
                            "path": m.get("path") or "",
                            "plugin": m.get("plugin") or "",
                            "version": m.get("version") or "",
                        }
                        for m in mirrors
                    ],
                    "aliases": sorted(all_aliases),
                    "catalogs": sorted(all_catalogs),
                    "is_homonym": is_homonym,
                }
            )

    # Ingest authorized client catalogs (plugins, mcp, cli, agents, workflows, specialist_resources)
    client_catalogs = [
        ("antigravity", _load_json_if_exists(output_dir / "antigravity-client-catalog.json")),
        ("codex", _load_json_if_exists(output_dir / "codex-client-catalog.json")),
    ]

    for kind, table_key in CLIENT_TABLES.items():
        merged: dict[str, dict] = {}
        for client_name, catalog in client_catalogs:
            table = catalog.get(table_key)
            if not isinstance(table, dict):
                continue
            for raw_name, status in sorted(table.items()):
                if kind == "plugin" and excluded_identifier(f"plugin:{raw_name}"):
                    continue
                k = _norm_key(raw_name)
                if not k:
                    continue
                entry = merged.setdefault(
                    k,
                    {
                        "name": raw_name,
                        "key": k,
                        "clients": {},
                        "aliases": set(),
                    },
                )
                entry["clients"][client_name] = str(status)
                if raw_name != entry["name"]:
                    entry["aliases"].add(raw_name)

        for k, entry in sorted(merged.items()):
            digest = client_revision(kind, k, entry["clients"])
            primary_client = "antigravity" if "antigravity" in entry["clients"] else sorted(entry["clients"])[0]
            source_path = str(output_dir / f"{primary_client}-client-catalog.json")
            items.append(
                {
                    "canonical_id": f"{kind}::{k}",
                    "kind": kind,
                    "key": k,
                    "name": entry["name"],
                    "namespace": f"{kind}/{primary_client}",
                    "description": f"{kind.replace('_', ' ').title()} capability `{entry['name']}`",
                    "source": f"{primary_client}_client_catalog",
                    "source_path": source_path,
                    "resolved_path": _safe_resolve(source_path),
                    "digest": digest,
                    "compliance": "STANDARD",
                    "plugin": "",
                    "version": "",
                    "mirrors": [],
                    "aliases": sorted(entry["aliases"]),
                    "catalogs": [],
                    "clients": entry["clients"],
                    "is_homonym": False,
                }
            )

    by_kind: dict[str, int] = defaultdict(int)
    for item in items:
        by_kind[item["kind"]] += 1

    denominator = len(items)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "vault": str(vault),
        "unique_elaborable_denominator": denominator,
        "denominator": denominator,
        "by_kind": dict(sorted(by_kind.items())),
        "duplicates_consolidated": duplicates_consolidated,
        "yaml_missing_recovered": yaml_missing_recovered,
        "non_elaborable_count": len(non_elaborable),
        "cold_index_total": cold_index_total,
        "awesome_index_total": awesome_index_total,
        "catalog_coverage": catalog_coverage,
        "non_elaborable": non_elaborable,
        "items": items,
    }


def init_queue_db(db_path: Path, inventory: dict, *, mark_removed: bool = False) -> dict:
    """Initialize or idempotently update output/phase0-queue.sqlite from canonical inventory."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat()

    db = configure_sqlite_connection(sqlite3.connect(db_path, timeout=30.0))
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS queue_items(
                    canonical_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    namespace TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    digest TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    batch_id TEXT DEFAULT '',
                    attempts INTEGER DEFAULT 0,
                    reason TEXT DEFAULT '',
                    updated_at TEXT NOT NULL
                )
                """
            )
            db.execute("CREATE INDEX IF NOT EXISTS idx_queue_status_kind ON queue_items(status, kind)")

            existing = {
                row["canonical_id"]: dict(row)
                for row in db.execute("SELECT canonical_id, digest, status FROM queue_items")
            }

            inserted = 0
            updated = 0
            revived = 0
            removed = 0
            active_cids: set[str] = set()
            for item in inventory.get("items", []):
                cid = item["canonical_id"]
                active_cids.add(cid)
                prev = existing.get(cid)
                if prev is None:
                    db.execute(
                        """
                        INSERT INTO queue_items(
                            canonical_id, kind, namespace, source_path, digest,
                            status, batch_id, attempts, reason, updated_at
                        ) VALUES (?, ?, ?, ?, ?, 'PENDING', '', 0, '', ?)
                        """,
                        (cid, item["kind"], item["namespace"], item["source_path"], item["digest"], now),
                    )
                    inserted += 1
                elif prev["status"] == "REMOVED":
                    new_status = "PENDING_UPDATE" if prev["digest"] != item["digest"] else "PENDING"
                    db.execute(
                        """
                        UPDATE queue_items
                        SET kind=?, namespace=?, source_path=?, digest=?, status=?, reason='', updated_at=?
                        WHERE canonical_id=?
                        """,
                        (item["kind"], item["namespace"], item["source_path"], item["digest"], new_status, now, cid),
                    )
                    revived += 1
                elif prev["digest"] != item["digest"]:
                    new_status = "PENDING_UPDATE" if prev["status"] == "DONE" else "PENDING"
                    db.execute(
                        """
                        UPDATE queue_items
                        SET kind=?, namespace=?, source_path=?, digest=?, status=?, updated_at=?
                        WHERE canonical_id=?
                        """,
                        (item["kind"], item["namespace"], item["source_path"], item["digest"], new_status, now, cid),
                    )
                    updated += 1

            if mark_removed:
                absent_cids = [
                    cid
                    for cid, row in existing.items()
                    if cid not in active_cids and row["status"] != "REMOVED"
                ]
                if absent_cids:
                    db.executemany(
                        "UPDATE queue_items SET status='REMOVED', batch_id='', reason='resource_removed', updated_at=? WHERE canonical_id=?",
                        ((now, cid) for cid in absent_cids),
                    )
                    removed = len(absent_cids)

        total = db.execute("SELECT COUNT(*) FROM queue_items").fetchone()[0]
        pending = db.execute(
            "SELECT COUNT(*) FROM queue_items WHERE status IN ('PENDING', 'PENDING_UPDATE')"
        ).fetchone()[0]
        by_kind = {
            row["kind"]: row["n"]
            for row in db.execute("SELECT kind, COUNT(*) AS n FROM queue_items GROUP BY kind ORDER BY kind")
        }
    finally:
        db.close()

    return {
        "db_path": str(db_path),
        "total": total,
        "pending": pending,
        "inserted": inserted,
        "updated": updated,
        "revived": revived,
        "removed": removed,
        "by_kind": by_kind,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build Phase 0 canonical inventory and queue DB.")
    parser.add_argument("--vault", required=True, help="Path to Agent Capability Wiki vault")
    args = parser.parse_args(argv)

    vault = Path(args.vault)
    output_dir = vault / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    inventory = build_canonical_inventory(vault)
    inv_path = output_dir / "phase0-canonical-inventory.json"
    inv_path.write_text(json.dumps(inventory, indent=2, ensure_ascii=False), encoding="utf-8")

    queue_summary = init_queue_db(output_dir / "phase0-queue.sqlite", inventory)
    summary = {
        "inventory_path": str(inv_path),
        "unique_elaborable_denominator": inventory["unique_elaborable_denominator"],
        "by_kind": inventory["by_kind"],
        "duplicates_consolidated": inventory["duplicates_consolidated"],
        "yaml_missing_recovered": inventory["yaml_missing_recovered"],
        "non_elaborable_count": inventory["non_elaborable_count"],
        "cold_index_total": inventory["cold_index_total"],
        "awesome_index_total": inventory["awesome_index_total"],
        "catalog_coverage": inventory["catalog_coverage"],
        "queue": queue_summary,
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
