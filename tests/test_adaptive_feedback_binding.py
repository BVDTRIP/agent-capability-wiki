from pathlib import Path
import hashlib

import pytest

from capwiki.mcp import server
from capwiki.core.registry import Registry


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    (vault / "output").mkdir(parents=True)
    root = tmp_path / "skills"
    path = root / "asyncio" / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\nname: asyncio\ndescription: asyncio regression\n---\n", encoding="utf-8")
    reg = Registry(vault / "output" / "inventory.sqlite")
    reg.scan([("cold", root)])
    reg.close()
    monkeypatch.setattr(server, "VAULT", vault)
    monkeypatch.setattr(server, "_READ_RECEIPTS", server.OrderedDict())
    monkeypatch.setattr(server, "_TASK_RECEIPTS", server.OrderedDict())
    monkeypatch.setattr(server, "ensure_fresh_inventory", lambda _: None)
    monkeypatch.setattr(server, "load_codex_catalog", lambda _: {"client": "codex"})
    monkeypatch.setenv("ACW_CLIENT", "codex")
    monkeypatch.delenv("CAPABILITY_WIKI_NO_TELEMETRY", raising=False)
    return vault, root, path


def test_binding_server_resolves_and_hashes_current_file(catalog):
    vault, root, path = catalog
    binding = server._verified_feedback_binding("asyncio", None)
    assert binding["canonical_id"] == "skill::cold/asyncio"
    assert binding["source_revision"] == "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    assert server._verified_feedback_binding("asyncio", "skill::bogus/asyncio") is None
    assert server._verified_feedback_binding("other", "skill::cold/asyncio") is None
    assert server._verified_feedback_binding("skill::cold/asyncio", None) == binding


def test_binding_rejects_ambiguous_names(catalog):
    vault, root, path = catalog
    other = root / "fork" / "SKILL.md"
    other.parent.mkdir()
    other.write_text("---\nname: asyncio\ndescription: different\n---\n", encoding="utf-8")
    reg = Registry(vault / "output" / "inventory.sqlite")
    reg.scan([("cold", root)])
    reg.close()
    assert server._verified_feedback_binding("asyncio", None) is None
    assert server._verified_feedback_binding("asyncio", "skill::cold/asyncio") is None


def test_read_revision_is_exact_bytes_and_no_truncated_binding(catalog):
    _, _, path = catalog
    text, size, binary, truncated, revision = server._read_bounded_with_revision(path)
    assert not binary and not truncated
    assert revision == "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    path.write_bytes(b"a" * (server.MAX_SKILL_BYTES + 1))
    assert server._read_bounded_with_revision(path)[-1] is None
    path.write_bytes(b"\x00bad")
    assert server._read_bounded_with_revision(path)[-1] is None


def test_changed_file_is_not_verified_against_registry(catalog):
    _, _, path = catalog
    old = server._verified_feedback_binding("asyncio", None)
    assert old
    path.write_text("---\nname: asyncio\ndescription: changed after read\n---\n", encoding="utf-8")
    assert server._verified_feedback_binding("asyncio", None) is None


def test_correlated_legacy_signature_and_retry_dedup(catalog):
    vault, _, _ = catalog
    server._register_task_context(
        "Debug asyncio regression",
        "Python",
        "codex",
        [{"canonical_id": "skill::cold/asyncio", "name": "asyncio"}],
    )
    assert not server.read_skill("asyncio").is_error
    first = server.record_skill_feedback("asyncio", "useful", "cold")
    second = server.record_skill_feedback(
        "asyncio",
        "useful",
        "cold",
        task=" debug  ASYNCIO regression ",
        context="python",
        canonical_id="skill::cold/asyncio",
    )
    assert first["signal_origin"] == second["signal_origin"] == "agent_explicit"
    assert first["task_id"] == second["task_id"]
    assert first["event_id"] == second["event_id"]
    assert first["source_revision"] == second["source_revision"]
    assert first["task"] == "Debug asyncio regression"
    assert first["context"] == "Python"
    assert first["client"] == "codex"


def test_no_receipt_or_unmatched_task_stays_legacy(catalog):
    vault, _, _ = catalog
    result = server.record_skill_feedback("asyncio", "used", "cold", task="unrelated arbitrary")
    assert result["signal_origin"] == "legacy_unknown"
    assert not result["task_id"] and not result["source_revision"]
    server._register_task_context(
        "debug asyncio regression",
        "python",
        "codex",
        [{"canonical_id": "skill::cold/asyncio", "name": "asyncio"}],
    )
    assert not server.read_skill("asyncio").is_error
    result = server.record_skill_feedback("asyncio", "useful", task="invented task")
    assert result["signal_origin"] == "legacy_unknown"
    assert not result["source_revision"]


def test_wrong_id_and_privileged_fields_cannot_escalate(catalog):
    vault, _, _ = catalog
    assert server.record_skill_feedback("asyncio", canonical_id="skill::wrong/asyncio")["skipped"]
    with pytest.raises(TypeError):
        server.record_skill_feedback("asyncio", signal_origin="user_explicit")
    with pytest.raises(TypeError):
        server.record_skill_feedback("asyncio", source_revision="sha256:" + "a" * 64)
    with pytest.raises(TypeError):
        server.record_skill_feedback("asyncio", client="antigravity")
    assert not (vault / "output" / "feedback-usage.jsonl").exists()


def test_read_revision_change_stays_unbound(catalog):
    vault, _, path = catalog
    server._register_task_context(
        "debug asyncio regression",
        "",
        "codex",
        [{"canonical_id": "skill::cold/asyncio", "name": "asyncio"}],
    )
    assert not server.read_skill("asyncio").is_error
    path.write_text("---\nname: asyncio\ndescription: changed after read\n---\n", encoding="utf-8")
    result = server.record_skill_feedback("asyncio", "useful", task="debug asyncio regression")
    assert result["signal_origin"] == "legacy_unknown"
    assert not result["source_revision"]


def test_multiple_task_contexts_require_disambiguation(catalog):
    _, _, _ = catalog
    for task in ("debug asyncio regression", "diagnose asyncio deadlock"):
        server._register_task_context(
            task,
            "python",
            "codex",
            [{"canonical_id": "skill::cold/asyncio", "name": "asyncio"}],
        )
    assert not server.read_skill("asyncio").is_error
    result = server.record_skill_feedback("asyncio", "useful")
    assert result["signal_origin"] == "legacy_unknown"
    first = server.record_skill_feedback("asyncio", "useful", task="debug asyncio regression")
    second = server.record_skill_feedback("asyncio", "not_useful", task="diagnose asyncio deadlock")
    assert first["signal_origin"] == second["signal_origin"] == "agent_explicit"
    assert first["task_id"] != second["task_id"]
