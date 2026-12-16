from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from capwiki.adapters import detect_all_runtimes
from capwiki.config.paths import InstancePaths
from capwiki.core.engine import CapWikiEngine
from capwiki.integrations.manager import IntegrationManager, resolve_mcp_command
from capwiki.memory.store import SkillMemoryStore
from capwiki.obsidian.backup import create_backup, restore_backup, verify_backup
from capwiki.obsidian.lint import lint_vault
from capwiki.semantic.providers import FastEmbedProvider, LexicalOnlyProvider, LocalHashEmbedProvider, OllamaProvider
from capwiki.ui_server.app import serve_ui


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="capwiki", description="CapWiki CLI")
    parser.add_argument("--instance", help="Override instance directory")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("paths", help="Print resolved instance paths")

    p_init = sub.add_parser("init", help="Initialize a CapWiki instance and Obsidian vault")
    p_init.add_argument("--yes", action="store_true", help="Non-interactive mode")
    p_init.add_argument("--home", help="Override home directory for runtime detection")

    p_setup = sub.add_parser("setup", help="Preview and authorize first-run configuration")
    p_setup.add_argument("--home", help="Override home directory")
    p_setup.add_argument("--client", action="append", choices=["codex", "antigravity", "cursor", "opencode", "claude_code", "gemini_cli"])
    setup_action = p_setup.add_mutually_exclusive_group()
    setup_action.add_argument("--plan", action="store_true", help="Preview without changes")
    setup_action.add_argument("--apply", action="store_true", help="Apply approved plan")
    p_setup.add_argument("--accept-detected-sources", action="store_true", help="Authorize listed sources and selected integrations")
    p_setup.add_argument("--expect-plan", help="Require the exact digest from a previous preview")
    p_setup.add_argument("--mode", choices=["manual", "assist"], default="manual", help="Manual or opt-in assisted discovery (supported hooks only)")
    p_setup.add_argument("--json", action="store_true", dest="as_json")

    p_scan = sub.add_parser("scan", help="Scan authorized capability sources and update Wiki/index")
    p_scan.add_argument("--home", help="Override home directory for source discovery")

    p_sync = sub.add_parser("sync", help="Incrementally sync capabilities, Wiki, and indices")
    p_sync.add_argument("--home", help="Override home directory for source discovery")

    p_search = sub.add_parser("search", help="Search capabilities using lexical/hybrid retrieval + memory")
    p_search.add_argument("query", help="Search query")
    p_search.add_argument("--context", default="", help="Optional technology stack or domain hint")
    p_search.add_argument("--scope", choices=["task", "plan"], default="task")
    p_search.add_argument("--client", default="generic", choices=["generic", "codex", "antigravity", "cursor", "opencode", "claude_code", "gemini_cli"])
    p_search.add_argument("--requested", action="append", help="Explicit requested capability (repeatable)")
    p_search.add_argument("--excluded", action="append", help="Excluded capability (repeatable)")
    p_search.add_argument("--fusion", choices=["rrf", "weighted_linear"], default="rrf")
    p_search.add_argument("--json", action="store_true", dest="as_json")

    from capwiki.companion import CLIENTS, MODES
    p_read = sub.add_parser("read-skill", help="Read verified skill instructions")
    p_read.add_argument("identifier")
    p_read.add_argument("--client", choices=CLIENTS, default="generic")
    p_companion = sub.add_parser("companion", help="Open the desktop companion or run an operation")
    p_companion.add_argument("mode", nargs="?", choices=[*MODES, "gui", "wiki", "guide", "skills"], default="gui")
    p_companion.add_argument("query", nargs="?", default="")
    p_companion.add_argument("--client", choices=CLIENTS, default="generic")
    p_companion.add_argument("--context", default="")
    p_companion.add_argument("--requested", action="append", default=[])
    p_companion.add_argument("--excluded", action="append", default=[])
    p_companion.add_argument("--json", action="store_true", dest="as_json")

    p_library = sub.add_parser("query-library", help="Search the synchronized skill catalogs")
    p_library.add_argument("query", nargs="+")
    p_library.add_argument("--top", type=int, default=5)
    p_library.add_argument("--json", action="store_true", dest="as_json")
    p_library.add_argument("--carbon", action="store_true")

    p_graph = sub.add_parser("graph", help="Navigate the synchronized skill graph")
    graph_actions = p_graph.add_subparsers(dest="action", required=True)
    graph_actions.add_parser("query").add_argument("query")
    p_graph_path = graph_actions.add_parser("path")
    p_graph_path.add_argument("source")
    p_graph_path.add_argument("target")

    sub.add_parser("providers", help="Inspect available semantic providers")

    p_wiki = sub.add_parser("wiki", help="LLM Wiki operations")
    wiki_sub = p_wiki.add_subparsers(dest="wiki_action")
    p_ingest = wiki_sub.add_parser("ingest", help="Ingest a source document into raw/ and wiki/sources/")
    p_ingest.add_argument("file", help="Path to source document")
    wiki_sub.add_parser("reconcile", help="Recover pending document versions from verified raw objects")

    p_prepare = wiki_sub.add_parser("prepare", help="Prepare a raw source using the original LLM Wiki helper")
    p_prepare.add_argument("file")
    p_query = wiki_sub.add_parser("query", help="Search the original LLM Wiki")
    p_query.add_argument("query")
    p_query.add_argument("--limit", type=int, default=10)

    p_doc = sub.add_parser("doctor", help="Run instance health and Obsidian link checks")
    p_doc.add_argument("--home", help="Override home directory")
    p_doc.add_argument("--client", choices=["codex", "antigravity", "cursor", "opencode", "claude_code", "gemini_cli"], help="Verify the owned MCP integration over local stdio")
    p_doc.add_argument("--json", action="store_true", help="Emit JSON diagnostics (default)")
    p_requeue = sub.add_parser("requeue-batch", help="Recover an explicitly identified abandoned curation batch")
    p_requeue.add_argument("batch_id", help="Batch ID reported by doctor")
    p_requeue.add_argument("--apply", action="store_true", help="Apply only after confirming the old worker is stopped")
    sub.add_parser("lint", help="Lint Obsidian wikilinks")
    sub.add_parser("backup", help="Create a SHA-256 verified backup zip")

    p_restore = sub.add_parser("restore", help="Restore backup zip into instance")
    p_restore.add_argument("zip_path", help="Path to backup zip")

    p_mem = sub.add_parser("memory", help="Manage Skill Memory")
    p_mem.add_argument("action", choices=["stats", "export", "clear"])
    p_mem.add_argument("--dest", help="Export destination file")
    p_mem.add_argument("--suggest-promotions", action="store_true", help="Include advisory usage statistics")

    p_int = sub.add_parser("integrate", help="Install or uninstall runtime MCP integration")
    p_int.add_argument("runtime", help="Target runtime name")
    p_int.add_argument("--apply", action="store_true", help="Apply changes (default is dry-run)")
    p_int.add_argument("--uninstall", action="store_true", help="Remove capwiki integration")
    p_int.add_argument("--home", help="Override home directory")
    p_int.add_argument("--mode", choices=["manual", "assist"], help="Change discovery mode for an owned integration")

    p_ui = sub.add_parser("ui", help="Start localhost-only dashboard")
    p_ui.add_argument("--port", type=int, default=8765)

    args = parser.parse_args(argv)
    paths = InstancePaths.resolve(args.instance)

    if args.command == "paths":
        print(paths.root)
        return 0

    if args.command == "setup":
        from capwiki.setup import run_setup_cli
        return run_setup_cli(paths, args)

    if args.command == "init":
        from capwiki.setup import initial_config, initialize_instance

        home = Path(args.home) if args.home else Path.home()
        runtimes = detect_all_runtimes(home)
        cfg = initial_config(paths, home)
        sync_summary = initialize_instance(paths, home, cfg)
        if not sync_summary["scan_complete"]:
            print(json.dumps(sync_summary, indent=2))
            return 1
        print(
            f"CapWiki initialized at {paths.root} "
            f"({len(runtimes)} runtime(s) detected, {sync_summary['skills_indexed']} skill(s) indexed, "
            f"provider={sync_summary['provider']})"
        )
        return 0

    if args.command in ("scan", "sync"):
        engine = CapWikiEngine(paths)
        home = Path(args.home) if args.home else None
        summary = engine.scan_and_sync(home=home)
        print(json.dumps(summary, indent=2))
        return 0 if summary["scan_complete"] else 1

    if args.command == "requeue-batch":
        from capwiki.core.phase0_batch import requeue_batch

        print(json.dumps(requeue_batch(paths.root / "output/phase0-queue.sqlite", args.batch_id, dry_run=not args.apply), indent=2))
        return 0

    if args.command == "search":
        engine = CapWikiEngine(paths)
        res = engine.search(args.query, scope=args.scope, fusion=args.fusion, client=args.client,
                            requested=args.requested, excluded=args.excluded, context=args.context)
        if args.as_json:
            print(json.dumps(res, indent=2))
        else:
            print(f"[{res['retrieval_mode']}] {len(res['items'])} result(s)")
            for item in res["items"]:
                print(f"- {item['name']} ({item['score']}, {item['availability']}): {item['description']}")
        return 0

    if args.command == "read-skill":
        from capwiki.mcp import server
        original = server.VAULT
        try:
            server.VAULT = paths.root
            result = server.read_skill(args.identifier, client=args.client)
        finally:
            server.VAULT = original
        print(result.model_dump_json(by_alias=True))
        return 1 if result.is_error else 0

    if args.command == "companion":
        from capwiki.companion import run_companion
        return run_companion(paths, args)

    if args.command == "query-library":
        from capwiki.core.query_library import query_library

        if args.top < 1:
            parser.error("--top must be positive")
        result = query_library(paths, " ".join(args.query), max_results=args.top, use_carbon=args.carbon)
        if args.as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            for tier in ("tier1_local", "tier2_awesome", "tier3_mcp"):
                for item in result[tier]:
                    print(f"{item['score']:.2f} {item['name']} ({tier})")
        return 0

    if args.command == "graph":
        from capwiki.core.inventory import open_inventory
        from capwiki.core.phase0_binding import current_revision

        try:
            snapshot = json.loads(paths.skill_graph_file.read_text(encoding="utf-8"))
            if snapshot.get("navigation") != "graphify" or not paths.graphify_file.is_file():
                raise ValueError("This instance has no Graphify graph. Run sync with Graphify installed.")
            graph_text = paths.graphify_file.read_text(encoding="utf-8")
            if hashlib.sha256(graph_text.encode("utf-8")).hexdigest() != snapshot.get("graphify_sha256"):
                raise ValueError("Graph data and source snapshot differ. Run sync.")
            registry = open_inventory(paths.root)
            try:
                policy = registry.policy
                for item in snapshot["nodes"]:
                    if "source_revision" not in item:
                        continue
                    source = item["source_file"]
                    if (
                        policy is None or policy.status(source) != "available"
                        or not current_revision(source, item["source_revision"])
                    ):
                        raise ValueError("Graph source authorization or revision changed. Run sync.")
            finally:
                registry.close()
            operands = [args.query] if args.action == "query" else [args.source, args.target]
            if any(value.startswith("-") for value in operands):
                raise ValueError("Graph operands must not start with a dash.")
            with TemporaryDirectory(prefix=".graph-query-", dir=paths.graphify_file.parent) as temp:
                graph = Path(temp) / "graph.json"
                graph.write_text(graph_text, encoding="utf-8")
                return subprocess.run(
                    [sys.executable, "-B", "-m", "graphify", args.action, *operands,
                     "--graph", str(graph)],
                    cwd=paths.root, check=False, timeout=30,
                ).returncode
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
            print(str(exc), file=sys.stderr)
            return 1

    if args.command == "providers":
        provs = [LexicalOnlyProvider(), LocalHashEmbedProvider(), FastEmbedProvider(), OllamaProvider()]
        print(json.dumps([{"name": p.name, "available": p.is_available()} for p in provs], indent=2))
        return 0

    if args.command == "wiki" and args.wiki_action in {"prepare", "query"}:
        from capwiki.core.native_retrieval import NATIVE, search
        try:
            if args.wiki_action == "query":
                result = search(paths.root, args.query, args.limit)
            else:
                source = Path(args.file).resolve(strict=True)
                if not source.is_file() or not source.is_relative_to(paths.raw_dir.resolve()):
                    raise ValueError("Source must be inside this instance's raw directory")
                completed = subprocess.run(
                    [sys.executable, "-B", str(NATIVE.with_name("ingest_source.py")),
                     "--vault", str(paths.root), "--source", str(source), "--json"],
                    check=True, capture_output=True, encoding="utf-8", timeout=30,
                    env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                )
                result = json.loads(completed.stdout)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(str(exc), file=sys.stderr)
            return 1

    if args.command == "wiki" and args.wiki_action == "reconcile":
        summary = CapWikiEngine(paths).reconcile_ingestion()
        print(json.dumps(summary, indent=2))
        return 1 if summary["pending_versions"] else 0

    if args.command == "wiki" and args.wiki_action == "ingest":
        engine = CapWikiEngine(paths)
        print(json.dumps(engine.ingest_document(Path(args.file)), indent=2))
        return 0

    if args.command == "doctor":
        engine = CapWikiEngine(paths)
        home = Path(args.home) if getattr(args, "home", None) else None
        report = engine.doctor(home=home)
        if args.client:
            from capwiki.integrations.verification import verify_integration
            report["activation"] = verify_integration(
                paths, runtime=args.client, home=home or Path.home()).to_dict()
        print(json.dumps(report, indent=2))
        return 0 if not args.client or report["activation"]["status"] == "mcp_verified" else 1

    if args.command == "lint":
        print(json.dumps(lint_vault(paths), indent=2))
        return 0

    if args.command == "backup":
        zp = create_backup(paths)
        if not verify_backup(zp):
            print("Backup SHA-256 verification failed", file=sys.stderr)
            return 1
        print(zp)
        return 0

    if args.command == "restore":
        zp = Path(args.zip_path)
        if not verify_backup(zp):
            print("Backup SHA-256 verification failed", file=sys.stderr)
            return 1
        restore_backup(zp, paths.root)
        print(f"Restored to {paths.root}")
        return 0

    if args.command == "memory":
        store = SkillMemoryStore.for_instance(paths)
        if args.action == "stats":
            result = {"events": len(store._read_entries())}
            if args.suggest_promotions:
                from capwiki.core.feedback import advisory_report
                result["advisory"] = advisory_report(paths.root)
            print(json.dumps(result))
        elif args.action == "export":
            dest = Path(args.dest or (paths.backups_dir / "memory-export.jsonl"))
            print(store.export_memory(dest))
        elif args.action == "clear":
            store.clear_memory()
            print("Memory cleared")
        return 0

    if args.command == "integrate":
        mgr = IntegrationManager(paths.backups_dir)
        home = Path(args.home) if args.home else None
        if args.uninstall:
            res = mgr.uninstall(args.runtime, home=home, dry_run=not args.apply)
        else:
            res = mgr.install(
                args.runtime,
                home=home,
                command=resolve_mcp_command(),
                env={"CAPWIKI_INSTANCE": str(paths.root)},
                dry_run=not args.apply,
                mode=args.mode,
            )
        print(json.dumps(res, indent=2))
        return 1 if res.get("reason") in {"ownership_conflict", "ownership_unverified"} else 0

    if args.command == "ui":
        serve_ui(paths, port=args.port)
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
