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


def record_usage_event(vault, skill, event, *, tier="unknown", outcome="", task="", recorded_at=None):
    """Record router exposure (`recommended`) separately from real usage (`selected`)."""
    event_norm = (event or "").strip().lower()
    outcome_norm = (outcome or "").strip().lower()
    if event_norm not in VALID_EVENTS:
        raise ValueError(f"Unsupported usage event: {event!r}")
    if outcome_norm not in VALID_OUTCOMES:
        raise ValueError(f"Unsupported usage outcome: {outcome!r}")
    ts = recorded_at or datetime.now(timezone.utc).isoformat()
    return _append(vault, "USAGE", {
        "stage": "USAGE",
        "skill": (skill or "").strip(),
        "event": event_norm,
        "outcome": outcome_norm or ("used" if event_norm == "selected" else ""),
        "tier": (tier or "unknown").strip().lower(),
        "task": (task or "")[:160],
        "recorded_at": ts,
    })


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
        if not skill:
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


def recall_memory_skills(vault, query, *, days=30, limit=2, validate=None):
    """Return real previously used skills matching query tokens from feedback-usage.jsonl."""
    q_tokens = {t for t in re.findall(r"[a-z0-9]+", (query or "").casefold()) if len(t) >= 3}
    if not q_tokens or limit <= 0:
        return []
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    agg = {}
    bindings = {}
    for rec in list_stage(vault, "USAGE"):
        if rec.get("event") != "selected" or rec.get("outcome", "") == "ignored":
            continue
        skill = (rec.get("skill") or "").strip()
        if not skill:
            continue
        try:
            ts = datetime.fromisoformat(rec["recorded_at"].replace("Z", "+00:00"))
        except Exception:
            continue
        if ts < cutoff:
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
        entry = agg.setdefault(skill, {"uses": 0, "tokens": set(re.findall(r"[a-z0-9]+", skill.casefold()))})
        if validate is not None:
            entry["binding"] = bindings[key]
        entry["uses"] += 1
        entry["tokens"].update(t for t in re.findall(r"[a-z0-9]+", (rec.get("task") or "").casefold()) if len(t) >= 3)

    scored = []
    for skill, info in agg.items():
        overlap = len(q_tokens & info["tokens"])
        if overlap > 0:
            scored.append((overlap, info["uses"], skill))
    scored.sort(key=lambda x: (-x[0], -x[1], x[2]))
    return [
        {
            "name": skill,
            **agg[skill].get("binding", {}),
            "tier": "MEM",
            "reason": f"Memoria: usata {uses}x negli ultimi {days}g",
        }
        for _, uses, skill in scored[:limit]
    ]
