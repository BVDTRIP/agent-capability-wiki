from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest

from capwiki.memory.store import SkillMemoryStore
from capwiki.semantic.hybrid import HybridRetriever
from capwiki.semantic.providers import (
    LexicalOnlyProvider,
    LocalHashEmbedProvider,
    OpenAICompatProvider,
)
from capwiki.semantic.vector_store import VectorStore


def test_vector_store_upsert_sha_invalidation_and_search(tmp_path: Path) -> None:
    store = VectorStore(tmp_path / "vectors.sqlite")
    try:
        provider = LocalHashEmbedProvider(dim=32)
        vecs = provider.embed(["accessibility keyboard aria contrast", "python packaging wheel"])
        store.upsert("skill::a11y", "sha_v1", provider.name, vecs[0])
        store.upsert("skill::pkg", "sha_v1", provider.name, vecs[1])

        hits = store.search(provider.embed(["aria keyboard accessibility"])[0], top_k=2)
        assert hits[0][0] == "skill::a11y"
        assert hits[0][1] > hits[1][1]

        # Re-upsert with new sha256 replaces old entry cleanly
        store.upsert("skill::a11y", "sha_v2", provider.name, vecs[1])
        assert store.get_sha("skill::a11y") == "sha_v2"
    finally:
        store.close()


def test_hybrid_retriever_fusion_degradation_and_remote_consent(tmp_path: Path) -> None:
    store = VectorStore(tmp_path / "vectors.sqlite")
    try:
        provider = LocalHashEmbedProvider(dim=32)
        docs = [
            ("skill::a11y", "sha1", "accessibility audit aria keyboard contrast"),
            ("skill::sql", "sha2", "postgres database schema migration"),
        ]
        for cid, sha, text in docs:
            store.upsert(cid, sha, provider.name, provider.embed([text])[0])

        lexical_scores = {"skill::sql": 0.9, "skill::a11y": 0.4}
        retriever = HybridRetriever(vector_store=store, provider=provider)
        res = retriever.rank(
            query="aria keyboard contrast",
            lexical_scores=lexical_scores,
            fusion="rrf",
            top_k=2,
        )
        assert res["retrieval_mode"] == "hybrid"
        assert res["items"][0]["canonical_id"] == "skill::a11y"

        # Degraded mode when semantic provider is unavailable
        degraded = HybridRetriever(vector_store=store, provider=LexicalOnlyProvider())
        res_deg = degraded.rank(query="postgres", lexical_scores=lexical_scores, top_k=2)
        assert res_deg["retrieval_mode"] == "degraded_lexical"
        assert res_deg["items"][0]["canonical_id"] == "skill::sql"

        # Remote provider blocked without explicit consent
        remote = OpenAICompatProvider(endpoint="https://example.invalid/v1", model="text-embedding-3-small", remote_consent_granted=False)
        assert remote.is_available() is False
        with pytest.raises(PermissionError):
            remote.embed(["hello"])
    finally:
        store.close()


def test_skill_memory_lifecycle_decay_invalidation_and_anti_distortion(tmp_path: Path) -> None:
    mem = SkillMemoryStore(tmp_path / "memory.jsonl")
    mem.record("skill::a11y", event="discovered", query="aria", content_sha256="sha1")
    mem.record("skill::a11y", event="selected", query="aria", content_sha256="sha1")
    # Discovered/selected alone do not count as successful usage
    assert mem.effective_score("skill::a11y", query="aria", current_sha256="sha1") == 0.0

    # Positive usage events boost score, capped at max_boost=0.25
    for _ in range(20):
        mem.record("skill::a11y", event="outcome_positive", query="aria", content_sha256="sha1")
    boost = mem.effective_score("skill::a11y", query="aria", current_sha256="sha1")
    assert 0.0 < boost <= 0.25

    # SHA-256 change invalidates stale memory for that skill
    assert mem.effective_score("skill::a11y", query="aria", current_sha256="sha2_changed") == 0.0

    # Time decay: old event has lower weight than recent event
    old_ts = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
    mem.record("skill::old", event="outcome_positive", query="legacy", content_sha256="sha_o", timestamp=old_ts)
    mem.record("skill::new", event="outcome_positive", query="legacy", content_sha256="sha_n")
    assert mem.effective_score("skill::new", query="legacy", current_sha256="sha_n") > mem.effective_score(
        "skill::old", query="legacy", current_sha256="sha_o"
    )

    # Export and clear
    export_path = tmp_path / "export.jsonl"
    mem.export_memory(export_path)
    assert export_path.is_file()
    mem.clear_memory()
    assert mem.effective_score("skill::new", query="legacy", current_sha256="sha_n") == 0.0
