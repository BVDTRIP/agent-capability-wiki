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

def test_instance_vectors_rebuild_when_model_dimension_changes(tmp_path):
    from capwiki.config.paths import InstancePaths
    from capwiki.config.settings import CapWikiConfig, SourceRoot
    from capwiki.core.engine import CapWikiEngine

    root = tmp_path / "synthetic"
    root.mkdir()
    (root / "SKILL.md").write_text(
        "---\nname: spectral-lag\ndescription: Measure spectral lag in river telemetry\n---\n# Workflow\nRead fixture.",
        encoding="utf-8",
    )
    paths = InstancePaths.resolve(tmp_path / "instance")
    config = CapWikiConfig(sources=[SourceRoot(name="sample", path=str(root))])
    first = CapWikiEngine(paths, config=config, provider=LocalHashEmbedProvider(dim=32))
    assert first.scan_and_sync()["vectors_updated"] == 1
    assert first.scan_and_sync()["vectors_updated"] == 0
    second = CapWikiEngine(paths, config=config, provider=LocalHashEmbedProvider(dim=64))
    assert second.search("spectral lag")["retrieval_mode"] == "degraded_lexical"
    assert second.scan_and_sync()["vectors_updated"] == 1
    assert second.search("spectral lag")["retrieval_mode"] == "hybrid"


def test_invalid_embedding_batch_keeps_lexical_snapshot(tmp_path):
    from capwiki.config.paths import InstancePaths
    from capwiki.config.settings import CapWikiConfig, SourceRoot
    from capwiki.core.engine import CapWikiEngine

    class InvalidProvider(LocalHashEmbedProvider):
        def embed(self, texts):
            return [[float("nan")] * self.dim]

    root = tmp_path / "synthetic"
    root.mkdir()
    (root / "SKILL.md").write_text(
        "---\nname: kelp-sensor\ndescription: Calibrate benthic telemetry\n---\n# Workflow\nRead fixture.",
        encoding="utf-8",
    )
    paths = InstancePaths.resolve(tmp_path / "instance")
    config = CapWikiConfig(sources=[SourceRoot(name="sample", path=str(root))])
    engine = CapWikiEngine(paths, config=config, provider=InvalidProvider(dim=32))
    report = engine.scan_and_sync()
    assert report["scan_complete"] and report["vectors_updated"] == 0
    assert report["embedding_status"] == "failed"
    assert engine.search("benthic telemetry")["items"][0]["name"] == "kelp-sensor"


def test_vector_batch_rejects_float32_overflow_atomically(tmp_path):
    store = VectorStore(tmp_path / "vectors.sqlite")
    try:
        store.upsert("skill::old", "original", "model", [1.0, 0.0])
        with pytest.raises(ValueError):
            store.upsert_many([
                ("skill::old", "changed", "model", [0.0, 1.0]),
                ("skill::new", "new", "model", [1e100, 1.0]),
            ])
        assert store.identities() == {"skill::old": ("original", "model")}
    finally:
        store.close()


def test_embedding_batch_rejects_wrong_declared_dimension(tmp_path):
    from capwiki.config.paths import InstancePaths
    from capwiki.config.settings import CapWikiConfig, SourceRoot
    from capwiki.core.engine import CapWikiEngine

    class WrongDimensionProvider(LocalHashEmbedProvider):
        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    root = tmp_path / "synthetic"
    root.mkdir()
    (root / "SKILL.md").write_text(
        "---\nname: tidal-calibration\ndescription: Calibrate tide gauges\n---\n# Workflow\nRead fixture.",
        encoding="utf-8",
    )
    paths = InstancePaths.resolve(tmp_path / "instance")
    config = CapWikiConfig(sources=[SourceRoot(name="sample", path=str(root))])
    engine = CapWikiEngine(paths, config=config, provider=WrongDimensionProvider(dim=32))
    report = engine.scan_and_sync()
    assert report["scan_complete"] and report["vectors_updated"] == 0
    assert report["embedding_status"] == "failed"
    store = VectorStore(paths.vectors_db)
    try:
        assert store.identities() == {}
    finally:
        store.close()


def test_instance_memory_preserves_legacy_bytes_and_exports_original_usage(tmp_path):
    import json
    from capwiki.config.paths import InstancePaths
    from capwiki.core.feedback import record_usage_event, list_stage

    paths = InstancePaths.resolve(tmp_path / "instance")
    old = SkillMemoryStore(paths.usage_log)
    old.record("skill::tide", event="outcome_positive", query="survey tide", content_sha256="old-revision")
    before = paths.usage_log.read_bytes()
    record_usage_event(paths.root, "skill::tide", "recommended", task="survey tide")
    store = SkillMemoryStore.for_instance(paths)
    assert store.effective_score("skill::tide", query="survey tide", current_sha256="old-revision") > 0
    store.record("skill::tide", event="outcome_positive", query="survey tide", content_sha256="new-revision")
    assert paths.usage_log.read_bytes() == before
    assert len(list_stage(paths.root, "USAGE")) == 2
    assert len(store._read_entries()) == 2
    exported = store.export_memory(tmp_path / "export.jsonl")
    rows = [json.loads(line) for line in exported.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 3
    assert any(row.get("event") == "recommended" for row in rows)
    assert any(row.get("content_sha256") == "old-revision" for row in rows)
    assert any(row.get("content_sha256") == "new-revision" for row in rows)


def test_invalid_or_irrelevant_query_embedding_reports_lexical_degradation(tmp_path):
    class FixtureProvider(LocalHashEmbedProvider):
        def embed(self, texts):
            return self.response

    provider = FixtureProvider(dim=2)
    store = VectorStore(tmp_path / "vectors.sqlite")
    try:
        store.upsert("skill::reef", "rev", "fixture", [1.0, 0.0])
        retriever = HybridRetriever(vector_store=store, provider=provider)
        for response, status in (([[0.0, 1.0]], "no_relevant_hits"), ([[1.0, 0.0, 0.0]], "failed:ValueError")):
            provider.response = response
            ranked = retriever.rank(query="synthetic query", lexical_scores={"skill::reef": 0.5}, model="fixture")
            assert ranked["retrieval_mode"] == "degraded_lexical"
            assert ranked["semantic_status"] == status
            assert ranked["items"][0]["reason"] == "lexical_only"
            assert ranked["items"][0]["score"] == 0.5
    finally:
        store.close()
