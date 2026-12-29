from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from capwiki.core.client_inventory import load_codex_catalog
from capwiki.core.curation import apply_summary
from capwiki.core.inventory import ensure_fresh_inventory
from capwiki.core.phase0_batch import find_ghost_removed_cards, prune_removed_cards
from capwiki.core.phase0_graph_pages import build_interconnected_pages
from capwiki.core.phase0_inventory import build_canonical_inventory, init_queue_db
from capwiki.core.registry import Registry, normalized
from capwiki.core.retrieval import knowledge
from capwiki.core.router import CODEX_CONFIG, VAULT
from capwiki.core.source_policy_superpowers import excluded_record
from capwiki.core.subrouter_builder import build_subrouter_index
from capwiki.core.unified_store import build_unified_store
from capwiki.core.wiki_index import refresh_index

_INTERNAL_EDGE_TYPES = (
    "subrouter_child",
    "belongs_to_plugin",
    "complementary",
    "workflow_next",
    "graph_neighbor",
)

_UNIFIED_STORE_SOURCES = (
    "inventory.sqlite",
    "skill_gateway.sqlite",
    "phase0-canonical-inventory.json",
    "subrouters.json",
    "phase0-carbon-reconciliation.json",
    "memory-receipts.sqlite",
)


def _atomic_write_json(
    target: Path,
    payload: Any,
    *,
    ensure_ascii: bool = False,
    trailing_newline: bool = False,
) -> None:
    """Atomically write JSON via same-directory temp file, fsync, and os.replace."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.parent / f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    content = json.dumps(payload, indent=2, ensure_ascii=ensure_ascii)
    if trailing_newline:
        content += "\n"
    try:
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(10):
            try:
                os.replace(tmp_path, target)
                return
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.01)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _open_sqlite_ro(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=30.0)
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        return conn
    except Exception:
        conn.close()
        raise


def _wal_aware_file_stamp(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        st = path.stat()
    except OSError:
        return None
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


def _load_active_canonical_ids(vault: Path) -> set[str] | None:
    inv_path = vault / "output" / "phase0-canonical-inventory.json"
    if not inv_path.is_file():
        return None
    try:
        inv_data = json.loads(inv_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(inv_data, dict):
        return None
    return {
        str(item["canonical_id"])
        for item in inv_data.get("items", [])
        if isinstance(item, dict) and item.get("canonical_id")
    }


def _find_ghost_removed_cards(vault: Path, active_cids: set[str] | None = None) -> list[str]:
    ghosts = find_ghost_removed_cards(vault, active_cids=active_cids)
    return [str(p.relative_to(vault).as_posix()) for p in ghosts]


def _count_dangling_edges(vault: Path) -> tuple[int, int]:
    """Return `(dangling_edges, external_unresolved_edges)` for `edges.verified = 0`."""
    cap_db = vault / "output" / "capwiki.sqlite"
    if not cap_db.is_file():
        return 0, 0
    conn = _open_sqlite_ro(cap_db)
    try:
        ph = ", ".join("?" for _ in _INTERNAL_EDGE_TYPES)
        internal_row = conn.execute(
            f"SELECT COUNT(*) FROM edges WHERE verified = 0 AND edge_type IN ({ph})",
            _INTERNAL_EDGE_TYPES,
        ).fetchone()
        external_row = conn.execute(
            f"SELECT COUNT(*) FROM edges WHERE verified = 0 AND edge_type NOT IN ({ph})",
            _INTERNAL_EDGE_TYPES,
        ).fetchone()
        return (
            int(internal_row[0]) if internal_row else 0,
            int(external_row[0]) if external_row else 0,
        )
    except sqlite3.OperationalError:
        return 0, 0
    finally:
        conn.close()


def _is_unified_store_stale(vault: Path) -> bool:
    output = vault / "output"
    cap_db = output / "capwiki.sqlite"
    cap_stamp = _wal_aware_file_stamp(cap_db)
    if cap_stamp is None:
        return True

    recorded_stamps: dict[str, Any] | None = None
    try:
        conn = _open_sqlite_ro(cap_db)
        try:
            row = conn.execute(
                "SELECT meta_value FROM sync_meta WHERE meta_key = 'source_stamps_json'"
            ).fetchone()
            if row and row[0]:
                parsed = json.loads(row[0])
                if isinstance(parsed, dict):
                    recorded_stamps = parsed
        finally:
            conn.close()
    except (sqlite3.Error, json.JSONDecodeError, OSError):
        recorded_stamps = None

    if recorded_stamps is not None:
        for src_name in _UNIFIED_STORE_SOURCES:
            current = _wal_aware_file_stamp(output / src_name)
            recorded = recorded_stamps.get(src_name)
            if current is None and recorded is None:
                continue
            if (current is None) != (recorded is None):
                return True
            if not isinstance(recorded, dict):
                return True
            if (
                current["size"] != recorded.get("size")
                or current["mtime_ns"] != recorded.get("mtime_ns")
                or current.get("wal_size", 0) != recorded.get("wal_size", 0)
            ):
                return True
        return False

    cap_mtime = cap_stamp["mtime_ns"]
    for src_name in _UNIFIED_STORE_SOURCES:
        src_stamp = _wal_aware_file_stamp(output / src_name)
        if src_stamp is not None and src_stamp["mtime_ns"] > cap_mtime:
            return True
    return False


def _count_decayed_subrouters(registry: Registry, vault: Path) -> int:
    sub_path = vault / "output" / "subrouters.json"
    if not sub_path.is_file():
        return 0
    try:
        data = json.loads(sub_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return 0
    if not isinstance(data, dict):
        return 0

    live_keys: set[str] = set()
    for row in registry.db.execute("SELECT key FROM skills"):
        if row["key"]:
            live_keys.add(str(row["key"]))
    for table, col in (("catalog_entries", "key"), ("aliases", "alias_key")):
        try:
            for row in registry.db.execute(f"SELECT {col} FROM {table}"):
                if row[col]:
                    live_keys.add(str(row[col]))
        except sqlite3.OperationalError:
            pass

    active_cids = _load_active_canonical_ids(vault)
    decayed = 0
    for router in data.get("subrouters", []):
        if not isinstance(router, dict):
            continue
        for child in router.get("children", []):
            if not isinstance(child, dict):
                continue
            cid = child.get("canonical_id")
            if not isinstance(cid, str) or not cid:
                continue
            if cid.startswith("skill::"):
                tail = cid[len("skill::"):].rsplit("/", 1)[-1].split("@", 1)[0]
                if normalized(tail) not in live_keys:
                    decayed += 1
            elif active_cids is not None and cid not in active_cids:
                decayed += 1
    return decayed


def _find_digest_contradictions(registry: Registry) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"digests": set(), "sources": set(), "count": 0}
    )
    for row in registry.db.execute(
        "SELECT name, key, source, plugin, path, digest FROM skills "
        "WHERE digest IS NOT NULL AND digest != ''"
    ):
        rec = dict(row)
        if excluded_record(rec):
            continue
        key = str(rec.get("key") or "").strip()
        if not key:
            continue
        bucket = by_key[key]
        bucket["digests"].add(str(rec["digest"]))
        bucket["sources"].add(str(rec.get("source") or ""))
        bucket["count"] += 1

    contradictions: list[dict[str, Any]] = []
    for key in sorted(by_key):
        bucket = by_key[key]
        if len(bucket["digests"]) > 1:
            contradictions.append({
                "key": key,
                "digests": sorted(bucket["digests"]),
                "sources": sorted(s for s in bucket["sources"] if s),
                "count": bucket["count"],
            })
    return contradictions


def doctor(registry: Registry, vault: Path | str) -> dict[str, Any]:
    vault = Path(vault)
    wiki = vault / "wiki/entities/capabilities"
    pages, diagnostics = knowledge(registry, wiki)
    integrity = registry.db.execute("PRAGMA quick_check").fetchone()[0]
    stale_sources = []
    for row in registry.db.execute("SELECT path, modified, size FROM skills"):
        path = Path(row["path"])
        try:
            status = path.stat()
        except OSError:
            stale_sources.append({"path": str(path), "status": "UNAVAILABLE"})
            continue
        if (status.st_mtime_ns, status.st_size) != (row["modified"], row["size"]):
            stale_sources.append({"path": str(path), "status": "SOURCE_CHANGED"})

    ghost_cards = _find_ghost_removed_cards(vault)
    dangling_edges, external_unresolved_edges = _count_dangling_edges(vault)
    unified_store_stale = _is_unified_store_stale(vault)
    decayed_subrouters = _count_decayed_subrouters(registry, vault)
    digest_contradictions = _find_digest_contradictions(registry)
    drift = {
        "ghost_removed_cards": {
            "count": len(ghost_cards),
            "sample_paths": ghost_cards[:20],
        },
        "dangling_edges": dangling_edges,
        "external_unresolved_edges": external_unresolved_edges,
        "unified_store_stale": unified_store_stale,
        "decayed_subrouters": decayed_subrouters,
        "digest_contradictions": digest_contradictions,
        "healthy": (
            len(ghost_cards) == 0
            and not unified_store_stale
            and dangling_edges == 0
            and decayed_subrouters == 0
        ),
    }

    return {
        "integrity": integrity,
        "inventory": registry.counts(),
        "scan_diagnostics": registry.errors,
        "stale_sources": stale_sources,
        "wiki_pages_accepted": len(pages),
        "wiki_diagnostics": diagnostics,
        "drift": drift,
    }


def reconcile(
    vault: Path | str,
    *,
    dry_run: bool = False,
    rebuild_unified: bool = True,
    roots=None,
    catalogs=None,
    plugin_roots=None,
    skill_roots=None,
) -> dict[str, Any]:
    """Deterministic, idempotent orchestrator aligning inventory, wiki cards, subrouters,
    graph pages, WikiIndex, and output/capwiki.sqlite in one command.
    Preserves raw/ untouched and archives pruned cards safely under backups/.
    """
    t0 = time.perf_counter()
    vault_path = Path(vault)
    output_dir = vault_path / "output"
    stages: dict[str, Any] = {}

    if dry_run:
        ghost_cards = _find_ghost_removed_cards(vault_path)
        stages["inventory"] = {
            "planned": True,
            "inventory_exists": (output_dir / "inventory.sqlite").is_file(),
        }
        stages["canonical_and_prune"] = {
            "planned": True,
            "would_prune_count": len(ghost_cards),
            "would_prune_sample": ghost_cards[:20],
        }
        stages["subrouters"] = {
            "planned": True,
            "output_path": str(output_dir / "subrouters.json"),
        }
        stages["graph_pages"] = {"planned": True}
        stages["wiki_index"] = {"planned": True}
        stages["unified_store"] = {
            "planned": bool(rebuild_unified),
            "unified_store_exists": (output_dir / "capwiki.sqlite").is_file(),
        }
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "ok": True,
            "dry_run": True,
            "vault": str(vault_path),
            "elapsed_ms": elapsed_ms,
            "stages": stages,
        }

    output_dir.mkdir(parents=True, exist_ok=True)

    # Stage 1: Inventory scan / freshness refresh
    stages["inventory"] = ensure_fresh_inventory(
        vault_path,
        roots=roots,
        catalogs=catalogs,
        force=True,
    )

    # Stage 2: Canonical inventory rebuild + safe ghost card pruning (NEVER touches raw/)
    canonical = build_canonical_inventory(vault_path)
    canonical_path = output_dir / "phase0-canonical-inventory.json"
    _atomic_write_json(canonical_path, canonical, ensure_ascii=False)
    queue_summary = init_queue_db(output_dir / "phase0-queue.sqlite", canonical, mark_removed=True)
    archive_dir = (
        vault_path
        / "backups"
        / "reconcile-removed"
        / datetime.now(timezone.utc).strftime("%Y-%m-%d")
    )
    prune_summary = prune_removed_cards(vault_path, archive_dir=archive_dir)
    stages["canonical_and_prune"] = {
        "inventory_path": str(canonical_path),
        "unique_elaborable_denominator": canonical.get("unique_elaborable_denominator", 0),
        "queue": queue_summary,
        "pruned_count": prune_summary["pruned_count"],
        "archived_paths": prune_summary["archived_paths"],
        "archive_dir": prune_summary["archive_dir"],
    }

    # Stage 3: subrouter_builder -> output/subrouters.json
    items = canonical.get("items", []) if isinstance(canonical, dict) else []
    sub_payload = build_subrouter_index(items)
    sub_path = output_dir / "subrouters.json"
    _atomic_write_json(sub_path, sub_payload, ensure_ascii=False, trailing_newline=True)
    stages["subrouters"] = {
        "output_path": str(sub_path),
        "subrouter_families": len(sub_payload["subrouters"]),
        "total_children": sum(len(r["children"]) for r in sub_payload["subrouters"]),
    }

    # Stage 4: phase0_graph_pages
    graph_summary = build_interconnected_pages(vault_path)
    stages["graph_pages"] = {
        "validated_entities": graph_summary.get("validated_entities", 0),
        "verified_relations_used": graph_summary.get("verified_relations_used", 0),
        "total_generated_or_updated": graph_summary.get("total_generated_or_updated", 0),
        "broken_links_count": graph_summary.get("broken_links_count", 0),
    }

    # Stage 5: WikiIndex.refresh() + build_unified_store(vault)
    reg = Registry(output_dir / "inventory.sqlite")
    try:
        stages["wiki_index"] = refresh_index(vault_path, reg)
    finally:
        reg.close()

    if rebuild_unified:
        stages["unified_store"] = build_unified_store(vault_path)
    else:
        stages["unified_store"] = {"skipped": True}

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "ok": True,
        "dry_run": False,
        "vault": str(vault_path),
        "elapsed_ms": elapsed_ms,
        "stages": stages,
    }


def main(argv: list[str] | None = None) -> None:
    args_list = list(sys.argv[1:] if argv is None else argv)

    if args_list and args_list[0] == "doctor":
        doc_parser = argparse.ArgumentParser(
            prog="python -m capwiki.core.maintenance doctor",
            description="Run read-only Drift Sentinel and health diagnostics on a CapWiki vault.",
        )
        doc_parser.add_argument("--vault", type=Path, default=VAULT, help="Path to vault root")
        doc_parser.add_argument(
            "--write-report",
            action="store_true",
            help="Write output/doctor-report.json and codex-client-catalog.json",
        )
        dargs = doc_parser.parse_args(args_list[1:])
        vault = Path(dargs.vault)
        output = vault / "output"
        inventory = output / "inventory.sqlite"
        if not inventory.is_file():
            doc_parser.error("inventory missing. Run python -m capwiki.core.inventory first.")
        registry = Registry(inventory)
        try:
            report = doctor(registry, vault)
            if dargs.write_report:
                _atomic_write_json(
                    output / "codex-client-catalog.json",
                    load_codex_catalog(CODEX_CONFIG),
                    ensure_ascii=False,
                )
                _atomic_write_json(output / "doctor-report.json", report, ensure_ascii=False)
            print(json.dumps(report, indent=2, ensure_ascii=True))
        finally:
            registry.close()
        return

    if args_list and args_list[0] == "reconcile":
        rec_parser = argparse.ArgumentParser(
            prog="python -m capwiki.core.maintenance reconcile",
            description="Deterministically reconcile inventory, wiki cards, subrouters, index, and unified store.",
        )
        rec_parser.add_argument("--vault", type=Path, default=VAULT, help="Path to vault root")
        rec_parser.add_argument("--dry-run", action="store_true", help="Report planned actions without mutating files")
        rec_parser.add_argument("--no-unified", action="store_true", help="Skip rebuilding output/capwiki.sqlite")
        rargs = rec_parser.parse_args(args_list[1:])
        result = reconcile(
            rargs.vault,
            dry_run=rargs.dry_run,
            rebuild_unified=not rargs.no_unified,
        )
        print(json.dumps(result, indent=2, ensure_ascii=True))
        return

    # Legacy default CLI interface (backward compatible)
    parser = argparse.ArgumentParser(description="Diagnose the capability pilot or record candidate feedback")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--feedback")
    action.add_argument("--reviewed-summary")
    parser.add_argument("--expected-revision")
    parser.add_argument("--review-evidence")
    parser.add_argument("--capability")
    args = parser.parse_args(args_list)
    output = VAULT / "output"
    if args.feedback:
        if not args.capability:
            parser.error("--feedback requires --capability")
        with (output / "feedback-candidates.jsonl").open("a", encoding="utf-8") as file:
            entry = {
                "capability": args.capability, "feedback": args.feedback, "status": "UNREVIEWED",
                "recorded_at": datetime.now(timezone.utc).isoformat(),
            }
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return
    if args.reviewed_summary is not None and not (args.capability and args.expected_revision and args.review_evidence):
        parser.error("--reviewed-summary requires --capability, --expected-revision and --review-evidence")
    inventory = output / "inventory.sqlite"
    if not inventory.is_file():
        parser.error("inventory missing. Run python -m capwiki.core.inventory first.")
    registry = Registry(inventory)
    try:
        if args.reviewed_summary is not None:
            try:
                result = apply_summary(registry, VAULT, args.capability, args.expected_revision,
                                       args.reviewed_summary, args.review_evidence)
            except ValueError as exc:
                parser.error(str(exc))
            print(json.dumps(result, ensure_ascii=True))
            return
        report = doctor(registry, VAULT)
        _atomic_write_json(
            output / "codex-client-catalog.json",
            load_codex_catalog(CODEX_CONFIG),
            ensure_ascii=False,
        )
        _atomic_write_json(output / "doctor-report.json", report, ensure_ascii=False)
        print(json.dumps({key: len(value) if isinstance(value, list) else value for key, value in report.items()}))
    finally:
        registry.close()


if __name__ == "__main__":
    main()
