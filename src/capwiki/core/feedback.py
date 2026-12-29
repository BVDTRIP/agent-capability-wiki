"""Structured feedback ledger separating RAW observations, HYPOTHESES, and VALIDATED knowledge.

Never mutates router rules or wiki pages automatically.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from pathlib import Path

STAGE_FILES = {
    "RAW": "output/feedback-raw.jsonl",
    "HYPOTHESIS": "output/feedback-hypotheses.jsonl",
    "VALIDATED": "output/feedback-validated.jsonl",
    "USAGE": "output/feedback-usage.jsonl",
}

VALID_EVENTS = frozenset({"recommended", "selected"})
VALID_OUTCOMES = frozenset({"", "used", "useful", "ignored"})
ALLOWED_CLIENTS = frozenset({"unknown", "generic", "codex", "antigravity", "opencode", "claude-code", "locally-uncensored", "cursor", "gemini_cli"})


def _append(vault, stage, record):
    path = Path(vault) / STAGE_FILES[stage]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=True) + "\n")
    return record


def record_raw_feedback(vault, kind, capability, detail):
    ts = datetime.now(timezone.utc).isoformat()
    fid = hashlib.sha256(f"{ts}|{kind}|{capability}|{detail}".encode("utf-8")).hexdigest()[:12]
    return _append(vault, "RAW", {
        "id": fid,
        "stage": "RAW",
        "kind": kind,
        "capability": capability,
        "detail": detail,
        "recorded_at": ts,
    })


def propose_hypothesis(vault, hypothesis_id, summary, evidence_ids):
    return _append(vault, "HYPOTHESIS", {
        "id": hypothesis_id,
        "stage": "HYPOTHESIS",
        "summary": summary,
        "evidence_ids": list(evidence_ids),
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    })


def validate_knowledge(vault, hypothesis_id, reviewer, note):
    return _append(vault, "VALIDATED", {
        "hypothesis_id": hypothesis_id,
        "stage": "VALIDATED",
        "reviewer": reviewer,
        "note": note,
        "validated_at": datetime.now(timezone.utc).isoformat(),
    })


def list_stage(vault, stage):
    path = Path(vault) / STAGE_FILES[stage]
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def record_usage_event(vault, skill, event, *, tier="unknown", outcome="", task="", recorded_at=None, client=None):
    """Record router exposure (`recommended`) separately from real usage (`selected`)."""
    if excluded_legacy_feedback(skill):
        return {"skipped": True, "reason": "excluded_skill_source"}
    event_norm = (event or "").strip().lower()
    outcome_norm = (outcome or "").strip().lower()
    if event_norm not in VALID_EVENTS:
        raise ValueError(f"Unsupported usage event: {event!r}")
    if outcome_norm not in VALID_OUTCOMES:
        raise ValueError(f"Unsupported usage outcome: {outcome!r}")
    ts = recorded_at or datetime.now(timezone.utc).isoformat()
    record = {
        "stage": "USAGE",
        "skill": (skill or "").strip(),
        "event": event_norm,
        "outcome": outcome_norm or ("used" if event_norm == "selected" else ""),
        "tier": (tier or "unknown").strip().lower(),
        "task": (task or "")[:160],
        "recorded_at": ts,
    }
    if client is not None:
        norm_client = str(client).strip().lower().replace("_", "-")
        if norm_client == "gemini-cli":
            norm_client = "gemini_cli"
        record["client"] = norm_client if norm_client in ALLOWED_CLIENTS else "unknown"
    return _append(vault, "USAGE", record)


def lifecycle_usage_record(entry, *, tier="unknown", outcome=None):
    """Project a lifecycle event onto the original usage record contract."""
    event = entry["event"]
    if outcome is not None and outcome not in VALID_OUTCOMES:
        raise ValueError(f"Unsupported usage outcome: {outcome!r}")
    used = event in {"used", "outcome_positive", "outcome_negative"}
    projected_event = "selected" if used else "recommended" if event == "discovered" else "lifecycle"
    return {
        **entry,
        "lifecycle_event": event,
        "stage": "USAGE",
        "skill": entry["canonical_id"],
        "event": projected_event,
        "outcome": (outcome or ("ignored" if event == "outcome_negative" else "used")) if used else "",
        "tier": tier,
        "task": entry["query"][:160],
        "recorded_at": entry["timestamp"],
    }


def record_lifecycle_event(vault, entry, *, tier="unknown", outcome=None):
    return _append(vault, "USAGE", lifecycle_usage_record(entry, tier=tier, outcome=outcome))


def advisory_report(vault, *, days=30, promote_threshold=5, hot_skills=()):
    """Advisory-only Cold<->Hot report. Never moves, copies, or deletes skill files."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    stats = {}
    for rec in list_stage(vault, "USAGE"):
        skill = (rec.get("skill") or "").strip()
        if not skill or excluded_legacy_feedback(skill) or excluded_identifier(rec.get("canonical_id")):
            continue
        try:
            ts = datetime.fromisoformat(rec["recorded_at"].replace("Z", "+00:00"))
        except Exception:
            continue
        if ts < cutoff:
            continue
        bucket = stats.setdefault(skill, {
            "skill": skill,
            "tier": rec.get("tier", "unknown"),
            "recommended": 0,
            "selected_used": 0,
            "selected_ignored": 0,
        })
        if rec.get("tier") and rec["tier"] != "unknown":
            bucket["tier"] = rec["tier"]
        if rec.get("event") == "recommended":
            bucket["recommended"] += 1
        elif rec.get("event") == "selected":
            if rec.get("outcome") == "ignored":
                bucket["selected_ignored"] += 1
            else:
                bucket["selected_used"] += 1

    promote_to_hot = sorted(
        [
            b for b in stats.values()
            if b["tier"].startswith(("cold", "awesome")) and b["selected_used"] >= promote_threshold
        ],
        key=lambda x: (-x["selected_used"], x["skill"]),
    )
    archive_from_hot = sorted(
        skill for skill in set(hot_skills)
        if stats.get(skill, {}).get("selected_used", 0) == 0
    )
    return {
        "mode": "advisory_only",
        "window_days": days,
        "promote_threshold": promote_threshold,
        "total_tracked_skills": len(stats),
        "promote_to_hot": promote_to_hot,
        "archive_from_hot": archive_from_hot,
        "skills": sorted(stats.values(), key=lambda x: (-x["selected_used"], -x["recommended"], x["skill"])),
    }


from capwiki.core.source_policy_superpowers import excluded_identifier, excluded_legacy_feedback
from capwiki.core.context_reranker import FUNCTION_STOPWORDS, LOW_SPECIFICITY_TOKENS, classify_task_context

GENERIC_MEMORY_STOPWORDS = (
    FUNCTION_STOPWORDS
    | LOW_SPECIFICITY_TOKENS
    | frozenset({
        "architecture", "audit", "check", "client", "code", "completion", "config", "context",
        "dashboard", "debug", "debugging", "design", "desktop", "domain", "engine", "engineering",
        "fix", "frontend", "guide", "hardening", "implementation", "local", "memory", "model",
        "module", "page", "plan", "planning", "plugin", "plugins", "production", "project", "qa",
        "query", "release", "report", "review", "router", "runtime", "schema", "search", "server",
        "session", "skill", "skills", "source", "spec", "state", "status", "step", "sync",
        "system", "task", "test", "testing", "tests", "tool", "ui", "update", "usage", "user",
        "validation", "verification", "verify", "visual", "web", "workflow",
    })
)



def memory_match(query, historical_task, skill, *, context="", min_task_overlap=2):
    """Require specific overlap and reject incoherent historical domains."""
    def specific(text):
        return {token for token in re.findall(r"[^\W_]+", (text or "").casefold())
                if len(token) >= 3 and token not in GENERIC_MEMORY_STOPWORDS}
    current = specific(f"{query or ''} {context or ''}")
    slug = specific(str(skill).rsplit("/", 1)[-1].removeprefix("skill::"))
    historical = specific(historical_task)
    slug_hits = len(current & slug)
    task_hits = len(current & historical)
    if not slug_hits and task_hits < min_task_overlap:
        return 0
    domains = {d for d, _ in classify_task_context(query, context=context).primary_domains}
    if not slug_hits and domains and historical_task:
        previous = {d for d, _ in classify_task_context(historical_task).primary_domains}
        if previous and not (domains & previous):
            return 0
    return slug_hits * 3 + task_hits


def recall_memory_skills(vault, query, *, days=30, limit=2, validate=None, context=""):
    """Recall recent real usage, optionally requiring current revision bindings."""
    if limit <= 0:
        return []
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    agg = {}
    bindings = {}
    for rec in list_stage(vault, "USAGE"):
        if rec.get("event") != "selected" or rec.get("outcome", "") == "ignored":
            continue
        skill = (rec.get("skill") or "").strip()
        if (not skill or excluded_identifier(skill) or excluded_identifier(rec.get("canonical_id"))
                or (validate is None and excluded_legacy_feedback(skill))):
            continue
        try:
            ts = datetime.fromisoformat(rec["recorded_at"].replace("Z", "+00:00"))
            if ts.tzinfo is None or ts < cutoff:
                continue
        except (KeyError, ValueError, TypeError):
            continue
        task = rec.get("task") or ""
        if task.startswith("read_skill:"):
            task = ""
        overlap = memory_match(query, task, skill, context=context)
        if not overlap:
            continue
        if validate is not None:
            cid, digest = rec.get("canonical_id"), rec.get("content_sha256")
            if not cid or not digest:
                continue
            key = (cid, digest)
            if key not in bindings:
                bindings[key] = validate(cid, digest)
            if not bindings[key]:
                continue
            skill = cid
        entry = agg.setdefault(skill, {"uses": 0, "overlap": 0})
        if validate is not None:
            entry["binding"] = bindings[key]
        entry["uses"] += 1
        entry["overlap"] = max(entry["overlap"], overlap)
    scored = sorted(agg, key=lambda skill: (-agg[skill]["overlap"], -agg[skill]["uses"], skill))
    return [
        {"name": skill, **agg[skill].get("binding", {}), "tier": "MEM",
         "reason": f"Contextual memory: used {agg[skill]['uses']}x in the last {days} days"}
        for skill in scored[:limit]
    ]
