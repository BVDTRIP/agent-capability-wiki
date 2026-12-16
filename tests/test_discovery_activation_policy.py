"""Synthetic host payloads; a hook response is not proof of native dispatch."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from capwiki.config.paths import InstancePaths
from capwiki.integrations.hooks import decide_discovery, hook_output, render_hook_script
from capwiki.integrations.manager import IntegrationManager, resolve_mcp_command
from capwiki.setup import apply_setup, plan_setup


@pytest.mark.parametrize("runtime", ["codex", "antigravity"])
@pytest.mark.parametrize("trigger", ["/capwiki", "$graphify-router"])
def test_explicit_trigger_preserved(runtime, trigger):
    assert decide_discovery(trigger, mode="manual", runtime=runtime).explicit_trigger


@pytest.mark.parametrize("prompt", [
    "debug failing Python integration tests", "progetta schema database SQL e migrazioni",
])
def test_assist_activates_new_technical_task(prompt):
    assert decide_discovery(prompt, mode="assist", runtime="codex").activate
    assert not decide_discovery(prompt, mode="manual", runtime="codex").activate


@pytest.mark.parametrize("prompt", ["", "ciao!", "grazie", "continua", "ok", "go ahead",
    "debug the code without skills", "correggi il codice senza skill", "non usare skill",
    "> /capwiki", "\x60/capwiki\x60", 'Explain "/capwiki"', "\x60\x60\x60\n/capwiki\n\x60\x60\x60"])
def test_assist_ignores_conversation_opt_out_and_quoted_triggers(prompt):
    assert not decide_discovery(prompt, mode="assist", runtime="codex").activate


def test_assist_plan_and_subtask_scope():
    assert decide_discovery("plan database schema migrations", mode="assist", runtime="codex").scope == "plan"
    assert decide_discovery("subtask: plan database migration", mode="assist", runtime="codex").scope == "task"
    assert decide_discovery("usa la skill tdd", mode="assist", runtime="codex").activate


def test_assist_duplicate_invocation_emits_once(tmp_path):
    (tmp_path / "data").mkdir()
    payload = {"prompt": "debug Python integration tests", "session_id": "s1", "turn_id": "t1"}
    first = hook_output("codex", payload, mode="assist", instance=tmp_path)
    assert first
    assert hook_output("codex", payload, mode="assist", instance=tmp_path) is None
    assert hook_output("codex", {**payload, "turn_id": "t2"}, mode="assist", instance=tmp_path)
    raw = (tmp_path / "data/discovery-hook.sqlite").read_bytes()
    assert b"debug Python" not in raw and b'"s1"' not in raw
    assert hook_output("antigravity", {"lastUserInput": payload["prompt"], "invocationNum": 1}, mode="assist")
    assert hook_output("antigravity", {"lastUserInput": payload["prompt"], "invocationNum": 2}, mode="assist") is None


def test_hook_fail_open_and_no_raw_prompt(monkeypatch, tmp_path):
    payload = {"prompt": "debug Python code SECRET-FIXTURE", "cwd": "UNTRUSTED-PATH"}
    output = hook_output("codex", payload, mode="assist")
    assert output and "SECRET-FIXTURE" not in json.dumps(output) and "UNTRUSTED-PATH" not in json.dumps(output)
    def fail(*args, **kwargs):
        raise RuntimeError("synthetic")
    monkeypatch.setattr("capwiki.core.context_reranker.classify_task_context", fail)
    assert hook_output("codex", payload, mode="assist") is None
    assert hook_output("codex", [], mode="assist") is None


@pytest.mark.parametrize("runtime", ["codex", "antigravity"])
def test_rendered_hook_runs_and_fails_open(tmp_path, runtime):
    script = tmp_path / "hook.py"
    script.write_text(render_hook_script(runtime, mode="assist"), encoding="utf-8")
    payload = {"prompt": "debug Python tests", "lastUserInput": "debug Python tests", "invocationNum": 1}
    good = subprocess.run([sys.executable, str(script)], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=10)
    assert good.returncode == 0 and json.loads(good.stdout)
    bad = subprocess.run([sys.executable, str(script)], input="{",
                         capture_output=True, text=True, timeout=10)
    assert bad.returncode == 0 and not bad.stdout


def test_owned_mode_preview_upgrade_and_rollback(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    paths = InstancePaths.resolve(tmp_path / "instance")
    paths.ensure_dirs()
    manager = IntegrationManager(paths.backups_dir)
    args = dict(home=home, command=resolve_mcp_command(), env={"CAPWIKI_INSTANCE": str(paths.root)})
    initial = manager.install("codex", **args, dry_run=False)
    hook = Path(initial["hook_path"])
    before = hook.read_bytes()
    preview = manager.install("codex", **args, mode="assist")
    assert preview["discovery_mode"] == "assist" and hook.read_bytes() == before
    manager.install("codex", **args, mode="assist", dry_run=False)
    assert "mode='assist'" in hook.read_text(encoding="utf-8")
    manager.install("codex", **args, dry_run=False)
    assert "mode='assist'" in hook.read_text(encoding="utf-8")
    manager.install("codex", **args, mode="manual", dry_run=False)
    assert hook.read_bytes() == before
    assert manager.uninstall("codex", home=home, dry_run=False)["removed"]


def test_setup_assist_bound_to_preview(tmp_path):
    home = tmp_path / "home"
    skill = home / ".codex/skills/fixture/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: fixture\ndescription: Python tests\n---\n", encoding="utf-8")
    paths = InstancePaths.resolve(tmp_path / "instance")
    plan = plan_setup(paths, home=home, clients=("codex",), mode="assist")
    assert plan.integration_previews["codex"]["discovery_mode"] == "assist"
    assert apply_setup(plan, approve_sources=True, mode="manual").status == "needs_input"
    assert not paths.root.exists()
    result = apply_setup(plan, approve_sources=True)
    assert result.status == "configured", result
    assert result.client_results["codex"]["discovery_mode"] == "assist"


def test_unsupported_runtime_cannot_install_assist(tmp_path):
    manager = IntegrationManager(tmp_path / "backups")
    with pytest.raises(ValueError, match="unavailable"):
        manager.install("cursor", home=tmp_path, command=resolve_mcp_command(), env={}, mode="assist")
