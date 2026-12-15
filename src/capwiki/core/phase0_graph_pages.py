from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import yaml

TODAY = "2026-12-13"
_WIKILINK_RE = re.compile(r"\[\[([^\[\]]+)\]\]")
_FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)

# Canonical domain taxonomy: (slug, title, keywords)
DOMAIN_SPECS: list[tuple[str, str, tuple[str, ...]]] = [
    ("ai-and-agents", "AI, LLM & Agent Systems", (
        "ai", "llm", "agent", "agents", "prompt", "rag", "embedding", "embeddings",
        "model", "models", "mcp", "subagent", "swarm", "openai", "anthropic", "gemini",
        "claude", "codex", "hugging", "huggingface", "langchain", "langgraph", "autogen",
        "crewai", "memory", "context", "notebooklm", "nlm", "routing", "router", "skill",
    )),
    ("cloud-and-infrastructure", "Cloud, Azure, AWS & Infrastructure", (
        "azure", "aws", "gcp", "cloud", "kubernetes", "k8s", "docker", "terraform",
        "devops", "gitops", "ci", "cd", "deploy", "deployment", "infra", "infrastructure",
        "serverless", "lambda", "cloudflare", "vercel", "netlify", "helm", "ansible",
        "observability", "monitoring", "telemetry", "prometheus", "grafana", "sentry",
    )),
    ("frontend-and-ui", "Frontend, UI & Web Frameworks", (
        "frontend", "ui", "ux", "react", "nextjs", "next", "vue", "svelte", "angular",
        "css", "tailwind", "html", "dom", "component", "components", "web", "browser",
        "a11y", "accessibility", "hig", "responsive", "shadcn", "radix", "storybook",
    )),
    ("backend-and-api", "Backend, APIs & Distributed Systems", (
        "backend", "api", "rest", "graphql", "grpc", "fastapi", "express", "nestjs",
        "django", "flask", "nodejs", "node", "microservice", "microservices", "webhook",
        "auth", "oauth", "jwt", "websocket", "queue", "worker", "server", "http",
    )),
    ("video-and-motion", "Video Production, Motion & Animation", (
        "video", "motion", "animation", "animations", "gsap", "hyperframes", "remotion",
        "ffmpeg", "render", "keyframe", "keyframes", "timeline", "showreel", "storytelling",
        "caption", "captions", "subtitle", "subtitles", "edit", "editing", "vfx", "cinematic",
        "scrolltrigger", "threejs", "webgl", "canvas", "svg",
    )),
    ("design-and-creative", "Visual Design, Brand & Creative Media", (
        "design", "visual", "brand", "branding", "figma", "canva", "photo", "photography",
        "image", "images", "illustration", "typography", "color", "palette", "layout",
        "impeccable", "aesthetic", "creative", "art", "poster", "slide", "slides", "deck",
        "presentation", "marp", "slideshow",
    )),
    ("music-and-audio", "Music, Lyrics & Audio Engineering", (
        "music", "audio", "lyric", "lyrics", "rhyme", "rhymeforge", "song", "beat",
        "beats", "rap", "voice", "tts", "speech", "whisper", "sound", "podcast", "synth",
    )),
    ("security-and-audit", "Security, Auditing & Compliance", (
        "security", "audit", "sast", "dast", "vulnerability", "pentest", "crypto",
        "encryption", "compliance", "owasp", "zero-trust", "threat", "forensics",
        "reverse", "binary", "decompile", "malware", "hardening", "privacy", "gdpr",
    )),
    ("data-and-databases", "Data Engineering, SQL & Analytics", (
        "data", "database", "databases", "sql", "postgres", "postgresql", "sqlite",
        "mysql", "mongodb", "redis", "supabase", "prisma", "analytics", "etl", "dbt",
        "spark", "pandas", "numpy", "bi", "warehouse", "bigquery", "snowflake", "graph",
        "neo4j", "vector",
    )),
    ("code-quality-and-testing", "Software Engineering, Testing & Debugging", (
        "code", "coding", "test", "testing", "tdd", "pytest", "jest", "playwright",
        "cypress", "debug", "debugging", "refactor", "refactoring", "review", "lint",
        "performance", "benchmark", "profiling", "architecture", "clean", "git", "github",
        "python", "typescript", "javascript", "rust", "golang", "go", "java", "csharp",
        "cpp", "bash", "shell", "fp", "functional",
    )),
    ("browser-and-automation", "Browser Automation, Scraping & Workflows", (
        "automation", "scrape", "scraping", "crawler", "n8n", "zapier", "make",
        "workflow", "workflows", "rpa", "cli", "script", "scripts", "schedule", "cron",
        "webhook", "bot", "playwright", "puppeteer", "selenium", "devtools",
    )),
    ("seo-and-marketing", "SEO, Growth & Content Marketing", (
        "seo", "marketing", "growth", "content", "copywriting", "social", "instagram",
        "youtube", "tiktok", "twitter", "linkedin", "ads", "analytics", "conversion",
        "cro", "funnel", "email", "newsletter", "aso", "ecommerce", "shopify", "stripe",
        "sales", "crm", "hubspot",
    )),
    ("erp-and-business", "ERP, Odoo & Enterprise Operations", (
        "odoo", "erp", "finance", "accounting", "invoice", "legal", "hr", "operations",
        "project", "jira", "linear", "notion", "confluence", "slack", "teams", "excel",
        "spreadsheet", "powerpoint", "word", "pdf", "docx", "xlsx", "pptx",
    )),
    ("mobile-and-systems", "Mobile, Desktop & Embedded Systems", (
        "mobile", "ios", "android", "swift", "kotlin", "flutter", "dart", "react-native",
        "electron", "tauri", "desktop", "windows", "linux", "macos", "makepad", "unity",
        "game", "gaming", "embedded", "firmware", "hardware", "iot",
    )),
    ("productivity-and-knowledge", "Knowledge Management, Docs & Research", (
        "obsidian", "wiki", "markdown", "docs", "documentation", "research", "writing",
        "notes", "note", "knowledge", "planning", "plan", "brainstorming", "book",
        "paper", "scientific", "literature", "study", "learning", "adhd", "productivity",
    )),
]

FALLBACK_DOMAIN = ("general-and-cross-domain", "General & Cross-Domain Capabilities")


def _normalize_target(target: str) -> str:
    cleaned = target.split("|", 1)[0].split("#", 1)[0].strip().replace("\\", "/")
    if cleaned.endswith(".md"):
        cleaned = cleaned[:-3]
    return cleaned.lstrip("/")


def _parse_frontmatter(text: str) -> dict[str, Any]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    try:
        end_idx = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        return {}
    try:
        parsed = yaml.safe_load("\n".join(lines[1:end_idx]))
        return parsed if isinstance(parsed, dict) else {}
    except yaml.YAMLError:
        return {}


def _yaml_frontmatter(
    title: str,
    category: str,
    summary: str,
    tags: list[str],
    sources: int,
    updated: str = TODAY,
) -> str:
    payload = {
        "title": title,
        "category": category,
        "summary": summary,
        "tags": tags,
        "sources": sources,
        "updated": updated,
    }
    dumped = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{dumped}\n---\n"


def _classify_domains(entity: dict[str, Any]) -> list[str]:
    tokens: set[str] = set()
    for field in ("domains", "tags", "aliases"):
        for val in entity.get(field) or []:
            for tok in re.split(r"[^a-z0-9]+", str(val).lower()):
                if tok:
                    tokens.add(tok)
    for field in ("capability", "title", "namespace", "summary"):
        val = str(entity.get(field) or "").lower()
        for tok in re.split(r"[^a-z0-9]+", val):
            if len(tok) >= 2:
                tokens.add(tok)

    matched: list[str] = []
    for slug, _title, keywords in DOMAIN_SPECS:
        if any(kw in tokens for kw in keywords):
            matched.append(slug)

    if not matched:
        matched.append(FALLBACK_DOMAIN[0])
    # Cap to top 3 most relevant domains to keep graph crisp
    return matched[:3]


def _load_entities(vault: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    wiki_dir = vault / "wiki"
    entities_dir = wiki_dir / "entities"
    entities: list[dict[str, Any]] = []
    cid_map: dict[str, dict[str, Any]] = {}

    if not entities_dir.exists():
        return entities, cid_map

    for md_file in sorted(entities_dir.rglob("*.md")):
        rel = md_file.relative_to(wiki_dir).as_posix()[:-3]
        fm = _parse_frontmatter(md_file.read_text(encoding="utf-8-sig"))
        cid = fm.get("canonical_id")
        if not cid:
            continue
        rec = {
            "rel_path": rel,
            "file": md_file.name,
            "canonical_id": str(cid),
            "title": str(fm.get("title") or md_file.stem),
            "capability": str(fm.get("capability") or md_file.stem),
            "kind": str(fm.get("kind") or "skill"),
            "namespace": str(fm.get("namespace") or "unknown"),
            "summary": str(fm.get("summary") or "").strip(),
            "domains": [str(x) for x in (fm.get("domains") or []) if x],
            "tags": [str(x) for x in (fm.get("tags") or []) if x],
            "aliases": [str(x) for x in (fm.get("aliases") or []) if x],
            "provenance": str(fm.get("provenance") or "unknown"),
            "carbon_status": str(fm.get("carbon_status") or "unknown"),
            "graphify_status": str(fm.get("graphify_status") or "unknown"),
            "validation_status": str(fm.get("validation_status") or "unknown"),
        }
        entities.append(rec)
        cid_map[rec["canonical_id"]] = rec

    return entities, cid_map


def _verify_wikilinks(vault: Path, files: list[Path]) -> dict[str, list[str]]:
    wiki_dir = vault / "wiki"
    valid_targets: set[str] = set()
    for md_file in wiki_dir.rglob("*.md"):
        rel = md_file.relative_to(wiki_dir).as_posix()
        rel_no_ext = rel[:-3] if rel.endswith(".md") else rel
        valid_targets.add(rel_no_ext)
        valid_targets.add(md_file.stem)

    broken: dict[str, list[str]] = {}
    for path in files:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8-sig")
        body = _FENCED_CODE_RE.sub("", text)
        file_broken: list[str] = []
        for match in _WIKILINK_RE.finditer(body):
            target = _normalize_target(match.group(1))
            if not target:
                continue
            if target not in valid_targets and target.rsplit("/", 1)[-1] not in valid_targets:
                if target not in file_broken:
                    file_broken.append(target)
        if file_broken:
            broken[path.relative_to(wiki_dir).as_posix()] = file_broken
    return broken


def _wlink(rel_path: str, label: str | None = None, valid_set: set[str] | None = None) -> str:
    clean = _normalize_target(rel_path)
    if valid_set is not None and clean not in valid_set:
        return label or clean
    if label:
        safe_label = label.replace("|", "/").replace("]", ")").replace("[", "(")
        return f"[[{clean}|{safe_label}]]"
    return f"[[{clean}]]"


def build_interconnected_pages(vault: Path) -> dict[str, Any]:
    vault = Path(vault)
    wiki_dir = vault / "wiki"
    output_dir = vault / "output"

    inv_path = output_dir / "phase0-canonical-inventory.json"
    carb_path = output_dir / "phase0-carbon-reconciliation.json"
    inventory = json.loads(inv_path.read_text(encoding="utf-8")) if inv_path.exists() else {}
    carbon = json.loads(carb_path.read_text(encoding="utf-8")) if carb_path.exists() else {}

    entities, cid_map = _load_entities(vault)

    # Pre-register all valid targets (existing wiki pages + planned structural pages)
    valid_targets: set[str] = set()
    for md_file in wiki_dir.rglob("*.md"):
        rel = md_file.relative_to(wiki_dir).as_posix()
        valid_targets.add(rel[:-3] if rel.endswith(".md") else rel)

    domain_titles: dict[str, str] = {slug: title for slug, title, _ in DOMAIN_SPECS}
    domain_titles[FALLBACK_DOMAIN[0]] = FALLBACK_DOMAIN[1]

    domain_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ent in entities:
        for dom in _classify_domains(ent):
            domain_buckets[dom].append(ent)

    active_domains = sorted(domain_buckets.keys())
    for dom in active_domains:
        valid_targets.add(f"concepts/domains/{dom}")

    family_specs: list[tuple[str, str, str]] = [
        ("skills", "Skills Family", "All validated agent skills across warm, cold, awesome, and plugin-bundled catalogs."),
        ("plugins", "Plugins Family", "Installed and cataloged plugins bundling skills, hooks, rules, and MCP servers."),
        ("mcp", "MCP Servers Family", "Model Context Protocol servers exposing deterministic tools and resources."),
        ("cli", "CLI Tools Family", "Command-line utilities and headless operator tools."),
        ("agents", "Agents & Subagents Family", "Specialized autonomous subagent personas and orchestrators."),
        ("hyperframes-and-video", "HyperFrames & Video Skill Family", "Video rendering, motion graphics, FFmpeg, Remotion, and HyperFrames capabilities."),
        ("gsap-and-animation", "GSAP & Animation Skill Family", "GSAP core, timeline, ScrollTrigger, React, and web animation capabilities."),
        ("azure-and-cloud", "Azure & Cloud Skill Family", "Azure, AWS, Kubernetes, Terraform, and cloud infrastructure capabilities."),
        ("plugin-bundled-skills", "Plugin-Bundled Skills Family", "Skills distributed inside plugin caches and curated plugin packs."),
    ]
    for fslug, _ftitle, _fdesc in family_specs:
        valid_targets.add(f"concepts/families/{fslug}")

    planned_pages = [
        "comparisons/homonyms-and-disambiguation",
        "comparisons/capability-kinds-comparison",
        "concepts/workflows/core-agent-workflows",
        "synthesis/capability-architecture-overview",
        "synthesis/non-elaborable-and-contradictions",
        "index",
    ]
    for p in planned_pages:
        valid_targets.add(p)

    generated_files: list[Path] = []
    counts_by_folder: Counter[str] = Counter()

    def write_page(rel_no_ext: str, content: str) -> Path:
        target = wiki_dir / f"{rel_no_ext}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        generated_files.append(target)
        folder = Path(rel_no_ext).parent.as_posix()
        counts_by_folder[folder] += 1
        return target

    # 1. Domain pages: wiki/concepts/domains/<domain>.md
    for dom in active_domains:
        members = sorted(domain_buckets[dom], key=lambda x: (x["kind"], x["title"].lower(), x["rel_path"]))
        by_kind = Counter(m["kind"] for m in members)
        title = domain_titles[dom]
        summary = f"Domain index for {title} covering {len(members)} validated capabilities."
        fm = _yaml_frontmatter(
            title=title,
            category="concept",
            summary=summary,
            tags=["domain", dom, "phase0"],
            sources=len(members),
        )
        lines = [
            fm,
            f"# {title}\n",
            f"> {summary}\n",
            "## Overview\n",
            f"- **Total validated capabilities:** {len(members)}",
            "- **Breakdown by kind:** " + ", ".join(f"`{k}`: {v}" for k, v in sorted(by_kind.items())),
            f"- **Parent synthesis:** {_wlink('synthesis/capability-architecture-overview', 'Capability Architecture Overview', valid_targets)}",
            f"- **Related workflows:** {_wlink('concepts/workflows/core-agent-workflows', 'Core Agent Workflows', valid_targets)}\n",
            "## Capabilities in this Domain\n",
        ]
        for m in members:
            short_sum = m["summary"].replace("\n", " ").strip()
            if len(short_sum) > 140:
                short_sum = short_sum[:137].rstrip() + "..."
            suffix = f" — {short_sum}" if short_sum else ""
            lines.append(f"- {_wlink(m['rel_path'], m['title'], valid_targets)} (`{m['kind']}`, `{m['namespace']}`){suffix}")
        lines.append("")
        write_page(f"concepts/domains/{dom}", "\n".join(lines))

    # 2. Family pages: wiki/concepts/families/<family>.md
    family_members: dict[str, list[dict[str, Any]]] = {
        "skills": [e for e in entities if e["kind"] == "skill"],
        "plugins": [e for e in entities if e["kind"] == "plugin"],
        "mcp": [e for e in entities if e["kind"] == "mcp"],
        "cli": [e for e in entities if e["kind"] == "cli"],
        "agents": [e for e in entities if e["kind"] == "agent"],
        "hyperframes-and-video": [
            e for e in entities
            if any(k in e["capability"].lower() or k in e["title"].lower()
                   for k in ("hyperframes", "video", "ffmpeg", "remotion", "motion", "showreel"))
        ],
        "gsap-and-animation": [
            e for e in entities
            if any(k in e["capability"].lower() or k in e["title"].lower()
                   for k in ("gsap", "animation", "scrolltrigger", "keyframe"))
        ],
        "azure-and-cloud": [
            e for e in entities
            if any(k in e["capability"].lower() or k in " ".join(e["domains"]).lower()
                   for k in ("azure", "aws", "kubernetes", "terraform", "cloud", "docker"))
        ],
        "plugin-bundled-skills": [
            e for e in entities if e["kind"] == "skill" and e["namespace"].startswith("plugin_cache")
        ],
    }

    for fslug, ftitle, fdesc in family_specs:
        members = sorted(family_members[fslug], key=lambda x: (x["namespace"], x["title"].lower(), x["rel_path"]))
        by_ns = Counter(m["namespace"] for m in members)
        summary = f"{ftitle} ({len(members)} validated capabilities): {fdesc}"
        fm = _yaml_frontmatter(
            title=ftitle,
            category="concept",
            summary=summary,
            tags=["family", fslug, "phase0"],
            sources=len(members),
        )
        lines = [
            fm,
            f"# {ftitle}\n",
            f"> {fdesc}\n",
            "## Summary\n",
            f"- **Total members:** {len(members)}",
            f"- **Comparison:** {_wlink('comparisons/capability-kinds-comparison', 'Capability Kinds Comparison', valid_targets)}",
            f"- **Architecture overview:** {_wlink('synthesis/capability-architecture-overview', 'Capability Architecture Overview', valid_targets)}",
            "- **Top namespaces:** " + ", ".join(f"`{ns}` ({cnt})" for ns, cnt in by_ns.most_common(10)) + "\n",
        ]
        if fslug == "skills":
            lines.append("## Sub-Families & Domain Navigation\n")
            for sub_slug, sub_title, _ in family_specs[5:]:
                lines.append(f"- {_wlink(f'concepts/families/{sub_slug}', sub_title, valid_targets)} ({len(family_members[sub_slug])} capabilities)")
            lines.append("")
            lines.append("## Domains Covering Skills\n")
            for dom in active_domains:
                dom_skill_count = sum(1 for e in domain_buckets[dom] if e["kind"] == "skill")
                if dom_skill_count:
                    lines.append(f"- {_wlink(f'concepts/domains/{dom}', domain_titles[dom], valid_targets)} ({dom_skill_count} skills)")
            lines.append("")
            lines.append("## Representative Skills by Namespace (Top 25 per Namespace)\n")
            grouped_ns: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for m in members:
                grouped_ns[m["namespace"]].append(m)
            for ns, cnt in by_ns.most_common(15):
                lines.append(f"### `{ns}` ({cnt})\n")
                for m in grouped_ns[ns][:25]:
                    lines.append(f"- {_wlink(m['rel_path'], m['title'], valid_targets)}")
                if cnt > 25:
                    lines.append(f"- *...and {cnt - 25} more in domain indexes above.*")
                lines.append("")
        else:
            lines.append("## Members\n")
            for m in members:
                short_sum = m["summary"].replace("\n", " ").strip()
                if len(short_sum) > 120:
                    short_sum = short_sum[:117].rstrip() + "..."
                suffix = f" — {short_sum}" if short_sum else ""
                lines.append(f"- {_wlink(m['rel_path'], m['title'], valid_targets)} (`{m['namespace']}`){suffix}")
            lines.append("")
        write_page(f"concepts/families/{fslug}", "\n".join(lines))

    # 3. Comparison pages: wiki/comparisons/
    # 3a. homonyms-and-disambiguation.md
    inv_items = inventory.get("items") or []
    homonym_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in inv_items:
        if it.get("is_homonym"):
            homonym_groups[str(it.get("name") or it.get("key") or "")].append(it)

    hom_fm = _yaml_frontmatter(
        title="Homonyms & Disambiguation",
        category="comparison",
        summary=f"Disambiguation catalog for {len(homonym_groups)} distinct homonym names ({sum(len(v) for v in homonym_groups.values())} distinct capabilities) with different digests/namespaces.",
        tags=["comparison", "homonyms", "disambiguation", "phase0"],
        sources=sum(len(v) for v in homonym_groups.values()),
    )
    hom_lines = [
        hom_fm,
        "# Homonyms & Disambiguation\n",
        "Capabilities sharing the same short name across different namespaces, plugins, or source digests are **never merged arbitrarily**. Each distinct `(canonical_id, digest)` pair is preserved as its own entity page.\n",
        "## Summary\n",
        f"- **Distinct homonym names:** {len(homonym_groups)}",
        f"- **Total disambiguated capabilities:** {sum(len(v) for v in homonym_groups.values())}",
        f"- **Exact mirrors consolidated without identity loss:** {inventory.get('duplicates_consolidated', 0)}",
        f"- **Related overview:** {_wlink('synthesis/capability-architecture-overview', 'Capability Architecture Overview', valid_targets)}\n",
        "## Disambiguated Homonym Groups\n",
    ]
    for name in sorted(homonym_groups.keys(), key=lambda s: (-len(homonym_groups[s]), s.lower())):
        group = homonym_groups[name]
        hom_lines.append(f"### `{name}` ({len(group)} variants)\n")
        for it in sorted(group, key=lambda x: str(x.get("canonical_id", ""))):
            cid = str(it.get("canonical_id") or "")
            ns = str(it.get("namespace") or "unknown")
            dig = str(it.get("digest") or "")[:12]
            ent = cid_map.get(cid)
            if ent:
                link_str = _wlink(ent["rel_path"], f"{ent['title']} ({ns})", valid_targets)
            else:
                link_str = f"`{cid}` ({ns})"
            hom_lines.append(f"- {link_str} — `canonical_id`: `{cid}`, digest: `{dig}`")
        hom_lines.append("")
    write_page("comparisons/homonyms-and-disambiguation", "\n".join(hom_lines))

    # 3b. capability-kinds-comparison.md
    by_kind_counts = Counter(e["kind"] for e in entities)
    kind_fm = _yaml_frontmatter(
        title="Capability Kinds Comparison",
        category="comparison",
        summary=f"Structural comparison of the {len(by_kind_counts)} active capability kinds across {len(entities)} validated entities.",
        tags=["comparison", "kinds", "architecture", "phase0"],
        sources=len(entities),
    )
    kind_lines = [
        kind_fm,
        "# Capability Kinds Comparison\n",
        "Comparison of the active capability categories in the Agent Capability Wiki.\n",
        "| Kind | Count | Family Page | Primary Role |",
        "| --- | ---: | --- | --- |",
        f"| `skill` | {by_kind_counts.get('skill', 0)} | {_wlink('concepts/families/skills', 'Skills Family', valid_targets)} | Reusable procedural instructions (`SKILL.md`) loaded on demand |",
        f"| `plugin` | {by_kind_counts.get('plugin', 0)} | {_wlink('concepts/families/plugins', 'Plugins Family', valid_targets)} | Namespaced bundles of skills, hooks, rules, agents, and MCP servers |",
        f"| `mcp` | {by_kind_counts.get('mcp', 0)} | {_wlink('concepts/families/mcp', 'MCP Servers Family', valid_targets)} | Deterministic external tool & resource servers over MCP |",
        f"| `cli` | {by_kind_counts.get('cli', 0)} | {_wlink('concepts/families/cli', 'CLI Tools Family', valid_targets)} | Headless command-line utilities invoked via shell |",
        f"| `agent` | {by_kind_counts.get('agent', 0)} | {_wlink('concepts/families/agents', 'Agents & Subagents Family', valid_targets)} | Specialized autonomous subagent personas with isolated context |\n",
        "## Cross-Links\n",
        f"- {_wlink('comparisons/homonyms-and-disambiguation', 'Homonyms & Disambiguation', valid_targets)}",
        f"- {_wlink('synthesis/capability-architecture-overview', 'Capability Architecture Overview', valid_targets)}",
        f"- {_wlink('concepts/workflows/core-agent-workflows', 'Core Agent Workflows', valid_targets)}\n",
    ]
    write_page("comparisons/capability-kinds-comparison", "\n".join(kind_lines))

    # 4. Workflow page: wiki/concepts/workflows/core-agent-workflows.md
    verified_rels = carbon.get("verified_relations") or []
    valid_edges: list[tuple[dict[str, Any], dict[str, Any], str]] = []
    adj: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for rel in verified_rels:
        src_cid = str(rel.get("source") or "")
        tgt_cid = str(rel.get("target") or "")
        rtype = str(rel.get("relation_type") or "related")
        if src_cid in cid_map and tgt_cid in cid_map and src_cid != tgt_cid:
            valid_edges.append((cid_map[src_cid], cid_map[tgt_cid], rtype))
            adj[src_cid].append((tgt_cid, rtype))

    top_hubs = sorted(adj.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:25]
    wf_fm = _yaml_frontmatter(
        title="Core Agent Workflows",
        category="concept",
        summary=f"Verified cross-capability workflows grounded in {len(valid_edges)} validated Graphify/Carbon relations.",
        tags=["workflow", "graphify", "relations", "phase0"],
        sources=len(valid_edges),
    )
    wf_lines = [
        wf_fm,
        "# Core Agent Workflows\n",
        f"This page consolidates verified cross-capability workflows backed by **{len(valid_edges)}** validated Graphify/Carbon relations where both endpoints exist in the canonical wiki.\n",
        "## Related Structural Pages\n",
        f"- {_wlink('synthesis/capability-architecture-overview', 'Capability Architecture Overview', valid_targets)}",
        f"- {_wlink('synthesis/pilot-workflows', 'Pilot Workflows', valid_targets)}",
        f"- {_wlink('comparisons/capability-kinds-comparison', 'Capability Kinds Comparison', valid_targets)}\n",
        "## Verified Capability Hubs & Connected Workflows\n",
    ]
    for src_cid, neighbors in top_hubs:
        src = cid_map[src_cid]
        wf_lines.append(f"### {_wlink(src['rel_path'], src['title'], valid_targets)} (`{len(neighbors)}` verified links)\n")
        seen_tgt: set[str] = set()
        for tgt_cid, rtype in sorted(neighbors, key=lambda x: x[0]):
            if tgt_cid in seen_tgt:
                continue
            seen_tgt.add(tgt_cid)
            tgt = cid_map[tgt_cid]
            wf_lines.append(f"- `{rtype}` -> {_wlink(tgt['rel_path'], tgt['title'], valid_targets)} (`{tgt['kind']}`)")
        wf_lines.append("")
    write_page("concepts/workflows/core-agent-workflows", "\n".join(wf_lines))

    # 5. Synthesis pages: wiki/synthesis/
    # 5a. capability-architecture-overview.md
    carb_counts = carbon.get("counts") or {}
    arch_fm = _yaml_frontmatter(
        title="Capability Architecture Overview",
        category="synthesis",
        summary=f"Master architectural synthesis of {len(entities)} validated capabilities across {len(active_domains)} domains, {len(family_specs)} families, and {len(valid_edges)} verified Graphify relations.",
        tags=["synthesis", "architecture", "overview", "phase0"],
        sources=len(entities),
    )
    arch_lines = [
        arch_fm,
        "# Capability Architecture Overview\n",
        "High-level synthesis of the Phase 0 Agent Capability Wiki knowledge base.\n",
        "## Corpus Metrics\n",
        f"- **Unique elaborable denominator:** {inventory.get('unique_elaborable_denominator', len(entities))}",
        f"- **Validated entity cards:** {len(entities)}",
        f"- **Exact mirrors consolidated:** {inventory.get('duplicates_consolidated', 0)}",
        f"- **Disambiguated homonym names:** {len(homonym_groups)} ({sum(len(v) for v in homonym_groups.values())} variants)",
        f"- **Non-elaborable items documented:** {len(inventory.get('non_elaborable') or [])}",
        f"- **Carbon matched valid:** {carb_counts.get('matched_valid', len(carbon.get('matched_valid') or {}))}",
        f"- **Carbon contradictions flagged:** {len(carbon.get('contradictions') or [])}",
        f"- **Verified Graphify relations:** {len(valid_edges)}\n",
        "## Domain Map\n",
    ]
    for dom in active_domains:
        arch_lines.append(f"- {_wlink(f'concepts/domains/{dom}', domain_titles[dom], valid_targets)} ({len(domain_buckets[dom])} capabilities)")
    arch_lines.append("\n## Capability Families\n")
    for fslug, ftitle, _ in family_specs:
        arch_lines.append(f"- {_wlink(f'concepts/families/{fslug}', ftitle, valid_targets)} ({len(family_members[fslug])} members)")
    arch_lines.append("\n## Comparisons, Workflows & Governance\n")
    arch_lines.append(f"- {_wlink('comparisons/capability-kinds-comparison', 'Capability Kinds Comparison', valid_targets)}")
    arch_lines.append(f"- {_wlink('comparisons/homonyms-and-disambiguation', 'Homonyms & Disambiguation', valid_targets)}")
    arch_lines.append(f"- {_wlink('concepts/workflows/core-agent-workflows', 'Core Agent Workflows', valid_targets)}")
    arch_lines.append(f"- {_wlink('synthesis/non-elaborable-and-contradictions', 'Non-Elaborable Items & Carbon Contradictions', valid_targets)}")
    arch_lines.append(f"- {_wlink('synthesis/pilot-workflows', 'Pilot Workflows', valid_targets)}\n")
    write_page("synthesis/capability-architecture-overview", "\n".join(arch_lines))

    # 5b. non-elaborable-and-contradictions.md
    non_elab = inventory.get("non_elaborable") or []
    contradictions = carbon.get("contradictions") or []
    by_reason = Counter(str(x.get("reason") or "UNKNOWN") for x in non_elab)
    ne_fm = _yaml_frontmatter(
        title="Non-Elaborable Items & Carbon Contradictions",
        category="synthesis",
        summary=f"Explicit register of {len(non_elab)} non-elaborable catalog items and {len(contradictions)} Carbon/live source contradictions.",
        tags=["synthesis", "governance", "contradictions", "non-elaborable", "phase0"],
        sources=len(non_elab) + len(contradictions),
    )
    ne_lines = [
        ne_fm,
        "# Non-Elaborable Items & Carbon Contradictions\n",
        "Per Phase 0 Global Constraints, non-elaborable resources are never silently dropped or counted as completed, and Carbon/Graphify divergences against live sources are flagged explicitly.\n",
        f"- **Architecture overview:** {_wlink('synthesis/capability-architecture-overview', 'Capability Architecture Overview', valid_targets)}\n",
        f"## Carbon vs. Live Source Contradictions ({len(contradictions)})\n",
    ]
    if not contradictions:
        ne_lines.append("No Carbon contradictions recorded.\n")
    else:
        for c in contradictions:
            cid = str(c.get("canonical_id") or "")
            ent = cid_map.get(cid)
            link_str = _wlink(ent["rel_path"], ent["title"], valid_targets) if ent else f"`{cid}`"
            ne_lines.append(f"### {link_str} (`{cid}`)\n")
            ne_lines.append(str(c.get("inline_warning") or "> ⚠️ Contradiction: Carbon revision diverges from live source."))
            ne_lines.append(f"- **Reason:** `{c.get('reason', 'UNKNOWN')}`")
            ne_lines.append(f"- **Provenance:** `{c.get('provenance', 'unknown')}`")
            ne_lines.append(f"- **Carbon revision:** `{c.get('carbon_revision', '')}`")
            ne_lines.append(f"- **Live digest:** `{c.get('live_digest', '')}`\n")

    ne_lines.append(f"## Non-Elaborable Resources ({len(non_elab)})\n")
    ne_lines.append("**Breakdown by reason:** " + ", ".join(f"`{r}`: {cnt}" for r, cnt in sorted(by_reason.items())) + "\n")
    ne_lines.append("| # | Name | Kind | Source | Reason | Path / Details |")
    ne_lines.append("| ---: | --- | --- | --- | --- | --- |")
    for idx, item in enumerate(sorted(non_elab, key=lambda x: (str(x.get("reason", "")), str(x.get("name", "")))), start=1):
        name = str(item.get("name") or "").replace("|", "/")
        kind = str(item.get("kind") or "")
        src = str(item.get("source") or "")
        reason = str(item.get("reason") or "")
        path_str = str(item.get("path") or "").replace("|", "/")
        details = str(item.get("details") or "").replace("|", "/")
        info = f"`{path_str}` — {details}" if details else f"`{path_str}`"
        ne_lines.append(f"| {idx} | `{name}` | `{kind}` | `{src}` | `{reason}` | {info} |")
    ne_lines.append("")
    write_page("synthesis/non-elaborable-and-contradictions", "\n".join(ne_lines))

    # 6. Update wiki/index.md
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    idx_lines = [
        "# Agent Capability Wiki — Index\n",
        f"Updated: {now_iso} | Validated Entities: {len(entities)} | Domains: {len(active_domains)} | Families: {len(family_specs)} | Comparisons: 2 | Workflows: 1 | Synthesis: 3\n",
        "## Synthesis\n",
        f"- {_wlink('synthesis/capability-architecture-overview', 'Capability Architecture Overview', valid_targets)}",
        f"- {_wlink('synthesis/non-elaborable-and-contradictions', 'Non-Elaborable Items & Carbon Contradictions', valid_targets)}",
        f"- {_wlink('synthesis/pilot-workflows', 'Pilot Workflows', valid_targets)}\n",
        "## Comparisons\n",
        f"- {_wlink('comparisons/capability-kinds-comparison', 'Capability Kinds Comparison', valid_targets)}",
        f"- {_wlink('comparisons/homonyms-and-disambiguation', 'Homonyms & Disambiguation', valid_targets)}\n",
        "## Workflows\n",
        f"- {_wlink('concepts/workflows/core-agent-workflows', 'Core Agent Workflows', valid_targets)}\n",
        "## Capability Families\n",
    ]
    for fslug, ftitle, _ in family_specs:
        idx_lines.append(f"- {_wlink(f'concepts/families/{fslug}', ftitle, valid_targets)} ({len(family_members[fslug])})")
    idx_lines.append("\n## Domains\n")
    for dom in active_domains:
        idx_lines.append(f"- {_wlink(f'concepts/domains/{dom}', domain_titles[dom], valid_targets)} ({len(domain_buckets[dom])})")
    idx_lines.append("\n## Entity Counts by Kind\n")
    for k, v in sorted(by_kind_counts.items()):
        idx_lines.append(f"- `{k}`: {v}")
    idx_lines.append("")
    write_page("index", "\n".join(idx_lines))

    # 7. Append entry to wiki/log.md (idempotent)
    log_path = wiki_dir / "log.md"
    log_heading = f"## [{TODAY}] update | Phase 0 Capability Wiki full curation & graph interconnection"
    log_entry = (
        f"\n{log_heading}\n"
        f"Generated interconnected structural graph pages: "
        f"{counts_by_folder.get('concepts/domains', 0)} domains, "
        f"{counts_by_folder.get('concepts/families', 0)} families, "
        f"{counts_by_folder.get('comparisons', 0)} comparisons, "
        f"{counts_by_folder.get('concepts/workflows', 0)} workflows, "
        f"{counts_by_folder.get('synthesis', 0)} synthesis pages; "
        f"updated `wiki/index.md` covering {len(entities)} validated entities and {len(valid_edges)} verified Graphify relations.\n"
    )
    if log_path.exists():
        existing_log = log_path.read_text(encoding="utf-8-sig")
        if log_heading not in existing_log:
            log_path.write_text(existing_log.rstrip() + "\n" + log_entry, encoding="utf-8")
    else:
        log_path.write_text("# Log — Agent Capability Wiki\n" + log_entry, encoding="utf-8")

    # 8. Verify 0 broken wikilinks across all generated/updated pages
    broken_links = _verify_wikilinks(vault, generated_files)

    return {
        "vault": str(vault),
        "validated_entities": len(entities),
        "verified_relations_used": len(valid_edges),
        "counts_by_folder": dict(sorted(counts_by_folder.items())),
        "total_generated_or_updated": len(generated_files),
        "broken_links_count": sum(len(v) for v in broken_links.values()),
        "broken_links": broken_links,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Phase 0 interconnected Wiki graph pages.")
    parser.add_argument("--vault", type=Path, required=True, help="Path to Agent Capability Wiki vault")
    args = parser.parse_args(argv)
    result = build_interconnected_pages(args.vault)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result["broken_links_count"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
