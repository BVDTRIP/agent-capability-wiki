"""Phase 0 Task 7: Gate 0.7 programmatic evaluator and completion report publisher."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from capwiki.core.phase0_batch import get_status
from capwiki.core.phase0_schema import (
    NOT_DECLARED,
    _FENCED_CODE_RE,
    _WIKILINK_RE,
    _collect_valid_targets,
    _normalize_target,
    _parse_frontmatter,
)


def _load_json(path: Path) -> tuple[bool, dict[str, Any]]:
    if not path.is_file():
        return False, {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return True, data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return False, {}


def _load_done_cids(db_path: Path) -> set[str]:
    if not db_path.is_file():
        return set()
    conn = sqlite3.connect(db_path, timeout=30.0)
    try:
        rows = conn.execute("SELECT canonical_id FROM queue_items WHERE status = 'DONE'").fetchall()
        return {str(r[0]) for r in rows}
    except sqlite3.Error:
        return set()
    finally:
        conn.close()


def evaluate_operational_gate(vault: Path) -> dict[str, Any]:
    from collections import Counter, defaultdict
    from contextlib import closing
    from capwiki.core.registry import Registry
    from capwiki.core.wiki_index import WikiIndex

    registry_path = vault / "output/inventory.sqlite"
    if not registry_path.is_file():
        return {"passed": False, "reason": "REGISTRY_MISSING"}
    with closing(Registry(registry_path)) as registry, closing(WikiIndex(vault, registry)) as index:
        refresh = index.refresh()
        counts = Counter()
        verified = set()
        for cid in index.inventory.items:
            result = index.exact(cid)
            if result and result["knowledge_status"] == "SOURCE_VERIFIED":
                verified.add(cid)
                counts["SOURCE_VERIFIED"] += 1
                counts[result["retrieval_status"]] += 1
                counts[(result.get("resolution") or {}).get("status", "AVAILABILITY_UNKNOWN")] += 1

        def path_key(path):
            return str(Path(path).resolve()).casefold()

        paths = defaultdict(set)
        for cid, item in index.inventory.items.items():
            if item["kind"] == "skill":
                for path in [item["source_path"], item.get("resolved_path"),
                             *(mirror["path"] for mirror in item.get("mirrors", []))]:
                    if path:
                        paths[path_key(path)].add(cid)
        dispositions = defaultdict(Counter)
        catalog_issues = []
        for row in registry.db.execute("SELECT * FROM catalog_entries"):
            status = row["status"]
            if status not in {"MISSING", "BROKEN_LINK", "OUTSIDE_BOUNDARY"}:
                ids = set().union(*(paths[path_key(row[col])] for col in ("declared_path", "resolved_path") if row[col]))
                status = ("MAPPED" if len(ids) == 1 and ids <= verified
                          else "UNVERIFIED" if len(ids) <= 1 else "AMBIGUOUS")
                if status != "MAPPED":
                    catalog_issues.append({"catalog": row["catalog"], "name": row["catalog_name"],
                                           "status": status, "canonical_ids": sorted(ids)})
            dispositions[row["catalog"]][status] += 1
        counts["STRUCTURALLY_VALIDATED"] = index.db.execute("SELECT count(*) FROM pages").fetchone()[0]
        counts["SEMANTICALLY_REVIEWED"] = 0
        unverified = sorted(index.inventory.items.keys() - verified)
        return {
            "passed": bool(verified) and not (unverified or catalog_issues or refresh["invalid_pages"] or index.inventory.duplicate_ids),
            "counts": dict(counts), "duplicate_inventory_ids": index.inventory.duplicate_ids, "unverified": unverified, "catalogs": dict(dispositions),
            "catalog_issues": catalog_issues, "invalid_pages": refresh["invalid_pages"],
        }


def evaluate_phase0_gate(vault: Path) -> dict[str, Any]:
    """Programmatically evaluate all 11 Gate 0.7 criteria against the vault."""
    vault = Path(vault)
    output_dir = vault / "output"
    wiki_dir = vault / "wiki"

    inv_exists, inventory = _load_json(output_dir / "phase0-canonical-inventory.json")
    recon_exists, recon = _load_json(output_dir / "phase0-carbon-reconciliation.json")
    db_path = output_dir / "phase0-queue.sqlite"
    queue_status = get_status(db_path)
    done_cids = _load_done_cids(db_path)

    items: list[dict[str, Any]] = list(inventory.get("items") or [])
    non_elaborable: list[dict[str, Any]] = list(inventory.get("non_elaborable") or [])

    # 1. cold_index_coverage
    elaborable_cold = [i for i in items if "cold_index" in (i.get("catalogs") or [])]
    done_cold = sum(1 for i in elaborable_cold if i.get("canonical_id") in done_cids)
    non_elab_cold = sum(1 for x in non_elaborable if x.get("source") == "cold_index")
    cold_total = int(inventory.get("cold_index_total") or 0)
    cold_pct = 100.0 if not elaborable_cold else round((done_cold / len(elaborable_cold)) * 100.0, 2)
    cold_passed = inv_exists and (done_cold == len(elaborable_cold)) and (
        len(elaborable_cold) > 0 or cold_total == 0
    )

    # 2. awesome_index_coverage
    elaborable_awesome = [i for i in items if "awesome_index" in (i.get("catalogs") or [])]
    done_awesome = sum(1 for i in elaborable_awesome if i.get("canonical_id") in done_cids)
    non_elab_awesome = sum(1 for x in non_elaborable if x.get("source") == "awesome_index")
    awesome_total = int(inventory.get("awesome_index_total") or 0)
    awesome_pct = 100.0 if not elaborable_awesome else round((done_awesome / len(elaborable_awesome)) * 100.0, 2)
    awesome_passed = inv_exists and (done_awesome == len(elaborable_awesome)) and (
        len(elaborable_awesome) > 0 or awesome_total == 0
    )

    # 3. distinct_capabilities_coverage
    denom = int(inventory.get("unique_elaborable_denominator") or 0)
    done_total = int(queue_status["done"])
    distinct_pct = 0.0 if denom == 0 else round((done_total / denom) * 100.0, 2)
    distinct_passed = inv_exists and denom > 0 and done_total == denom

    # 4 & 10. Scan entity cards for verifiable provenance and unverifiable/contradiction flags
    entities_dir = wiki_dir / "entities"
    entity_cards = sorted(entities_dir.rglob("*.md")) if entities_dir.is_dir() else []
    verified_provenance_count = 0
    missing_provenance_cards: list[str] = []
    unverifiable_flagged_cards = 0
    contradiction_flagged_cards = 0

    for card in entity_cards:
        try:
            text = card.read_text(encoding="utf-8-sig")
        except OSError:
            missing_provenance_cards.append(str(card.relative_to(wiki_dir).as_posix()))
            continue
        fm, body, err = _parse_frontmatter(text)
        if err is None and isinstance(fm, dict):
            sp = fm.get("source_path")
            prov = fm.get("provenance")
            if isinstance(sp, str) and sp.strip() and isinstance(prov, str) and prov.strip():
                verified_provenance_count += 1
            else:
                missing_provenance_cards.append(str(card.relative_to(wiki_dir).as_posix()))
        else:
            missing_provenance_cards.append(str(card.relative_to(wiki_dir).as_posix()))

        if NOT_DECLARED in body:
            unverifiable_flagged_cards += 1
        if "> ⚠️ Contradiction:" in body:
            contradiction_flagged_cards += 1

    total_entity_cards = len(entity_cards)
    prov_pct = 0.0 if total_entity_cards == 0 else round((verified_provenance_count / total_entity_cards) * 100.0, 2)
    prov_passed = total_entity_cards > 0 and verified_provenance_count == total_entity_cards

    # 5. duplicates_consolidated
    cids = [str(i.get("canonical_id") or "") for i in items if i.get("canonical_id")]
    unique_cids = set(cids)
    dups_consolidated = int(inventory.get("duplicates_consolidated") or 0)
    dups_passed = inv_exists and len(cids) == len(unique_cids) and len(items) == denom and dups_consolidated >= 0

    # 6. carbon_patrimony
    recon_counts = recon.get("counts") or {}
    carbon_matched = int(recon_counts.get("matched_valid") or 0)
    carbon_contradictions = int(recon_counts.get("contradictions") or 0)
    carbon_obsolete = int(recon_counts.get("obsolete_not_found") or 0)
    carbon_unmatched = int(recon_counts.get("unmatched_needs_fresh_extraction") or 0)
    carbon_passed = recon_exists and (carbon_matched + carbon_contradictions + carbon_obsolete + carbon_unmatched) > 0

    # 7. graphify_patrimony
    verified_relations = int(recon_counts.get("verified_relations") or 0)
    graph_dirs = [
        wiki_dir / "concepts" / "domains",
        wiki_dir / "concepts" / "families",
        wiki_dir / "concepts" / "workflows",
        wiki_dir / "comparisons",
        wiki_dir / "synthesis",
    ]
    graph_pages_by_dir: dict[str, int] = {}
    graph_pages_total = 0
    for gd in graph_dirs:
        cnt = len(list(gd.glob("*.md"))) if gd.is_dir() else 0
        graph_pages_by_dir[gd.relative_to(wiki_dir).as_posix()] = cnt
        graph_pages_total += cnt
    graphify_passed = recon_exists and graph_pages_total > 0

    # 8. broken_links across all valid wiki/**/*.md (excluding dot-prefixed scaffolding like .templates/)
    valid_targets = _collect_valid_targets(vault)
    normalized_valid = {_normalize_target(t) for t in valid_targets}
    all_wiki_pages = [
        p
        for p in (sorted(wiki_dir.rglob("*.md")) if wiki_dir.is_dir() else [])
        if not any(part.startswith(".") for part in p.relative_to(wiki_dir).parts)
    ]
    broken_link_entries: list[dict[str, str]] = []
    for page in all_wiki_pages:
        try:
            raw = page.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        _, body, _ = _parse_frontmatter(raw)
        body_no_code = _FENCED_CODE_RE.sub("", body)
        rel_page = page.relative_to(wiki_dir).as_posix()
        for match in _WIKILINK_RE.finditer(body_no_code):
            target = _normalize_target(match.group(1))
            if not target:
                continue
            if target not in normalized_valid and target.rsplit("/", 1)[-1] not in normalized_valid:
                broken_link_entries.append({"page": rel_page, "target": target})
    broken_links_passed = len(all_wiki_pages) > 0 and len(broken_link_entries) == 0

    # 9. missing_or_unauthorized_recorded
    non_elab_declared = int(inventory.get("non_elaborable_count") or 0)
    all_non_elab_documented = all(
        bool(x.get("reason")) and bool(x.get("path") or x.get("name")) for x in non_elaborable
    )
    missing_recorded_passed = inv_exists and (non_elab_declared == len(non_elaborable)) and all_non_elab_documented

    # 10. unverifiable_flagged
    recon_contradictions_list = recon.get("contradictions") or []
    all_contradictions_reasoned = all(
        isinstance(c, dict) and bool(c.get("reason")) for c in recon_contradictions_list
    )
    unverifiable_passed = recon_exists and all_contradictions_reasoned and total_entity_cards > 0

    # 11. queue_exhausted
    queue_passed = (
        queue_status["total"] > 0
        and queue_status["pending"] == 0
        and queue_status["pending_update"] == 0
        and queue_status["in_progress"] == 0
        and queue_status["failed"] == 0
        and queue_status["done"] == queue_status["total"]
    )

    criteria: dict[str, dict[str, Any]] = {
        "cold_index_coverage": {
            "passed": cold_passed,
            "elaborable_total": len(elaborable_cold),
            "elaborable_done": done_cold,
            "non_elaborable_recorded": non_elab_cold,
            "catalog_total": cold_total,
            "coverage_pct": cold_pct,
        },
        "awesome_index_coverage": {
            "passed": awesome_passed,
            "elaborable_total": len(elaborable_awesome),
            "elaborable_done": done_awesome,
            "non_elaborable_recorded": non_elab_awesome,
            "catalog_total": awesome_total,
            "coverage_pct": awesome_pct,
        },
        "distinct_capabilities_coverage": {
            "passed": distinct_passed,
            "done": done_total,
            "unique_elaborable_denominator": denom,
            "coverage_pct": distinct_pct,
        },
        "verifiable_provenance": {
            "passed": prov_passed,
            "verified_cards": verified_provenance_count,
            "total_entity_cards": total_entity_cards,
            "coverage_pct": prov_pct,
            "missing_sample": missing_provenance_cards[:20],
        },
        "duplicates_consolidated": {
            "passed": dups_passed,
            "duplicates_consolidated": dups_consolidated,
            "unique_canonical_ids": len(unique_cids),
            "total_items": len(items),
        },
        "carbon_patrimony": {
            "passed": carbon_passed,
            "matched_valid": carbon_matched,
            "contradictions": carbon_contradictions,
            "obsolete_not_found": carbon_obsolete,
            "unmatched_needs_fresh_extraction": carbon_unmatched,
        },
        "graphify_patrimony": {
            "passed": graphify_passed,
            "verified_relations": verified_relations,
            "graph_pages_total": graph_pages_total,
            "graph_pages_by_dir": graph_pages_by_dir,
        },
        "broken_links": {
            "passed": broken_links_passed,
            "count": len(broken_link_entries),
            "total_wiki_pages_scanned": len(all_wiki_pages),
            "sample": broken_link_entries[:20],
        },
        "missing_or_unauthorized_recorded": {
            "passed": missing_recorded_passed,
            "non_elaborable_count": non_elab_declared,
            "documented_entries": len(non_elaborable),
        },
        "unverifiable_flagged": {
            "passed": unverifiable_passed,
            "cards_with_not_declared": unverifiable_flagged_cards,
            "cards_with_contradiction_warning": contradiction_flagged_cards,
            "reconciled_contradictions": len(recon_contradictions_list),
        },
        "queue_exhausted": {
            "passed": queue_passed,
            "total": queue_status["total"],
            "done": queue_status["done"],
            "pending": queue_status["pending"],
            "pending_update": queue_status["pending_update"],
            "in_progress": queue_status["in_progress"],
            "failed": queue_status["failed"],
        },
    }

    passed = all(c["passed"] for c in criteria.values())
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "vault": str(vault),
        "passed": passed,
        "criteria_passed": sum(1 for c in criteria.values() if c["passed"]),
        "criteria_total": len(criteria),
        "criteria": criteria,
    }


def render_completion_report_md(report: dict[str, Any]) -> str:
    """Render wiki/synthesis/phase0-completion-report.md with valid LLM Wiki frontmatter."""
    today = dt.date.today().isoformat()
    passed_label = "PASSED" if report["passed"] else "FAILED"
    c = report["criteria"]

    rows = [
        (
            "1. Copertura Cold INDEX",
            "PASS" if c["cold_index_coverage"]["passed"] else "FAIL",
            f"{c['cold_index_coverage']['elaborable_done']}/{c['cold_index_coverage']['elaborable_total']} "
            f"({c['cold_index_coverage']['coverage_pct']}%, non elaborabili: {c['cold_index_coverage']['non_elaborable_recorded']})",
        ),
        (
            "2. Copertura AWESOME_INDEX",
            "PASS" if c["awesome_index_coverage"]["passed"] else "FAIL",
            f"{c['awesome_index_coverage']['elaborable_done']}/{c['awesome_index_coverage']['elaborable_total']} "
            f"({c['awesome_index_coverage']['coverage_pct']}%, non elaborabili: {c['awesome_index_coverage']['non_elaborable_recorded']})",
        ),
        (
            "3. Copertura capacità distinte",
            "PASS" if c["distinct_capabilities_coverage"]["passed"] else "FAIL",
            f"{c['distinct_capabilities_coverage']['done']}/{c['distinct_capabilities_coverage']['unique_elaborable_denominator']} "
            f"({c['distinct_capabilities_coverage']['coverage_pct']}%)",
        ),
        (
            "4. Provenienza verificabile",
            "PASS" if c["verifiable_provenance"]["passed"] else "FAIL",
            f"{c['verifiable_provenance']['verified_cards']}/{c['verifiable_provenance']['total_entity_cards']} "
            f"({c['verifiable_provenance']['coverage_pct']}%)",
        ),
        (
            "5. Duplicati consolidati",
            "PASS" if c["duplicates_consolidated"]["passed"] else "FAIL",
            f"{c['duplicates_consolidated']['duplicates_consolidated']} mirror consolidati, "
            f"{c['duplicates_consolidated']['unique_canonical_ids']} canonical_id unici",
        ),
        (
            "6. Patrimonio Carbon",
            "PASS" if c["carbon_patrimony"]["passed"] else "FAIL",
            f"matched={c['carbon_patrimony']['matched_valid']}, contradictions={c['carbon_patrimony']['contradictions']}, "
            f"obsolete={c['carbon_patrimony']['obsolete_not_found']}, fresh={c['carbon_patrimony']['unmatched_needs_fresh_extraction']}",
        ),
        (
            "7. Patrimonio Graphify",
            "PASS" if c["graphify_patrimony"]["passed"] else "FAIL",
            f"verified_relations={c['graphify_patrimony']['verified_relations']}, "
            f"graph_pages={c['graphify_patrimony']['graph_pages_total']}",
        ),
        (
            "8. Collegamenti interrotti",
            "PASS" if c["broken_links"]["passed"] else "FAIL",
            f"{c['broken_links']['count']} broken links su {c['broken_links']['total_wiki_pages_scanned']} pagine wiki",
        ),
        (
            "9. Risorse mancanti/non autorizzate",
            "PASS" if c["missing_or_unauthorized_recorded"]["passed"] else "FAIL",
            f"{c['missing_or_unauthorized_recorded']['documented_entries']}/{c['missing_or_unauthorized_recorded']['non_elaborable_count']} registrate",
        ),
        (
            "10. Conoscenze non verificabili",
            "PASS" if c["unverifiable_flagged"]["passed"] else "FAIL",
            f"cards_not_declared={c['unverifiable_flagged']['cards_with_not_declared']}, "
            f"contradiction_warnings={c['unverifiable_flagged']['cards_with_contradiction_warning']}",
        ),
        (
            "11. Coda risorse esaurita",
            "PASS" if c["queue_exhausted"]["passed"] else "FAIL",
            f"done={c['queue_exhausted']['done']}/{c['queue_exhausted']['total']}, "
            f"pending={c['queue_exhausted']['pending']}, pending_update={c['queue_exhausted']['pending_update']}, "
            f"in_progress={c['queue_exhausted']['in_progress']}, failed={c['queue_exhausted']['failed']}",
        ),
    ]

    table_lines = [
        "| Criterio Gate 0.7 | Esito | Evidenza Verificata |",
        "| --- | --- | --- |",
    ]
    for name, status, evidence in rows:
        table_lines.append(f"| {name} | **{status}** | {evidence} |")

    lines = [
        "---",
        "title: Phase 0 Completion Report (Gate 0.7)",
        "category: synthesis",
        f"summary: Report programmatico di verifica del Gate 0.7 per il completamento della Phase 0 ({passed_label}).",
        "tags:",
        "  - synthesis",
        "  - phase0",
        "  - gate-0-7",
        "sources: 3",
        f"updated: {today}",
        "---",
        "",
        f"# Phase 0 Completion Report — Gate 0.7 ({passed_label})",
        "",
        f"- **Esito complessivo:** `{passed_label}` ({report['criteria_passed']}/{report['criteria_total']} criteri superati)",
        f"- **Generato il:** `{report['generated_at']}`",
        f"- **Report JSON:** `output/phase0-gate-report.json`",
        "",
        "## Tabella Metriche Gate 0.7",
        "",
        *table_lines,
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate Phase 0 Gate 0.7 and publish completion report.")
    parser.add_argument(
        "--vault",
        type=Path,
        default=Path(r"D:\Agent Capability Wiki"),
        help="Path to Agent Capability Wiki vault",
    )
    args = parser.parse_args(argv)
    vault = args.vault.resolve()

    report = evaluate_phase0_gate(vault)
    operational = evaluate_operational_gate(vault)
    report["criteria"]["operational_retrieval"] = operational
    report["criteria_total"] += 1
    report["criteria_passed"] += int(operational["passed"])
    report["passed"] = report["passed"] and operational["passed"]

    json_out = vault / "output" / "phase0-gate-report.json"
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    md_out = vault / "wiki" / "synthesis" / "phase0-completion-report.md"
    md_out.parent.mkdir(parents=True, exist_ok=True)
    summary = render_completion_report_md(report)
    verdict = "PASS" if operational["passed"] else "FAIL"
    counts = operational.get("counts", {})
    summary += "\n## Verifica operativa\n\n"
    summary += f"- Esito **{verdict}**\n"
    for state, count in counts.items():
        summary += f"- `{state}` — {count}\n"
    md_out.write_text(summary, encoding="utf-8")

    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
