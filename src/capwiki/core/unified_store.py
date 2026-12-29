"""Arch B Unified Canonical Core SQLite WAL store (`output/capwiki.sqlite`) and offline pre-builder."""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from capwiki.core.registry import SOURCE_PRIORITY, configure_sqlite_connection, normalized

SCHEMA_VERSION = "archb-v1"

EDGE_TYPE_WEIGHTS: dict[str, float] = {
    "belongs_to_plugin": 1.0,
    "requires": 0.95,
    "requires_mcp_tool": 0.90,
    "workflow_next": 0.90,
    "subrouter_child": 0.85,
    "graph_neighbor": 0.80,
    "exposes_mcp_server": 0.75,
    "plugin_mcp_server": 0.75,
    "complementary": 0.70,
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS entities(
    canonical_id TEXT PRIMARY KEY,
    key TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    provenance TEXT NOT NULL,
    digest TEXT,
    primary_path TEXT,
    domain TEXT,
    description TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'active',
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS mirrors(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_id TEXT NOT NULL REFERENCES entities(canonical_id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    digest TEXT,
    path TEXT NOT NULL,
    source TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    is_primary INTEGER NOT NULL DEFAULT 0,
    UNIQUE(canonical_id, path)
);

CREATE TABLE IF NOT EXISTS edges(
    src_id TEXT NOT NULL,
    dst_id TEXT NOT NULL,
    edge_type TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 1.0,
    source TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY(src_id, dst_id, edge_type)
);

CREATE VIRTUAL TABLE IF NOT EXISTS fts_entities USING fts5(
    canonical_id UNINDEXED,
    name,
    key,
    domain,
    description,
    neighbors,
    tokenize='porter unicode61'
);

CREATE TABLE IF NOT EXISTS receipts(
    receipt_type TEXT NOT NULL,
    key_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    recorded_at REAL NOT NULL,
    PRIMARY KEY(receipt_type, key_id)
);

CREATE TABLE IF NOT EXISTS sync_meta(
    meta_key TEXT PRIMARY KEY,
    meta_value TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_entities_key ON entities(key);
CREATE INDEX IF NOT EXISTS idx_mirrors_key_digest ON mirrors(key, digest);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src_id);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst_id);
CREATE INDEX IF NOT EXISTS idx_edges_type ON edges(edge_type);
"""

_FTS_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def _open_rw_connection(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    try:
        configure_sqlite_connection(conn)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.row_factory = sqlite3.Row
        return conn
    except Exception:
        conn.close()
        raise


def _open_ro_source(db_path: Path, *, immutable: bool = False) -> sqlite3.Connection:
    suffix = "?mode=ro&immutable=1" if immutable else "?mode=ro"
    uri = f"{db_path.resolve().as_uri()}{suffix}"
    conn = sqlite3.connect(uri, uri=True, timeout=30.0)
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        conn.row_factory = sqlite3.Row
        return conn
    except Exception:
        conn.close()
        raise


def _norm_path(path_value: str | None) -> str:
    if not path_value:
        return ""
    return os.path.normcase(os.path.normpath(str(path_value)))


def _source_priority(source: str | None) -> int:
    if not source:
        return 100
    return int(SOURCE_PRIORITY.get(source, 100))


def _file_stamp(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    st = path.stat()
    mtime_ns = st.st_mtime_ns
    wal_size = 0
    wal_path = Path(f"{path}-wal")
    if wal_path.is_file():
        try:
            wst = wal_path.stat()
            if wst.st_size > 0:
                mtime_ns = max(mtime_ns, wst.st_mtime_ns)
                wal_size = wst.st_size
        except OSError:
            pass
    stamp: dict[str, Any] = {"exists": True, "size": st.st_size, "mtime_ns": mtime_ns}
    if wal_size > 0:
        stamp["wal_size"] = wal_size
    return stamp


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _is_sqlite_file(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def _backup_replace_sqlite(src: Path, dst: Path) -> None:
    """Fallback online backup when Windows file locks prevent os.replace()."""
    src_conn = _open_ro_source(src, immutable=True)
    dst_conn: sqlite3.Connection | None = None
    try:
        dst_conn = _open_rw_connection(dst)
        src_conn.backup(dst_conn)
        try:
            dst_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            dst_conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
    finally:
        if dst_conn is not None:
            try:
                dst_conn.close()
            except Exception:
                pass
        try:
            src_conn.close()
        except Exception:
            pass
    for suffix in ("", "-wal", "-shm"):
        _safe_unlink(Path(f"{src}{suffix}"))


def _atomic_replace_windows_safe(src: Path, dst: Path, *, retries: int = 4, base_delay: float = 0.02) -> None:
    wal_path = Path(f"{dst}-wal")
    shm_path = Path(f"{dst}-shm")
    if dst.is_file() and (wal_path.exists() or shm_path.exists()) and _is_sqlite_file(dst) and _is_sqlite_file(src):
        _backup_replace_sqlite(src, dst)
        return
    last_err: OSError | None = None
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            _safe_unlink(wal_path)
            _safe_unlink(shm_path)
            return
        except PermissionError as exc:
            last_err = exc
            time.sleep(base_delay * (attempt + 1))
    if dst.is_file():
        _backup_replace_sqlite(src, dst)
        return
    if last_err is not None:
        raise last_err


def _resolve_entity_ref(
    ref: str | None,
    *,
    by_id: dict[str, str],
    by_kind_key: dict[tuple[str, str], str],
    by_key: dict[str, str],
    gateway_id_map: dict[str, str],
) -> str | None:
    if not ref:
        return None
    ref = str(ref).strip()
    if not ref:
        return None
    if ref in by_id:
        return by_id[ref]
    if ref in gateway_id_map:
        return gateway_id_map[ref]

    # Parse prefixed forms like "plugin::antigravity_plugins/foo" or "skill::cold/bar@1234"
    if "::" in ref:
        kind_part, rest = ref.split("::", 1)
        kind_norm = kind_part.strip().lower()
        if kind_norm == "mcp_server":
            kind_norm = "mcp"
        rest_no_hash = rest.split("@", 1)[0]
        tail = rest_no_hash.rsplit("/", 1)[-1]
        for candidate_key in (rest_no_hash, tail):
            nk = normalized(candidate_key)
            if (kind_norm, nk) in by_kind_key:
                return by_kind_key[(kind_norm, nk)]
        candidate_id = f"{kind_norm}::{normalized(tail)}"
        if candidate_id in by_id:
            return by_id[candidate_id]
        if kind_norm in ("skill", "plugin", "mcp", "cli") and normalized(tail) in by_key:
            return by_key[normalized(tail)]
        return None

    nk = normalized(ref)
    if nk in by_key:
        return by_key[nk]
    return None


def _populate_entities_and_mirrors(
    vault: Path,
    now_ts: float,
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, dict[str, dict[str, Any]]],
    list[tuple[str, str, str, str]],
    dict[str, str],
    dict[str, Any],
]:
    out = vault / "output"
    entities: dict[str, dict[str, Any]] = {}
    mirrors_by_cid: dict[str, dict[str, dict[str, Any]]] = {}
    inline_neighbors: list[tuple[str, str, str, str]] = []
    gateway_id_map: dict[str, str] = {}
    stamps: dict[str, Any] = {}

    by_key_digest: dict[tuple[str, str], str] = {}
    by_path: dict[str, str] = {}
    by_key_first: dict[str, str] = {}

    def _add_mirror(cid: str, key: str, digest: str | None, path: str | None, source: str | None) -> None:
        if not path:
            return
        norm_p = _norm_path(path)
        if not norm_p:
            return
        src = source or "unknown"
        prio = _source_priority(src)
        bucket = mirrors_by_cid.setdefault(cid, {})
        existing = bucket.get(norm_p)
        if existing is None or prio < existing["priority"]:
            bucket[norm_p] = {
                "canonical_id": cid,
                "key": key,
                "digest": digest,
                "path": str(path),
                "source": src,
                "priority": prio,
            }
        by_path.setdefault(norm_p, cid)

    # 1. Load phase0-canonical-inventory.json (optional)
    canonical_path = out / "phase0-canonical-inventory.json"
    stamps["phase0-canonical-inventory.json"] = _file_stamp(canonical_path)
    if canonical_path.is_file():
        data = json.loads(canonical_path.read_text(encoding="utf-8"))
        for item in data.get("items", []):
            cid = str(item.get("canonical_id") or "").strip()
            if not cid:
                continue
            key = str(item.get("key") or normalized(str(item.get("name") or cid)))
            name = str(item.get("name") or key)
            kind = str(item.get("kind") or "skill")
            provenance = str(item.get("source") or item.get("namespace") or "unknown")
            digest = item.get("digest") or None
            primary_path = item.get("resolved_path") or item.get("source_path") or None
            domain = str(item.get("domain") or "") or None
            description = str(item.get("description") or "")
            meta = {
                k: item[k]
                for k in ("namespace", "plugin", "version", "compliance", "aliases", "catalogs", "clients", "is_homonym")
                if k in item and item[k] not in (None, "", [])
            }
            entities[cid] = {
                "canonical_id": cid,
                "key": key,
                "name": name,
                "kind": kind,
                "provenance": provenance,
                "digest": digest,
                "primary_path": str(primary_path) if primary_path else None,
                "domain": domain,
                "description": description,
                "metadata": meta,
                "status": "active",
                "updated_at": now_ts,
            }
            if digest:
                by_key_digest.setdefault((normalized(key), str(digest)), cid)
            by_key_first.setdefault(normalized(key), cid)

            if primary_path:
                _add_mirror(cid, key, digest, str(primary_path), provenance)
            src_path = item.get("source_path")
            if src_path and _norm_path(src_path) != _norm_path(primary_path):
                _add_mirror(cid, key, digest, str(src_path), provenance)
            for m in item.get("mirrors") or []:
                if isinstance(m, dict) and m.get("path"):
                    _add_mirror(cid, key, digest, str(m["path"]), str(m.get("source") or "cold_mirror"))
            for nb in item.get("graph_neighbors") or item.get("neighbors") or []:
                if isinstance(nb, str) and nb.strip():
                    inline_neighbors.append((cid, nb.strip(), "graph_neighbor", "canonical_inventory"))
        for rel in data.get("verified_relations") or data.get("edges") or []:
            if isinstance(rel, dict) and rel.get("source") and rel.get("target"):
                inline_neighbors.append(
                    (
                        str(rel["source"]),
                        str(rel["target"]),
                        str(rel.get("relation_type") or rel.get("edge_type") or "graph_neighbor"),
                        str(rel.get("provenance") or "canonical_inventory"),
                    )
                )

    # 2. Load live inventory.sqlite skills table (optional, read-only)
    inv_path = out / "inventory.sqlite"
    stamps["inventory.sqlite"] = _file_stamp(inv_path)
    if inv_path.is_file():
        con = _open_ro_source(inv_path)
        try:
            has_skills = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='skills'"
            ).fetchone()
            if has_skills:
                for row in con.execute(
                    "SELECT name, key, description, source, plugin, version, path, digest, compliance FROM skills"
                ):
                    r_key = str(row["key"] or normalized(str(row["name"] or "")))
                    nk = normalized(r_key)
                    r_digest = row["digest"] or None
                    r_path = str(row["path"] or "")
                    r_source = str(row["source"] or "unknown")
                    norm_p = _norm_path(r_path)

                    cid: str | None = None
                    if r_digest and (nk, str(r_digest)) in by_key_digest:
                        cid = by_key_digest[(nk, str(r_digest))]
                    elif norm_p and norm_p in by_path:
                        cid = by_path[norm_p]
                    elif not r_digest and nk in by_key_first:
                        cid = by_key_first[nk]

                    if cid is None:
                        base_cid = f"skill::{nk}"
                        if base_cid in entities and r_digest:
                            cid = f"{base_cid}@{str(r_digest)[:8]}"
                        else:
                            cid = base_cid
                        if cid not in entities:
                            meta = {}
                            if row["plugin"]:
                                meta["plugin"] = row["plugin"]
                            if row["version"]:
                                meta["version"] = row["version"]
                            if row["compliance"]:
                                meta["compliance"] = row["compliance"]
                            entities[cid] = {
                                "canonical_id": cid,
                                "key": r_key,
                                "name": str(row["name"] or r_key),
                                "kind": "skill",
                                "provenance": r_source,
                                "digest": r_digest,
                                "primary_path": r_path or None,
                                "domain": None,
                                "description": str(row["description"] or ""),
                                "metadata": meta,
                                "status": "active",
                                "updated_at": now_ts,
                            }
                            if r_digest:
                                by_key_digest.setdefault((nk, str(r_digest)), cid)
                            by_key_first.setdefault(nk, cid)

                    _add_mirror(cid, r_key, r_digest, r_path, r_source)
        finally:
            con.close()

    # 3. Enrich domain and gateway ID mappings from skill_gateway.sqlite (optional, read-only)
    gw_path = out / "skill_gateway.sqlite"
    stamps["skill_gateway.sqlite"] = _file_stamp(gw_path)
    if gw_path.is_file():
        con = _open_ro_source(gw_path)
        try:
            tables = {
                r[0]
                for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if "gateway_skills" in tables:
                cols = {r[1] for r in con.execute("PRAGMA table_info(gateway_skills)")}
                sel_cols = [c for c in ("skill_id", "key", "path", "domain") if c in cols]
                if "skill_id" in sel_cols:
                    for row in con.execute(f"SELECT {', '.join(sel_cols)} FROM gateway_skills"):
                        sid = str(row["skill_id"])
                        r_path = str(row["path"]) if "path" in cols and row["path"] else ""
                        r_key = str(row["key"]) if "key" in cols and row["key"] else ""
                        r_domain = str(row["domain"]) if "domain" in cols and row["domain"] else ""

                        matched_cid = None
                        if r_path and _norm_path(r_path) in by_path:
                            matched_cid = by_path[_norm_path(r_path)]
                        elif sid in entities:
                            matched_cid = sid
                        elif r_key and normalized(r_key) in by_key_first:
                            matched_cid = by_key_first[normalized(r_key)]

                        if matched_cid:
                            gateway_id_map[sid] = matched_cid
                            if r_domain and not entities[matched_cid].get("domain"):
                                entities[matched_cid]["domain"] = r_domain

            if "gateway_plugins" in tables:
                cols = {r[1] for r in con.execute("PRAGMA table_info(gateway_plugins)")}
                if "plugin_id" in cols and "key" in cols:
                    sel_cols = [c for c in ("plugin_id", "key", "path") if c in cols]
                    has_path = "path" in cols
                    for row in con.execute(f"SELECT {', '.join(sel_cols)} FROM gateway_plugins"):
                        pid = str(row["plugin_id"])
                        pkey = normalized(str(row["key"] or ""))
                        ppath = _norm_path(row["path"]) if has_path and row["path"] else ""
                        matched_cid = None
                        if ppath and ppath in by_path:
                            matched_cid = by_path[ppath]
                        elif f"plugin::{pkey}" in entities:
                            matched_cid = f"plugin::{pkey}"
                        elif pkey in by_key_first:
                            matched_cid = by_key_first[pkey]
                        if matched_cid:
                            gateway_id_map[pid] = matched_cid
        finally:
            con.close()

    # 4. Enrich domains & verified graph_neighbor relations from phase0-carbon-reconciliation.json (optional)
    rec_path = out / "phase0-carbon-reconciliation.json"
    stamps["phase0-carbon-reconciliation.json"] = _file_stamp(rec_path)
    if rec_path.is_file():
        rec_data = json.loads(rec_path.read_text(encoding="utf-8"))
        matched_valid = rec_data.get("matched_valid") or {}
        if isinstance(matched_valid, dict):
            for cid, entry in matched_valid.items():
                if cid in entities and isinstance(entry, dict):
                    domains = entry.get("domains") or []
                    if domains and not entities[cid].get("domain"):
                        entities[cid]["domain"] = str(domains[0])
        for rel in rec_data.get("verified_relations") or []:
            if isinstance(rel, dict) and rel.get("source") and rel.get("target"):
                inline_neighbors.append(
                    (
                        str(rel["source"]),
                        str(rel["target"]),
                        str(rel.get("relation_type") or "graph_neighbor"),
                        str(rel.get("provenance") or "carbon_reconciliation"),
                    )
                )

    return entities, mirrors_by_cid, inline_neighbors, gateway_id_map, stamps


def _populate_edges(
    vault: Path,
    entities: dict[str, dict[str, Any]],
    inline_neighbors: list[tuple[str, str, str, str]],
    gateway_id_map: dict[str, str],
    stamps: dict[str, Any],
) -> dict[tuple[str, str, str], dict[str, Any]]:
    out = vault / "output"
    by_id = {cid: cid for cid in entities}
    by_kind_key: dict[tuple[str, str], str] = {}
    by_key: dict[str, str] = {}
    for cid, ent in sorted(entities.items()):
        nk = normalized(ent["key"])
        by_kind_key.setdefault((ent["kind"].lower(), nk), cid)
        by_key.setdefault(nk, cid)

    dedup_edges: dict[tuple[str, str, str], dict[str, Any]] = {}

    def _add_edge(
        src_raw: str,
        dst_raw: str,
        edge_type: str,
        source: str,
        *,
        weight: float | None = None,
        require_both_resolved: bool = False,
    ) -> None:
        src_id = _resolve_entity_ref(
            src_raw,
            by_id=by_id,
            by_kind_key=by_kind_key,
            by_key=by_key,
            gateway_id_map=gateway_id_map,
        )
        dst_id = _resolve_entity_ref(
            dst_raw,
            by_id=by_id,
            by_kind_key=by_kind_key,
            by_key=by_key,
            gateway_id_map=gateway_id_map,
        )
        if src_id is None:
            return
        if dst_id is None:
            if require_both_resolved:
                return
            resolved_dst = str(dst_raw).strip()
            if not resolved_dst:
                return
            verified = 0
        else:
            resolved_dst = dst_id
            verified = 1

        if src_id == resolved_dst:
            return

        et = str(edge_type or "related").strip()
        w = float(weight) if weight is not None else float(EDGE_TYPE_WEIGHTS.get(et, 0.6))
        triple = (src_id, resolved_dst, et)
        prev = dedup_edges.get(triple)
        if prev is None or (verified, w) > (prev["verified"], prev["weight"]):
            dedup_edges[triple] = {
                "src_id": src_id,
                "dst_id": resolved_dst,
                "edge_type": et,
                "weight": w,
                "source": str(source or "unknown"),
                "verified": verified,
            }

    # 1. skill_gateway.sqlite edges (supports both gateway_edges and generic edges table)
    gw_path = out / "skill_gateway.sqlite"
    if gw_path.is_file():
        con = _open_ro_source(gw_path)
        try:
            tables = {
                r[0]
                for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            if "gateway_edges" in tables:
                for row in con.execute(
                    "SELECT source_id, target_ref, target_id, relation, origin FROM gateway_edges"
                ):
                    target = row["target_id"] or row["target_ref"]
                    _add_edge(
                        str(row["source_id"]),
                        str(target),
                        str(row["relation"]),
                        f"skill_gateway:{row['origin']}",
                        require_both_resolved=False,
                    )
            if "edges" in tables:
                cols = {r[1] for r in con.execute("PRAGMA table_info(edges)")}
                if {"src_id", "dst_id", "edge_type"} <= cols:
                    w_expr = "weight" if "weight" in cols else "NULL AS weight"
                    s_expr = "source" if "source" in cols else "'skill_gateway' AS source"
                    for row in con.execute(
                        f"SELECT src_id, dst_id, edge_type, {w_expr}, {s_expr} FROM edges"
                    ):
                        _add_edge(
                            str(row["src_id"]),
                            str(row["dst_id"]),
                            str(row["edge_type"]),
                            str(row["source"] or "skill_gateway"),
                            weight=row["weight"],
                            require_both_resolved=False,
                        )
        finally:
            con.close()

    # 2. subrouters.json (subrouter_child edges)
    sub_path = out / "subrouters.json"
    stamps["subrouters.json"] = _file_stamp(sub_path)
    if sub_path.is_file():
        sub_data = json.loads(sub_path.read_text(encoding="utf-8"))
        for sr in sub_data.get("subrouters", []):
            sr_id = str(sr.get("id") or "subrouter")
            parent_id = sr.get("parent_id")
            if not parent_id:
                continue
            for child in sr.get("children") or []:
                child_cid = child.get("canonical_id") if isinstance(child, dict) else child
                if child_cid:
                    _add_edge(
                        str(parent_id),
                        str(child_cid),
                        "subrouter_child",
                        f"subrouter:{sr_id}",
                        require_both_resolved=False,
                    )

    # 3. Inline graph_neighbor / reconciliation relations (require both endpoints resolved)
    for src_raw, dst_raw, et, src_label in inline_neighbors:
        _add_edge(
            src_raw,
            dst_raw,
            et,
            src_label,
            require_both_resolved=True,
        )

    return dedup_edges


def _populate_receipts(vault: Path, conn: sqlite3.Connection, stamps: dict[str, Any]) -> int:
    rec_db = vault / "output" / "memory-receipts.sqlite"
    stamps["memory-receipts.sqlite"] = _file_stamp(rec_db)
    if not rec_db.is_file():
        return 0

    rows_to_insert: list[tuple[str, str, str, float]] = []
    src = _open_ro_source(rec_db)
    try:
        tables = {
            r[0]
            for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "task_receipts" in tables:
            for row in src.execute("SELECT * FROM task_receipts"):
                payload = dict(row)
                rows_to_insert.append(
                    (
                        "task",
                        str(payload["task_id"]),
                        json.dumps(payload, ensure_ascii=False, sort_keys=True),
                        float(payload.get("recorded_at") or 0.0),
                    )
                )
        if "read_receipts" in tables:
            for row in src.execute("SELECT * FROM read_receipts"):
                payload = dict(row)
                key_id = f"{payload['canonical_id']}::{payload['client']}"
                rows_to_insert.append(
                    (
                        "read",
                        key_id,
                        json.dumps(payload, ensure_ascii=False, sort_keys=True),
                        float(payload.get("recorded_at") or 0.0),
                    )
                )
    finally:
        src.close()

    if rows_to_insert:
        conn.executemany(
            "INSERT OR REPLACE INTO receipts(receipt_type, key_id, payload_json, recorded_at) VALUES (?, ?, ?, ?)",
            rows_to_insert,
        )
    return len(rows_to_insert)


def build_unified_store(vault: Path | str, output_path: Path | str | None = None) -> dict[str, Any]:
    """Offline atomic pre-builder for `<vault>/output/capwiki.sqlite`."""
    t0 = time.perf_counter()
    vault_path = Path(vault).resolve()
    target_path = Path(output_path).resolve() if output_path is not None else (vault_path / "output" / "capwiki.sqlite")
    target_path.parent.mkdir(parents=True, exist_ok=True)

    tmp_path = target_path.parent / f"{target_path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    now_ts = time.time()
    built_at_iso = datetime.now(timezone.utc).isoformat()

    for suffix in ("", "-wal", "-shm"):
        _safe_unlink(Path(f"{tmp_path}{suffix}"))

    conn: sqlite3.Connection | None = None
    try:
        entities, mirrors_by_cid, inline_neighbors, gateway_id_map, stamps = _populate_entities_and_mirrors(
            vault_path, now_ts
        )
        dedup_edges = _populate_edges(vault_path, entities, inline_neighbors, gateway_id_map, stamps)

        conn = _open_rw_connection(tmp_path)
        conn.executescript(SCHEMA_SQL)

        with conn:
            entity_rows: list[tuple[Any, ...]] = []
            mirror_rows: list[tuple[Any, ...]] = []
            for cid in sorted(entities):
                ent = entities[cid]
                m_list = sorted(
                    mirrors_by_cid.get(cid, {}).values(),
                    key=lambda m: (m["priority"], m["path"]),
                )
                primary_path = m_list[0]["path"] if m_list else ent["primary_path"]
                ent["primary_path"] = primary_path
                entity_rows.append(
                    (
                        cid,
                        ent["key"],
                        ent["name"],
                        ent["kind"],
                        ent["provenance"],
                        ent["digest"],
                        primary_path,
                        ent["domain"],
                        ent["description"],
                        json.dumps(ent["metadata"], ensure_ascii=False, sort_keys=True),
                        ent["status"],
                        ent["updated_at"],
                    )
                )
                for idx, m in enumerate(m_list):
                    mirror_rows.append(
                        (
                            cid,
                            m["key"],
                            m["digest"],
                            m["path"],
                            m["source"],
                            m["priority"],
                            1 if idx == 0 else 0,
                        )
                    )

            conn.executemany(
                """
                INSERT INTO entities(
                    canonical_id, key, name, kind, provenance, digest,
                    primary_path, domain, description, metadata_json, status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                entity_rows,
            )
            conn.executemany(
                """
                INSERT INTO mirrors(canonical_id, key, digest, path, source, priority, is_primary)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                mirror_rows,
            )

            edge_rows = [
                (e["src_id"], e["dst_id"], e["edge_type"], e["weight"], e["source"], e["verified"])
                for e in sorted(dedup_edges.values(), key=lambda x: (x["src_id"], x["dst_id"], x["edge_type"]))
            ]
            conn.executemany(
                "INSERT INTO edges(src_id, dst_id, edge_type, weight, source, verified) VALUES (?, ?, ?, ?, ?, ?)",
                edge_rows,
            )

            neighbor_labels: dict[str, set[str]] = {}
            for e in dedup_edges.values():
                if e["verified"] != 1:
                    continue
                src_ent = entities.get(e["src_id"])
                dst_ent = entities.get(e["dst_id"])
                if src_ent and dst_ent:
                    neighbor_labels.setdefault(e["src_id"], set()).add(dst_ent["name"])
                    neighbor_labels.setdefault(e["dst_id"], set()).add(src_ent["name"])

            fts_rows = [
                (
                    cid,
                    ent["name"],
                    ent["key"],
                    ent["domain"] or "",
                    ent["description"] or "",
                    " ".join(sorted(neighbor_labels.get(cid, set()))),
                )
                for cid, ent in sorted(entities.items())
                if ent["status"] == "active"
            ]
            conn.executemany(
                "INSERT INTO fts_entities(canonical_id, name, key, domain, description, neighbors) VALUES (?, ?, ?, ?, ?, ?)",
                fts_rows,
            )

            receipt_count = _populate_receipts(vault_path, conn, stamps)

            verified_edge_count = sum(1 for e in dedup_edges.values() if e["verified"] == 1)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            meta_items = {
                "schema_version": SCHEMA_VERSION,
                "built_at": built_at_iso,
                "build_ms": str(elapsed_ms),
                "source_stamps_json": json.dumps(stamps, ensure_ascii=False, sort_keys=True),
                "entity_count": str(len(entity_rows)),
                "mirror_count": str(len(mirror_rows)),
                "edge_count": str(len(edge_rows)),
                "verified_edge_count": str(verified_edge_count),
                "fts_count": str(len(fts_rows)),
                "receipt_count": str(receipt_count),
            }
            conn.executemany(
                "INSERT OR REPLACE INTO sync_meta(meta_key, meta_value, updated_at) VALUES (?, ?, ?)",
                [(k, v, now_ts) for k, v in meta_items.items()],
            )

        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.close()
        conn = None

        _safe_unlink(Path(f"{tmp_path}-wal"))
        _safe_unlink(Path(f"{tmp_path}-shm"))

        _atomic_replace_windows_safe(tmp_path, target_path)

        total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        db_size_bytes = target_path.stat().st_size
        return {
            "schema_version": SCHEMA_VERSION,
            "db_path": str(target_path),
            "built_at": built_at_iso,
            "build_ms": total_ms,
            "entities": len(entity_rows),
            "mirrors": len(mirror_rows),
            "edges": len(edge_rows),
            "verified_edges": verified_edge_count,
            "fts_entities": len(fts_rows),
            "receipts": receipt_count,
            "db_size_bytes": db_size_bytes,
            "db_size_mb": round(db_size_bytes / (1024 * 1024), 3),
        }
    except Exception:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        for suffix in ("", "-wal", "-shm"):
            _safe_unlink(Path(f"{tmp_path}{suffix}"))
        raise


def _build_fts_query(raw_query: str) -> str:
    tokens = _FTS_TOKEN_RE.findall(raw_query or "")
    if not tokens:
        return ""
    seen: set[str] = set()
    clean: list[str] = []
    for tok in tokens:
        low = tok.lower()
        if low in ("and", "or", "not", "near"):
            continue
        if low not in seen:
            seen.add(low)
            clean.append(f'"{tok}"')
    if not clean:
        clean = [f'"{tokens[0]}"']
    return " OR ".join(clean)


class UnifiedStore:
    """Read facade over `<vault>/output/capwiki.sqlite`."""

    def __init__(self, vault_or_db_path: str | Path, *, read_only: bool = False):
        p = Path(vault_or_db_path)
        if p.suffix.lower() in (".sqlite", ".db") or p.is_file():
            self.db_path = p
        else:
            self.db_path = p / "output" / "capwiki.sqlite"
        self._read_only = bool(read_only)
        self._conn: sqlite3.Connection | None = None

    def exists(self) -> bool:
        return self.db_path.is_file() and self.db_path.stat().st_size > 0

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            if not self.exists():
                raise FileNotFoundError(f"Unified store not found: {self.db_path}")
            self._conn = (
                _open_ro_source(self.db_path)
                if self._read_only
                else _open_rw_connection(self.db_path)
            )
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "UnifiedStore":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def get_entity(self, canonical_id_or_key: str) -> dict[str, Any] | None:
        if not canonical_id_or_key:
            return None
        conn = self._connect()
        row = conn.execute(
            "SELECT * FROM entities WHERE canonical_id = ?",
            (canonical_id_or_key,),
        ).fetchone()
        if row is None:
            row = conn.execute(
                """
                SELECT * FROM entities
                WHERE key = ? OR key = ?
                ORDER BY CASE WHEN status = 'active' THEN 0 ELSE 1 END, canonical_id ASC
                LIMIT 1
                """,
                (canonical_id_or_key, normalized(canonical_id_or_key)),
            ).fetchone()
        if row is None:
            return None
        data = dict(row)
        try:
            data["metadata"] = json.loads(data.get("metadata_json") or "{}")
        except json.JSONDecodeError:
            data["metadata"] = {}
        return data

    def get_mirrors(self, canonical_id: str) -> list[dict[str, Any]]:
        conn = self._connect()
        rows = conn.execute(
            """
            SELECT id, canonical_id, key, digest, path, source, priority, is_primary
            FROM mirrors
            WHERE canonical_id = ?
            ORDER BY is_primary DESC, priority ASC, path ASC
            """,
            (canonical_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_1hop_neighbors(
        self,
        canonical_ids: Sequence[str],
        *,
        edge_types: Sequence[str] | None = None,
        verified_only: bool = True,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        seeds = [str(cid) for cid in canonical_ids if cid]
        if not seeds or limit <= 0:
            return []
        seed_set = set(seeds)
        conn = self._connect()

        placeholders = ", ".join("?" for _ in seeds)
        params: list[Any] = [*seeds, *seeds]
        where_clauses = [f"(e.src_id IN ({placeholders}) OR e.dst_id IN ({placeholders}))"]
        if verified_only:
            where_clauses.append("e.verified = 1")
        if edge_types:
            et_list = [str(et) for et in edge_types if et]
            if et_list:
                et_ph = ", ".join("?" for _ in et_list)
                where_clauses.append(f"e.edge_type IN ({et_ph})")
                params.extend(et_list)

        sql = f"""
            SELECT e.src_id, e.dst_id, e.edge_type, e.weight, e.source, e.verified
            FROM edges e
            WHERE {' AND '.join(where_clauses)}
        """
        raw_edges = conn.execute(sql, params).fetchall()

        best_by_neighbor: dict[str, dict[str, Any]] = {}
        for row in raw_edges:
            src_id = row["src_id"]
            dst_id = row["dst_id"]
            if src_id in seed_set and dst_id not in seed_set:
                nb_id, via_id = dst_id, src_id
            elif dst_id in seed_set and src_id not in seed_set:
                nb_id, via_id = src_id, dst_id
            else:
                continue

            cand = {
                "canonical_id": nb_id,
                "edge_type": row["edge_type"],
                "weight": float(row["weight"]),
                "via_id": via_id,
                "source": row["source"],
                "verified": int(row["verified"]),
            }
            prev = best_by_neighbor.get(nb_id)
            if prev is None or (
                (-cand["weight"], cand["edge_type"], cand["via_id"])
                < (-prev["weight"], prev["edge_type"], prev["via_id"])
            ):
                best_by_neighbor[nb_id] = cand

        if not best_by_neighbor:
            return []

        top_items = sorted(
            best_by_neighbor.values(),
            key=lambda r: (-r["weight"], r["canonical_id"]),
        )[:limit]

        nb_ids = [item["canonical_id"] for item in top_items]
        nb_ph = ", ".join("?" for _ in nb_ids)
        ent_rows = conn.execute(
            f"SELECT canonical_id, name, key, domain FROM entities WHERE canonical_id IN ({nb_ph})",
            nb_ids,
        ).fetchall()
        ent_map = {r["canonical_id"]: dict(r) for r in ent_rows}

        results: list[dict[str, Any]] = []
        for item in top_items:
            nb_id = item["canonical_id"]
            ent = ent_map.get(nb_id)
            item["name"] = ent["name"] if ent else nb_id
            item["key"] = ent["key"] if ent else nb_id
            item["domain"] = ent["domain"] if ent else None
            results.append(item)

        return results

    def search_fts(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        fts_query = _build_fts_query(query)
        if not fts_query:
            return []
        conn = self._connect()
        rows = conn.execute(
            """
            SELECT
                e.canonical_id,
                e.key,
                e.name,
                e.kind,
                e.provenance,
                e.domain,
                e.description,
                e.primary_path,
                bm25(fts_entities) AS rank
            FROM fts_entities
            JOIN entities e ON e.canonical_id = fts_entities.canonical_id
            WHERE fts_entities MATCH ?
            ORDER BY rank ASC, e.canonical_id ASC
            LIMIT ?
            """,
            (fts_query, int(limit)),
        ).fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            d = dict(row)
            d["score"] = round(-float(d["rank"]), 6)
            results.append(d)
        return results

    def stats(self) -> dict[str, Any]:
        conn = self._connect()
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        counts = {
            "entities": conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0],
            "mirrors": conn.execute("SELECT COUNT(*) FROM mirrors").fetchone()[0],
            "edges": conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0],
            "verified_edges": conn.execute("SELECT COUNT(*) FROM edges WHERE verified = 1").fetchone()[0],
            "fts_entities": conn.execute("SELECT COUNT(*) FROM fts_entities").fetchone()[0],
            "receipts": conn.execute("SELECT COUNT(*) FROM receipts").fetchone()[0],
        }
        sync_meta = {
            row["meta_key"]: row["meta_value"]
            for row in conn.execute("SELECT meta_key, meta_value FROM sync_meta")
        }
        db_size_bytes = self.db_path.stat().st_size
        return {
            **counts,
            "journal_mode": str(journal_mode),
            "db_path": str(self.db_path),
            "db_size_bytes": db_size_bytes,
            "db_size_mb": round(db_size_bytes / (1024 * 1024), 3),
            "sync_meta": sync_meta,
        }


def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m capwiki.core.unified_store",
        description="Arch B Unified Canonical SQLite WAL store CLI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser("build", help="Atomically build output/capwiki.sqlite offline.")
    p_build.add_argument("--vault", required=True, help="Path to Agent Capability Wiki vault root.")
    p_build.add_argument("--output", default=None, help="Optional explicit output SQLite path.")

    p_stats = sub.add_parser("stats", help="Print JSON statistics for output/capwiki.sqlite.")
    p_stats.add_argument("--vault", required=True, help="Path to Agent Capability Wiki vault root.")
    p_stats.add_argument("--output", default=None, help="Optional explicit output SQLite path.")

    args = parser.parse_args(argv)
    if args.command == "build":
        result = build_unified_store(Path(args.vault), Path(args.output) if args.output else None)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    if args.command == "stats":
        target = Path(args.output) if args.output else Path(args.vault)
        with UnifiedStore(target) as store:
            if not store.exists():
                print(json.dumps({"error": f"Unified store not found: {store.db_path}"}))
                return 1
            print(json.dumps(store.stats(), indent=2, ensure_ascii=False))
            return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
