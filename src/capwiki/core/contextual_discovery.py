from __future__ import annotations

from dataclasses import asdict, dataclass, field
import re
from typing import Any

from capwiki.core.context_reranker import (
    DOMAIN_TAXONOMY,
    FUNCTION_STOPWORDS,
    classify_task_context,
)


# Canonical 12-domain taxonomy -> Contextual Skill Intelligence Area Labels
DOMAIN_AREA_MAP: dict[str, str] = {
    "planning-architecture": "Architecture & System Design",
    "backend-api": "Software Engineering",
    "code-review-git": "Software Engineering",
    "ui-design": "UI/UX & Interaction Design",
    "agent-orchestration": "AI & Agent Orchestration",
    "security": "Security Engineering",
    "testing-qa": "Testing & Quality Assurance",
    "docs-knowledge": "Documentation & Developer Experience",
    "debugging-perf": "Performance & Reliability",
    "database": "Database & Data Engineering",
    "devops-packaging": "DevOps & Infrastructure",
    "media-creative": "Media & Creative Production",
}

_ACTIVE_STATES = frozenset({"loaded", "used"})
_SELECTED_STATES = frozenset({"selected"})
_CANDIDATE_STATES = frozenset({"candidate", "found", "memory_recall"})

_TRIVIAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*(hi|hello|ciao|grazie|thanks|ok|yes|no|s[Ã¬i])\s*[.!?]*\s*$", re.IGNORECASE),
    re.compile(r"^\s*(what time|che ore|git status|pwd|ls|dir|whoami)\b", re.IGNORECASE),
)

_TOKEN_RE = re.compile(r"[A-Za-z0-9_+#.-]{2,}")

# Lightweight IT->EN technical keyword normalization so natural-language Italian prompts
# decompose into crisp English search tokens for CapWiki FTS5 + Context Reranker.
_IT_EN_TECH_MAP: dict[str, str] = {
    "pianifica": "plan",
    "progetta": "design",
    "progettazione": "architecture design",
    "architettura": "architecture",
    "sicurezza": "security",
    "vulnerabilitÃ ": "vulnerability",
    "vulnerabilita": "vulnerability",
    "autenticazione": "authentication",
    "autorizzazione": "authorization",
    "interfaccia": "ui interface",
    "utente": "ux",
    "accessibilitÃ ": "accessibility a11y",
    "accessibilita": "accessibility a11y",
    "prestazioni": "performance",
    "affidabilitÃ ": "reliability",
    "affidabilita": "reliability",
    "documentazione": "documentation",
    "riga": "cli",
    "comando": "command",
    "terminale": "terminal",
    "subagenti": "subagents",
    "subagent": "subagent",
    "multi-agente": "multi-agent",
    "orchestrazione": "orchestration",
    "ricerca": "research",
    "valutazione": "evaluation",
    "valuta": "evaluate",
    "collaudo": "testing",
    "verifica": "verification",
    "migrazione": "migration",
    "rifattorizzazione": "refactoring",
    "distribuzione": "deployment",
}


@dataclass(frozen=True)
class TaskAnalysis:
    """10-field structured task representation required before CapWiki discovery."""

    objective: str
    context: str = ""
    system_state: str = ""
    stack: list[str] = field(default_factory=list)
    activities: list[str] = field(default_factory=list)
    phases: list[str] = field(default_factory=list)
    required_skills: list[str] = field(default_factory=list)
    complementary_skills: list[str] = field(default_factory=list)
    risks_constraints: list[str] = field(default_factory=list)
    subagent_responsibilities: dict[str, list[str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DomainQuery:
    """Structured domain-scoped query contract for CapWiki batch retrieval."""

    area: str
    domain_id: str
    context: str
    objective: str
    query: str
    skills_needed: list[str]
    constraints: list[str]
    instruction_type: str
    priority: str
    phase: str
    limit: int = 3

    def to_mcp_query(self) -> dict[str, Any]:
        return {
            "context": self.context,
            "query": self.query,
            "limit": self.limit,
            "area": self.area,
            "domain_id": self.domain_id,
            "objective": self.objective,
            "skills_needed": self.skills_needed,
            "constraints": self.constraints,
            "instruction_type": self.instruction_type,
            "priority": self.priority,
            "phase": self.phase,
        }


def is_trivial_task(request: str) -> bool:
    """Return True when a request is trivial and should skip CapWiki discovery."""
    clean = (request or "").strip()
    if not clean:
        return True
    for pat in _TRIVIAL_PATTERNS:
        if pat.search(clean):
            return True
    tokens = [
        t.lower()
        for t in _TOKEN_RE.findall(clean)
        if t.lower() not in FUNCTION_STOPWORDS and len(t) > 2
    ]
    if len(tokens) <= 2 and not any(
        k in clean.lower()
        for k in ("plan", "pianifica", "audit", "design", "refactor", "mcp", "cli", "security", "ui", "debug")
    ):
        return True
    return False


def _normalize_en_tokens(phrases: list[str], *, max_terms: int = 12) -> str:
    seen: set[str] = set()
    kept: list[str] = []
    for phrase in phrases:
        for raw in _TOKEN_RE.findall((phrase or "").replace("/", " ")):
            low = raw.lower().strip(".-_")
            if len(low) < 2 or low in FUNCTION_STOPWORDS:
                continue
            mapped = _IT_EN_TECH_MAP.get(low, low)
            for sub in mapped.split():
                if sub not in seen and sub not in FUNCTION_STOPWORDS:
                    seen.add(sub)
                    kept.append(sub)
                    if len(kept) >= max_terms:
                        return " ".join(kept)
    return " ".join(kept)


def _classify_domain_and_area(phrase: str, base_context: str) -> tuple[str, str]:
    normalized_phrase = _normalize_en_tokens([phrase], max_terms=16)
    low = f"{normalized_phrase} {phrase}".lower()

    if any(k in low for k in ("security", "owasp", "vulnerability", "cve", "sast", "hardening", "threat")):
        return "security", DOMAIN_AREA_MAP["security"]
    if any(k in low for k in ("pytest", "vitest", "jest", "tdd", "regression", "contract test", "testing", "qa", "evaluation", "benchmark")):
        return "testing-qa", DOMAIN_AREA_MAP["testing-qa"]
    if any(k in low for k in ("ui", "ux", "a11y", "accessibility", "aria", "frontend", "design system", "component", "visual")):
        return "ui-design", DOMAIN_AREA_MAP["ui-design"]
    if any(k in low for k in ("database", "sql", "postgres", "sqlite", "supabase", "migration", "rls", "vector")):
        return "database", DOMAIN_AREA_MAP["database"]
    if any(k in low for k in ("cli", "terminal", "command line", "docs", "documentation", "dx", "developer experience", "discoverability")):
        return "docs-knowledge", DOMAIN_AREA_MAP["docs-knowledge"]
    if any(k in low for k in ("subagent", "multi-agent", "orchestration", "orchestrator", "agent workflow", "delegation")):
        return "agent-orchestration", DOMAIN_AREA_MAP["agent-orchestration"]
    if any(k in low for k in ("mcp", "protocol", "schema", "architecture", "system design", "interoperability")):
        return "planning-architecture", DOMAIN_AREA_MAP["planning-architecture"]
    if any(k in low for k in ("debug", "debugging", "timeout", "latency", "profiling", "reliability", "memory leak", "performance")):
        return "debugging-perf", DOMAIN_AREA_MAP["debugging-perf"]
    if any(k in low for k in ("docker", "kubernetes", "deploy", "packaging", "installer", "ci/cd", "infra")):
        return "devops-packaging", DOMAIN_AREA_MAP["devops-packaging"]
    if any(k in low for k in ("typescript", "refactor", "refactoring", "api", "rest", "graphql", "backend", "clean code")):
        return "backend-api", DOMAIN_AREA_MAP["backend-api"]

    task_ctx = classify_task_context(normalized_phrase or phrase, base_context)
    primary = getattr(task_ctx, "primary_domain", None)
    if primary and primary in DOMAIN_AREA_MAP:
        return primary, DOMAIN_AREA_MAP[primary]
    for dom in getattr(task_ctx, "domains", ()) or ():
        if dom in DOMAIN_AREA_MAP:
            return dom, DOMAIN_AREA_MAP[dom]
    return "backend-api", "Software Engineering"


def analyze_request(
    request: str,
    *,
    context: str = "",
    system_state: str = "",
    stack: list[str] | None = None,
    subagents: dict[str, list[str]] | None = None,
    constraints: list[str] | None = None,
) -> TaskAnalysis:
    """Decompose a raw NL user request + optional runtime context into a 10-field TaskAnalysis.

    Never invents technologies not present in `request`, `context`, or `stack`.
    """
    raw_req = (request or "").strip()
    raw_ctx = (context or "").strip()
    inferred_stack = list(stack or [])
    if not inferred_stack:
        combined_text = f"{raw_req} {raw_ctx}"
        known_stacks = (
            "Python", "TypeScript", "JavaScript", "Rust", "Go", "FastMCP", "MCP",
            "React", "Next.js", "Tailwind", "Node.js", "PostgreSQL", "SQLite",
            "Supabase", "Docker", "Kubernetes", "pytest", "Vitest", "FastAPI",
        )
        for tech in known_stacks:
            if re.search(rf"\b{re.escape(tech)}\b", combined_text, flags=re.IGNORECASE):
                inferred_stack.append(tech)

    # Split request clauses into atomic activities/competencies without inventing unrelated domains
    clauses = [
        c.strip()
        for c in re.split(r"(?:[,;\n]+|\b(?:and|with|plus|e|con|inoltre)\b)", raw_req, flags=re.IGNORECASE)
        if c and len(_normalize_en_tokens([c])) >= 3
    ]
    if not clauses and raw_req:
        clauses = [raw_req]

    norm_full = _normalize_en_tokens([raw_req, raw_ctx], max_terms=24)
    task_ctx = classify_task_context(norm_full or raw_req, raw_ctx)

    required_skills: list[str] = []
    seen_req: set[str] = set()
    for cl in clauses:
        en_cl = _normalize_en_tokens([cl], max_terms=8)
        if en_cl and en_cl not in seen_req:
            seen_req.add(en_cl)
            required_skills.append(en_cl)

    # Score active domains in DOMAIN_TAXONOMY to surface multi-domain facets present in the prompt
    tok_set = set((norm_full or "").split())
    scored_domains: list[tuple[float, str, list[str]]] = []
    for dom_id, weights in DOMAIN_TAXONOMY.items():
        matched_words = [w for w in tok_set if w in weights]
        if matched_words:
            score = sum(weights[w] for w in matched_words)
            if score >= 2.2:
                scored_domains.append((score, dom_id, sorted(matched_words, key=lambda w: -weights[w])[:4]))
    scored_domains.sort(reverse=True)

    complementary: list[str] = []
    for _, dom_id, top_words in scored_domains[:4]:
        phrase = " ".join(top_words)
        if phrase and phrase not in seen_req and phrase not in complementary:
            complementary.append(phrase)

    # Infer operational phases from intent
    low_req = f"{raw_req} {norm_full}".lower()
    phases: list[str] = []
    if any(w in low_req for w in ("audit", "analyze", "analizza", "inspect", "research", "ricerca", "debug")):
        phases.append("analyze")
    if any(w in low_req for w in ("plan", "pianifica", "design", "progetta", "architecture", "redesign")):
        phases.append("design")
    if any(w in low_req for w in ("implement", "build", "refactor", "fix", "create", "develop")):
        phases.append("implement")
    phases.append("verify")

    # Include subagent competencies if delegated roles were specified
    sub_map = dict(subagents or {})
    for role, comps in sub_map.items():
        for comp in comps:
            en_c = _normalize_en_tokens([comp], max_terms=8)
            if en_c and en_c not in seen_req:
                seen_req.add(en_c)
                required_skills.append(en_c)

    return TaskAnalysis(
        objective=raw_req,
        context=raw_ctx,
        system_state=(system_state or "").strip(),
        stack=inferred_stack,
        activities=clauses,
        phases=phases,
        required_skills=required_skills or ([norm_full] if norm_full else [raw_req]),
        complementary_skills=complementary,
        risks_constraints=list(constraints or []),
        subagent_responsibilities=sub_map,
    )


def build_contextual_queries(
    analysis: TaskAnalysis,
    *,
    max_batches: int = 3,
    default_limit: int = 3,
) -> list[dict[str, Any]]:
    """Build domain-grouped, MCP-compatible query dicts for `search_skills(queries=[...])`."""
    if is_trivial_task(analysis.objective) and not analysis.required_skills and not analysis.subagent_responsibilities:
        return []

    cap = max(1, min(int(max_batches), 4))
    groups: dict[str, tuple[str, list[str]]] = {}
    base_ctx = " ".join(x for x in (analysis.context, " ".join(analysis.stack)) if x).strip()

    seed_skills = list(analysis.required_skills) or [analysis.objective]
    for skill in seed_skills:
        phrase = (skill or "").strip()
        if not phrase:
            continue
        dom_id, area = _classify_domain_and_area(phrase, base_ctx)
        if area not in groups:
            groups[area] = (dom_id, [])
        groups[area][1].append(phrase)

    for skill in analysis.complementary_skills:
        phrase = (skill or "").strip()
        if not phrase:
            continue
        dom_id, area = _classify_domain_and_area(phrase, base_ctx)
        if area in groups:
            groups[area][1].append(phrase)
        elif len(groups) < cap:
            groups[area] = (dom_id, [phrase])

    if not groups:
        fallback_q = _normalize_en_tokens([analysis.objective, *analysis.stack], max_terms=10)
        return [
            DomainQuery(
                area="Software Engineering",
                domain_id="backend-api",
                context=base_ctx or analysis.objective,
                objective=analysis.objective,
                query=fallback_q or analysis.objective,
                skills_needed=[analysis.objective],
                constraints=list(analysis.risks_constraints),
                instruction_type="operational",
                priority="high",
                phase=analysis.phases[0] if analysis.phases else "plan",
                limit=default_limit,
            ).to_mcp_query()
        ]

    ordered_areas = sorted(groups.items(), key=lambda kv: (-len(kv[1][1]), kv[0]))
    if len(ordered_areas) > cap:
        primary = ordered_areas[: cap - 1]
        overflow_dom = ordered_areas[cap - 1][1][0]
        overflow_skills = [s for _, (_, skills) in ordered_areas[cap - 1 :] for s in skills]
        primary.append((ordered_areas[cap - 1][0], (overflow_dom, overflow_skills)))
        ordered_areas = primary

    results: list[dict[str, Any]] = []
    stack_hint = " ".join(analysis.stack[:3]).strip()
    for idx, (area, (dom_id, skills)) in enumerate(ordered_areas):
        phase = (
            analysis.phases[idx]
            if idx < len(analysis.phases)
            else (analysis.phases[-1] if analysis.phases else "plan")
        )
        query_phrases = list(skills)
        if stack_hint:
            query_phrases.append(stack_hint)
        query_text = _normalize_en_tokens(query_phrases, max_terms=10)
        ctx_text = f"{area} ({base_ctx})" if base_ctx else area
        results.append(
            DomainQuery(
                area=area,
                domain_id=dom_id,
                context=ctx_text,
                objective=analysis.objective,
                query=query_text or " ".join(skills),
                skills_needed=skills,
                constraints=list(analysis.risks_constraints),
                instruction_type="operational-checklist" if phase == "verify" else "architectural-and-operational",
                priority="high" if idx == 0 else "medium",
                phase=phase,
                limit=default_limit,
            ).to_mcp_query()
        )
    return results


def _competency_tokens(text: str) -> set[str]:
    norm = _normalize_en_tokens([text], max_terms=12)
    return {t for t in norm.split() if len(t) >= 3}


def _matches_competency(req_comp: str, skill_entry: dict[str, Any]) -> bool:
    req_low = req_comp.strip().lower()
    if not req_low:
        return False
    explicit = [str(c).strip().lower() for c in (skill_entry.get("competencies") or []) if str(c).strip()]
    if req_low in explicit:
        return True
    req_toks = _competency_tokens(req_low)
    if not req_toks:
        return False
    for exp in explicit:
        exp_toks = _competency_tokens(exp)
        if exp_toks and len(req_toks & exp_toks) >= max(1, min(len(req_toks), len(exp_toks)) - 1):
            return True
    blob = " ".join(
        str(skill_entry.get(k) or "")
        for k in ("name", "description", "reason", "matchedDomain", "matched_domain")
    )
    blob_toks = _competency_tokens(blob)
    if len(req_toks) == 1:
        return bool(req_toks & blob_toks)
    return len(req_toks & blob_toks) >= max(2, (len(req_toks) + 1) // 2)


def check_subagent_coverage(
    required_competencies: list[str],
    provided_skills: list[dict[str, Any]],
) -> dict[str, Any]:
    """Verify whether provided skills already cover a subagent's competencies.

    Only skills in `loaded` or `used` state count as `covered`.
    Skills in `candidate` / `selected` / `found` state are flagged in `stale_or_unloaded`
    so the orchestrator or subagent loads their full instructions (`load_skill`) instead
    of treating a search hit as an active skill.
    """
    active_skills = [
        s for s in provided_skills
        if str(s.get("state") or "").strip().lower() in _ACTIVE_STATES
    ]
    unloaded_skills = [
        s for s in provided_skills
        if str(s.get("state") or "").strip().lower() not in _ACTIVE_STATES
    ]

    covered: list[str] = []
    stale_or_unloaded: list[str] = []
    missing: list[str] = []

    for req in required_competencies:
        key = str(req).strip()
        if not key:
            continue
        if any(_matches_competency(key, s) for s in active_skills):
            covered.append(key.lower())
        elif any(_matches_competency(key, s) for s in unloaded_skills):
            stale_or_unloaded.append(key.lower())
        else:
            missing.append(key.lower())

    needs_search = bool(missing)
    needs_load_only = bool(stale_or_unloaded) and not needs_search
    return {
        "covered": covered,
        "missing": missing,
        "stale_or_unloaded": stale_or_unloaded,
        "is_fully_covered": not missing and not stale_or_unloaded,
        "needs_autonomous_search": needs_search,
        "needs_skill_load": bool(stale_or_unloaded),
        "skip_redundant_search": not needs_search,
    }


def build_subagent_skill_brief(
    role: str,
    task_objective: str,
    required_competencies: list[str],
    provided_skills: list[dict[str, Any]],
    *,
    context: str = "",
    stack: list[str] | None = None,
) -> dict[str, Any]:
    """Build a deterministic subagent delegation brief with deduplicated skill handoff and targeted gap queries."""
    coverage = check_subagent_coverage(required_competencies, provided_skills)
    active_handoff = [
        {
            "name": s.get("name", ""),
            "canonical_id": s.get("canonical_id") or s.get("canonicalId") or "",
            "provenance": s.get("provenance") or s.get("tier") or "CORE",
            "state": s.get("state", "loaded"),
        }
        for s in provided_skills
        if str(s.get("state") or "").strip().lower() in _ACTIVE_STATES
    ]
    pending_loads = [
        s.get("canonical_id") or s.get("canonicalId") or s.get("name")
        for s in provided_skills
        if str(s.get("state") or "").strip().lower() in (_SELECTED_STATES | _CANDIDATE_STATES)
        and any(_matches_competency(c, s) for c in coverage["stale_or_unloaded"])
    ]

    followup_queries: list[dict[str, Any]] = []
    if coverage["missing"]:
        sub_analysis = TaskAnalysis(
            objective=f"{role}: {task_objective}",
            context=context,
            stack=list(stack or []),
            required_skills=list(coverage["missing"]),
            phases=["execute"],
        )
        followup_queries = build_contextual_queries(sub_analysis, max_batches=2, default_limit=3)

    return {
        "role": role,
        "objective": task_objective,
        "required_competencies": required_competencies,
        "provided_active_skills": active_handoff,
        "coverage": coverage,
        "pending_skill_loads": [p for p in pending_loads if p],
        "missing_competency_queries": followup_queries,
    }

