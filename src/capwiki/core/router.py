import argparse
import json
from pathlib import Path

from capwiki.config.paths import InstancePaths
from capwiki.core.client_adapters import inspect_file, read_instructions
from capwiki.core.client_inventory import (
    codex_skill_enablement,
    load_antigravity_catalog,
    load_claude_code_catalog,
    load_codex_catalog,
    load_opencode_catalog,
)
from capwiki.core.inventory import ensure_fresh_inventory, open_inventory
from capwiki.core.registry import Registry
from capwiki.core.retrieval import route, route_structured

VAULT = InstancePaths.resolve().root
CODEX_CONFIG = Path.home() / ".codex/config.toml"
CODEX_CACHE = CODEX_CONFIG.parent / "plugins/cache"


def attach_client_evidence(result, client, catalog, *, read_requested=False):
    for request in result["requested"]:
        if "kind" in request:
            continue
        for match in request["matches"]:
            if catalog is not None and client == "codex":
                match["enablement"] = codex_skill_enablement(catalog, match, CODEX_CACHE)
            read = (
                read_requested and request["status"] == "FOUND"
                and match["enablement"] != "DISABLED"
            )
            operation = read_instructions if read else inspect_file
            match["client_evidence"] = operation(match, client)
    if client == "codex" and catalog is not None:
        for recommendation in result.get("recommendations", []):
            for match in (recommendation.get("resolution") or {}).get("matches", []):
                if recommendation.get("kind") == "skill":
                    match["enablement"] = codex_skill_enablement(catalog, match, CODEX_CACHE)



def _normalize_client(client: str | None) -> str:
    return str(client or "codex").strip().lower().replace("_", "-")


def _load_catalog_for_client(client: str | None):
    norm = _normalize_client(client)
    if norm == "codex":
        return load_codex_catalog(CODEX_CONFIG)
    if norm == "antigravity":
        return load_antigravity_catalog()
    if norm == "opencode":
        return load_opencode_catalog()
    if norm == "claude-code":
        return load_claude_code_catalog()
    return None


def main():
    parser = argparse.ArgumentParser(description="Agent Capability Wiki Engine Router")
    parser.add_argument("query", nargs="?", default=None)
    parser.add_argument("--request-json", help="Structured JSON contract payload")
    parser.add_argument("--request-file", help="Path to structured JSON contract payload")
    parser.add_argument("--context", default="", help="Optional stack or domain context")
    parser.add_argument("--explicit", action="append")
    parser.add_argument("--exclude", action="append")
    parser.add_argument("--no-discover", action="store_true")
    parser.add_argument("--limit", type=int, default=5)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--inventory-only", action="store_true")
    modes.add_argument("--native-wiki", action="store_true")
    parser.add_argument("--client", default="codex")
    parser.add_argument("--read-requested", action="store_true")
    parser.add_argument("--no-auto-refresh", action="store_true")
    parser.add_argument("--no-dedup", action="store_true")
    args = parser.parse_args()

    payload = None
    if args.request_json:
        payload = json.loads(args.request_json)
    elif args.request_file:
        payload = json.loads(Path(args.request_file).read_text(encoding="utf-8-sig"))
    elif args.query is None:
        parser.error("provide a query or --request-json / --request-file")

    raw_client = (payload.get("client") if isinstance(payload, dict) and payload.get("client") else args.client)
    client = _normalize_client(raw_client)
    inventory = VAULT / "output/inventory.sqlite"
    if not args.no_auto_refresh:
        ensure_fresh_inventory(VAULT)
    if not inventory.is_file():
        parser.error("inventory missing. Run python -m capwiki.core.inventory first.")
    registry = open_inventory(VAULT)
    try:
        wiki = None if args.inventory_only else VAULT / "wiki/entities/capabilities"
        catalog = _load_catalog_for_client(client)
        if payload is not None:
            result = route_structured(
                registry, wiki, payload,
                limit=args.limit,
                native_vault=VAULT if args.native_wiki else None,
                client_catalog=catalog,
                dedup=not args.no_dedup, context=args.context,
                vault=VAULT, client=client,
            )
        else:
            result = route(
                registry, wiki, args.query, args.explicit, args.limit,
                native_vault=VAULT if args.native_wiki else None,
                client_catalog=catalog,
                excluded_names=args.exclude,
                discover_additional=not args.no_discover,
                dedup=not args.no_dedup, context=args.context,
                vault=VAULT, client=client,
            )
        attach_client_evidence(result, client, catalog, read_requested=args.read_requested)
        print(json.dumps(result, ensure_ascii=True, indent=2))
    finally:
        registry.close()


if __name__ == "__main__":
    main()
