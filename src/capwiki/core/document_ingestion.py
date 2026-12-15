"""Append-only LLM Wiki document versions, with a durable recovery manifest."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from capwiki.config.paths import InstancePaths
from capwiki.obsidian.vault import init_obsidian_vault


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _safe_path(root: Path, relative: str) -> Path:
    path = root / relative
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Ingestion path escapes instance")
    for part in (path, *path.parents):
        if part == root:
            break
        if _is_link(part):
            raise ValueError("Ingestion path is a symlink or reparse point")
    return path


def _publish_immutable(path: Path, data: bytes) -> bool:
    """Publish a complete file exclusively; never replace an existing path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".ingest-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(name, path)
        except FileExistsError:
            return False
        return True
    finally:
        Path(name).unlink(missing_ok=True)


class DocumentIngestion:
    def __init__(self, paths: InstancePaths) -> None:
        self.paths = paths
        self.db_path = _safe_path(paths.root, "data/document-ingestion.sqlite")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _initialize(self, conn: sqlite3.Connection) -> None:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS document_versions (
                source_id TEXT NOT NULL,
                source_path TEXT NOT NULL,
                source_name TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                version INTEGER NOT NULL,
                card_relpath TEXT NOT NULL,
                created_at TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('pending', 'ready')),
                PRIMARY KEY (source_id, sha256),
                UNIQUE (source_id, version),
                UNIQUE (card_relpath)
            )
        """)
        conn.commit()

    def status(self) -> dict:
        if not self.db_path.exists():
            return {"ready_versions": 0, "pending_versions": 0}
        with closing(self._connect()) as conn:
            # An interruption before the first schema commit has no published version.
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_versions'"
            ).fetchone()
            counts = dict(conn.execute(
                "SELECT state, COUNT(*) FROM document_versions GROUP BY state"
            ).fetchall()) if exists else {}
        return {"ready_versions": counts.get("ready", 0), "pending_versions": counts.get("pending", 0)}

    def _raw_path(self, sha: str) -> Path:
        return _safe_path(self.paths.root, f"raw/objects/{sha}")

    def _card_bytes(self, row: sqlite3.Row, data: bytes) -> bytes:
        preview = " ".join(
            line.strip() for line in data.decode("utf-8", errors="replace").splitlines()[:5] if line.strip()
        )[:300]
        return (
            f"---\nsource_file: {json.dumps(row['source_name'])}\n"
            f"source_id: {json.dumps(row['source_id'])}\n"
            f"source_version: {row['version']}\nprovenance: extracted\n"
            f"content_sha256: {json.dumps(row['sha256'])}\n"
            f"raw_object: {json.dumps('raw/objects/' + row['sha256'])}\n---\n\n"
            f"# {Path(row['source_name']).stem}\n\n{preview}\n"
        ).encode("utf-8")

    def _finish(self, conn: sqlite3.Connection, row: sqlite3.Row, data: bytes) -> dict:
        raw = self._raw_path(row["sha256"])
        if _digest(data) != row["sha256"]:
            raise ValueError("Raw object digest does not match manifest")
        if not raw.exists():
            _publish_immutable(raw, data)
        if _is_link(raw) or not raw.is_file() or _digest(raw.read_bytes()) != row["sha256"]:
            raise ValueError("Existing raw object failed integrity validation")

        card_rel = row["card_relpath"]
        base_stem = Path(card_rel).stem
        collision = 0
        card_data = self._card_bytes(row, data)
        # Ready cards may have been curated; preserve them byte-for-byte.
        # Pending cards may collide with unknown files, so use a new name.
        while True:
            card = _safe_path(self.paths.root, card_rel)
            if not card.exists():
                if _publish_immutable(card, card_data):
                    break
                continue
            if card.is_file() and (row["state"] == "ready" or card.read_bytes() == card_data):
                break
            if row["state"] == "ready":
                raise ValueError("Document card is not a regular file")
            collision += 1
            card_rel = f"wiki/sources/{base_stem}-conflict-{collision}.md"

        log = _safe_path(self.paths.root, "wiki/log.md")
        marker = f"<!-- capwiki-ingest:{row['source_id']}:{row['sha256']} -->"
        line = f"- [{row['created_at']}] Ingested [[{card.stem}]] (sha256:{row['sha256'][:12]}) {marker}"
        # The manifest is authoritative; the human-readable log can be retried.
        if line not in log.read_text(encoding="utf-8").splitlines():
            with log.open("a", encoding="utf-8") as stream:
                stream.write(f"\n{line}\n")
                stream.flush()
                os.fsync(stream.fileno())
        conn.execute(
            "UPDATE document_versions SET state='ready', card_relpath=? WHERE source_id=? AND sha256=?",
            (card_rel, row["source_id"], row["sha256"]),
        )
        return {
            "raw_path": str(raw), "wiki_card": str(card), "sha256": row["sha256"],
            "source_id": row["source_id"], "version": row["version"],
        }

    def ingest(self, source: Path) -> dict:
        source = source.resolve(strict=True)
        data = source.read_bytes()
        sha = _digest(data)
        identity = os.path.normcase(str(source))
        source_id = _digest(os.fsencode(identity))
        slug = re.sub(r"[^a-z0-9._-]+", "-", source.stem.casefold()).strip("-.")[:32] or "document"
        # Verify owned directories before the initializer can write through links.
        with closing(self._connect()) as conn:
            self._initialize(conn)
            conn.execute("BEGIN IMMEDIATE")
            for rel in ("raw/objects", "wiki/sources", "wiki/log.md", ".obsidian/app.json",
                        ".obsidian/core-plugins.json", "wiki/.templates/capability.md",
                        "wiki/capability-catalog.base", "wiki/index.md", "wiki/entities/capabilities"):
                _safe_path(self.paths.root, rel)
            init_obsidian_vault(self.paths)
            row = conn.execute(
                "SELECT * FROM document_versions WHERE source_id=? AND sha256=?", (source_id, sha)
            ).fetchone()
            if row is None:
                version = conn.execute(
                    "SELECT COALESCE(MAX(version), 0)+1 FROM document_versions WHERE source_id=?", (source_id,)
                ).fetchone()[0]
                card_rel = f"wiki/sources/{slug}--{source_id[:24]}--v{version}.md"
                conn.execute(
                    "INSERT INTO document_versions VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')",
                    (source_id, str(source), source.name, sha, version, card_rel,
                     datetime.now(timezone.utc).isoformat()),
                )
            # Persist the intent before publishing any raw/card bytes.
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM document_versions WHERE source_id=? AND sha256=?", (source_id, sha)
            ).fetchone()
            result = self._finish(conn, row, data)
            conn.commit()
            return result

    def reconcile(self) -> dict:
        """Finish pending versions from verified raw objects; never re-read external sources."""
        if not self.db_path.exists():
            return self.status()
        errors = []
        with closing(self._connect()) as conn:
            self._initialize(conn)
            keys = conn.execute(
                "SELECT source_id, sha256 FROM document_versions WHERE state='pending' ORDER BY version"
            ).fetchall()
            for key in keys:
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    row = conn.execute(
                        "SELECT * FROM document_versions WHERE source_id=? AND sha256=? AND state='pending'", tuple(key)
                    ).fetchone()
                    if row is not None:
                        raw = self._raw_path(row["sha256"])
                        if not raw.is_file():
                            raise FileNotFoundError("Pending raw object missing; explicit reimport required")
                        self._finish(conn, row, raw.read_bytes())
                    conn.commit()
                except (OSError, ValueError) as exc:
                    conn.rollback()
                    errors.append({"source_id": key["source_id"], "sha256": key["sha256"], "error": type(exc).__name__})
        return {**self.status(), "errors": errors}
