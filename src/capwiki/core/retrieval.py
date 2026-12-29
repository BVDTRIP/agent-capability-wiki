import copy
import json
import re
import sqlite3
import subprocess
import threading
from pathlib import Path

import yaml

from capwiki.core.source_policy_superpowers import excluded_record
from capwiki.core.client_inventory import resolve_resource, resource_kind
from capwiki.core.context_reranker import build_semantic_profile, classify_task_context, rerank_candidates, score_candidate
from capwiki.core.native_retrieval import blend, search
from capwiki.core.phase0_binding import CanonicalInventory, current_revision
from capwiki.core.wiki_index import WikiIndex
from capwiki.core.registry import normalized


TOKEN = r"[@$]?[\w-]+(?:/[\w-]+)?(?:@[\w.\-]+)?(?::[\w-]+(?:@[\w-]+)?)?"
DIRECTIVE = re.compile(
    r"(?:^|[,;.]\s*|\b(?:poi|quindi|dopo|inoltre|ora|adesso|per favore|please|puoi|can you|then|and then|now)\s+)"
    r"\b(?:usa|utilizza|applica|use|apply|carica|load)\s+",
    re.IGNORECASE,
)
CONNECTOR = re.compile(r"\s*(?:,\s*(?:(?:e|and)\s+)?|\s+(?:e|and)\s+)")
NEGATION_BEFORE_DIRECTIVE = re.compile(
    r"(?:^|[,;.]\s*|\b(?:ma|but)\s+)(?:non|senza|evita|not|without|don't|avoid)\s+(?:usare|utilizzare|applicare|caricare|use|apply|load)?\s*$",
    re.IGNORECASE,
)
LIST_STOP_WORDS = frozenset({
    "senza", "without", "not", "non", "ma", "but", "evita", "avoid",
    "per", "con", "su", "in", "di", "a", "da", "tra", "fra", "che", "quando", "se", "prima", "dopo",
    "for", "to", "with", "on", "from", "that", "which", "when", "if", "before", "after", "while",
    "poi", "quindi", "inoltre", "ora", "adesso", "then", "now", "also",
    "correggi", "verifica", "analizza", "scrivi", "crea", "esegui", "controlla", "migliora", "aggiorna", "spiega",
    "fix", "check", "analyze", "write", "create", "run", "build", "review", "update", "test", "explain", "debug",
})
EXCLUSION_RE = re.compile(
    r"\b(?:senza|without|evita|avoid|non\s+usare|don't\s+use)\s+(" + TOKEN + r")",
    re.IGNORECASE,
)


def excluded_requests(query):
    found = []
    for match in EXCLUSION_RE.finditer(query or ""):
        cleaned = match.group(1).lstrip("$@")
        if cleaned.casefold() not in LIST_STOP_WORDS and cleaned not in found:
            found.append(cleaned)
    return found


def explicit_requests(registry, query, aliases):
    requests = []
    for directive in DIRECTIVE.finditer(query):
        prefix = query[:directive.start()]
        # Reject negated directives like "Non usare X" or "senza usare X"
        clause_prefix = re.split(r"[,;.]", prefix)[-1]
        if re.search(r"\b(?:non|senza|evita|not|without|don't|avoid)\s*$", clause_prefix, re.IGNORECASE):
            continue
        remaining = query[directive.end():].replace("`", "")
        while match := re.match(TOKEN, remaining):
            name = match[0]
            if name.casefold() in LIST_STOP_WORDS:
                break
            end_pos = match.end()
            # Check for two-word spaced skill name (e.g. "Systematic Debugging" -> "systematic-debugging")
            next_space = re.match(r"\s+(" + TOKEN + r")", remaining[end_pos:])
            if next_space and next_space.group(1).casefold() not in LIST_STOP_WORDS:
                combined = f"{name}-{next_space.group(1)}".lstrip("$@")
                if normalized(combined) in aliases or registry.resolve([combined])[0]["matches"]:
                    name = combined.lower()
                    end_pos += next_space.end()
            cleaned = name.lstrip("$@")
            if cleaned not in requests:
                requests.append(cleaned)
            connector = CONNECTOR.match(remaining, end_pos)
            if not connector:
                break
            remaining = remaining[connector.end():]
    if requests:
        return requests
    raw = query.strip().strip("`")
    if re.fullmatch(TOKEN, raw) and (
        raw.startswith(("$", "@"))
        or resource_kind(raw)
        or normalized(raw) in aliases
        or registry.resolve([raw])[0]["matches"]
    ):
        return [raw.lstrip("$@")]
    return []


def knowledge(registry, directory):
    documents, diagnostics = {}, []
    if directory is None:
        return documents, diagnostics
    inventory = CanonicalInventory.for_directory(directory)
    for page in sorted(directory.glob("*.md")):
        try:
            lines = page.read_text(encoding="utf-8-sig").splitlines()
            if not lines or lines[0] != "---":
                raise ValueError("missing frontmatter")
            end = lines.index("---", 1)
            fields = yaml.safe_load("\n".join(lines[1:end]))
            if not isinstance(fields, dict):
                raise ValueError("invalid frontmatter")
            for key in ("capability", "registry_id", "source_revision", "summary"):
                if not isinstance(fields.get(key), str) or not fields[key].strip():
                    raise ValueError(f"missing {key}")
            if fields.get("canonical_id") == fields["registry_id"]:
                revisions = inventory.skill_matches(registry, fields)
            else:
                revisions = [
                    item for item in registry.resolve([fields["capability"]])[0]["matches"]
                    if item["identity"] == fields["registry_id"] and item["digest"] == fields["source_revision"]
                ]
            if len(revisions) != 1:
                status = "AMBIGUOUS_SOURCE" if revisions else "STALE_SOURCE"
                diagnostics.append({"page": str(page), "status": status})
                continue
            current = revisions[0]
            if not current_revision(current["path"], fields["source_revision"]):
                diagnostics.append({"page": str(page), "status": "STALE_SOURCE"})
                continue
            if fields["registry_id"] in documents:
                diagnostics.append({"page": str(page), "status": "DUPLICATE_PAGE"})
                continue
            aliases = fields.get("aliases", [])
            if not isinstance(aliases, list) or not all(isinstance(alias, str) and alias.strip() for alias in aliases):
                raise ValueError("invalid aliases")
            documents[fields["registry_id"]] = (current, fields["summary"], str(page), aliases)
        except (OSError, ValueError, yaml.YAMLError) as exc:
            diagnostics.append({"page": str(page), "status": "INVALID_PAGE", "error": str(exc)})
    return documents, diagnostics


STOPWORDS = frozenset({
    # Italian function words
    "a", "ad", "al", "alla", "alle", "allo", "che", "chi", "ci", "come", "con", "da", "dal", "dalla",
    "dalle", "dallo", "dei", "del", "della", "delle", "dello", "di", "e", "ed", "fra", "gli", "ha",
    "hanno", "ho", "i", "il", "in", "la", "le", "li", "lo", "ma", "mi", "ne", "nei", "nel", "nella",
    "nelle", "nello", "non", "o", "per", "piu", "più", "quale", "quali", "se", "si", "spiega", "su",
    "sul", "sulla", "sulle", "sullo", "tra", "un", "una", "uno", "vi",
    # English function words
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "for", "from", "has", "have", "how",
    "in", "is", "it", "of", "on", "or", "that", "the", "this", "to", "what", "when", "where",
    "which", "who", "why", "with",
})


def _content_terms(query):
    return [
        t for t in dict.fromkeys(re.findall(r"[^\W_]+", query.casefold()))
        if len(t) >= 3 and t not in STOPWORDS
    ]


_PLURAL_KEY_EXCEPTIONS = {
    "caches": "cache",
    "cookies": "cookie",
    "news": "news",
    "series": "series",
    "species": "species",
}


def _plural_key(term):
    """Treat common English singular and plural forms as one lexical match."""
    if term in _PLURAL_KEY_EXCEPTIONS:
        return _PLURAL_KEY_EXCEPTIONS[term]
    if len(term) > 4 and term.endswith("ies"):
        return term[:-3] + "y"
    if len(term) > 4 and term.endswith(("ches", "shes", "sses", "xes", "zzes")):
        return term[:-2]
    # Keep short technical identifiers distinct, e.g. NAT and NATS.
    if len(term) > 4 and term.endswith("s") and not term.endswith(("ss", "us", "is")):
        return term[:-1]
    return term


def recommendations(registry, documents, query, limit, context=""):
    raw_terms = _content_terms(query)
    task_ctx = classify_task_context(query, context=context or "")
    expanded_clean = [
        t for t in dict.fromkeys(raw_terms + task_ctx.expanded_terms)
        if len(t) >= 2 and t not in STOPWORDS
    ]
    safe_terms = [sub for t in expanded_clean for sub in re.findall(r"[a-z0-9]+", t.casefold()) if len(sub) >= 2]
    safe_terms = list(dict.fromkeys(safe_terms))
    if not safe_terms or limit <= 0:
        return []
    query_forms = {term: _plural_key(term) for term in safe_terms}
    query_keys = set(query_forms.values())
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute(
            "CREATE VIRTUAL TABLE search USING fts5("
            "name, description, summary, page UNINDEXED, "
            "tokenize = 'porter unicode61 remove_diacritics 2')"
        )
        rows = registry.db.execute("SELECT name, description, path, plugin FROM skills")
        records = {(row["name"], row["description"]) for row in rows
                   if not excluded_record(dict(row)) and registry.available_path(row["path"])}
        connection.executemany("INSERT INTO search VALUES (?, ?, '', '')", sorted(records))
        connection.executemany(
            "INSERT INTO search VALUES (?, ?, ?, ?)",
            ((row["name"], row["description"], summary, page) for row, summary, page, _ in documents.values()),
        )
        expression = " OR ".join(f'"{term}"' for term in safe_terms)
        hits = connection.execute(
            "SELECT name, description, summary, page, bm25(search, 4, 1, 2) AS score FROM search "
            "WHERE search MATCH ? ORDER BY score, name, page",
            (expression,),
        )
        candidates = {}
        for name, description, summary, page, score in hits:
            if name in candidates:
                continue
            if len(raw_terms) >= 2 and not page and score > -9.5:
                blob_tokens = set(re.findall(r"[^\W_]+", f"{name} {description} {summary}".casefold()))
                exact_keys = {query_forms[term] for term in query_forms.keys() & blob_tokens}
                if len(exact_keys) < 2:
                    candidate_keys = {_plural_key(term) for term in blob_tokens}
                    if len(query_keys & candidate_keys) < 2:
                        continue
            if not registry.resolve([name])[0]["matches"]:
                continue
            candidates[name] = {
                "name": name,
                "wiki_page": page or None,
                "score": score,
                "client_tier": 2,
                "semantic_profile": build_semantic_profile(
                    name=name,
                    summary=f"{description} {summary}".strip(),
                ),
            }
        reranked = rerank_candidates(task_ctx, list(candidates.values()))
        out = []
        for item in reranked[:limit]:
            out.append({
                "name": item["name"],
                "wiki_page": item["wiki_page"],
                "score": item["score"],
                "matched_domain": item.get("matched_domain"),
                "reason": item.get("reason"),
            })
        return out
    finally:
        connection.close()


DEFAULT_WORKFLOWS_PATH = Path(__file__).resolve().parent / "workflows.json"
_WORKFLOW_CACHE = {"key": None, "data": []}
_WORKFLOW_CACHE_LOCK = threading.Lock()


def _keyword_matches(keyword: str, text: str) -> bool:
    kw = (keyword or "").strip()
    if not kw or not text:
        return False
    pattern = rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _safe_mtime_ns(path: Path | None) -> int | None:
    if path is None:
        return None
    try:
        return path.stat().st_mtime_ns if path.is_file() else None
    except OSError:
        return None


def _valid_workflow_id(wf) -> str | None:
    if not isinstance(wf, dict):
        return None
    wf_id = wf.get("id")
    if isinstance(wf_id, str) and wf_id.strip():
        return wf_id.strip()
    return None


def load_workflows(workflows_path=None, vault=None):
    path = Path(workflows_path) if workflows_path else DEFAULT_WORKFLOWS_PATH
    local_path = (Path(vault) / "output/workflows.local.json") if vault is not None else None
    base_mtime = _safe_mtime_ns(path)
    local_mtime = _safe_mtime_ns(local_path)
    if base_mtime is None and local_mtime is None:
        return []
    cache_key = (path, base_mtime, local_path if local_mtime is not None else None, local_mtime)
    with _WORKFLOW_CACHE_LOCK:
        if _WORKFLOW_CACHE["key"] == cache_key:
            return copy.deepcopy(_WORKFLOW_CACHE["data"])

    base_workflows = []
    if base_mtime is not None:
        try:
            raw_base = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(raw_base, dict) and isinstance(raw_base.get("workflows"), list):
                base_workflows = [wf for wf in raw_base["workflows"] if _valid_workflow_id(wf)]
        except (OSError, ValueError):
            base_workflows = []

    merged = list(base_workflows)
    if local_mtime is not None and local_path is not None:
        try:
            raw_local = json.loads(local_path.read_text(encoding="utf-8-sig"))
            local_workflows = raw_local.get("workflows", []) if isinstance(raw_local, dict) else []
            if isinstance(local_workflows, list):
                index_by_id = {}
                for idx, wf in enumerate(merged):
                    wf_id = _valid_workflow_id(wf)
                    if wf_id is not None:
                        index_by_id[wf_id] = idx
                for lwf in local_workflows:
                    wf_id = _valid_workflow_id(lwf)
                    if wf_id is None:
                        continue
                    if wf_id in index_by_id:
                        merged[index_by_id[wf_id]] = lwf
                    else:
                        index_by_id[wf_id] = len(merged)
                        merged.append(lwf)
        except (OSError, ValueError):
            pass

    with _WORKFLOW_CACHE_LOCK:
        _WORKFLOW_CACHE["key"] = cache_key
        _WORKFLOW_CACHE["data"] = copy.deepcopy(merged)
    return copy.deepcopy(merged)


def validate_workflows(registry, workflows_path=None, vault=None):
    """Verify every skill_name referenced in workflows.json exists in the skill registry."""
    missing = []
    workflows = load_workflows(workflows_path, vault=vault)
    for wf in workflows:
        for step in wf.get("steps", []):
            skill = step.get("skill_name", "")
            if not skill or not registry.resolve([skill])[0]["matches"]:
                missing.append({"workflow": wf.get("id"), "skill_name": skill})
    return {"valid": not missing, "workflow_count": len(workflows), "missing_skills": missing}


def suggest_workflow(requested, recs, excluded_keys, *, query="", workflows_path=None, vault=None, client=None):
    """Match a declarative workflow template from workflows.json by active skills or IT/EN keywords."""
    workflows = load_workflows(workflows_path, vault=vault)
    if not workflows:
        return None
    names = {normalized(r["requested"]) for r in requested} | {normalized(r["name"]) for r in recs}
    q_text = query or ""
    norm_client = str(client).strip().lower().replace("_", "-") if client else None
    best = None
    best_score = 0
    for wf in workflows:
        if not isinstance(wf, dict) or not wf.get("id"):
            continue
        runtime_scope = wf.get("runtime_scope")
        if norm_client and isinstance(runtime_scope, list) and runtime_scope:
            allowed = {str(c).strip().lower().replace("_", "-") for c in runtime_scope}
            if norm_client not in allowed:
                continue
        raw_steps = wf.get("steps")
        step_list = raw_steps if isinstance(raw_steps, list) else []
        step_skills = [
            normalized(s["skill_name"])
            for s in step_list
            if isinstance(s, dict) and isinstance(s.get("skill_name"), str) and s["skill_name"].strip()
        ]
        skill_hits = sum(1 for s in step_skills if s in names)
        raw_kws = wf.get("trigger_keywords")
        kw_list = raw_kws if isinstance(raw_kws, list) else []
        kw_hits = sum(1 for kw in kw_list if isinstance(kw, str) and _keyword_matches(kw, q_text))
        score = skill_hits * 3 + kw_hits * 2
        if score > best_score:
            best_score = score
            best = wf
    if not best:
        return None
    raw_max = best.get("max_skills_per_step", 1)
    try:
        max_per_step = max(1, int(raw_max)) if not isinstance(raw_max, bool) else 1
    except (TypeError, ValueError):
        max_per_step = 1
    role_counts: dict[str, int] = {}
    seen_role_skill: set[tuple[str, str]] = set()
    steps = []
    raw_best_steps = best.get("steps")
    for s in (raw_best_steps if isinstance(raw_best_steps, list) else []):
        if not isinstance(s, dict):
            continue
        skill_name = s.get("skill_name")
        role = s.get("role")
        if not isinstance(skill_name, str) or not skill_name.strip():
            continue
        if not isinstance(role, str) or not role.strip():
            continue
        norm_skill = normalized(skill_name)
        role_key = role.strip().casefold()
        if norm_skill in excluded_keys:
            continue
        if (role_key, norm_skill) in seen_role_skill:
            continue
        if role_counts.get(role_key, 0) >= max_per_step:
            continue
        seen_role_skill.add((role_key, norm_skill))
        role_counts[role_key] = role_counts.get(role_key, 0) + 1
        entry = {"role": role, "skill_name": skill_name}
        if "canonical_id" in s and s["canonical_id"] is not None:
            entry["canonical_id"] = s["canonical_id"]
        if "fallback_skill" in s and s["fallback_skill"] is not None:
            entry["fallback_skill"] = s["fallback_skill"]
        steps.append(entry)
    complementary = [
        s["skill_name"] for s in steps
        if normalized(s["skill_name"]) not in names
    ]
    return {
        "pattern": best["id"],
        "max_skills_per_step": max_per_step,
        "complementary": complementary,
        "steps": [s["role"] for s in steps],
        "ordered_steps": steps,
    }


def _match_tier(match, caller_client):
    source = str(match.get("source") or "").casefold()
    path = str(match.get("path") or "").casefold()
    is_cold = ("_cold" in path or "cold-skills" in path or source.startswith(("cold", "awesome_index")))
    if is_cold:
        return 5
    if caller_client == "antigravity":
        if source.startswith("antigravity_active"):
            return 0
        if source.startswith("antigravity_plugins") or "\\.gemini\\config\\plugins\\" in path:
            return 1
        if source.startswith(("antigravity_builtin", "antigravity_warm", "shared_warm", "builtin")):
            return 2
        if source.startswith("plugin_cache") or match.get("plugin"):
            return 3
        if source.startswith(("codex", "opencode", "claude_code")):
            return 4
        return 2
    if caller_client == "codex":
        if source.startswith("codex") and "plugin" not in source:
            return 0
        if source.startswith("plugin_cache") or "\\.codex\\plugins\\" in path:
            return 1
        if source.startswith("shared_warm"):
            return 2
        if source.startswith("antigravity_plugins") or match.get("plugin"):
            return 3
        if source.startswith(("antigravity", "opencode", "claude_code")):
            return 4
        return 2
    if caller_client == "opencode":
        if source.startswith("opencode") or "\\.config\\opencode\\" in path or "/.config/opencode/" in path:
            return 0
        if source.startswith("shared_warm") or "\\.agents\\skills\\" in path or "/.agents/skills/" in path:
            return 1
        if source.startswith(("plugin_cache", "antigravity_plugins")) or match.get("plugin"):
            return 2
        if source.startswith(("antigravity", "codex", "claude_code", "builtin")):
            return 3
        return 3
    if caller_client == "claude-code":
        if source.startswith("claude_code") or "\\.claude\\" in path or "/.claude/" in path:
            return 0
        if source.startswith("shared_warm") or "\\.agents\\skills\\" in path or "/.agents/skills/" in path:
            return 1
        if source.startswith(("plugin_cache", "antigravity_plugins")) or match.get("plugin"):
            return 2
        if source.startswith(("antigravity", "codex", "opencode", "builtin")):
            return 3
        return 3
    return 2


def route(
    registry,
    wiki_directory,
    query,
    explicit_names=None,
    limit=5,
    *,
    native_vault=None,
    native_search=search,
    client_catalog=None,
    excluded_names=None,
    discover_additional=True,
    wiki_index=None,
    dedup=True,
    rank_candidates=None,
    context="",
    vault=None,
    client=None,
):
    if wiki_index is None and wiki_directory is not None and native_vault is None:
        directory = Path(wiki_directory).resolve()
        if directory.parts[-3:-1] == ("wiki", "entities"):
            inferred_vault = directory.parents[2]
            if (inferred_vault / "output/phase0-canonical-inventory.json").is_file():
                from contextlib import closing

                with closing(WikiIndex(inferred_vault, registry, client_catalog)) as index:
                    index.ensure()
                    return route(
                        registry, wiki_directory, query, explicit_names, limit,
                        client_catalog=client_catalog, excluded_names=excluded_names,
                        discover_additional=discover_additional, wiki_index=index,
                        dedup=dedup, rank_candidates=rank_candidates, context=context,
                        vault=vault or inferred_vault, client=client,
                    )
    documents, diagnostics = knowledge(registry, wiki_directory) if wiki_index is None else ({}, [])
    aliases = wiki_index if wiki_index is not None else {}
    for row, _, page, names in documents.values():
        for name in names:
            aliases.setdefault(normalized(name), []).append({**row, "alias_source": page})
    excluded = excluded_requests(query) if excluded_names is None else list(excluded_names)
    excluded_keys = {normalized(name) for name in excluded}
    excluded_identities = set()
    excluded_paths = set()
    for ex_name in excluded:
        exact_excluded = wiki_index.exact(ex_name) if wiki_index is not None and "::" in ex_name else None
        ex_res = (exact_excluded or {}).get("resolution") or registry.resolve([ex_name])[0]
        ex_matches = list(ex_res.get("matches", []))
        if not ex_matches:
            ex_matches = list(aliases.get(normalized(ex_name), []))
        for m in ex_matches:
            if m.get("name"):
                excluded_keys.add(normalized(m["name"]))
            if m.get("key"):
                excluded_keys.add(m["key"])
            if m.get("identity"):
                excluded_identities.add(m["identity"])
            if m.get("path"):
                excluded_paths.add(str(m["path"]).casefold())
            for loc in m.get("locations", []):
                excluded_paths.add(str(loc).casefold())

    explicit_raw = explicit_requests(registry, query, aliases) if explicit_names is None else list(explicit_names)
    requested = []
    for name in explicit_raw:
        if normalized(name) in excluded_keys:
            diagnostics.append({"status": "EXCLUSION_CONFLICT", "requested": name, "excluded_by": name})
            requested.append({"requested": name, "status": "CONFLICT", "reason": "EXCLUDED_CONFLICT", "matches": []})
            continue
        exact = wiki_index.exact(name) if wiki_index is not None and "::" in name else None
        if exact and exact.get("resolution"):
            result = {"requested": name, **exact["resolution"]}
        else:
            result = resolve_resource(name, client_catalog) or registry.resolve([name])[0]
        if "kind" not in result and not result["matches"]:
            matches = aliases.get(normalized(result["requested"]), [])
            if matches:
                result["matches"] = matches
                result["status"] = "FOUND" if len(matches) == 1 else "AMBIGUOUS"
        # Check if any resolved match conflicts with excluded identities/keys/paths
        if result.get("matches"):
            remaining_matches = []
            conflicted = False
            for m in result["matches"]:
                m_keys = {normalized(m["name"])} if m.get("name") else set()
                if m.get("key"):
                    m_keys.add(m["key"])
                m_paths = {str(m.get("path", "")).casefold()} | {str(l).casefold() for l in m.get("locations", [])}
                if (
                    (m_keys & excluded_keys)
                    or (m.get("identity") in excluded_identities)
                    or (m_paths & excluded_paths)
                ):
                    conflicted = True
                else:
                    remaining_matches.append(m)
            if conflicted and not remaining_matches:
                diagnostics.append({"status": "EXCLUSION_CONFLICT", "requested": name, "excluded_by": excluded})
                result["matches"] = []
                result["status"] = "CONFLICT"
                result["reason"] = "EXCLUDED_CONFLICT"
            elif conflicted:
                result["matches"] = remaining_matches
                result["status"] = "FOUND" if len(remaining_matches) == 1 else "AMBIGUOUS"
        if (
            "kind" not in result
            and result.get("status") == "AMBIGUOUS"
            and len(result.get("matches", [])) > 1
            and isinstance(client_catalog, dict)
        ):
            caller_client = client_catalog.get("client")
            scored = [(_match_tier(m, caller_client), m) for m in result["matches"]]
            best_tier = min(t for t, _ in scored)
            winners = [m for t, m in scored if t == best_tier]
            if len(winners) == 1:
                result["matches"] = winners
                result["status"] = "FOUND"
                result["disambiguated_from"] = len(scored)
        if wiki_index is not None and result.get("status") == "FOUND" and len(result.get("matches", [])) == 1:
            match = result["matches"][0]
            if match.get("variant_id") and not match.get("canonical_id"):
                bindings = wiki_index.get(normalized(match["name"]), [])
                ids = {binding["canonical_id"] for binding in bindings
                       if binding.get("variant_id") == match["variant_id"] and binding.get("canonical_id")}
                if len(ids) == 1:
                    result["matches"] = [{**match, "canonical_id": ids.pop()}]
        # A configured facade must not describe a Registry match as loadable
        # without the original current canonical Wiki binding.
        if rank_candidates is not None and "kind" not in result and result.get("status") == "FOUND":
            matches = result.get("matches", [])
            match = matches[0] if len(matches) == 1 else {}
            exact = wiki_index.exact(match["canonical_id"]) if match.get("canonical_id") else None
            verified = (exact.get("resolution") or {}).get("matches", []) if exact else []
            if not (len(verified) == 1 and verified[0].get("variant_id") == match.get("variant_id")
                    and (exact["resolution"] or {}).get("status") == "FOUND"):
                result["matches"] = []
                result["status"] = "NOT_LOADABLE"
            else:
                result["matches"] = verified
        requested.append(result)

    blocked_names = set()
    if rank_candidates is not None:
        for request in requested:
            if "kind" not in request and request["status"] in {"AMBIGUOUS", "CONFLICT", "NOT_LOADABLE"}:
                blocked_names.add(normalized(request["requested"]))
                blocked_names.update(normalized(match["name"]) for match in request.get("matches", []) if match.get("name"))

    def candidate_allowed(item):
        if normalized(item["name"]) in excluded_keys or normalized(item["name"]) in blocked_names:
            return False
        item_matches = (item.get("resolution") or {}).get("matches", [])
        return not any(
            m.get("identity") in excluded_identities or
            str(m.get("path", "")).casefold() in excluded_paths
            for m in item_matches
        )

    if discover_additional:
        ranking_limit = limit + len(excluded_keys)
        ranked = (
            wiki_index.search(_content_terms(query), ranking_limit, excluded=excluded_keys, dedup=dedup,
                              rank_candidates=rank_candidates, candidate_allowed=candidate_allowed, query=query, context=context)
            if wiki_index is not None else recommendations(registry, documents, query, ranking_limit, context=context)
        )
        filtered_query = " ".join(_content_terms(query))
        if native_vault is not None and documents and filtered_query and limit > 0:
            try:
                ranked = blend(
                    native_vault,
                    documents,
                    ranked,
                    native_search(native_vault, filtered_query, limit + len(excluded_keys)),
                    limit + len(excluded_keys),
                )
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                diagnostics.append({"status": "NATIVE_SEARCH_UNAVAILABLE", "reason": type(exc).__name__})
        filtered_ranked = []
        for item in ranked:
            if normalized(item["name"]) in excluded_keys:
                continue
            if wiki_index is not None:
                item_matches = (item.get("resolution") or {}).get("matches", [])
            else:
                item_matches = registry.resolve([item["name"]])[0].get("matches", [])
            if any(
                (m.get("identity") in excluded_identities)
                or (str(m.get("path", "")).casefold() in excluded_paths)
                for m in item_matches
            ):
                continue
            filtered_ranked.append(item)
            if len(filtered_ranked) >= limit:
                break
        ranked = filtered_ranked
    else:
        ranked = []
    out = {
        "requested": requested,
        "excluded": excluded,
        "recommendations": ranked,
        "diagnostics": diagnostics,
    }
    if discover_additional:
        eff_client = client or (client_catalog.get("client") if isinstance(client_catalog, dict) else None)
        eff_vault = vault or (getattr(wiki_index, "vault", None) if wiki_index is not None else None) or native_vault
        if eff_vault is None and wiki_directory is not None:
            _dir = Path(wiki_directory).resolve()
            if _dir.parts[-3:-1] == ("wiki", "entities"):
                eff_vault = _dir.parents[2]
        wf = suggest_workflow(requested, ranked, excluded_keys, query=query, vault=eff_vault, client=eff_client)
        if wf is not None:
            out["workflow"] = wf
        if wiki_index is not None:
            related = []
            seen = set()
            for item in ranked:
                for cid in item["graph_neighbors"]:
                    if cid in seen:
                        continue
                    seen.add(cid)
                    target = wiki_index.exact(cid)
                    if (target and normalized(target["name"]) not in excluded_keys
                            and (target.get("resolution") or {}).get("status") == "FOUND"):
                        related.append({"source": item["canonical_id"], "target": cid,
                                        "name": target["name"], "wiki_page": target["wiki_page"]})
                    if len(related) >= limit:
                        break
                if len(related) >= limit:
                    break
            if related:
                out["workflow_candidates"] = related
    return out


def route_structured(
    registry,
    wiki_directory,
    payload,
    *,
    limit=5,
    native_vault=None,
    native_search=search,
    client_catalog=None,
    wiki_index=None,
    dedup=True,
    rank_candidates=None,
    context="",
    vault=None,
    client=None,
):
    return route(
        registry,
        wiki_directory,
        payload.get("task", ""),
        explicit_names=payload.get("requested", []),
        limit=limit,
        native_vault=native_vault,
        native_search=native_search,
        client_catalog=client_catalog,
        excluded_names=payload.get("excluded", []),
        discover_additional=bool(payload.get("discover_additional", True)),
        wiki_index=wiki_index,
        dedup=dedup,
        rank_candidates=rank_candidates,
        context=context or str(payload.get("context") or ""),
        vault=vault,
        client=client,
    )


def verified_skill_binding(reg, index, skill, excluded=()):
    result = route_structured(
        reg, index.wiki / "entities/capabilities",
        {"requested": [skill], "excluded": list(excluded), "discover_additional": False},
        wiki_index=index, client_catalog=index.catalog,
    )["requested"][0]
    matches = result.get("matches", [])
    if result.get("status") != "FOUND" or len(matches) != 1:
        return None
    match = matches[0]
    cid = match.get("canonical_id")
    exact = index.exact(cid) if cid else None
    if not exact or (exact.get("resolution") or {}).get("status") != "FOUND":
        return None
    verified = exact["resolution"]["matches"][0]
    return verified if verified["variant_id"] == match["variant_id"] else None


class VerifiedRanking:
    """Optional embedding and usage ranking over the original WikiIndex candidates."""

    def __init__(self, *, query, provider, vectors, model, memory, fusion, context=""):
        self.query = query
        self.context = context
        self.provider = provider
        self.vectors = vectors
        self.model = model
        self.memory = memory
        self.fusion = fusion
        self.mode = "degraded_lexical"
        self.semantic_status = "not_requested"

    def __call__(self, index, lexical, allowed, limit):
        from capwiki.semantic.hybrid import HybridRetriever
        from capwiki.core.feedback import recall_memory_skills

        candidates = {item["canonical_id"]: item for item in lexical}
        positive = {cid: -float(item["score"]) for cid, item in candidates.items() if float(item["score"]) < 0}
        best = max(positive.values(), default=1.0)
        lexical_scores = {cid: value / best for cid, value in positive.items()}

        def verified(cid):
            item = candidates.get(cid) or index.exact(cid)
            if (item and item.get("kind") == "skill"
                    and (item.get("resolution") or {}).get("status") == "FOUND"
                    and (allowed is None or allowed(item))):
                matches = item["resolution"]["matches"]
                if len(matches) == 1:
                    candidates[cid] = item
                    return matches[0].get("digest")
            return None

        revisions = {}
        vector_failure = None
        identities = {}
        if self.vectors is not None:
            try:
                identities = self.vectors.identities()
            except (OSError, sqlite3.Error) as exc:
                vector_failure = f"failed:{type(exc).__name__}"
            for cid, (revision, model) in identities.items():
                if model != self.model:
                    continue
                canonical = index.inventory.items.get(cid)
                if canonical and canonical.get("digest") == revision and verified(cid) == revision:
                    revisions[cid] = revision
        result = HybridRetriever(vector_store=self.vectors, provider=self.provider).rank(
            query=" ".join(filter(None, (self.query, self.context))), lexical_scores=lexical_scores, fusion=self.fusion,
            top_k=max(50, limit * 3), abstention_min_score=0.001,
            eligible_ids=set(revisions), model=self.model, revisions=revisions,
        )
        self.mode = result["retrieval_mode"]
        self.semantic_status = vector_failure or result["semantic_status"]
        scores = {item["canonical_id"]: item for item in result["items"]}

        def validate_memory(cid, digest):
            if verified(cid) == digest:
                return {"canonical_id": cid}
            return None

        for item in recall_memory_skills(index.vault, self.query, limit=max(2, limit), validate=validate_memory, context=self.context):
            cid = item["canonical_id"]
            scores.setdefault(cid, {"score": 0.0, "reason": "memory_recall"})
        task_ctx = classify_task_context(self.query, context=self.context)
        output = []
        for cid, rank in scores.items():
            item = candidates[cid]
            digest = index._item_digest(item) if item.get("kind") == "skill" else None
            boost = self.memory.effective_score(cid, query=self.query, current_sha256=digest, context=self.context) if digest else 0.0
            utility, domain, reason = score_candidate(task_ctx, {**item, "score": item.get("bm25_score", 0.0)})
            # Preserve optional semantic fusion and abstention, but do not let an
            # RRF rank erase the original contextual specificity penalty.
            contextual_weight = max(0.1, min(2.0, 1.0 + utility / 40.0))
            score = round(rank["score"] * (contextual_weight if self.mode == "hybrid" else 1.0) + boost, 6)
            if rank["score"] == 0.0 and boost <= 0.0:
                continue
            output.append({**item, "score": -score, "ranking_score": score, "memory_boost": boost,
                           "ranking_reason": rank["reason"], "reason": reason, "matched_domain": domain,
                           "lexical_score": rank.get("lexical_score", 0.0),
                           "semantic_score": rank.get("semantic_score", 0.0)})
        return sorted(output, key=lambda item: (item["score"], item["canonical_id"]))
