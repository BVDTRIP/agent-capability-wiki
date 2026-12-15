"""Reversible observational shadow mode: compares legacy vs Wiki Engine with real timeouts and sanitized telemetry."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

_SECRET_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_\-]{8,}|Bearer\s+[A-Za-z0-9._\-]+|(?:api[_-]?key|token|secret|password)\s*[=:]\s*\S+)",
    re.IGNORECASE,
)


def _sanitize_error(exc_name: str, detail: str, query: str | None = None) -> str:
    msg = str(detail or "")
    if query and len(query) >= 4:
        msg = msg.replace(query, "<redacted-query>")
    msg = _SECRET_RE.sub("<redacted-secret>", msg)
    msg = " ".join(msg.split())
    if len(msg) > 160:
        msg = msg[:157] + "..."
    return f"{exc_name}: {msg}" if msg else exc_name


def extract_legacy_selected(legacy_result: object) -> list[str]:
    """Extract selected skill/resource identities from Graphify Router or Skill Router JSON."""
    if not isinstance(legacy_result, dict):
        return []
    out: list[str] = []
    seen: set[str] = set()

    def _add(val: object) -> None:
        if isinstance(val, str) and val.strip() and val not in seen:
            seen.add(val)
            out.append(val)

    def _collect(items: object) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if isinstance(item, str):
                _add(item)
            elif isinstance(item, dict):
                _add(
                    item.get("canonical_skill_id")
                    or item.get("skill_id")
                    or item.get("name")
                    or item.get("skill")
                    or item.get("id")
                    or item.get("title")
                )

    for key in ("selected_skills", "results", "matches", "cold_matches", "awesome_matches", "mcp_matches", "tier1_local", "tier2_awesome", "tier3_mcp"):
        _collect(legacy_result.get(key))
    # Also support capability-wiki native format if legacy_result is a wiki result
    if not out and isinstance(legacy_result.get("requested"), list):
        for r in legacy_result["requested"]:
            if isinstance(r, dict) and r.get("status") == "FOUND":
                _add(r.get("canonical_id") or r.get("name") or r.get("requested"))
        _collect(legacy_result.get("recommendations"))
    return out


def _run_candidate_subprocess(cmd: list[str], timeout_s: float, query: str | None, cwd: str | None = None) -> tuple[object, bool, str | None]:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            proc.communicate(timeout=0.2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
        return None, True, f"TimeoutError: exceeded {timeout_s}s"
    if proc.returncode != 0:
        return None, False, _sanitize_error("SubprocessError", f"exit={proc.returncode} {stderr}", query)
    try:
        return json.loads(stdout), False, None
    except Exception as exc:
        return None, False, _sanitize_error(type(exc).__name__, str(exc), query)


def _run_candidate_callable(candidate_fn, query: str | None, timeout_s: float) -> tuple[object, bool, str | None]:
    box: dict[str, object] = {}

    def _target() -> None:
        try:
            box["result"] = candidate_fn(query)
        except Exception as exc:
            box["error"] = exc

    th = threading.Thread(target=_target, daemon=True)
    th.start()
    th.join(timeout=timeout_s)
    if th.is_alive():
        return None, True, f"TimeoutError: exceeded {timeout_s}s"
    if "error" in box:
        exc = box["error"]
        return None, False, _sanitize_error(type(exc).__name__, str(exc), query)
    return box.get("result"), False, None


def observe_shadow(
    query,
    legacy_fn,
    candidate_fn=None,
    log_path=None,
    *,
    timeout_s: float = 2.0,
    candidate_cmd: list[str] | None = None,
    candidate_cwd: str | None = None,
    client: str = "unknown",
    mode: str = "unknown",
    backend_used: str = "legacy",
    legacy_ms_override: float | None = None,
):
    """Run legacy_fn as authoritative result; run candidate observationally with strict timeout and sanitized logs."""
    t0 = time.perf_counter()
    legacy_result = legacy_fn(query)
    legacy_ms = (
        round(float(legacy_ms_override), 2)
        if legacy_ms_override is not None
        else round((time.perf_counter() - t0) * 1000.0, 2)
    )

    if os.environ.get("ACW_SHADOW", "1").strip().lower() in {"0", "false", "off"}:
        return legacy_result, {"disabled": True, "legacy_ms": legacy_ms, "client": client, "mode": mode, "backend_used": backend_used}

    candidate_requested = []
    candidate_missing = []
    candidate_excluded = []
    candidate_recommendations = []
    timed_out = False
    candidate_error = None

    t1 = time.perf_counter()
    if candidate_cmd is not None:
        cand, timed_out, candidate_error = _run_candidate_subprocess(candidate_cmd, timeout_s, query, cwd=candidate_cwd)
    elif candidate_fn is not None:
        cand, timed_out, candidate_error = _run_candidate_callable(candidate_fn, query, timeout_s)
    else:
        cand = None
    candidate_ms = round((time.perf_counter() - t1) * 1000.0, 2)

    if isinstance(cand, dict):
        for r in cand.get("requested", []):
            if isinstance(r, dict):
                entry = {"requested": r.get("requested"), "status": r.get("status")}
                candidate_requested.append(entry)
                if r.get("status") in {"MISSING", "EXCLUDED", "CONFLICT"}:
                    candidate_missing.append(r.get("requested"))
        candidate_excluded = list(cand.get("excluded", []))
        candidate_recommendations = [
            r.get("name") or r.get("canonical_id")
            for r in cand.get("recommendations", [])
            if isinstance(r, dict)
        ]

    legacy_selected = extract_legacy_selected(legacy_result)

    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "query_sha256": hashlib.sha256((query or "").encode("utf-8")).hexdigest()[:16],
        "client": client,
        "mode": mode,
        "backend_used": backend_used,
        "legacy_selected": legacy_selected,
        "candidate_requested": candidate_requested,
        "candidate_missing": candidate_missing,
        "candidate_excluded": candidate_excluded,
        "candidate_recommendations": candidate_recommendations,
        "legacy_ms": legacy_ms,
        "candidate_ms": candidate_ms,
        "timed_out": timed_out,
        "candidate_error": candidate_error,
    }
    if log_path is not None:
        try:
            path = Path(log_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=True) + "\n")
        except OSError as exc:
            record["log_error"] = _sanitize_error(type(exc).__name__, str(exc), query)
    return legacy_result, record
