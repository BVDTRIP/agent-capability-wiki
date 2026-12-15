from __future__ import annotations

from typing import Literal

from capwiki.semantic.providers import SemanticProvider
from capwiki.semantic.vector_store import VectorStore


class HybridRetriever:
    """Combines lexical FTS5/BM25 scores with dense vector similarity and graceful degradation."""

    def __init__(self, *, vector_store: VectorStore | None, provider: SemanticProvider) -> None:
        self.vector_store = vector_store
        self.provider = provider

    def rank(
        self,
        *,
        query: str,
        lexical_scores: dict[str, float],
        fusion: Literal["rrf", "weighted_linear"] = "rrf",
        top_k: int = 5,
        abstention_min_score: float = 0.0,
        rrf_k: int = 60,
        semantic_weight: float = 0.65,
        eligible_ids: set[str] | None = None,
        model: str | None = None,
        revisions: dict[str, str] | None = None,
    ) -> dict:
        raw_sem_hits = {}
        if self.vector_store is not None and eligible_ids != set() and self.provider.is_available():
            try:
                query_vectors = self.provider.embed([query])
                if len(query_vectors) != 1:
                    raise ValueError("Unexpected query embedding count")
                raw_sem_hits = dict(self.vector_store.search(
                    query_vectors[0], top_k=max(top_k * 4, 20), allowed_ids=eligible_ids,
                    model=model, revisions=revisions,
                ))
            except (OSError, ValueError, RuntimeError, TypeError, KeyError):
                pass
        if not raw_sem_hits:
            ordered = sorted(lexical_scores.items(), key=lambda x: x[1], reverse=True)
            items = [
                {
                    "canonical_id": cid,
                    "score": round(score, 6),
                    "lexical_score": round(score, 6),
                    "semantic_score": 0.0,
                    "reason": "lexical_only",
                }
                for cid, score in ordered[:top_k]
                if score >= abstention_min_score
            ]
            return {
                "retrieval_mode": "degraded_lexical",
                "provider": self.provider.name,
                "abstained": len(items) == 0,
                "items": items,
            }

        sem_hits = {
            cid: score
            for cid, score in raw_sem_hits.items()
            if score > 0 and (cid in lexical_scores or score >= 0.25)
        }
        all_ids = set(lexical_scores.keys()) | set(sem_hits.keys())

        lex_ranked = {cid: idx + 1 for idx, (cid, _) in enumerate(sorted(lexical_scores.items(), key=lambda x: x[1], reverse=True))}
        sem_ranked = {cid: idx + 1 for idx, (cid, _) in enumerate(sorted(sem_hits.items(), key=lambda x: x[1], reverse=True))}

        combined: list[dict] = []
        for cid in all_ids:
            lex_s = lexical_scores.get(cid, 0.0)
            sem_s = sem_hits.get(cid, 0.0)
            if fusion == "rrf":
                score = (1.0 / (rrf_k + lex_ranked[cid]) if cid in lex_ranked else 0.0) + (
                    1.0 / (rrf_k + sem_ranked[cid]) if cid in sem_ranked else 0.0
                )
            else:
                score = (1.0 - semantic_weight) * lex_s + semantic_weight * sem_s
            if score >= abstention_min_score:
                combined.append(
                    {
                        "canonical_id": cid,
                        "score": round(score, 6),
                        "lexical_score": round(lex_s, 6),
                        "semantic_score": round(sem_s, 6),
                        "reason": f"hybrid_{fusion}",
                    }
                )
        combined.sort(
            key=lambda item: (item["score"], item["semantic_score"], item["lexical_score"], item["canonical_id"]),
            reverse=True,
        )
        top = combined[:top_k]
        return {
            "retrieval_mode": "hybrid",
            "provider": self.provider.name,
            "abstained": len(top) == 0,
            "items": top,
        }
