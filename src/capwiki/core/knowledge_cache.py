"""Two-tier SQLite persistent cache modeled on Obsidian's MetadataCache.

Tier 1 (`file_meta`): maps normalized file path -> (mtime_ns, size, sha256).
Tier 2 (`parsed_docs`): maps content sha256 -> JSON-serialized parsed payload.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable

SCHEMA_VERSION = "1"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS file_meta (
    path TEXT PRIMARY KEY,
    mtime_ns INTEGER NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_file_meta_sha256 ON file_meta(sha256);
CREATE TABLE IF NOT EXISTS parsed_docs (
    sha256 TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL
);
"""


def _norm_path(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def _dir_prefix(directory: Path | str) -> str:
    return _norm_path(directory).rstrip(os.sep) + os.sep


class KnowledgeCache:
    """Persistent two-tier file metadata and content-addressed parse cache."""

    def __init__(self, db_path: Path | str) -> None:
        self._is_memory = str(db_path) == ":memory:"
        self.db_path: str | Path = ":memory:" if self._is_memory else Path(db_path)
        self._hits = 0
        self._misses = 0
        self._hash_dedup_hits = 0
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = self._open_and_init()

    def _connect(self) -> sqlite3.Connection:
        if not self._is_memory:
            assert isinstance(self.db_path, Path)
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(
            ":memory:" if self._is_memory else str(self.db_path),
            timeout=30.0,
            check_same_thread=False,
        )

    def _reset_schema(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            DROP TABLE IF EXISTS file_meta;
            DROP TABLE IF EXISTS parsed_docs;
            DROP TABLE IF EXISTS meta;
            """
            + _SCHEMA_SQL
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
            (SCHEMA_VERSION,),
        )
        conn.commit()

    def _configure_and_migrate(self, conn: sqlite3.Connection) -> None:
        if not self._is_memory:
            conn.execute("PRAGMA journal_mode=WAL")
        has_meta = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
        ).fetchone()
        if has_meta:
            row = conn.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()
            if row is None or row[0] != SCHEMA_VERSION:
                self._reset_schema(conn)
            else:
                conn.executescript(_SCHEMA_SQL)
                conn.commit()
        else:
            self._reset_schema(conn)

    def _open_and_init(self) -> sqlite3.Connection:
        conn = self._connect()
        try:
            self._configure_and_migrate(conn)
            return conn
        except sqlite3.DatabaseError as exc:
            conn.close()
            if self._is_memory:
                raise
            if isinstance(exc, sqlite3.OperationalError):
                msg = str(exc).lower()
                if not any(tok in msg for tok in ("not a database", "malformed", "corrupt")):
                    raise
            assert isinstance(self.db_path, Path)
            for candidate in (
                self.db_path,
                Path(f"{self.db_path}-wal"),
                Path(f"{self.db_path}-shm"),
            ):
                candidate.unlink(missing_ok=True)
            fresh = self._connect()
            try:
                self._configure_and_migrate(fresh)
                return fresh
            except Exception:
                fresh.close()
                raise

    def _require_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise sqlite3.ProgrammingError("KnowledgeCache is closed")
        return self._conn

    def _remove_file_meta(self, key: str) -> None:
        with self._lock:
            conn = self._require_conn()
            conn.execute("DELETE FROM file_meta WHERE path = ?", (key,))
            conn.commit()

    def get_file_sha256(self, path: Path | str) -> str:
        """Return SHA-256 hex digest using (mtime_ns, size) stat fast-path."""
        path_obj = Path(path)
        key = _norm_path(path_obj)
        try:
            st = path_obj.stat()
        except OSError:
            self._remove_file_meta(key)
            raise

        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT mtime_ns, size, sha256 FROM file_meta WHERE path = ?",
                (key,),
            ).fetchone()
            if row is not None and row[0] == st.st_mtime_ns and row[1] == st.st_size:
                self._hits += 1
                return row[2]

        try:
            raw = path_obj.read_bytes()
        except OSError:
            self._remove_file_meta(key)
            raise

        digest = hashlib.sha256(raw).hexdigest()
        now = time.time()
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                "INSERT INTO file_meta(path, mtime_ns, size, sha256, updated_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(path) DO UPDATE SET "
                "mtime_ns = excluded.mtime_ns, size = excluded.size, "
                "sha256 = excluded.sha256, updated_at = excluded.updated_at",
                (key, st.st_mtime_ns, st.st_size, digest, now),
            )
            conn.commit()
            self._misses += 1
        return digest

    def get_or_parse(
        self,
        path: Path | str,
        parse_fn: Callable[[Path, bytes], Any],
    ) -> tuple[str, Any]:
        """Return (sha256, payload) with stat fast-path and SHA-256 deduplication."""
        path_obj = Path(path)
        key = _norm_path(path_obj)
        try:
            st = path_obj.stat()
        except OSError:
            self._remove_file_meta(key)
            raise

        with self._lock:
            conn = self._require_conn()
            meta_row = conn.execute(
                "SELECT mtime_ns, size, sha256 FROM file_meta WHERE path = ?",
                (key,),
            ).fetchone()
            if meta_row is not None and meta_row[0] == st.st_mtime_ns and meta_row[1] == st.st_size:
                cached_sha = meta_row[2]
                doc_row = conn.execute(
                    "SELECT payload_json FROM parsed_docs WHERE sha256 = ?",
                    (cached_sha,),
                ).fetchone()
                if doc_row is not None:
                    self._hits += 1
                    return cached_sha, json.loads(doc_row[0])

        try:
            raw = path_obj.read_bytes()
        except OSError:
            self._remove_file_meta(key)
            raise

        digest = hashlib.sha256(raw).hexdigest()
        now = time.time()
        with self._lock:
            conn = self._require_conn()
            doc_row = conn.execute(
                "SELECT payload_json FROM parsed_docs WHERE sha256 = ?",
                (digest,),
            ).fetchone()
            if doc_row is not None:
                conn.execute(
                    "INSERT INTO file_meta(path, mtime_ns, size, sha256, updated_at) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(path) DO UPDATE SET "
                    "mtime_ns = excluded.mtime_ns, size = excluded.size, "
                    "sha256 = excluded.sha256, updated_at = excluded.updated_at",
                    (key, st.st_mtime_ns, st.st_size, digest, now),
                )
                conn.commit()
                self._hash_dedup_hits += 1
                return digest, json.loads(doc_row[0])

        payload = parse_fn(path_obj, raw)
        payload_json = json.dumps(payload, ensure_ascii=False, default=str)

        with self._lock:
            conn = self._require_conn()
            conn.execute(
                "INSERT INTO parsed_docs(sha256, payload_json) VALUES (?, ?) "
                "ON CONFLICT(sha256) DO UPDATE SET payload_json = excluded.payload_json",
                (digest, payload_json),
            )
            conn.execute(
                "INSERT INTO file_meta(path, mtime_ns, size, sha256, updated_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(path) DO UPDATE SET "
                "mtime_ns = excluded.mtime_ns, size = excluded.size, "
                "sha256 = excluded.sha256, updated_at = excluded.updated_at",
                (key, st.st_mtime_ns, st.st_size, digest, now),
            )
            conn.commit()
            self._misses += 1
        return digest, payload

    def gc_directory(self, directory: Path | str, live_paths: set[str]) -> int:
        """Delete stale file_meta rows under directory and orphan parsed_docs rows."""
        prefix = _dir_prefix(directory)
        live_norm = {_norm_path(p) for p in live_paths}
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute("SELECT path FROM file_meta").fetchall()
            stale = [(row[0],) for row in rows if row[0].startswith(prefix) and row[0] not in live_norm]
            if stale:
                conn.executemany("DELETE FROM file_meta WHERE path = ?", stale)
            deleted_files = len(stale)
            cur = conn.execute(
                "DELETE FROM parsed_docs "
                "WHERE sha256 NOT IN (SELECT DISTINCT sha256 FROM file_meta)"
            )
            deleted_docs = max(cur.rowcount, 0)
            conn.commit()
            return deleted_files + deleted_docs

    def stats(self) -> dict[str, int]:
        """Return cache counter metrics and persisted entry counts."""
        with self._lock:
            conn = self._require_conn()
            file_entries = conn.execute("SELECT COUNT(*) FROM file_meta").fetchone()[0]
            parsed_entries = conn.execute("SELECT COUNT(*) FROM parsed_docs").fetchone()[0]
            return {
                "hits": self._hits,
                "misses": self._misses,
                "hash_dedup_hits": self._hash_dedup_hits,
                "file_entries": file_entries,
                "parsed_entries": parsed_entries,
            }

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def __enter__(self) -> KnowledgeCache:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
