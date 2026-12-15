import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from capwiki.core.client_inventory import load_codex_catalog
from capwiki.core.curation import apply_summary
from capwiki.core.registry import Registry
from capwiki.core.retrieval import knowledge
from capwiki.core.router import CODEX_CONFIG, VAULT


def doctor(registry, vault):
    wiki = vault / "wiki/entities/capabilities"
    pages, diagnostics = knowledge(registry, wiki)
    integrity = registry.db.execute("PRAGMA quick_check").fetchone()[0]
    stale_sources = []
    for row in registry.db.execute("SELECT path, modified, size FROM skills"):
        path = Path(row["path"])
        try:
            status = path.stat()
        except OSError:
            stale_sources.append({"path": str(path), "status": "UNAVAILABLE"})
            continue
        if (status.st_mtime_ns, status.st_size) != (row["modified"], row["size"]):
            stale_sources.append({"path": str(path), "status": "SOURCE_CHANGED"})
    return {
        "integrity": integrity,
        "inventory": registry.counts(),
        "scan_diagnostics": registry.errors,
        "stale_sources": stale_sources,
        "wiki_pages_accepted": len(pages),
        "wiki_diagnostics": diagnostics,
    }


def main():
    parser = argparse.ArgumentParser(description="Diagnose the capability pilot or record candidate feedback")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--feedback")
    action.add_argument("--reviewed-summary")
    parser.add_argument("--expected-revision")
    parser.add_argument("--review-evidence")
    parser.add_argument("--capability")
    args = parser.parse_args()
    output = VAULT / "output"
    if args.feedback:
        if not args.capability:
            parser.error("--feedback requires --capability")
        with (output / "feedback-candidates.jsonl").open("a", encoding="utf-8") as file:
            entry = {
                "capability": args.capability, "feedback": args.feedback, "status": "UNREVIEWED",
                "recorded_at": datetime.now(timezone.utc).isoformat(),
            }
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return
    if args.reviewed_summary is not None and not (args.capability and args.expected_revision and args.review_evidence):
        parser.error("--reviewed-summary requires --capability, --expected-revision and --review-evidence")
    inventory = output / "inventory.sqlite"
    if not inventory.is_file():
        parser.error("inventory missing. Run python -m capwiki.core.inventory first.")
    registry = Registry(inventory)
    try:
        if args.reviewed_summary is not None:
            try:
                result = apply_summary(registry, VAULT, args.capability, args.expected_revision,
                                       args.reviewed_summary, args.review_evidence)
            except ValueError as exc:
                parser.error(str(exc))
            print(json.dumps(result, ensure_ascii=True))
            return
        report = doctor(registry, VAULT)
        (output / "codex-client-catalog.json").write_text(
            json.dumps(load_codex_catalog(CODEX_CONFIG), indent=2), encoding="utf-8",
        )
        (output / "doctor-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps({key: len(value) if isinstance(value, list) else value for key, value in report.items()}))
    finally:
        registry.close()


if __name__ == "__main__":
    main()
