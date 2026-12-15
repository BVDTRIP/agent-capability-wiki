"""Original Query Library scoring over the instance's authorized Registry catalogs."""
from __future__ import annotations

import json
import re
from contextlib import closing
from typing import Any

from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig
from capwiki.core.catalog_parser import parse_catalog_markdown
from capwiki.core.inventory import configured_sources, open_inventory
from capwiki.core.phase0_inventory import client_revision
from capwiki.core.source_policy import absolute_path
from capwiki.core.phase0_binding import CanonicalInventory
from capwiki.semantic.carbon_client import CarbonUnavailableError, call_carbon_json_sync


IT_EN_SYNONYMS: dict[str, list[str]] = {
    "sicurezza": ["security", "audit", "pentest", "vulnerability", "sast"],
    "immagini": ["image", "photo", "portrait", "generation", "visual"],
    "immagine": ["image", "photo", "portrait", "generation"],
    "foto": ["photo", "portrait", "image", "photography"],
    "video": ["video", "motion", "render", "ffmpeg", "animation", "reel"],
    "animazione": ["animation", "motion", "gsap", "framer"],
    "animazioni": ["animation", "motion", "gsap", "framer"],
    "musica": ["music", "audio", "rap", "lyrics", "beat", "ableton"],
    "testo": ["lyrics", "text", "copywriting", "writing"],
    "rap": ["rap", "lyrics", "rhyme", "music"],
    "rime": ["rhyme", "rhyming", "lyrics", "rap"],
    "grafo": ["graph", "graphify", "knowledge", "cluster"],
    "database": ["database", "sql", "postgres", "sqlite", "schema"],
    "interfaccia": ["ui", "ux", "frontend", "react", "design", "dashboard"],
    "sito": ["web", "website", "frontend", "browser", "nextjs"],
    "automatizza": ["automation", "automate", "browser", "workflow"],
    "debug": ["debug", "debugging", "fix", "troubleshoot", "error"],
    "debugga": ["debug", "debugging", "fix", "troubleshoot"],
    "ottimizza": ["optimize", "performance", "speed", "benchmark"],
    "documentazione": ["docs", "documentation", "readme", "wiki"],
    "ricerca": ["research", "search", "literature", "deep"],
    "presentazione": ["slides", "slideshow", "pptx", "deck"],
}


def _expand_keywords(keywords: list[str]) -> tuple[list[str], list[str]]:
    base = [k.lower() for k in keywords if len(k) >= 2]
    expanded: list[str] = []
    seen = set(base)
    for kw in base:
        for syn in IT_EN_SYNONYMS.get(kw, []):
            if syn not in seen:
                seen.add(syn)
                expanded.append(syn)
    return base, expanded


def _score_catalog(name, category, desc, base_kws, syn_kws):
    full_query = " ".join(base_kws)
    name_l = name.lower()
    cat_l = category.lower()
    desc_l = desc.lower()
    name_tokens = set(re.findall(r"[a-z0-9]+", name_l))
    desc_tokens = set(re.findall(r"[a-z0-9]+", desc_l))
    cat_tokens = set(re.findall(r"[a-z0-9]+", cat_l))

    score = 0.0
    matched_base = 0
    if name_l == full_query or name_l.replace("-", " ") == full_query:
        score += 4.0

    for kw in base_kws:
        hit = False
        if kw in name_tokens:
            score += 2.2
            hit = True
        elif kw in name_l:
            score += 1.5
            hit = True
        if kw in desc_tokens:
            score += 1.4
            hit = True
        elif kw in desc_l:
            score += 1.0
            hit = True
        if kw in cat_tokens or kw in cat_l:
            score += 0.8
            hit = True
        if hit:
            matched_base += 1

    for syn in syn_kws:
        if syn in name_tokens or syn in name_l:
            score += 1.0
        elif syn in desc_tokens or syn in desc_l:
            score += 0.7
        elif syn in cat_l:
            score += 0.4

    if matched_base > 1:
        score += 0.6 * (matched_base - 1)

    return round(score, 2)


def _carbon_rerank(query: str, candidates: list[dict[str, Any]], top_k: int = 5, **options: Any) -> dict[str, Any]:
    compact = [
        {"tier": c["tier"], "name": c["name"], "category": c.get("category", ""), "description": c.get("description", "")[:140]}
        for c in candidates[:18]
    ]
    prompt = (
        "Sei il reranker semantico di `/skill-router`.\n"
        f"QUERY UTENTE: {query}\n"
        f"CANDIDATE DISPONIBILI:\n{json.dumps(compact, ensure_ascii=False)}\n\n"
        f"Seleziona le migliori (max {top_k}) skill in ordine di rilevanza scegliendo ESCLUSIVAMENTE i `name` presenti sopra.\n"
        'Restituisci ESCLUSIVAMENTE JSON valido: {"ranked_names": ["..."], "reason": "<1 frase>"}'
    )
    data = call_carbon_json_sync(prompt, timeout=60.0, **options)
    known_names = {candidate["name"] for candidate in compact}
    names = [n for n in data.get("ranked_names", []) if isinstance(n, str) and n in known_names]
    return {"ranked_names": names[:top_k], "reason": str(data.get("reason") or "Carbon rerank")}


def query_library(paths: InstancePaths, query: str, *, max_results: int = 5, use_carbon: bool = False):
    config = CapWikiConfig.load(paths.config_file)
    _, catalogs, policy = configured_sources(paths.root, config=config)
    live_catalog_entries = {}
    for catalog, location in catalogs:
        live_catalog_entries[catalog] = {
            (
                row["catalog_name"],
                str(absolute_path(location.parent / row["declared_path"])),
                row["category"],
                row["description"],
            )
            for row in parse_catalog_markdown(location, catalog)
        }
    recall = max(max_results, 10) if use_carbon else max_results
    base, synonyms = _expand_keywords(re.findall(r"\w+", query))
    tier1, tier2, tier3 = [], [], []
    with closing(open_inventory(paths.root, config=config)) as registry:
        for row in registry.db.execute("SELECT * FROM catalog_entries"):
            identity = (
                row["catalog_name"], str(absolute_path(row["declared_path"])), row["category"], row["description"]
            )
            if not base or identity not in live_catalog_entries.get(row["catalog"], ()):
                continue
            score = _score_catalog(row["catalog_name"], row["category"], row["description"], base, synonyms)
            if score <= 0:
                continue
            path = row["resolved_path"]
            if row["catalog"] == "awesome_index":
                tier, results = "tier2_awesome", tier2
                path = ""
            elif path and row["status"] in {"AVAILABLE", "LEGACY_NON_STANDARD"} and policy.status(path) == "available":
                matches = registry.resolve([row["catalog_name"]])[0]["matches"]
                if not any(path in match["locations"] for match in matches):
                    continue
                tier, results = "tier1_local", tier1
            else:
                continue
            results.append({
                "tier": tier, "score": score, "name": row["catalog_name"], "path": path,
                "category": row["category"], "description": row["description"],
            })
    inventory = CanonicalInventory(paths.root / "output" / "phase0-canonical-inventory.json")
    clients = {}
    for client in ("antigravity", "codex"):
        source = paths.root / "output" / f"{client}-client-catalog.json"
        if source.is_file():
            catalog = json.loads(source.read_text(encoding="utf-8-sig"))
            clients[client] = catalog.get("mcp_servers", {})
    for item in inventory.items.values():
        if item["kind"] != "mcp":
            continue
        enabled = {
            client: status
            for client, status in item["clients"].items()
            if isinstance(clients.get(client), dict) and clients[client].get(item["name"]) == status
        }
        if not enabled or client_revision("mcp", item["key"], enabled) != item["digest"]:
            continue
        name = item["name"].lower()
        score = sum(1.5 for key in base if key in name) + sum(0.6 for key in synonyms if key in name)
        if score > 0:
            tier3.append({
                "tier": "tier3_mcp", "score": round(score, 2), "name": item["name"], "status": "DISABILITATO" if all(
                    value == "DISABLED" for value in enabled.values()
                ) else "ATTIVO"
            })
    for results in (tier1, tier2, tier3):
        results.sort(key=lambda result: (-result["score"], result["name"]))
    tier1, tier2 = tier1[:recall], tier2[:recall]
    carbon = {"used": False, "status": "skipped", "reason": "Deterministic search", "ranked_names": []}
    if use_carbon and (tier1 or tier2):
        enrichment = config.enrichment
        try:
            if enrichment.provider != "vertex_carbon":
                raise CarbonUnavailableError("Vertex Carbon is not configured")
            ranked = _carbon_rerank(
                query, tier1 + tier2, top_k=max_results, model=enrichment.model,
                project=enrichment.vertex_project, location=enrichment.vertex_location,
                remote_consent_granted=enrichment.remote_consent_granted,
            )
            order = {name: index for index, name in enumerate(ranked["ranked_names"])}
            for results in (tier1, tier2):
                results.sort(key=lambda result: (order.get(result["name"], 999), -result["score"]))
            carbon = {"used": True, "status": "ok", **ranked}
        except (CarbonUnavailableError, TypeError, ValueError):
            carbon.update(status="unavailable", reason="Carbon rerank unavailable")
    return {
        "query": query, "tier1_local": tier1[:max_results], "tier2_awesome": tier2[:max_results],
        "tier3_mcp": tier3[:3], "carbon_rerank": carbon,
    }
