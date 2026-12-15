from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import unicodedata
from pathlib import Path
from collections.abc import Iterable
from typing import Any

import yaml

REQUIRED_FRONTMATTER_KEYS: tuple[str, ...] = (
    "title",
    "category",
    "capability",
    "canonical_id",
    "kind",
    "namespace",
    "aliases",
    "source_path",
    "source_revision",
    "version",
    "summary",
    "tags",
    "domains",
    "sources",
    "provenance",
    "carbon_status",
    "graphify_status",
    "validation_status",
    "updated",
)

REQUIRED_SECTIONS: tuple[str, ...] = (
    "Descrizione & Capacità",
    "Quando usare / Quando non usare",
    "Esempi di task",
    "Terminologia IT/EN",
    "Prerequisiti & Input/Output",
    "Limiti & Dipendenze",
    "Complementari & Alternative",
    "Workflow & Caricamento & Compatibilità Agenti",
    "Collegamenti & Provenienza Carbon/Graphify",
)

NOT_DECLARED = "Non dichiarato nelle fonti"

_STRING_KEYS = frozenset({
    "title",
    "category",
    "capability",
    "canonical_id",
    "kind",
    "namespace",
    "source_path",
    "source_revision",
    "version",
    "summary",
    "provenance",
    "carbon_status",
    "graphify_status",
    "validation_status",
    "updated",
})
_LIST_KEYS = frozenset({"aliases", "tags", "domains"})
_WIKILINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]")
_FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)


def _normalize_heading(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.strip().casefold())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped)


def _normalize_target(target: str) -> str:
    cleaned = target.split("|", 1)[0].split("#", 1)[0].strip().replace("\\", "/")
    if cleaned.endswith(".md"):
        cleaned = cleaned[:-3]
    return cleaned.lstrip("/")


class WikiLinkTargets(frozenset[str]):
    """Immutable batch-local normalization, retaining the original link rules."""

    def __new__(cls, targets: Iterable[str]):
        if isinstance(targets, cls):
            return targets
        return super().__new__(cls, (_normalize_target(target) for target in targets))


def _collect_valid_targets(vault: Path) -> set[str]:
    wiki_dir = vault / "wiki"
    targets: set[str] = set()
    if not wiki_dir.exists():
        return targets
    for md_file in wiki_dir.rglob("*.md"):
        rel = md_file.relative_to(wiki_dir).as_posix()
        rel_no_ext = rel[:-3] if rel.endswith(".md") else rel
        targets.add(rel_no_ext)
        targets.add(md_file.stem)
    return targets


def _parse_frontmatter(text: str) -> tuple[dict[str, Any] | None, str, str | None]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text, "missing frontmatter"
    try:
        end_idx = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        return None, text, "unterminated frontmatter"
    raw_yaml = "\n".join(lines[1:end_idx])
    body = "\n".join(lines[end_idx + 1 :])
    try:
        parsed = yaml.load(raw_yaml, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    except yaml.YAMLError as exc:
        return None, body, f"yaml error: {exc}"
    if not isinstance(parsed, dict):
        return None, body, "frontmatter is not a mapping"
    return parsed, body, None


def validate_wiki_card(path: Path, valid_targets: set[str] | WikiLinkTargets) -> dict[str, Any]:
    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return {
            "path": str(path),
            "status": "INVALID",
            "error": str(exc),
            "frontmatter": {},
            "missing_frontmatter": list(REQUIRED_FRONTMATTER_KEYS),
            "invalid_frontmatter": [],
            "missing_sections": list(REQUIRED_SECTIONS),
            "broken_links": [],
            "wikilinks": [],
        }

    fields, body, parse_error = _parse_frontmatter(raw_text)
    if parse_error is not None or fields is None:
        return {
            "path": str(path),
            "status": "INVALID",
            "error": parse_error or "invalid frontmatter",
            "frontmatter": {},
            "missing_frontmatter": list(REQUIRED_FRONTMATTER_KEYS),
            "invalid_frontmatter": [],
            "missing_sections": list(REQUIRED_SECTIONS),
            "broken_links": [],
            "wikilinks": [],
        }

    missing_frontmatter: list[str] = []
    invalid_frontmatter: list[str] = []
    for key in REQUIRED_FRONTMATTER_KEYS:
        if key not in fields or fields[key] is None:
            missing_frontmatter.append(key)
            continue
        val = fields[key]
        if key in _STRING_KEYS:
            if key == "updated" and isinstance(val, (dt.date, dt.datetime)):
                continue
            if not isinstance(val, str) or not val.strip():
                invalid_frontmatter.append(key)
        elif key in _LIST_KEYS:
            if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
                invalid_frontmatter.append(key)
        elif key == "sources":
            if isinstance(val, bool):
                invalid_frontmatter.append(key)
            elif isinstance(val, int):
                if val < 0:
                    invalid_frontmatter.append(key)
            elif isinstance(val, list):
                if not val:
                    invalid_frontmatter.append(key)
            else:
                invalid_frontmatter.append(key)

    found_headings = {_normalize_heading(m.group(1)) for m in _HEADING_RE.finditer(body)}
    missing_sections = [
        section for section in REQUIRED_SECTIONS if _normalize_heading(section) not in found_headings
    ]

    normalized_valid = WikiLinkTargets(valid_targets)
    body_without_code = _FENCED_CODE_RE.sub("", body)
    wikilinks: list[str] = []
    broken_links: list[str] = []
    for match in _WIKILINK_RE.finditer(body_without_code):
        target = _normalize_target(match.group(1))
        if not target:
            continue
        wikilinks.append(target)
        if target not in normalized_valid and target.rsplit("/", 1)[-1] not in normalized_valid:
            if target not in broken_links:
                broken_links.append(target)

    if broken_links:
        status = "INVALID"
    elif missing_frontmatter or invalid_frontmatter or missing_sections:
        status = "INCOMPLETE"
    else:
        status = "VALID"

    return {
        "path": str(path),
        "status": status,
        "frontmatter": fields,
        "missing_frontmatter": missing_frontmatter,
        "invalid_frontmatter": invalid_frontmatter,
        "missing_sections": missing_sections,
        "broken_links": broken_links,
        "wikilinks": wikilinks,
    }


def _is_auto_migrated_stub(raw_text: str, frontmatter: dict[str, Any]) -> bool:
    if frontmatter.get("carbon_enriched") is True:
        return True
    if "Carbon/Graphify migration" in raw_text:
        return True
    if frontmatter.get("provenance") == "active_overlay" and "title" not in frontmatter:
        return True
    if all(k not in frontmatter for k in ("title", "category", "updated")):
        return True
    return False


def audit_existing_cards(vault: Path) -> dict[str, Any]:
    cap_dir = vault / "wiki" / "entities" / "capabilities"
    valid_targets = WikiLinkTargets(_collect_valid_targets(vault))
    buckets: dict[str, list[str]] = {
        "curated_complete": [],
        "curated_needs_upgrade": [],
        "auto_migrated_needs_curation": [],
    }
    details: list[dict[str, Any]] = []

    cards = sorted(cap_dir.glob("*.md")) if cap_dir.exists() else []
    for card in cards:
        raw_text = card.read_text(encoding="utf-8-sig")
        validation = validate_wiki_card(card, valid_targets=valid_targets)
        if validation["status"] == "VALID":
            classification = "curated_complete"
        elif _is_auto_migrated_stub(raw_text, validation["frontmatter"]):
            classification = "auto_migrated_needs_curation"
        else:
            classification = "curated_needs_upgrade"

        buckets[classification].append(card.name)
        details.append({
            "file": card.name,
            "path": str(card),
            "classification": classification,
            "status": validation["status"],
            "missing_frontmatter": validation["missing_frontmatter"],
            "invalid_frontmatter": validation["invalid_frontmatter"],
            "missing_sections": validation["missing_sections"],
            "broken_links": validation["broken_links"],
        })

    return {
        "vault": str(vault),
        "total": len(cards),
        "counts": {k: len(v) for k, v in buckets.items()},
        "buckets": buckets,
        "details": details,
    }


def _format_link_or_plain(target: str, normalized_valid: WikiLinkTargets) -> str:
    norm = _normalize_target(target)
    if norm in normalized_valid:
        return f"[[{norm}]]"
    return norm


def _format_bullets(values: Any, default: str = NOT_DECLARED) -> str:
    if isinstance(values, str) and values.strip():
        return values.strip()
    if isinstance(values, list):
        cleaned = [str(v).strip() for v in values if str(v).strip()]
        if cleaned:
            return "\n".join(f"- {v}" for v in cleaned)
    return default


def render_v2_card(
    item: dict[str, Any],
    carbon_data: dict[str, Any] | None,
    relations: list[str],
    valid_targets: set[str] | WikiLinkTargets,
    extracted: dict[str, Any],
) -> str:
    carbon = carbon_data or {}
    ext = extracted or {}
    normalized_valid = WikiLinkTargets(valid_targets)

    name = str(item.get("name") or item.get("capability") or item.get("canonical_id") or "unknown").strip()
    canonical_id = str(item.get("canonical_id") or name).strip()
    registry_id = str(item.get("registry_id") or item.get("identity") or canonical_id).strip()
    kind = str(item.get("kind") or "skill").strip()
    namespace = str(item.get("namespace") or "local").strip()
    source_path = str(item.get("source_path") or NOT_DECLARED).strip()
    source_revision = str(item.get("digest") or item.get("source_revision") or "unknown").strip()
    version = str(item.get("version") or "local").strip()
    summary = str(
        ext.get("summary")
        or carbon.get("summary")
        or item.get("summary")
        or item.get("description")
        or NOT_DECLARED
    ).strip()
    aliases = [str(a).strip() for a in (item.get("aliases") or carbon.get("aliases") or []) if str(a).strip()]
    domains = [str(d).strip() for d in (item.get("domains") or carbon.get("domains") or []) if str(d).strip()]
    tags = [str(t).strip() for t in (item.get("tags") or ["capability", kind]) if str(t).strip()]
    sources = item.get("sources", 1)
    provenance = str(item.get("provenance") or namespace).strip()
    carbon_status = str(carbon.get("carbon_status") or "UNMATCHED").strip()
    graphify_status = str(carbon.get("graphify_status") or "NONE").strip()
    validation_status = str(item.get("validation_status") or "VERIFIED").strip()
    updated = str(item.get("updated") or dt.date.today().isoformat()).strip()

    frontmatter: dict[str, Any] = {
        "title": name,
        "category": "entity",
        "capability": name,
        "registry_id": registry_id,
        "canonical_id": canonical_id,
        "kind": kind,
        "namespace": namespace,
        "aliases": aliases,
        "source_path": source_path,
        "source_revision": source_revision,
        "version": version,
        "summary": summary,
        "tags": tags,
        "domains": domains,
        "sources": sources,
        "provenance": provenance,
        "carbon_status": carbon_status,
        "graphify_status": graphify_status,
        "validation_status": validation_status,
        "updated": updated,
    }

    fm_yaml = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True).strip()

    when_to_use = str(ext.get("when_to_use") or NOT_DECLARED).strip()
    when_not_to_use = str(ext.get("when_not_to_use") or NOT_DECLARED).strip()

    raw_complements = ext.get("complements") or []
    if isinstance(raw_complements, list) and raw_complements:
        complements_text = "\n".join(
            f"- {_format_link_or_plain(str(c), normalized_valid)}"
            for c in raw_complements
            if str(c).strip()
        )
    elif isinstance(raw_complements, str) and raw_complements.strip():
        complements_text = raw_complements.strip()
    else:
        complements_text = NOT_DECLARED

    rel_lines = [
        f"- {_format_link_or_plain(str(r), normalized_valid)}"
        for r in (relations or [])
        if str(r).strip()
    ]
    relations_block = "\n".join(rel_lines) if rel_lines else f"- {NOT_DECLARED}"

    sections = [
        f"---\n{fm_yaml}\n---\n",
        f"# {name}\n",
        f"## {REQUIRED_SECTIONS[0]}\n{_format_bullets(ext.get('description'), summary)}\n",
        f"## {REQUIRED_SECTIONS[1]}\n- **Quando usare:** {when_to_use}\n- **Quando non usare:** {when_not_to_use}\n",
        f"## {REQUIRED_SECTIONS[2]}\n{_format_bullets(ext.get('examples'))}\n",
        f"## {REQUIRED_SECTIONS[3]}\n{_format_bullets(ext.get('terminology'))}\n",
        f"## {REQUIRED_SECTIONS[4]}\n{_format_bullets(ext.get('prerequisites'))}\n",
        f"## {REQUIRED_SECTIONS[5]}\n{_format_bullets(ext.get('limits'))}\n",
        f"## {REQUIRED_SECTIONS[6]}\n{complements_text}\n",
        f"## {REQUIRED_SECTIONS[7]}\n{_format_bullets(ext.get('workflow'))}\n",
        (
            f"## {REQUIRED_SECTIONS[8]}\n"
            f"- **Provenienza:** `{provenance}` (`{source_path}`)\n"
            f"- **Carbon Status:** `{carbon_status}`\n"
            f"- **Graphify Status:** `{graphify_status}`\n"
            f"- **Relazioni verificate:**\n{relations_block}\n"
        ),
    ]
    return "\n".join(sections)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 0 LLM Wiki v2 schema validator & auditor")
    parser.add_argument("--audit-existing", action="store_true", help="Audit existing capability cards")
    parser.add_argument("--vault", type=Path, default=Path(r"D:\Agent Capability Wiki"), help="Path to wiki vault")
    args = parser.parse_args(argv)

    if args.audit_existing:
        report = audit_existing_cards(args.vault)
        out_path = args.vault / "output" / "phase0-existing-100-audit.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({"output": str(out_path), "total": report["total"], "counts": report["counts"]}, indent=2))
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
