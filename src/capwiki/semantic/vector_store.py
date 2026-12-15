from __future__ import annotations

import array
import math
import sqlite3
from pathlib import Path


def _pack(vec: list[float]) -> bytes:
    return array.array("f", vec).tobytes()


def _unpack(blob: bytes) -> list[float]:
    arr = array.array("f")
    arr.frombytes(blob)
    return list(arr)


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class VectorStore:
    """SQLite-backed dense vector store keyed by canonical_id and content_sha256."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.db_path, timeout=30)
        self.db.execute("PRAGMA user_version = 1")
        self.db.execute(
            """
            CREATE TABLE IF NOT EXISTS vectors (
                canonical_id TEXT PRIMARY KEY,
                content_sha256 TEXT NOT NULL,
                model TEXT NOT NULL,
                dim INTEGER NOT NULL,
                vector_blob BLOB NOT NULL
            )
            """
        )
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def get_sha(self, canonical_id: str) -> str | None:
        row = self.db.execute(
            "SELECT content_sha256 FROM vectors WHERE canonical_id = ?",
            (canonical_id,),
        ).fetchone()
        return row[0] if row else None

    def upsert(self, canonical_id: str, content_sha256: str, model: str, vector: list[float]) -> None:
        self.db.execute(
            """
            INSERT INTO vectors (canonical_id, content_sha256, model, dim, vector_blob)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(canonical_id) DO UPDATE SET
                content_sha256 = excluded.content_sha256,
                model = excluded.model,
                dim = excluded.dim,
                vector_blob = excluded.vector_blob
            """,
            (canonical_id, content_sha256, model, len(vector), _pack(vector)),
        )
        self.db.commit()

    def search(self, query_vector: list[float], *, top_k: int = 10, allowed_ids: set[str] | None = None) -> list[tuple[str, float]]:
        rows = self.db.execute("SELECT canonical_id, vector_blob FROM vectors").fetchall()
        scored = [(cid, _cosine(query_vector, _unpack(blob))) for cid, blob in rows if allowed_ids is None or cid in allowed_ids]
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:top_k]
