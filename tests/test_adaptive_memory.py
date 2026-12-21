import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import math

import pytest

from capwiki.core.context_reranker import classify_task_context, specific_context_concepts
from capwiki.core.feedback import (
    GENERIC_MEMORY_STOPWORDS,
    advisory_report,
    contextual_similarity,
    list_stage,
    recall_memory_skills,
    record_usage_event,
    score_adaptive_memory,
)


def test_v2_schema_and_legacy(tmp_path):
    p = tmp_path / "output" / "feedback-usage.jsonl"
    p.parent.mkdir()
    legacy = dict(
        stage="USAGE",
        skill="old",
        event="selected",
        outcome="ignored",
        task="old task",
        tier="cold",
        recorded_at="2026-12-17T00:00:00+00:00",
    )
    p.write_text(json.dumps(legacy) + "\n", encoding="utf-8")
    fields = dict(
        canonical_id="skill::cold/asyncio",
        source_revision="sha256:" + "a" * 64,
        client="codex",
        context="python",
        task_id="server-task",
        signal_origin="agent_explicit",
    )
    r = record_usage_event(
        tmp_path, "asyncio", "selected", outcome="not_useful", task="asyncio regression", **fields
    )
    assert r["schema_version"] == 2
    assert all(r[k] == v for k, v in fields.items())
    assert r["event_id"]
    assert list_stage(tmp_path, "USAGE")[0] == legacy
    again = record_usage_event(
        tmp_path, "asyncio", "selected", outcome="not_useful", task="asyncio regression", **fields
    )
    assert again["event_id"] == r["event_id"]
    assert recall_memory_skills(tmp_path, "asyncio regression") == []
    bucket = next(b for b in advisory_report(tmp_path)["skills"] if b["skill"] == "asyncio")
    assert bucket["selected_used"] == 0
    assert bucket["selected_not_useful"] == 2


def test_legacy_call_has_no_privileged_origin(tmp_path):
    r = record_usage_event(tmp_path, "a", "selected", task="task")
    assert r["signal_origin"] == "legacy_unknown"
    assert not r["source_revision"]
    assert not r["canonical_id"]
    assert not r["task_id"]
    assert r["outcome"] == "used"


@pytest.mark.parametrize(
    "kw", [{"signal_origin": "fake"}, {"outcome": "bad"}, {"source_revision": "forged"}]
)
def test_bad_event_metadata_rejected(tmp_path, kw):
    with pytest.raises(ValueError):
        record_usage_event(tmp_path, "a", "selected", **kw)


def test_corrupt_usage_row_isolated(tmp_path):
    r = record_usage_event(tmp_path, "a", "selected")
    p = tmp_path / "output" / "feedback-usage.jsonl"
    with p.open("ab") as f:
        f.write(b"{not-json}\n\xff\n[]\n")
    s = record_usage_event(tmp_path, "b", "selected")
    with pytest.warns(RuntimeWarning):
        assert list_stage(tmp_path, "USAGE") == [r, s]


def test_concurrent_append_keeps_all_records(tmp_path):
    def write(i):
        return record_usage_event(tmp_path, f"s{i}", "selected", task=str(i))

    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(write, range(80)))
    saved = list_stage(tmp_path, "USAGE")
    assert len(saved) == 80
    assert {r["event_id"] for r in saved} == {r["event_id"] for r in rows}


def test_specific_concepts_and_short_bilingual_examples():
    it = classify_task_context("Diagnosticare una regressione asyncio")
    en = classify_task_context("Debug asyncio regression")
    a = specific_context_concepts(it, GENERIC_MEMORY_STOPWORDS)
    b = specific_context_concepts(en, GENERIC_MEMORY_STOPWORDS)
    assert a & b == {"asyncio", "regression"}
    assert contextual_similarity(it, en) == pytest.approx(len(a & b) / len(a | b))
    it = classify_task_context("Creare animazioni HyperFrames")
    en = classify_task_context("HyperFrames HTML animation")
    a = specific_context_concepts(it, GENERIC_MEMORY_STOPWORDS)
    b = specific_context_concepts(en, GENERIC_MEMORY_STOPWORDS)
    assert a & b == {"hyperframe"}
    assert contextual_similarity(it, en) > 0


@pytest.mark.parametrize(
    "a,b",
    [
        ("Ottimizzare PostgreSQL", "Progettare UI React"),
        ("Migliorare il sistema", "Revisionare il progetto"),
        ("Migliorare il sistema", "Migliorare il sistema"),
        ("debug code test", "debug code test"),
        ("music", "music"),
        ("React", "React"),
    ],
)
def test_generic_single_concept_and_conflict_do_not_recall(a, b):
    assert contextual_similarity(classify_task_context(a), classify_task_context(b)) == 0


def test_domain_conflict_overrides_even_a_shared_vertical_anchor():
    a = classify_task_context("HyperFrames")
    b = classify_task_context("HyperFrames")
    # Explicitly simulate disjoint primary domains from the existing classifier;
    # anchor matching must not override its conflict gate.
    a.primary_domains = [("database", 10.0)]
    b.primary_domains = [("media-creative", 10.0)]
    assert contextual_similarity(a, b) == 0


NOW = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
CID = "skill::cold/asyncio"
REV = "sha256:" + "a" * 64


def event(vault, task_id, outcome="used", origin="agent_explicit", age=0, **overrides):
    kw = dict(
        canonical_id=CID,
        source_revision=REV,
        client="codex",
        context="",
        task_id=task_id,
        signal_origin=origin,
        task="asyncio regression",
        recorded_at=(NOW - timedelta(days=age)).isoformat(),
        outcome=outcome,
    )
    kw.update(overrides)
    return record_usage_event(vault, "asyncio", "selected", **kw)


def score(rows, query="asyncio regression", revisions=None):
    return score_adaptive_memory(
        rows,
        classify_task_context(query),
        {CID: REV} if revisions is None else revisions,
        now=NOW,
    )


def test_scoring_implicit_cap_and_negative_precedence(tmp_path):
    rows = [event(tmp_path, str(i)) for i in range(50)]
    r = score(rows)[0]
    assert r["implicit_component"] == pytest.approx(0.3)
    assert r["memory_score"] == pytest.approx(math.tanh(0.3))
    rows.append(event(tmp_path, "negative", "not_useful"))
    r = score(rows)[0]
    assert r["explicit_component"] == pytest.approx(-0.6)
    assert r["memory_score"] == pytest.approx(math.tanh(-0.3))


@pytest.mark.parametrize("age,factor", [(0, 1), (30, 0.5), (60, 0.25), (180, 1 / 64)])
def test_decay_exact_and_bounded(tmp_path, age, factor):
    r = score([event(tmp_path, "one", "useful", age=age)])[0]
    assert r["explicit_component"] == pytest.approx(0.35 * factor)
    assert r["memory_score"] == pytest.approx(math.tanh(0.35 * factor))


def test_retries_do_not_refresh_decay_and_tasks_have_one_final_signal(tmp_path):
    old = event(tmp_path, "same", "useful", age=30)
    duplicate = event(tmp_path, "same", "useful", age=0)
    assert old["event_id"] == duplicate["event_id"]
    assert score([duplicate, old])[0]["memory_score"] == pytest.approx(math.tanh(0.175))
    neg = event(tmp_path, "same", "not_useful", age=1)
    used = event(tmp_path, "same", "used", age=0)
    r = score([old, duplicate, neg, used])[0]
    assert r["matching_tasks"] == 1
    assert r["implicit_component"] == 0
    assert r["explicit_component"] == pytest.approx(-0.6 * 2 ** (-1 / 30))
    user = event(tmp_path, "same", "useful", origin="user_explicit", age=2)
    assert score([old, neg, user])[0]["explicit_component"] == pytest.approx(2 ** (-2 / 30))


def test_revision_legacy_neutral_invalid_and_future_are_excluded(tmp_path):
    valid = event(tmp_path, "valid", "useful")
    rows = [
        event(tmp_path, "ignored", "ignored"),
        event(tmp_path, "old", "useful", age=181),
        event(tmp_path, "future", "useful", age=-1),
        event(tmp_path, "legacy", "useful", origin="legacy_unknown"),
        event(tmp_path, "unknown", "useful", source_revision=None),
        event(tmp_path, "other-domain", "useful", task="postgresql schema"),
        {**valid, "recorded_at": "bad"},
        {**valid, "task_id": None},
    ]
    assert score(rows) == []
    assert score([valid], revisions={CID: "sha256:" + "b" * 64}) == []
    assert score([valid], revisions={}) == []


def test_user_positive_negative_and_saturation(tmp_path):
    r = score([event(tmp_path, "positive", "useful", origin="user_explicit")])[0]
    assert r["memory_score"] == pytest.approx(math.tanh(1))
    r = score([event(tmp_path, "negative", "not_useful", origin="user_explicit")])[0]
    assert r["memory_score"] == pytest.approx(math.tanh(-1.5))
    r = score([event(tmp_path, f"p{i}", "useful", origin="user_explicit") for i in range(200)])[0]
    assert -1 <= r["memory_score"] <= 1


def test_adaptive_explanation_survives_presentation(tmp_path):
    from capwiki.mcp.activity_presenter import protected_memory_merge
    from capwiki.mcp.server import _to_ui_item

    evidence = score([event(tmp_path, "one", "useful")])[0]
    item = protected_memory_merge([[]], [[evidence]], [1])[0][0]
    ui = _to_ui_item(item)
    assert ui["memoryEvidence"]["memory_score"] == evidence["memory_score"]
    assert ui["memoryEvidence"]["matching_tasks"] == 1
    assert ui["memoryEvidence"]["source_revision"] == REV
    assert ui["memoryEvidence"]["half_life_days"] == 30
    assert ui["memoryEvidence"]["window_days"] == 180
    assert "memoryEvidence" not in _to_ui_item(
        {"name": "legacy", "state": "memory_recall", "source": "memory"}
    )


def test_malformed_v2_fields_cannot_poison_valid_adaptive_events(tmp_path):
    valid = event(tmp_path, "one", "useful")
    bad = [{**valid, key: []} for key in ("client", "outcome", "signal_origin", "skill")]
    expected = score([valid])
    assert score(bad + [valid]) == expected


def test_malformed_legacy_fields_do_not_poison_recall_or_advisory(tmp_path):
    valid = record_usage_event(
        tmp_path, "asyncio", "selected", tier="cold", outcome="useful", task="asyncio regression"
    )
    path = tmp_path / "output" / "feedback-usage.jsonl"
    bad = [{**valid, key: []} for key in ("skill", "tier", "outcome", "task")]
    bad.append({**valid, "recorded_at": "2026-12-17T12:00:00"})
    with path.open("a", encoding="utf-8") as f:
        for row in bad:
            f.write(json.dumps(row) + "\n")
    assert [r["name"] for r in recall_memory_skills(tmp_path, "asyncio regression")] == ["asyncio"]
    assert advisory_report(tmp_path)["skills"][0]["selected_used"] == 1


@pytest.mark.parametrize(
    "a,b,anchor,concept",
    [
        ("Remotion video", "Remotion ffmpeg", "remotion", "remote"),
        ("Configurare MongoDB", "MongoDB database", "mongodb", "mongodb"),
        ("HyperFrames video", "HyperFrames animation", "hyperframes", "hyperframe"),
    ],
)
def test_single_specific_vertical_anchor_generalizes(a, b, anchor, concept):
    x, y = classify_task_context(a), classify_task_context(b)
    assert anchor in x.mentioned_anchors & y.mentioned_anchors
    first = specific_context_concepts(x, GENERIC_MEMORY_STOPWORDS)
    second = specific_context_concepts(y, GENERIC_MEMORY_STOPWORDS)
    assert first & second == {concept}
    assert {d for d, _ in x.primary_domains} & {d for d, _ in y.primary_domains}
    assert contextual_similarity(x, y) == pytest.approx(1 / len(first | second))
    assert contextual_similarity(y, x) == pytest.approx(1 / len(first | second))


@pytest.mark.parametrize(
    "a,b",
    [
        ("music", "music"),
        ("album", "album"),
        ("lyrics", "lyrics"),
        ("MongoDB schema", "PostgreSQL schema"),
        ("MongoDB database", "MongoDB video"),
        ("Remotion video", "Remotion database"),
        ("Remotion video", "Remotion cinematic rendering"),
    ],
)
def test_single_anchor_does_not_bypass_other_gates(a, b):
    assert contextual_similarity(classify_task_context(a), classify_task_context(b)) == 0


def test_supabase_anchor_matches_only_within_database_domain():
    a = classify_task_context("Supabase database")
    b = classify_task_context("Supabase postgresql")
    assert "supabase" in a.mentioned_anchors & b.mentioned_anchors
    assert contextual_similarity(a, b) == pytest.approx(1 / 3)
    assert contextual_similarity(a, classify_task_context("Supabase video")) == 0


def test_anchor_substring_and_unrelated_single_concept_not_enough():
    a = classify_task_context("community video")
    b = classify_task_context("community audio")
    # Portable context_reranker enforces word boundaries so 'community' never triggers 'unity'.
    assert "unity" not in a.mentioned_anchors
    assert "unity" not in b.mentioned_anchors
    assert contextual_similarity(a, b) == 0
    a = classify_task_context("MongoDB database")
    b = classify_task_context("MongoDB schema")
    # Shared concept must be the anchor itself, not another incidental word.
    a.expanded_terms = ["migration"]
    b.expanded_terms = ["migration"]
    assert contextual_similarity(a, b) == 0
