"""Phase 0 Task 4: Resumable batch processor, card curation, and incremental sync."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from contextlib import closing
from typing import Any

import yaml

from capwiki.core.document_ingestion import _publish_immutable
from capwiki.core.source_policy import SourcePolicy, is_reparse_point
from capwiki.core.phase0_inventory import build_canonical_inventory, init_queue_db
from capwiki.core.phase0_schema import (
    NOT_DECLARED,
    WikiLinkTargets,
    _collect_valid_targets,
    render_v2_card,
    validate_wiki_card,
)

KIND_ENTITY_SUBDIR: dict[str, str] = {
    "skill": "entities/capabilities",
    "plugin": "entities/plugins",
    "mcp": "entities/mcp",
    "cli": "entities/cli",
    "agent": "entities/agents",
    "workflow": "entities/workflows",
    "specialist_resource": "entities/resources",
}

_RAW_WIKILINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]")
_HEADING_SPLIT_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    return cleaned or "item"


def canonical_slug(item: dict[str, Any]) -> str:
    """Return a deterministic, collision-free slug for a canonical inventory item."""
    cid = str(item.get("canonical_id") or "")
    body = cid.split("::", 1)[-1] if "::" in cid else cid
    if "/" in body or "@" in body:
        hash_suffix = ""
        if "@" in body:
            body, hash_part = body.rsplit("@", 1)
            hash_suffix = f"--{_slugify(hash_part)}"
        parts = [_slugify(p) for p in body.split("/") if p.strip()]
        return "--".join(parts) + hash_suffix
    raw_key = str(item.get("key") or item.get("name") or body or "item")
    return _slugify(raw_key)


def canonical_target_relpath(item: dict[str, Any]) -> str:
    """Return canonical wiki-relative path (without .md) for an inventory item."""
    kind = str(item.get("kind") or "skill")
    subdir = KIND_ENTITY_SUBDIR.get(kind, "entities/resources")
    return f"{subdir}/{canonical_slug(item)}"


def _ensure_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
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
    conn.execute("CREATE INDEX IF NOT EXISTS idx_queue_status_kind ON queue_items(status, kind)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS batch_checkpoints(
            batch_id TEXT PRIMARY KEY,
            committed_at TEXT NOT NULL,
            total INTEGER NOT NULL,
            done INTEGER NOT NULL,
            failed INTEGER NOT NULL,
            details_json TEXT NOT NULL
        )
        """
    )


def claim_batch(
    db_path: Path,
    batch_size: int,
    kind: str | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Atomically claim up to `batch_size` pending items and mark them IN_PROGRESS."""
    db_path = Path(db_path)
    batch_id = f"batch-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}"
    now = _now_iso()

    conn = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_tables(conn)
        if kind:
            rows = conn.execute(
                """
                SELECT * FROM queue_items
                WHERE status IN ('PENDING', 'PENDING_UPDATE') AND kind = ?
                ORDER BY kind, canonical_id
                LIMIT ?
                """,
                (kind, max(0, int(batch_size))),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM queue_items
                WHERE status IN ('PENDING', 'PENDING_UPDATE')
                ORDER BY kind, canonical_id
                LIMIT ?
                """,
                (max(0, int(batch_size)),),
            ).fetchall()

        items = [dict(r) for r in rows]
        if items:
            for item in items:
                conn.execute(
                    """
                    UPDATE queue_items
                    SET status = 'IN_PROGRESS',
                        batch_id = ?,
                        attempts = attempts + 1,
                        updated_at = ?
                    WHERE canonical_id = ?
                    """,
                    (batch_id, now, item["canonical_id"]),
                )
                item["status"] = "IN_PROGRESS"
                item["batch_id"] = batch_id
                item["attempts"] = int(item.get("attempts") or 0) + 1
                item["updated_at"] = now
        conn.execute("COMMIT")
        return batch_id, items
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def commit_batch(
    vault: Path,
    db_path: Path,
    batch_id: str,
    results: list[dict[str, Any]],
    valid_targets: set[str] | WikiLinkTargets | None = None,
) -> dict[str, Any]:
    """Validate written cards, update queue statuses (DONE/FAILED), and checkpoint."""
    vault = Path(vault)
    db_path = Path(db_path)
    now = _now_iso()

    targets = WikiLinkTargets(valid_targets if valid_targets is not None else _collect_valid_targets(vault))

    done_count = 0
    failed_count = 0
    failures: list[dict[str, Any]] = []
    outcomes: list[tuple[str, str, str]] = []  # (canonical_id, status, reason)
    bindings = {}
    seen = set()

    for res in results:
        cid = str(res.get("canonical_id") or "")
        if not cid:
            continue
        if cid in seen:
            raise ValueError("Duplicate result for canonical ID")
        seen.add(cid)
        if res.get("preserved"):
            outcomes.append((cid, "PRESERVED", "unowned_or_edited_card"))
            continue
        if res.get("error"):
            reason = str(res["error"])
            outcomes.append((cid, "FAILED", reason))
            failed_count += 1
            failures.append({"canonical_id": cid, "reason": reason})
            continue

        card_path_raw = res.get("card_path")
        if not card_path_raw:
            reason = "missing card_path"
            outcomes.append((cid, "FAILED", reason))
            failed_count += 1
            failures.append({"canonical_id": cid, "reason": reason})
            continue

        card_path = Path(card_path_raw)
        if not card_path.resolve().is_relative_to(vault.resolve() / "wiki"):
            reason = "card_path_outside_wiki"
            outcomes.append((cid, "FAILED", reason))
            failed_count += 1
            failures.append({"canonical_id": cid, "reason": reason})
            continue
        if not card_path.is_file():
            reason = f"card file not found: {card_path}"
            outcomes.append((cid, "FAILED", reason))
            failed_count += 1
            failures.append({"canonical_id": cid, "reason": reason})
            continue

        validation = validate_wiki_card(card_path, valid_targets=targets)
        if validation["status"] == "VALID":
            fields = validation["frontmatter"]
            bindings[cid] = (fields["canonical_id"], fields["source_revision"], fields["source_path"], fields["kind"], fields["namespace"])
            outcomes.append((cid, "DONE", ""))
            done_count += 1
        else:
            parts = [f"status={validation['status']}"]
            if validation.get("error"):
                parts.append(f"error={validation['error']}")
            if validation.get("broken_links"):
                parts.append(f"broken_links={validation['broken_links']}")
            if validation.get("missing_frontmatter"):
                parts.append(f"missing_frontmatter={validation['missing_frontmatter']}")
            if validation.get("invalid_frontmatter"):
                parts.append(f"invalid_frontmatter={validation['invalid_frontmatter']}")
            if validation.get("missing_sections"):
                parts.append(f"missing_sections={validation['missing_sections']}")
            reason = "; ".join(parts)
            outcomes.append((cid, "FAILED", reason))
            failed_count += 1
            failures.append({"canonical_id": cid, "card_path": str(card_path), "reason": reason})

    conn = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_tables(conn)
        rejected = False
        for cid, status, reason in outcomes:
            current = conn.execute(
                "SELECT batch_id,status,digest,source_path,kind,namespace FROM queue_items WHERE canonical_id=?", (cid,)
            ).fetchone()
            # A late worker must never complete, fail, or reclaim a different
            # revision/batch. Identical terminal replays remain idempotent.
            if not current or current[0] != batch_id or current[1] not in ("IN_PROGRESS", status):
                rejected = True
                if status == "DONE":
                    done_count -= 1
                if status != "FAILED":
                    failed_count += 1
                failures.append({"canonical_id": cid, "reason": "stale_or_unclaimed_result"})
                continue
            if status == "DONE" and bindings[cid] != (cid, *current[2:]):
                done_count -= 1
                failed_count += 1
                status, reason = "FAILED", "card_revision_or_identity_mismatch"
                failures.append({"canonical_id": cid, "reason": reason})
            if current[1] != "IN_PROGRESS":
                if status != current[1]:
                    rejected = True
                continue
            conn.execute(
                """
                UPDATE queue_items
                SET status = ?, reason = ?, updated_at = ?
                WHERE canonical_id = ? AND batch_id = ? AND status = 'IN_PROGRESS'
                """,
                (status, reason, now, cid, batch_id),
            )
        checkpoint_conflict = "IGNORE" if rejected else "REPLACE"
        conn.execute(
            f"""
            INSERT OR {checkpoint_conflict} INTO batch_checkpoints(
                batch_id, committed_at, total, done, failed, details_json
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                now,
                len(outcomes),
                done_count,
                failed_count,
                json.dumps({"failures": failures}, ensure_ascii=False),
            ),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

    return {
        "batch_id": batch_id,
        "total": len(outcomes),
        "done": done_count,
        "failed": failed_count,
        "failures": failures,
    }


def _sanitize_raw_text(text: str) -> str:
    """Escape raw wikilinks in untrusted source prose so they cannot create broken links."""
    return _RAW_WIKILINK_RE.sub(lambda m: f"`{m.group(1).strip()}`", text)


def _split_frontmatter_and_body(raw: str) -> tuple[dict[str, Any], str]:
    lines = raw.splitlines()
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                fm_text = "\n".join(lines[1:i])
                body = "\n".join(lines[i + 1 :])
                try:
                    parsed = yaml.safe_load(fm_text)
                    if isinstance(parsed, dict):
                        return parsed, body
                except yaml.YAMLError:
                    pass
                return {}, body
    return {}, raw


def _parse_markdown_sections(body: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    matches = list(_HEADING_SPLIT_RE.finditer(body))
    if not matches:
        sections["_intro"] = body.strip()
        return sections
    intro = body[: matches[0].start()].strip()
    if intro:
        sections["_intro"] = intro
    for idx, match in enumerate(matches):
        heading = match.group(2).strip().lower()
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
        content = body[start:end].strip()
        if content:
            sections[heading] = content
    return sections


def _find_section(sections: dict[str, str], patterns: tuple[str, ...]) -> str:
    for heading, content in sections.items():
        if any(p in heading for p in patterns):
            snippet = _sanitize_raw_text(content)
            return snippet[:600].strip()
    return ""


def _first_paragraph(text: str) -> str:
    for block in re.split(r"\n\s*\n", text.strip()):
        cleaned = block.strip()
        if not cleaned or cleaned.startswith("#") or cleaned.startswith("```"):
            continue
        return _sanitize_raw_text(cleaned)[:400]
    return ""


def _extract_grounded_facts(
    item: dict[str, Any],
    carbon_match: dict[str, Any] | None,
    item_contradictions: list[dict[str, Any]],
    cid_to_relpath: dict[str, str],
    *,
    verified_skill: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """Extract grounded structured facts from source file + Carbon without inventing anything."""
    kind = str(item.get("kind") or "skill")
    source_path = str(item.get("resolved_path") or item.get("source_path") or "")

    fm: dict[str, Any] = {}
    body = ""
    if verified_skill is not None:
        fm, body = _split_frontmatter_and_body(verified_skill)
    elif kind == "skill" and source_path:
        p = Path(source_path)
        if p.is_file():
            try:
                raw = p.read_text(encoding="utf-8-sig", errors="replace")
                fm, body = _split_frontmatter_and_body(raw)
            except OSError:
                pass

    sections = _parse_markdown_sections(body) if body else {}

    fm_desc = _sanitize_raw_text(str(fm.get("description") or "").strip())
    carbon_summary = _sanitize_raw_text(str((carbon_match or {}).get("summary") or "").strip())
    item_desc = _sanitize_raw_text(str(item.get("description") or "").strip())
    intro_para = _first_paragraph(body)

    summary = fm_desc or carbon_summary or item_desc or intro_para or NOT_DECLARED
    desc_parts: list[str] = [summary]
    if intro_para and intro_para != summary and intro_para not in summary:
        desc_parts.append(intro_para)
    for c in item_contradictions:
        warning = str(c.get("inline_warning") or "").strip()
        if warning:
            desc_parts.append(warning)
    description = "\n\n".join(desc_parts)

    when_to_use = _find_section(sections, ("when to use", "use when", "quando usare", "trigger", "activation"))
    if not when_to_use and carbon_match and carbon_match.get("when_to_use"):
        when_to_use = "; ".join(_sanitize_raw_text(str(x)) for x in carbon_match["when_to_use"] if str(x).strip())
    if not when_to_use:
        when_to_use = NOT_DECLARED

    when_not_to_use = _find_section(
        sections, ("when not to use", "do not use", "don't use", "quando non usare", "out of scope", "non usare")
    )
    if not when_not_to_use and body:
        for line in body.splitlines():
            stripped = line.strip().lstrip("-* ").strip()
            if re.match(r"^(do not use|don't use|non usare)\b", stripped, re.IGNORECASE):
                when_not_to_use = _sanitize_raw_text(stripped)[:300]
                break
    if not when_not_to_use:
        when_not_to_use = NOT_DECLARED

    examples = _find_section(sections, ("example", "esempi", "quick start", "usage")) or NOT_DECLARED
    prerequisites = _find_section(
        sections, ("prerequisite", "requirement", "input", "output", "setup", "install", "dependenc")
    ) or NOT_DECLARED
    limits = _find_section(sections, ("limit", "constraint", "caveat", "warning", "guardrail")) or NOT_DECLARED

    terminology: list[str] = []
    if item.get("name"):
        terminology.append(f"Nome canonico: `{item['name']}`")
    aliases = sorted(set(item.get("aliases") or []) | set((carbon_match or {}).get("aliases") or []))
    if aliases:
        terminology.append("Alias: " + ", ".join(f"`{a}`" for a in aliases))
    domains = sorted(set(item.get("domains") or []) | set((carbon_match or {}).get("domains") or []))
    if domains:
        terminology.append("Domini: " + ", ".join(f"`{d}`" for d in domains))

    workflow_lines: list[str] = []
    workflow_lines.append(f"Kind: `{kind}` | Namespace: `{item.get('namespace') or 'local'}`")
    if item.get("catalogs"):
        workflow_lines.append("Cataloghi: " + ", ".join(f"`{c}`" for c in item["catalogs"]))
    if item.get("clients") and isinstance(item["clients"], dict):
        clients_desc = ", ".join(f"`{k}` ({v})" for k, v in sorted(item["clients"].items()))
        workflow_lines.append(f"Compatibilità client: {clients_desc}")
    if item.get("mirrors"):
        workflow_lines.append(f"Mirror consolidati: {len(item['mirrors'])}")
    wf_sec = _find_section(sections, ("workflow", "process", "steps", "loading"))
    if wf_sec:
        workflow_lines.append(wf_sec)

    raw_neighbors = list((carbon_match or {}).get("graph_neighbors") or [])
    relations: list[str] = []
    for n_cid in raw_neighbors:
        rel = cid_to_relpath.get(n_cid)
        if rel:
            relations.append(rel)

    if carbon_match:
        carbon_status = "VERIFIED_MATCH"
        graphify_status = "VERIFIED_RELATIONS" if relations else "MATCHED_NO_RELATIONS"
    elif item_contradictions:
        carbon_status = "CONTRADICTION_LIVE_PREFERRED"
        graphify_status = "NONE"
    else:
        carbon_status = "UNMATCHED"
        graphify_status = "NONE"

    carbon_data = {
        "summary": carbon_summary,
        "aliases": aliases,
        "domains": domains,
        "carbon_status": carbon_status,
        "graphify_status": graphify_status,
    }
    extracted = {
        "summary": summary,
        "description": description,
        "when_to_use": when_to_use,
        "when_not_to_use": when_not_to_use,
        "examples": examples,
        "terminology": terminology or NOT_DECLARED,
        "prerequisites": prerequisites,
        "limits": limits,
        "complements": relations or NOT_DECLARED,
        "workflow": workflow_lines,
    }
    return carbon_data, extracted, relations


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def _publish_card(vault: Path, conn: sqlite3.Connection, path: Path, cid: str, content: str,
                  *, batch_id: str, source_revision: str, source_path: str) -> str:
    """Only overwrite a card whose last generated bytes are still intact."""
    if not path.resolve().is_relative_to((vault / "wiki").resolve()) or not (vault / "wiki").resolve().is_relative_to(vault.resolve()):
        raise ValueError("card path escapes vault")
    for parent in (path, *path.parents):
        if parent == vault:
            break
        if parent.is_symlink() or (parent.exists() and is_reparse_point(parent)):
            raise ValueError("redirected card path")
    data = content.encode("utf-8")
    relative = path.relative_to(vault).as_posix()
    digest = hashlib.sha256(data).hexdigest()
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        claim = conn.execute(
            "SELECT batch_id,status,digest,source_path FROM queue_items WHERE canonical_id=?", (cid,)
        ).fetchone()
        if claim != (batch_id, "IN_PROGRESS", source_revision, source_path):
            raise ValueError("stale_or_unclaimed_publication")
        owned = conn.execute("SELECT canonical_id,written_sha256 FROM generated_cards WHERE path=?", (relative,)).fetchone()
        if path.exists():
            if not path.is_file():
                return "preserved"
            current = path.read_bytes()
            # Identical bytes need no mutation and do not establish ownership.
            if current == data:
                return "unchanged"
            if owned != (cid, hashlib.sha256(current).hexdigest()):
                return "preserved"
            if path.read_bytes() != current:
                return "preserved"
            # _atomic_write_text uses platform newline translation; publish exact bytes here.
            tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
            try:
                tmp.write_bytes(data)
                if path.is_symlink() or path.read_bytes() != current:
                    return "preserved"
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
        elif not _publish_immutable(path, data):
            return "preserved"
        conn.execute("INSERT OR REPLACE INTO generated_cards VALUES (?,?,?)", (relative, cid, digest))
    return "written"


def process_batch_curate(
    vault: Path,
    batch_size: int = 200,
    kind: str | None = None,
    *,
    skill_snapshot: dict[str, dict[str, Any]] | None = None,
    source_policy: SourcePolicy | None = None,
) -> dict[str, Any]:
    """Claim a batch, curate v2 cards from real sources + Carbon, write atomically, and commit."""
    vault = Path(vault)
    output_dir = vault / "output"
    db_path = output_dir / "phase0-queue.sqlite"

    inv_path = output_dir / "phase0-canonical-inventory.json"
    inventory = json.loads(inv_path.read_text(encoding="utf-8-sig")) if inv_path.is_file() else {"items": []}
    inv_by_cid: dict[str, dict[str, Any]] = {
        item["canonical_id"]: item for item in inventory.get("items", [])
    }
    cid_to_relpath: dict[str, str] = {
        cid: canonical_target_relpath(item) for cid, item in inv_by_cid.items()
    }

    recon_path = output_dir / "phase0-carbon-reconciliation.json"
    recon = json.loads(recon_path.read_text(encoding="utf-8-sig")) if recon_path.is_file() else {}
    matched_valid: dict[str, dict[str, Any]] = recon.get("matched_valid") or {}
    contradictions_by_cid: dict[str, list[dict[str, Any]]] = {}
    for c in recon.get("contradictions") or []:
        cid = str(c.get("canonical_id") or "")
        if cid:
            contradictions_by_cid.setdefault(cid, []).append(c)

    batch_id, claimed = claim_batch(db_path, batch_size=batch_size, kind=kind)
    if not claimed:
        st = get_status(db_path)
        return {
            "batch_id": batch_id,
            "claimed": 0,
            "done": 0,
            "failed": 0,
            "cards_written": 0,
            "cards_preserved": 0,
            "remaining": st["pending"] + st["pending_update"],
        }

    existing_targets = _collect_valid_targets(vault)
    batch_targets: set[str] = set()
    for row in claimed:
        cid = row["canonical_id"]
        item = inv_by_cid.get(cid) or {
            "canonical_id": cid,
            "kind": row["kind"],
            "namespace": row["namespace"],
            "source_path": row["source_path"],
            "digest": row["digest"],
            "name": cid.split("::", 1)[-1],
        }
        rel = canonical_target_relpath(item)
        batch_targets.add(rel)
        batch_targets.add(Path(rel).stem)

    valid_targets = WikiLinkTargets(existing_targets | batch_targets)

    results: list[dict[str, Any]] = []
    cards_written = cards_preserved = 0
    with closing(sqlite3.connect(db_path, timeout=30)) as publication_db:
        publication_db.execute("PRAGMA journal_mode=WAL")
        publication_db.execute("PRAGMA synchronous=FULL")
        publication_db.execute("""CREATE TABLE IF NOT EXISTS generated_cards (
            path TEXT PRIMARY KEY, canonical_id TEXT NOT NULL, written_sha256 TEXT NOT NULL
        )""")
        for row in claimed:
            cid = row["canonical_id"]
            item = inv_by_cid.get(cid) or {
                "canonical_id": cid,
                "kind": row["kind"],
                "namespace": row["namespace"],
                "source_path": row["source_path"],
                "digest": row["digest"],
                "name": cid.split("::", 1)[-1],
            }
            relpath = canonical_target_relpath(item)
            card_path = vault / "wiki" / f"{relpath}.md"
            try:
                verified_skill = None
                if item["kind"] == "skill" and skill_snapshot is not None:
                    skill = skill_snapshot.get(cid)
                    if (
                        skill is None
                        or skill["source_path"] != item["source_path"]
                        or skill["sha256"] != item["digest"]
                        or source_policy is None
                        or source_policy.status(skill["source_path"]) != "available"
                    ):
                        raise ValueError("Skill snapshot no longer matches an authorized canonical revision")
                    verified_skill = skill["content"]
                carbon_data, extracted, relations = _extract_grounded_facts(
                    item=item,
                    carbon_match=matched_valid.get(cid),
                    item_contradictions=contradictions_by_cid.get(cid, []),
                    cid_to_relpath=cid_to_relpath,
                    verified_skill=verified_skill,
                )
                md_content = render_v2_card(
                    item=item,
                    carbon_data=carbon_data,
                    relations=relations,
                    valid_targets=valid_targets,
                    extracted=extracted,
                )
                publication = _publish_card(vault, publication_db, card_path, cid, md_content,
                                            batch_id=batch_id, source_revision=item["digest"], source_path=item["source_path"])
                cards_written += publication == "written"
                cards_preserved += publication == "preserved"
                if publication == "preserved":
                    results.append({"canonical_id": cid, "preserved": True})
                else:
                    results.append({"canonical_id": cid, "card_path": str(card_path)})
            except Exception as exc:
                results.append({"canonical_id": cid, "error": str(exc)})

    commit_res = commit_batch(
        vault=vault,
        db_path=db_path,
        batch_id=batch_id,
        results=results,
        valid_targets=valid_targets,
    )
    st = get_status(db_path)
    return {
        "batch_id": batch_id,
        "claimed": len(claimed),
        "cards_written": cards_written,
        "cards_preserved": cards_preserved,
        "done": commit_res["done"],
        "failed": commit_res["failed"],
        "failures": commit_res["failures"],
        "remaining": st["pending"] + st["pending_update"],
    }


def _publish_snapshot(path: Path, payload: dict[str, Any]) -> None:
    if path.is_file():
        previous = json.loads(path.read_text(encoding="utf-8-sig"))
        if {k: v for k, v in previous.items() if k != "generated_at"} == {
            k: v for k, v in payload.items() if k != "generated_at"
        }:
            return
    _atomic_write_text(path, json.dumps(payload, indent=2, ensure_ascii=False))


def find_ghost_removed_cards(
    vault_root: Path,
    active_cids: set[str] | None = None,
) -> list[Path]:
    """Return sorted Paths of orphaned or REMOVED entity cards under wiki/entities/."""
    from capwiki.core.phase0_schema import _parse_frontmatter

    vault = Path(vault_root)
    entities_dir = vault / "wiki" / "entities"
    if not entities_dir.is_dir():
        return []

    if active_cids is None:
        inv_path = vault / "output" / "phase0-canonical-inventory.json"
        if inv_path.is_file():
            try:
                inv_data = json.loads(inv_path.read_text(encoding="utf-8-sig"))
                if isinstance(inv_data, dict):
                    active_cids = {
                        str(item["canonical_id"])
                        for item in inv_data.get("items", [])
                        if isinstance(item, dict) and item.get("canonical_id")
                    }
            except (OSError, json.JSONDecodeError):
                active_cids = None

    removed_queue_cids: set[str] = set()
    queue_db = vault / "output" / "phase0-queue.sqlite"
    if queue_db.is_file():
        qconn = sqlite3.connect(f"{queue_db.resolve().as_uri()}?mode=ro", uri=True, timeout=30.0)
        try:
            removed_queue_cids = {
                row[0]
                for row in qconn.execute("SELECT canonical_id FROM queue_items WHERE status = 'REMOVED'")
            }
        except sqlite3.OperationalError:
            removed_queue_cids = set()
        finally:
            qconn.close()

    ghosts: list[Path] = []
    for md_file in sorted(entities_dir.rglob("*.md")):
        try:
            fields, _, err = _parse_frontmatter(md_file.read_text(encoding="utf-8-sig"))
        except OSError:
            continue
        if err or not isinstance(fields, dict):
            continue
        status_val = str(fields.get("status") or "").strip().upper()
        cid = fields.get("canonical_id")
        cid_str = cid if isinstance(cid, str) and cid else ""
        is_ghost = (
            status_val == "REMOVED"
            or (bool(cid_str) and active_cids is not None and cid_str not in active_cids)
            or (bool(cid_str) and cid_str in removed_queue_cids)
        )
        if is_ghost:
            ghosts.append(md_file)
    return ghosts


def prune_removed_cards(
    vault_root: Path,
    archive_dir: Path | None = None,
) -> dict[str, Any]:
    """Archive orphaned REMOVED entity cards from wiki/entities/ before removing them."""
    import shutil

    vault = Path(vault_root)
    entities_dir = vault / "wiki" / "entities"
    if archive_dir is None:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M%S")
        archive_dir = vault / "backups" / "reconcile-removed" / stamp
    else:
        archive_dir = Path(archive_dir)

    if not entities_dir.is_dir():
        return {"pruned_count": 0, "archived_paths": [], "archive_dir": str(archive_dir)}

    ghosts = find_ghost_removed_cards(vault)
    archived_paths: list[str] = []
    for md_file in ghosts:
        rel = md_file.relative_to(entities_dir)
        dest = archive_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            counter = 1
            while True:
                cand = dest.with_name(f"{dest.stem}.{counter}{dest.suffix}")
                if not cand.exists():
                    dest = cand
                    break
                counter += 1
        shutil.move(str(md_file), str(dest))
        archived_paths.append(str(dest))

    return {
        "pruned_count": len(archived_paths),
        "archived_paths": archived_paths,
        "archive_dir": str(archive_dir),
    }


def sync_incremental(vault: Path) -> dict[str, Any]:
    """Detect new or digest-changed resources and enqueue them as PENDING_UPDATE."""
    vault = Path(vault)
    output_dir = vault / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    db_path = output_dir / "phase0-queue.sqlite"

    inventory = build_canonical_inventory(vault)
    inv_path = output_dir / "phase0-canonical-inventory.json"
    _publish_snapshot(inv_path, inventory)

    now = _now_iso()
    conn = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_tables(conn)
        existing = {
            row["canonical_id"]: dict(row)
            for row in conn.execute("SELECT canonical_id, digest, status, source_path, namespace FROM queue_items")
        }

        new_items = 0
        modified_items = 0
        unchanged = 0
        for item in inventory.get("items", []):
            cid = item["canonical_id"]
            prev = existing.get(cid)
            if prev is None:
                conn.execute(
                    """
                    INSERT INTO queue_items(
                        canonical_id, kind, namespace, source_path, digest,
                        status, batch_id, attempts, reason, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'PENDING_UPDATE', '', 0, 'new_resource', ?)
                    """,
                    (cid, item["kind"], item["namespace"], item["source_path"], item["digest"], now),
                )
                new_items += 1
            elif (prev["digest"], prev["source_path"], prev["namespace"]) != (
                    item["digest"], item["source_path"], item["namespace"]
            ) or prev["status"] in {"REMOVED", "FAILED"}:
                conn.execute(
                    """
                    UPDATE queue_items
                    SET kind = ?, namespace = ?, source_path = ?, digest = ?,
                        status = 'PENDING_UPDATE', reason = 'digest_changed', updated_at = ?
                    WHERE canonical_id = ?
                    """,
                    (item["kind"], item["namespace"], item["source_path"], item["digest"], now, cid),
                )
                modified_items += 1
            else:
                unchanged += 1

        active = {item["canonical_id"] for item in inventory.get("items", [])}
        removed = [cid for cid, row in existing.items()
                   if cid not in active and row["status"] != "REMOVED"]
        conn.executemany(
            "UPDATE queue_items SET status='REMOVED', batch_id='', reason='resource_removed', updated_at=? WHERE canonical_id=?",
            ((now, cid) for cid in removed),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

    st = get_status(db_path)
    return {
        "new_items": new_items,
        "modified_items": modified_items,
        "removed_items": len(removed),
        "unchanged": unchanged,
        "total": st["total"],
        "pending_update": st["pending_update"],
        "pending": st["pending"],
    }


def requeue_batch(db_path: Path, batch_id: str, *, dry_run: bool = True) -> dict[str, Any]:
    """Recover a specifically identified abandoned claim; caller must stop its worker first."""
    if not batch_id.strip():
        raise ValueError("A specific batch ID is required")
    result = {"batch_id": batch_id, "dry_run": dry_run, "eligible": 0, "requeued": 0}
    if not db_path.is_file():
        return result
    with closing(sqlite3.connect(db_path, timeout=30)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        count = conn.execute(
            "SELECT count(*) FROM queue_items WHERE batch_id=? AND status='IN_PROGRESS'", (batch_id,)
        ).fetchone()[0]
        result["eligible"] = count
        if not dry_run:
            result["requeued"] = conn.execute(
                """UPDATE queue_items SET status='PENDING_UPDATE',batch_id='',reason='explicit_abandoned_batch_recovery',updated_at=?
                WHERE batch_id=? AND status='IN_PROGRESS'""", (_now_iso(), batch_id)
            ).rowcount
    return result


def get_status(db_path: Path) -> dict[str, Any]:
    """Return queue counts by status, kind, and recent checkpoints."""
    db_path = Path(db_path)
    if not db_path.is_file():
        return {
            "db_path": str(db_path),
            "total": 0,
            "pending": 0,
            "pending_update": 0,
            "in_progress": 0,
            "active_batches": [],
            "done": 0,
            "failed": 0,
            "by_kind": {},
            "recent_checkpoints": [],
        }

    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        _ensure_tables(conn)
        by_status = {
            row["status"]: row["n"]
            for row in conn.execute("SELECT status, COUNT(*) AS n FROM queue_items GROUP BY status")
        }
        by_kind = {
            row["kind"]: row["n"]
            for row in conn.execute("SELECT kind, COUNT(*) AS n FROM queue_items GROUP BY kind ORDER BY kind")
        }
        active_batches = [dict(r) for r in conn.execute(
            """SELECT batch_id, count(*) AS items, min(updated_at) AS oldest_claim
            FROM queue_items WHERE status='IN_PROGRESS' GROUP BY batch_id ORDER BY batch_id"""
        )]
        checkpoints = [
            dict(r)
            for r in conn.execute(
                "SELECT batch_id, committed_at, total, done, failed FROM batch_checkpoints ORDER BY committed_at DESC LIMIT 10"
            )
        ]
    finally:
        conn.close()

    total = sum(by_status.values())
    return {
        "db_path": str(db_path),
        "total": total,
        "pending": by_status.get("PENDING", 0),
        "pending_update": by_status.get("PENDING_UPDATE", 0),
        "in_progress": by_status.get("IN_PROGRESS", 0),
        "active_batches": active_batches,
        "done": by_status.get("DONE", 0),
        "failed": by_status.get("FAILED", 0),
        "by_kind": by_kind,
        "recent_checkpoints": checkpoints,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 0 resumable batch processor & incremental sync.")
    parser.add_argument(
        "command",
        choices=("status", "claim", "run-batch", "run-all", "sync-incremental"),
        help="Batch command to execute",
    )
    parser.add_argument(
        "--vault",
        type=Path,
        default=Path(r"D:\Agent Capability Wiki"),
        help="Path to Agent Capability Wiki vault",
    )
    parser.add_argument("--batch-size", type=int, default=200, help="Batch size for claim/run-batch/run-all")
    parser.add_argument("--kind", type=str, default=None, help="Optional capability kind filter")
    args = parser.parse_args(argv)

    vault = args.vault.resolve()
    db_path = vault / "output" / "phase0-queue.sqlite"

    if args.command == "status":
        print(json.dumps(get_status(db_path), indent=2, ensure_ascii=False))
        return 0

    if args.command == "claim":
        batch_id, items = claim_batch(db_path, batch_size=args.batch_size, kind=args.kind)
        print(json.dumps({"batch_id": batch_id, "claimed": len(items), "items": items}, indent=2, ensure_ascii=False))
        return 0

    if args.command == "run-batch":
        res = process_batch_curate(vault=vault, batch_size=args.batch_size, kind=args.kind)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.command == "run-all":
        batches = []
        while True:
            res = process_batch_curate(vault=vault, batch_size=args.batch_size, kind=args.kind)
            if res["claimed"] == 0:
                break
            batches.append({k: res[k] for k in ("batch_id", "claimed", "done", "failed", "remaining")})
        print(
            json.dumps(
                {"batches_executed": len(batches), "batches": batches, "status": get_status(db_path)},
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "sync-incremental":
        from contextlib import closing
        from capwiki.core.client_inventory import load_antigravity_catalog, load_codex_catalog
        from capwiki.core.inventory import ensure_fresh_inventory
        from capwiki.core.phase0_carbon import reconcile_carbon_graphify
        from capwiki.core.registry import Registry
        from capwiki.core.wiki_index import refresh_index

        refresh = ensure_fresh_inventory(vault, force=True)
        for client, load_catalog in (
            ("antigravity", load_antigravity_catalog),
            ("codex", lambda: load_codex_catalog(Path.home() / ".codex/config.toml")),
        ):
            catalog_path = vault / "output" / f"{client}-client-catalog.json"
            if catalog_path.is_file():
                catalog = load_catalog()
                if catalog["status"] != "CONFIGURED":
                    raise RuntimeError(f"Cannot refresh {client} catalog: {catalog['status']}")
                _publish_snapshot(catalog_path, catalog)
        res = sync_incremental(vault=vault)
        inventory = json.loads((vault / "output/phase0-canonical-inventory.json").read_text(encoding="utf-8"))
        recon = reconcile_carbon_graphify(vault, inventory)
        _publish_snapshot(vault / "output/phase0-carbon-reconciliation.json", recon)
        batches = []
        while True:
            batch = process_batch_curate(vault, batch_size=args.batch_size)
            if not batch["claimed"]:
                break
            batches.append(batch)
        with closing(Registry(vault / "output/inventory.sqlite")) as registry:
            indexed = refresh_index(vault, registry)
        res.update(registry=refresh, batches=batches, index=indexed, final_queue=get_status(db_path))
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
