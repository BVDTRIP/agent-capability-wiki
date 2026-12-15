from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from capwiki.adapters.runtimes import _atomic_write_text
from capwiki.semantic.carbon_client import enrich_carbon_batches
from capwiki.semantic.providers import OllamaProvider

_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "when", "use", "used",
    "using", "your", "you", "are", "not", "can", "will", "all", "any", "has", "have",
    "more", "only", "also", "than", "then", "them", "they", "what", "how", "why", "who",
    "per", "con", "una", "uno", "del", "della", "delle", "degli", "nel", "nella", "che",
    "non", "come", "sono", "alla", "alle", "agli", "sul", "sulla", "tra", "fra", "senza",
    "skill", "skills", "file", "files", "tool", "tools", "code", "task", "tasks",
}


_BILINGUAL_MAP: dict[str, list[str]] = {
    "plan": ["piano di implementazione", "pianificazione", "scrivi piano", "implementation plan"],
    "planning": ["piano di implementazione", "pianificazione", "progettazione"],
    "debug": ["debug", "diagnosi bug", "trova causa errore", "root cause", "test fallito"],
    "debugging": ["debug sistematico", "analisi errore", "traccia bug", "root cause"],
    "test": ["test unitari", "tdd", "red green refactor", "scrivi test"],
    "tdd": ["test driven development", "test prima del codice", "red green refactor"],
    "brainstorm": ["esplora idee", "requisiti", "design iniziale", "progetta nuova feature"],
    "brainstorming": ["esplora idee", "requisiti", "progetta feature", "brainstorming"],
    "worktree": ["git worktree", "branch isolato", "workspace isolato", "lavoro in parallelo"],
    "worktrees": ["git worktree", "branch isolato", "workspace isolato"],
    "verify": ["verifica prima di completare", "controllo finale", "evidenze test"],
    "verification": ["verifica completamento", "controllo evidenze", "prove prima di chiudere"],
    "execute": ["esegui piano", "implementa piano", "esecuzione step"],
    "executing": ["esegui piano", "esecuzione piano implementazione"],
    "review": ["code review", "revisione codice", "controllo qualita"],
    "video": ["crea video", "montaggio video", "mp4", "hyperframes"],
    "obsidian": ["note obsidian", "vault obsidian", "markdown obsidian"],
    "canvas": ["mappa mentale", "diagramma visuale", "obsidian canvas"],
    "prompt": ["ottimizza prompt", "riscrivi prompt", "ingegneria prompt"],
    "graph": ["grafo conoscenza", "architettura codebase", "dipendenze codice"],
    "router": ["instrada task", "routing skill", "scegli skill"],
    "slop": ["scrittura umana", "togli tono ai", "testo naturale diretto"],
    "simple": ["soluzione semplice", "senza over-engineering", "minimo intervento", "yagni"],
    "colab": ["google colab", "gpu remota", "notebook colab"],
    "notebook": ["notebooklm", "fonti notebook", "memoria persistente"],
    "memory": ["memoria locale", "salva riassunto", "contesto persistente"],
    "security": ["sicurezza", "audit sicurezza", "vulnerabilita"],
    "plugin": ["gestione plugin", "crea plugin", "estensione"],
    "workflow": ["flusso lavoro", "automazione", "orchestrazione"],
    "subagent": ["subagenti paralleli", "delega agenti", "multi-agente"],
    "accessibility": ["accessibilita", "a11y", "contrasto aria"],
    "performance": ["prestazioni", "velocita", "ottimizzazione lcp"],
    "cookie": ["cookie", "sessione auth", "autenticazione"],
}


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", name.lower().strip()).strip("_")


def _dedup_list(items: list[str], limit: int = 16) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in items:
        s = re.sub(r"\s+", " ", str(raw or "")).strip()
        key = s.casefold()
        if s and len(s) >= 2 and key not in seen:
            seen.add(key)
            out.append(s)
            if len(out) >= limit:
                break
    return out


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    text = text.lstrip("\ufeff")
    if not text.startswith("---"):
        return {}, text
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", text, re.S)
    if not m:
        return {}, text
    raw_fm, body = m.group(1), m.group(2)
    fields: dict[str, Any] = {}
    current_key: str | None = None
    for line in raw_fm.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if re.match(r"^\s+-\s+", line) and current_key:
            val = re.sub(r"^\s+-\s+", "", line).strip().strip("\"'")
            fields.setdefault(current_key, [])
            if isinstance(fields[current_key], list):
                fields[current_key].append(val)
            continue
        if re.match(r"^\s+", line) and current_key and isinstance(fields.get(current_key), str):
            fields[current_key] = (fields[current_key] + " " + line.strip()).strip()
            continue
        kv = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if not kv:
            continue
        k, v = kv.group(1).strip().lower(), kv.group(2).strip()
        current_key = k
        if v in (">", "|", ">-", "|-", ""):
            fields[k] = ""
        elif v.startswith("[") and v.endswith("]"):
            fields[k] = [x.strip().strip("\"'") for x in v[1:-1].split(",") if x.strip()]
        else:
            fields[k] = v.strip("\"'")
    return fields, body


def extract_level1_deterministic(name: str, content: str) -> dict[str, Any]:
    """Level 1 deterministic extractor: 0 external deps, always populates non-empty fields."""
    fm, body = _parse_frontmatter(content)
    title = str(fm.get("name") or name).strip()
    desc = str(fm.get("description") or "").strip()
    tags = fm.get("tags") if isinstance(fm.get("tags"), list) else []
    category = str(fm.get("category") or "").strip()

    headings = [
        re.sub(r"[#*`]+", "", h).strip()
        for h in re.findall(r"^#{1,3}\s+(.+)$", body, re.M)
        if h.strip()
    ][:10]

    code_tokens = re.findall(r"`([A-Za-z0-9_./:-]{2,40})`", body)
    commands = _dedup_list(
        [c for c in code_tokens if not c.startswith(("http", "C:", "D:", "/"))],
        limit=10,
    )

    # Tokenize name + tags for high-precision bilingual alias expansion (avoid description noise)
    identity_words = [
        w.lower()
        for w in re.findall(r"[A-Za-zÀ-ÿ0-9][A-Za-zÀ-ÿ0-9_-]{2,}", " ".join([name.replace("-", " ").replace("_", " "), title, category, *tags]))
        if w.lower() not in _STOPWORDS
    ]
    # Tokenize name + description + tags + headings for domains/actions/objects
    seed_text = " ".join([name.replace("-", " ").replace("_", " "), title, desc, category, *tags, *headings[:5]])
    words = [
        w.lower()
        for w in re.findall(r"[A-Za-zÀ-ÿ0-9][A-Za-zÀ-ÿ0-9_-]{2,}", seed_text)
        if w.lower() not in _STOPWORDS
    ]

    bilingual_aliases: list[str] = [name, name.replace("-", " "), title]
    for t in tags:
        bilingual_aliases.append(str(t))
    for w in identity_words:
        for base_k, expansions in _BILINGUAL_MAP.items():
            if w == base_k or (w.startswith(base_k) and len(base_k) >= 4):
                bilingual_aliases.extend(expansions)
    bilingual_aliases.extend(headings[:3])
    bilingual_aliases.extend(commands[:3])

    domains = _dedup_list(
        ([category.lower()] if category else [])
        + [str(t).lower() for t in tags]
        + [w for w in words if len(w) >= 3][:6],
        limit=6,
    )
    if not domains:
        domains = [_slug(name) or "general"]

    capabilities = _dedup_list(
        ([desc[:220]] if desc else []) + headings[:4] + ([f"Uses tools/commands: {', '.join(commands[:4])}"] if commands else []),
        limit=6,
    )
    if not capabilities:
        capabilities = [f"Provides {name.replace('-', ' ')} workflow and instructions"]

    when_to_use = _dedup_list(
        ([desc[:200]] if desc else []) + [h for h in headings if len(h) > 6][:3],
        limit=4,
    )

    actions = _dedup_list(
        [w for w in words if w in {
            "create", "build", "debug", "test", "audit", "review", "plan", "execute",
            "verify", "route", "search", "extract", "render", "edit", "write", "fix",
            "migrate", "analyze", "design", "manage", "run", "sync", "generate",
        }],
        limit=5,
    ) or ["use", "run"]

    objects = _dedup_list(
        [w for w in words if w not in set(actions) and len(w) >= 3][:6],
        limit=6,
    ) or [_slug(name)]

    return {
        "domains": domains,
        "capabilities": capabilities,
        "aliases": _dedup_list(bilingual_aliases, limit=16),
        "actions": actions,
        "objects": objects,
        "when_to_use": when_to_use or capabilities[:2],
        "when_not_to_use": [],
        "commands": commands,
    }


def _build_local_llm_prompt(item: dict[str, str]) -> str:
    return (
        "Generate 8 to 12 short natural-language search aliases/intents in BOTH Italian and English "
        "that a developer would type to find this skill (do not just repeat the skill title).\n"
        'Return ONLY valid JSON: {"aliases": ["..."], "domains": ["..."], "when_to_use": ["..."]}.\n\n'
        f"SKILL: {item['name']}\n{item['excerpt'][:1800]}\n"
    )


def _merge_level2(l1: dict[str, Any], l2: dict[str, Any]) -> dict[str, Any]:
    merged = dict(l1)
    for field, limit in (("aliases", 20), ("domains", 8), ("when_to_use", 6), ("capabilities", 8)):
        extra = l2.get(field)
        if isinstance(extra, list) and extra:
            merged[field] = _dedup_list(list(l1.get(field, [])) + [str(x) for x in extra], limit=limit)
    return merged


def _level1_enrich(skill: dict[str, Any]) -> dict[str, Any]:
    name = str(skill.get("name") or "")
    content = str(skill.get("content") or skill.get("body") or "")
    return {
        **extract_level1_deterministic(name, content),
        "canonical_skill_id": skill["canonical_id"],
        "name": name,
        "slug": _slug(name),
        "tier": skill.get("tier", "hot"),
        "sha256": skill.get("sha256", ""),
        "enrichment_level": "deterministic_l1",
    }


def _level2_llm_metadata(
    skill: dict[str, Any],
    *,
    provider: str,
    endpoint: str | None,
    model: str | None,
    api_key_env: str | None,
    remote_consent_granted: bool,
) -> dict[str, Any] | None:
    prompt = _build_local_llm_prompt({
        "name": str(skill.get("name") or ""),
        "excerpt": str(skill.get("content") or skill.get("body") or skill.get("description") or ""),
    })
    try:
        if provider == "ollama":
            client = OllamaProvider(
                endpoint=endpoint or "http://127.0.0.1:11434",
                remote_consent_granted=remote_consent_granted,
            )
            if not client._endpoint_allowed():
                return None
            url = client.endpoint + "/api/generate"
            body = json.dumps({"model": model or "llama3.2", "prompt": prompt, "format": "json", "stream": False, "options": {"temperature": 0.2}}).encode("utf-8")
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            with client._open(req, timeout=30.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                raw = str(data.get("response", ""))
                parsed = json.loads(raw[raw.find("{") : raw.rfind("}") + 1])
                return parsed if isinstance(parsed, dict) else None
        if provider == "openai_compat":
            if not remote_consent_granted:
                return None
            key = os.environ.get(api_key_env or "OPENAI_API_KEY", "").strip()
            if not key or not endpoint:
                return None
            body = json.dumps(
                {"model": model or "gpt-4o-mini", "messages": [{"role": "user", "content": prompt}], "temperature": 0}
            ).encode("utf-8")
            req = urllib.request.Request(
                endpoint.rstrip("/") + "/chat/completions",
                data=body,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                raw = str(data["choices"][0]["message"]["content"])
                parsed = json.loads(raw[raw.find("{") : raw.rfind("}") + 1])
                return parsed if isinstance(parsed, dict) else None
    except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError, TypeError):
        return None
    return None


def build_semantic_overlay(
    skills: list[dict[str, Any]],
    *,
    overlay_path: Path,
    cache_path: Path,
    enrich_provider: str = "deterministic",
    remote_consent_granted: bool = False,
    endpoint: str | None = None,
    model: str | None = None,
    api_key_env: str | None = None,
    vertex_project: str | None = None,
    vertex_location: str | None = None,
) -> dict[str, Any]:
    """Incrementally build and cache the user's semantic overlay from discovered skills."""
    cache: dict[str, dict[str, Any]] = {}
    if cache_path.is_file():
        try:
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cache = loaded
        except (json.JSONDecodeError, OSError):
            cache = {}

    provider_identity = {
        "schema": 3,
        "provider": enrich_provider,
        "endpoint": hashlib.sha256((endpoint or "").encode("utf-8")).hexdigest(),
        "model": model,
        "credential_env": api_key_env,
        "remote_consent": remote_consent_granted,
        "vertex_project": hashlib.sha256((vertex_project or "").encode("utf-8")).hexdigest(),
        "vertex_location": vertex_location,
    }
    def identity(skill):
        return skill.get("sha256") or hashlib.sha256(str(skill).encode("utf-8")).hexdigest()

    def cached_record(cid, sha):
        cached = cache.get(cid)
        if (
            isinstance(cached, dict)
            and cached.get("sha256") == sha
            and cached.get("provider_identity") == provider_identity
            and isinstance(cached.get("record"), dict)
        ):
            return cached["record"]
        return None

    carbon_metadata = {}
    if enrich_provider == "vertex_carbon" and remote_consent_granted:
        carbon_metadata = enrich_carbon_batches(
            [
                {
                    "slug": skill["canonical_id"],
                    "name": skill["name"],
                    "excerpt": str(skill.get("content") or skill.get("body") or skill.get("description") or "")[:1800],
                }
                for skill in sorted(skills, key=lambda skill: skill["canonical_id"])
                if cached_record(skill["canonical_id"], identity(skill)) is None
            ],
            model=model, project=vertex_project, location=vertex_location,
            remote_consent_granted=remote_consent_granted,
        )

    entries: list[dict[str, Any]] = []
    cache_hits = 0
    cache_misses = 0
    new_cache: dict[str, dict[str, Any]] = {}
    for skill in sorted(skills, key=lambda item: item["canonical_id"]):
        cid = skill["canonical_id"]
        sha = identity(skill)
        cached = cached_record(cid, sha)
        if cached is not None:
            rec = cached
            cache_hits += 1
        else:
            rec = _level1_enrich(skill)
            extra = None
            if enrich_provider == "vertex_carbon":
                extra = carbon_metadata.get(cid)
            elif enrich_provider != "deterministic":
                extra = _level2_llm_metadata(
                    skill,
                    provider=enrich_provider,
                    endpoint=endpoint,
                    model=model,
                    api_key_env=api_key_env,
                    remote_consent_granted=remote_consent_granted,
                )
            if extra:
                merged = _merge_level2(rec, extra)
                if merged != rec:
                    rec = {**merged, "enrichment_level": f"llm_{enrich_provider}"}
            cache_misses += 1
        if enrich_provider == "deterministic" or rec["enrichment_level"] != "deterministic_l1":
            new_cache[cid] = {"sha256": sha, "provider_identity": provider_identity, "record": rec}
        entries.append(rec)

    payload = {
        "schema_version": 1,
        "enrichment_provider": enrich_provider,
        "skills_count": len(entries),
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "skills": entries,
    }
    overlay_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(overlay_path, json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    _atomic_write_text(cache_path, json.dumps(new_cache, indent=2, ensure_ascii=False) + "\n")
    return payload
