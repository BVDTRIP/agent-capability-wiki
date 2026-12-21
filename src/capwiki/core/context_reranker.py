"""Two-stage Context-Aware Structured Reranker (100% local, stdlib-only).

Provides:
  - Deterministic IT/EN + technical acronym expansion for Stage-1 recall and Stage-2 matching
  - 12-domain canonical task classification (`classify_task_context`)
  - Structured semantic profile extraction (`build_semantic_profile`) with vendor/vertical anchor detection
  - Composite Stage-2 candidate reranking (`rerank_candidates`) with Domain Alignment, Anti-Hijack Specificity Gate,
    Multi-Concept Coverage, and Graduated Client-Tier Prior.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
import unicodedata
from typing import Any

# Stopwords excluded from core concept counting
FUNCTION_STOPWORDS: frozenset[str] = frozenset({
    # Italian
    "a", "ad", "al", "alla", "alle", "allo", "anche", "che", "chi", "ci", "come", "con", "cosa",
    "da", "dal", "dalla", "dalle", "dallo", "dei", "del", "della", "delle", "dello", "di", "dopo",
    "dove", "e", "ed", "fare", "fra", "gia", "già", "gli", "ha", "hanno", "ho", "i", "il", "in",
    "la", "le", "li", "lo", "ma", "meno", "mi", "modo", "molto", "ne", "nei", "nel", "nella",
    "nelle", "nello", "non", "nostro", "o", "oggi", "ogni", "ora", "per", "piu", "più", "poi",
    "prima", "proprio", "puo", "può", "quale", "quali", "quando", "questa", "queste", "questi",
    "questo", "qui", "quindi", "se", "sei", "senza", "si", "sia", "solo", "sono", "sopra", "su",
    "sul", "sulla", "sulle", "sullo", "suo", "tra", "tutti", "tutto", "un", "una", "uno", "usa",
    "usare", "utilizza", "vi", "voglio",
    # English
    "a", "about", "after", "all", "also", "an", "and", "any", "are", "as", "at", "be", "before",
    "being", "between", "both", "but", "by", "can", "could", "did", "do", "does", "doing", "done",
    "each", "for", "from", "get", "got", "had", "has", "have", "having", "how", "if", "in", "into",
    "is", "it", "its", "just", "like", "make", "may", "me", "more", "most", "must", "my", "need",
    "new", "no", "not", "now", "of", "on", "one", "only", "or", "other", "our", "out", "over",
    "please", "same", "should", "so", "some", "such", "than", "that", "the", "their", "them",
    "then", "there", "these", "they", "this", "those", "through", "to", "too", "under", "up",
    "use", "using", "very", "want", "was", "we", "were", "what", "when", "where", "which", "while",
    "who", "why", "will", "with", "without", "would", "you", "your",
})

# Generic meta-tokens that occur across dozens of domains and should carry lower specificity weight
LOW_SPECIFICITY_TOKENS: frozenset[str] = frozenset({
    "app", "application", "build", "check", "code", "create", "data", "dev", "development",
    "engineer", "engineering", "feature", "file", "files", "fix", "general", "guide", "helper",
    "implement", "implementation", "local", "manage", "manager", "mode", "pattern", "patterns",
    "pro", "project", "run", "running", "script", "service", "setup", "skill", "skills",
    "software", "source", "specialist", "standard", "support", "system", "task", "tasks",
    "tool", "tools", "update", "user", "work", "workflow",
})

# Bilingual IT->EN + Technical Acronym Expansion Lexicon
BILINGUAL_EXPANSIONS: dict[str, tuple[str, ...]] = {
    # Accessibility & UI / Frontend
    "a11y": ("accessibility", "aria", "contrast", "keyboard", "semantic"),
    "accessibilita": ("accessibility", "a11y", "aria", "contrast", "keyboard"),
    "contrasto": ("contrast", "color", "accessibility", "a11y", "debugging"),
    "colori": ("color", "contrast"),
    "tastiera": ("keyboard", "navigation", "focus", "a11y"),
    "navigazione": ("navigation", "keyboard"),
    "interfaccia": ("ui", "frontend", "interface", "design", "components"),
    "grafica": ("ui", "visual", "design", "layout"),
    "stile": ("styling", "theming", "css", "design"),
    "tema": ("theme", "theming", "tokens", "design"),
    "componenti": ("components", "ui", "design"),
    "schermata": ("screen", "ui", "layout", "page"),
    # Web Performance & Browser Debugging
    "lcp": ("largest", "contentful", "paint", "performance", "vitals"),
    "cwv": ("core", "web", "vitals", "lcp", "performance"),
    "lentamente": ("slow", "performance", "optimize", "lcp"),
    "lenta": ("slow", "performance", "optimize", "lcp"),
    "carica": ("load", "loading"),
    "ottimizza": ("optimize", "optimization", "performance"),
    "oom": ("memory", "leak", "heap", "snapshot"),
    "sessione": ("session", "cookie", "auth"),
    # Database & Backend
    "db": ("database", "sql", "schema", "query"),
    "tabella": ("table", "database", "schema", "view"),
    "tabelle": ("tables", "database", "schema"),
    "indici": ("indexes", "indexing", "database", "query", "sql"),
    "migrazione": ("migration", "migrations", "schema", "database"),
    "migrazioni": ("migrations", "migration", "schema", "database"),
    "autenticazione": ("authentication", "auth", "oauth", "session", "jwt"),
    "permessi": ("permissions", "authorization", "rls", "policy"),
    "rls": ("row", "level", "security", "postgres", "supabase"),
    # Debugging, Testing & Verification
    "tdd": ("test", "driven", "development", "unit", "red", "green", "refactor"),
    "debugga": ("debug", "debugging", "systematic", "root", "cause"),
    "malfunzionamenti": ("bug", "failure", "unexpected", "debugging"),
    "indagine": ("investigate", "diagnose", "systematic", "debugging"),
    "causale": ("root", "cause", "debugging"),
    "regressione": ("regression", "test", "debugging", "bugfix"),
    "errore": ("error", "bug", "failure", "debugging"),
    "errori": ("errors", "issues", "events", "debugging"),
    "verifica": ("verify", "verification", "completion", "evidence"),
    "evidenze": ("evidence", "verification", "completion"),
    "controlla": ("check", "audit", "inspect", "debug"),
    # Planning, Brainstorming, Execution, Git & Review
    "piano": ("plan", "plans", "planning", "writing", "implementation"),
    "pianifica": ("plan", "planning", "writing", "spec"),
    "dettagliato": ("detailed", "implementation", "step"),
    "toccare": ("touching", "editing"),
    "codice": ("code", "implementation"),
    "esplora": ("explore", "brainstorming", "ideas", "requirements"),
    "requisiti": ("requirements", "spec", "brainstorming", "design"),
    "progettare": ("design", "brainstorming", "planning", "feature"),
    "approvato": ("approved", "plan", "executing"),
    "esegui": ("execute", "executing", "run", "dispatching"),
    "passo": ("step", "task", "executing", "plan"),
    "chiudere": ("finishing", "finish", "close", "merge", "branch"),
    "chiudi": ("finishing", "finish", "close", "merge", "branch"),
    "sviluppo": ("development", "branch"),
    "passano": ("pass", "passing", "tests"),
    "decidi": ("decide", "finishing", "integrate"),
    "revisione": ("review", "code", "requesting"),
    # Agents, Skills, Automation & Infra
    "parallelo": ("parallel", "independent", "dispatching", "agents", "subagents"),
    "indipendenti": ("independent", "parallel", "dispatching", "tasks"),
    "subagenti": ("subagents", "agents", "parallel", "dispatching"),
    "separati": ("separate", "isolated", "parallel", "worktrees"),
    "ricorrente": ("recurring", "scheduled", "automation", "cron"),
    "schedulato": ("scheduled", "recurring", "automation", "background"),
    "mattina": ("morning", "scheduled", "recurring", "automation"),
    "avvia": ("start", "launch", "create", "operate", "session"),
    "remota": ("remote", "vm", "session"),
    "riga": ("command", "line", "cli"),
    "comando": ("command", "cli", "terminal"),
    "instrada": ("route", "router", "routing"),
    # Docs, Obsidian, NotebookLM, Writing & YAGNI
    "memoria": ("memory", "vault", "obsidian", "local"),
    "salva": ("save", "write", "report", "markdown"),
    "risultati": ("results", "audit", "report"),
    "interroga": ("query", "search", "chat", "sources", "notebook"),
    "fonti": ("sources", "notebook", "notebooklm"),
    "salvate": ("saved", "sources", "notebook"),
    "formatta": ("format", "markdown", "notes", "obsidian"),
    "mappa": ("map", "mind", "canvas", "visual", "graph"),
    "mentale": ("mind", "map", "canvas"),
    "visiva": ("visual", "canvas"),
    "riscrivi": ("rewrite", "edit", "sharper", "prompt", "human"),
    "umano": ("human", "writing", "direct", "slop"),
    "robotico": ("ai", "slop", "sounding", "writing"),
    "diretto": ("direct", "clear", "concise", "human"),
    "semplice": ("simple", "simplest", "lazy", "yagni", "minimal", "ponytail"),
    "soluzione": ("solution", "simplest", "minimal"),
    "trasforma": ("transform", "optimize", "prompt", "frameworks"),
    # Video & Media
    "ricrea": ("recreate", "reverse", "rebuild", "replicate", "video"),
    "replica": ("replicate", "reverse", "copy", "remake", "video"),
    "produzione": ("production", "produce", "create", "editing", "render"),
    "montaggio": ("editing", "montage", "production", "video"),
    # Universal IT modality verbs (all domains)
    "crea": ("create", "build", "produce", "author"),
    "creare": ("create", "build", "produce", "author"),
    "sviluppa": ("develop", "build", "implement", "create"),
    "costruisci": ("build", "create", "implement", "design"),
    "scrivi": ("write", "author", "draft", "create"),
    "pubblicare": ("publish", "upload", "post", "distribute"),
    "pubblica": ("publish", "upload", "post", "distribute"),
    "condividi": ("share", "publish", "post", "social"),
    "promuovi": ("promote", "marketing", "publish", "campaign"),
    "scannerizzare": ("scan", "scrape", "extract", "url"),
    "estrai": ("extract", "scrape", "parse", "ingest"),
    "scarica": ("download", "fetch", "scrape", "extract"),
    "trascrivere": ("transcribe", "transcript", "subtitles", "caption"),
    "riassumere": ("summarize", "summary", "understand"),
    "riassumi": ("summarize", "summary", "digest", "understand"),
    "comprendi": ("understand", "comprehend", "summarize", "analyze"),
    "rilascia": ("release", "deploy", "packaging"),
    "monitora": ("monitor", "monitoring", "alert", "observability"),
    # Security
    "sicurezza": ("security", "hardening", "vulnerabilities", "audit"),
    "dipendenze": ("dependencies", "supply", "chain", "packages"),
    # Italian technical vocabulary and inflections
    "schermate": ("screens", "ui", "layout"),
    "tipografia": ("typography",),
    "tipografico": ("typography",),
    "tipografici": ("typography",),
    "etichetta": ("label", "labels"),
    "etichette": ("label", "labels"),
    "interrogazione": ("query",),
    "interrogazioni": ("query", "queries"),
    "richiesta": ("request",),
    "richieste": ("request", "requests"),
    "rotta": ("endpoint", "route"),
    "rotte": ("endpoint", "endpoints", "routes"),
    "valida": ("validate", "validation"),
    "validare": ("validate", "validation"),
    "validazione": ("validate", "validation"),
    "unitario": ("unit",),
    "unitari": ("unit",),
    "unitaria": ("unit",),
    "unitarie": ("unit",),
    "parallela": ("parallel",),
    "parallele": ("parallel",),
    "paralleli": ("parallel",),
    "subagente": ("subagent", "subagents"),
    "delega": ("delegate", "delegation"),
    "delegare": ("delegate", "delegation"),
    "delegazione": ("delegate", "delegation"),
    "immagine": ("image", "images"),
    "immagini": ("image", "images"),
    "rilascio": ("release",),
    "rilasci": ("release", "releases"),
    "distribuzione": ("deployment", "distribution"),
    "monta": ("edit", "editing"),
    "montare": ("edit", "editing"),
    "sottotitolo": ("subtitles", "captions"),
    "sottotitoli": ("subtitles", "captions"),
    "sottotitolazione": ("subtitles", "captioning"),
    "didascalia": ("caption", "captions"),
    "didascalie": ("caption", "captions"),
    "transizione": ("transition", "transitions"),
    "transizioni": ("transition", "transitions"),
    "sequenza": ("timeline", "sequence"),
    "comprimi": ("compress", "compression"),
    "comprimere": ("compress", "compression"),
    "compressione": ("compress", "compression"),
    "musicale": ("music",),
    "musicali": ("music",),
    "mixaggio": ("mixing",),
    "grafico": ("chart", "charts"),
    "grafici": ("chart", "charts"),
    "diagramma": ("chart", "diagram"),
    "diagrammi": ("chart", "charts", "diagrams"),
    "visualizza": ("visualize", "visualization"),
    "visualizzazione": ("visualize", "visualization"),
    "dati": ("data",),
}

MULTIWORD_EXPANSIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("create a new", ("writing-skills", "skill-creator", "writing", "skills", "creating", "authoring")),
    ("reusable agent skill", ("writing-skills", "skill-creator", "writing", "skills", "creating", "skill")),
    ("skill from scratch", ("writing-skills", "skill-creator", "writing", "skills", "creating", "new")),
    ("red green refactor", ("test-driven-development", "implementing", "feature", "bugfix", "before", "writing")),
    ("unit tests first", ("test-driven-development", "implementing", "feature", "before", "implementation")),
    ("over-engineering", ("ponytail", "yagni", "simplest", "karpathy", "surgical")),
    ("over engineering", ("ponytail", "yagni", "simplest", "karpathy", "surgical")),
    ("riga di comando", ("cli", "command", "line", "terminal")),
    ("mappa mentale", ("canvas", "json-canvas", "mind", "map")),
    ("branch di sviluppo", ("finishing-a-development-branch", "development", "branch", "merge")),
    ("subagenti separati", ("dispatching-parallel-agents", "parallel", "agents", "independent", "without", "shared", "state")),
    ("in parallelo", ("dispatching-parallel-agents", "parallel", "independent", "agents")),
    ("task indipendenti", ("dispatching-parallel-agents", "independent", "tasks", "parallel")),
    ("job ricorrente", ("automation", "scheduled", "recurring", "background")),
    ("label aria", ("a11y-debugging", "aria", "accessibility", "contrast", "keyboard")),
    ("contrasto colori", ("a11y-debugging", "color", "contrast", "accessibility")),
    ("piano di implementazione", ("writing-plans", "implementation", "plan", "spec")),
    ("sessione corrente", ("executing-plans", "inline", "plan", "session")),
    ("passo dopo passo", ("executing-plans", "step", "task", "plan")),
    ("meno robotico", ("no-ai-slop", "human", "slop", "writing")),
    ("piu umano", ("no-ai-slop", "human", "slop", "writing")),
    ("interactive html ui", ("mcp-app-development", "generative_ui", "interactive", "ui", "mcp", "app")),
    ("mcp server tool", ("mcp-app-development", "mcp", "server", "tools", "side", "pane")),
    ("row level security", ("supabase-postgres-best-practices", "supabase", "postgres", "rls", "policy")),
    ("gemini notebook", ("nlm-skill", "nlm", "notebooklm", "podcast", "audio", "overview")),
)

# Phrases give ambiguous words sufficient context to map a technical sense.
ITALIAN_PHRASE_EXPANSIONS: dict[str, tuple[str, ...]] = {
    "immagine di contenitore": ("container", "image"),
    "immagini di contenitori": ("container", "images"),
    "prova unitaria": ("unit", "test"),
    "prove unitarie": ("unit", "tests"),
    "copertura del codice": ("code", "coverage"),
    "attivita parallela": ("parallel", "task"),
    "attivita parallele": ("parallel", "tasks"),
    "attivita concorrenti": ("parallel", "tasks"),
    "voce musicale": ("vocals",),
    "voci musicali": ("vocals",),
    "voce cantata": ("vocals",),
    "voci cantate": ("vocals",),
    "foglio di calcolo": ("spreadsheet",),
    "fogli di calcolo": ("spreadsheet",),
}

# 12 Canonical Task Domains -> weighted indicator keywords
DOMAIN_TAXONOMY: dict[str, dict[str, float]] = {
    "ui-design": {
        "ui": 2.5, "ux": 2.5, "frontend": 2.2, "design": 2.0, "layout": 2.2, "css": 2.4,
        "tailwind": 2.5, "astryx": 3.5, "impeccable": 3.5, "component": 1.8, "components": 2.0,
        "theming": 2.5, "theme": 2.0, "tokens": 1.8, "responsive": 2.2, "accessibility": 2.6,
        "a11y": 3.0, "aria": 2.8, "contrast": 2.2, "visual": 1.6, "dashboard": 1.8,
        "interface": 1.8, "typography": 2.4, "mockup": 2.2, "figma": 2.5, "styling": 2.2,
    },
    "database": {
        "database": 3.0, "databases": 3.0, "sql": 3.0, "postgres": 3.2, "postgresql": 3.2,
        "sqlite": 2.8, "mysql": 3.0, "prisma": 3.2, "drizzle": 3.0, "orm": 2.6, "schema": 2.2,
        "migration": 2.4, "migrations": 2.4, "query": 1.8, "queries": 2.0, "index": 1.5,
        "indexes": 2.2, "indexing": 2.0, "table": 1.6, "tables": 1.8, "relational": 2.8,
        "supabase": 2.8, "rls": 2.8, "mongodb": 2.8, "redis": 2.6, "fts5": 2.8,
    },
    "backend-api": {
        "api": 2.4, "rest": 2.4, "graphql": 2.8, "endpoint": 2.4, "endpoints": 2.4,
        "backend": 2.4, "fastapi": 2.8, "express": 2.6, "django": 2.6, "flask": 2.6,
        "auth": 2.2, "authentication": 2.5, "authorization": 2.5, "oauth": 2.8, "jwt": 2.8,
        "cookie": 2.8, "cookies": 2.8, "samesite": 3.2, "session": 2.2, "redirect": 2.0,
        "401": 2.8, "403": 2.6, "middleware": 2.4, "gateway": 2.4, "webhook": 2.4,
    },
    "debugging-perf": {
        "debug": 2.6, "debugging": 2.8, "bug": 2.6, "bugs": 2.6, "failure": 2.2, "failing": 2.2,
        "troubleshoot": 2.6, "troubleshooting": 2.6, "diagnose": 2.5, "root": 1.6, "cause": 1.6,
        "trace": 2.0, "sentry": 3.4, "memory": 2.0, "leak": 3.0, "leaks": 3.0, "heap": 3.2,
        "snapshot": 2.6, "snapshots": 2.6, "oom": 3.4, "lcp": 3.4, "vitals": 3.0, "cwv": 3.2,
        "slow": 2.2, "latency": 2.4, "performance": 2.2, "profiling": 2.6,
    },
    "testing-qa": {
        "test": 2.2, "tests": 2.4, "testing": 2.6, "tdd": 3.5, "unit": 2.2, "pytest": 2.8,
        "jest": 2.8, "vitest": 2.8, "fixture": 2.5, "fixtures": 2.5, "mock": 2.2, "mocks": 2.2,
        "regression": 2.4, "assertion": 2.4, "assertions": 2.4, "coverage": 2.2,
        "verification": 2.2, "verify": 2.0, "evidence": 2.2, "completion": 2.0, "refactor": 1.8,
    },
    "planning-architecture": {
        "plan": 2.6, "plans": 2.8, "planning": 2.8, "spec": 2.6, "requirements": 2.4,
        "brainstorm": 3.2, "brainstorming": 3.2, "ideas": 2.0, "architecture": 2.4,
        "knowledge": 1.8, "graph": 2.4, "graphify": 3.2, "gitnexus": 3.2, "codebase": 2.0,
        "executing": 2.4, "step": 1.4, "roadmap": 2.4, "decomposition": 2.4,
    },
    "code-review-git": {
        "review": 2.6, "reviewer": 2.6, "merge": 2.8, "merging": 2.8, "branch": 2.6,
        "branches": 2.4, "worktree": 3.4, "worktrees": 3.4, "git": 2.2, "checkout": 2.4,
        "commit": 1.8, "pull": 1.8, "pr": 2.2, "diff": 2.0, "finishing": 2.4,
    },
    "security": {
        "security": 3.0, "vulnerability": 3.0, "vulnerabilities": 3.0, "hardening": 3.0,
        "supply": 2.4, "chain": 2.2, "auditor": 2.4, "cve": 3.2, "sast": 3.2, "owasp": 3.2,
        "privacy": 2.8, "encryption": 2.8, "secrets": 2.6, "injection": 2.6, "compliance": 2.2,
    },
    "devops-packaging": {
        "packaging": 3.0, "package": 2.0, "installer": 3.2, "distribution": 2.6,
        "productization": 3.0, "cross-platform": 2.6, "cross": 1.4, "platform": 1.4,
        "release": 2.2, "deploy": 2.4, "deployment": 2.6, "docker": 2.8, "container": 2.6,
        "kubernetes": 3.0, "ci": 2.2, "cd": 2.0, "colab": 3.4, "gpu": 2.8, "tpu": 2.8,
        "cron": 2.8, "scheduled": 2.8, "recurring": 2.8, "automation": 2.6, "background": 1.8,
    },
    "agent-orchestration": {
        "agent": 1.8, "agents": 2.2, "subagent": 3.0, "subagents": 3.2, "parallel": 2.6,
        "dispatching": 3.0, "swarm": 3.0, "mcp": 3.0, "plugin": 2.4, "plugins": 2.4,
        "skill": 2.0, "skills": 2.4, "router": 2.6, "routing": 2.6, "prompt": 2.8,
        "prompts": 2.8, "risen": 3.4, "rtf": 3.2, "magnitude": 3.2, "9router": 3.4,
        "context7": 3.4, "documentation": 2.0, "sdk": 2.0, "framework": 1.6, "library": 1.8,
    },
    "docs-knowledge": {
        "obsidian": 3.5, "vault": 2.8, "wikilink": 3.4, "wikilinks": 3.4, "callout": 3.0,
        "frontmatter": 2.8, "canvas": 3.2, "base": 2.2, "bases": 3.0, "markdown": 2.4,
        "note": 2.2, "notes": 2.4, "notebooklm": 3.5, "nlm": 3.4, "notebook": 2.8,
        "podcast": 3.0, "quiz": 2.6, "wiki": 2.4, "report": 2.4, "slop": 3.4, "prose": 2.8,
        "human": 2.0, "writing": 2.0, "yagni": 3.4, "ponytail": 3.5, "karpathy": 3.4,
        "defuddle": 3.4, "knap": 3.4,
    },
    "media-creative": {
        "video": 3.2, "mp4": 3.4, "hyperframes": 3.6, "footage": 3.2, "frame": 2.4,
        "color": 1.5, "grade": 2.6, "audio": 2.8, "ffmpeg": 3.2, "music": 3.2, "album": 3.4,
        "lyric": 3.4, "lyrics": 3.4, "rap": 3.4, "rhyme": 3.4,
        "photo": 2.8, "photography": 3.0, "image": 2.4, "heygen": 3.4, "voiceover": 3.2,
    },
}

DOMAIN_LABELS_IT: dict[str, str] = {
    "ui-design": "ui-design",
    "database": "database",
    "backend-api": "backend-api",
    "debugging-perf": "debugging-perf",
    "testing-qa": "testing-qa",
    "planning-architecture": "planning",
    "code-review-git": "code-review/git",
    "security": "security",
    "devops-packaging": "devops/packaging",
    "agent-orchestration": "agent/mcp",
    "docs-knowledge": "docs/knowledge",
    "media-creative": "media/creative",
}

# Vendor / framework / niche vertical anchors.
# If a skill's slug or path contains one of these anchors, the skill is considered *anchor-locked*:
#   - When the query/context mentions the anchor -> STRONG specialist boost.
#   - When the query/context does NOT mention the anchor -> anti-hijack specificity penalty.
VERTICAL_ANCHORS: frozenset[str] = frozenset({
    # Niche UI / Game / Native frameworks
    "makepad", "tauri", "flutter", "swiftui", "jetpack", "unity", "unreal", "godot", "bevy",
    "threejs", "gsap", "scrolltrigger", "remotion", "hyperframes", "storybook", "figma", "canva",
    # Cloud / SaaS / Vendor-specific SDKs & Integrations
    "upstash", "qstash", "supabase", "mongodb", "cosmosdb", "dynamodb", "neo4j", "pinecone", "weaviate",
    "qdrant", "milvus", "algolia", "elasticsearch", "bigquery", "snowflake", "databricks",
    "activecampaign", "airtable", "amplitude", "hubspot", "salesforce", "zendesk", "jira",
    "confluence", "asana", "monday", "clickup", "notion", "linear", "slack", "discord",
    "telegram", "whatsapp", "twilio", "sendgrid", "mailchimp", "customerio", "intercom",
    "stripe", "paypal", "shopify", "woocommerce", "magento", "wordpress", "drupal", "webflow",
    "vercel", "netlify", "cloudflare", "heroku", "railway", "flyio", "aws", "azure", "gcp",
    "bullmq", "celery", "kafka", "rabbitmq", "temporal", "airflow", "prefect", "dagster",
    "testrail", "datadog", "newrelic", "grafana", "prometheus", "pagerduty", "sentry",
    # Local vertical suites / domain-locked ecosystems
    "artcraft", "album", "lyric", "lyrics", "rap", "music",
    "obsidian", "notebooklm", "nlm", "colab", "9router", "magnitude", "heretic",
    "seo", "eeat", "adsense", "adwords", "tiktok", "instagram", "youtube", "linkedin",
    "blockchain", "solidity", "web3", "ethereum", "solana", "nft", "defi",
    "ios", "android", "xcode", "cocoapods", "gradle", "expo",
    "yao", "andruia", "helium", "rube", "composio", "apify", "base44", "postman", "coderabbit",
    "codex", "n8n", "zapier", "makecom", "homeassistant", "obsidian",
})

# Pairs of domains that are strongly incompatible when the task has a single clear focus
INCOMPATIBLE_DOMAINS: dict[str, frozenset[str]] = {
    "ui-design": frozenset({"media-creative", "database", "security"}),
    "database": frozenset({"media-creative", "ui-design"}),
    "devops-packaging": frozenset({"media-creative", "docs-knowledge"}),
    "testing-qa": frozenset({"media-creative"}),
    "code-review-git": frozenset({"media-creative"}),
    "security": frozenset({"media-creative"}),
    "backend-api": frozenset({"media-creative"}),
}

# Universal orthogonal intent modalities across ALL 12 domains (code, UI, DB, API, docs, media, security, devops, agents)
INTENT_MODALITIES: dict[str, frozenset[str]] = {
    "produce": frozenset({
        "create", "produce", "production", "author", "authoring", "build", "make", "edit",
        "editing", "render", "rendering", "animate", "animation", "compose", "motion",
        "design", "generate", "filmmaking", "storyboard", "montage", "craft", "implement",
        "write", "writing", "direct", "directing", "develop", "architect", "model",
        "prototype", "scaffold", "draft", "mix", "master", "photograph", "illustrate",
    }),
    "publish": frozenset({
        "publish", "publishing", "publisher", "upload", "uploader", "post", "posting",
        "distribute", "syndicate", "share", "schedule", "social", "channel", "marketing",
        "monetize", "promote", "campaign", "broadcast", "seo", "newsletter", "crosspost",
        "repurpose", "outreach", "growth", "tweet", "thread",
    }),
    "ingest_analyze": frozenset({
        "scrape", "scraping", "scraper", "crawl", "crawler", "spider", "extract", "extraction",
        "extractor", "download", "downloader", "fetch", "url", "urls", "transcript", "transcribe",
        "transcription", "summarize", "summarizer", "summary", "caption", "subtitles",
        "scan", "scanner", "understand", "comprehend", "ingest", "watch", "clipper",
        "digest", "recap", "harvest", "ocr", "parse", "parser",
    }),
    "debug_audit": frozenset({
        "debug", "debugging", "diagnose", "troubleshoot", "troubleshooting", "fix", "bug",
        "leak", "audit", "auditor", "vulnerability", "lint", "verify", "verification",
        "test", "testing", "qa", "inspect", "profile", "benchmark",
    }),
    "ops_deploy": frozenset({
        "deploy", "deployment", "release", "packaging", "installer", "ci", "cd", "docker",
        "kubernetes", "infra", "monitor", "monitoring", "backup", "migrate", "migration",
        "observability", "alert", "hosting",
    }),
}

INCOMPATIBLE_MODALITIES: dict[str, frozenset[str]] = {
    "produce": frozenset({"publish", "ingest_analyze"}),
    "publish": frozenset({"produce", "ingest_analyze", "debug_audit"}),
    "ingest_analyze": frozenset({"produce", "publish", "ops_deploy"}),
    "debug_audit": frozenset({"publish"}),
    "ops_deploy": frozenset({"publish", "ingest_analyze"}),
}


def _detect_modalities(tokens: set[str] | list[str]) -> set[str]:
    stemmed = _stem_set(tokens)
    found: set[str] = set()
    for mod, vocab in INTENT_MODALITIES.items():
        if any(w in stemmed or _stem_lite(w) in stemmed for w in vocab):
            found.add(mod)
    return found

# Discovery prior: Skill Recovery / Capability Wiki exists to recover NON-ACTIVE capabilities
# (`COLD`, `AWESOME`, on-demand `WARM` / external catalog skills) that are NOT already injected into the
# agent's active system prompt. Client namespace tier (`client_tier`) is kept ONLY for homonym deduplication
# (picking the clean client-readable path when the same skill exists in multiple mirrors), never to privilege
# already-active skills over non-active specialists!
NON_ACTIVE_DISCOVERY_BOOST: float = 3.5
NON_SKILL_RESOURCE_PENALTY: float = -3.5


def _tokenize(text: str) -> list[str]:
    if not text:
        return []
    return re.findall(r"[a-z0-9]+", "".join(ch for ch in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(ch)))


def _stem_lite(token: str) -> str:
    """Lightweight deterministic English suffix normalizer for in-memory token overlap."""
    t = token.casefold()
    if len(t) <= 3:
        return t
    if t.endswith("ies") and len(t) > 4:
        return t[:-3] + "y"
    if t.endswith("ing") and len(t) > 5:
        base = t[:-3]
        if len(base) >= 3 and base[-1] == base[-2]:
            base = base[:-1]
        return base
    if t.endswith("tion") and len(t) > 6:
        return t[:-4] + "te"
    if t.endswith("es") and len(t) > 4 and t[-3] in "sxz":
        return t[:-2]
    if t.endswith("ed") and len(t) > 4:
        return t[:-2]
    if t.endswith("s") and not t.endswith("ss") and len(t) > 3:
        return t[:-1]
    return t


_ACTION_STEMS = frozenset(_stem_lite(action) for action in (
    "design", "build", "create", "debug", "diagnose", "test", "verify", "review",
    "merge", "plan", "execute", "optimize", "audit", "package", "deploy", "automate",
    "query", "migrate", "rewrite", "route", "recreate", "replicate",
))

# Keep the first weight for stems shared by multiple keywords, as in the exact lookup's fallback.
_STEMMED_DOMAIN_WEIGHTS = {
    domain: {_stem_lite(keyword): weight for keyword, weight in reversed(weights.items())}
    for domain, weights in DOMAIN_TAXONOMY.items()
}


def _stem_set(tokens: list[str] | set[str]) -> set[str]:
    out: set[str] = set()
    for tok in tokens:
        if len(tok) >= 2:
            out.add(tok)
            out.add(_stem_lite(tok))
    return out


@dataclass
class TaskContext:
    raw_query: str
    context: str = ""
    core_terms: list[str] = field(default_factory=list)
    expanded_terms: list[str] = field(default_factory=list)
    primary_domains: list[tuple[str, float]] = field(default_factory=list)
    intent_actions: set[str] = field(default_factory=set)
    intent_modalities: set[str] = field(default_factory=set)
    mentioned_anchors: set[str] = field(default_factory=set)
    has_technical_signal: bool = False


def classify_task_context(query: str, context: str = "") -> TaskContext:
    """Classify task + optional stack/domain context into 12 canonical domains and expand bilingual terms."""
    combined_raw = f"{query or ''} {context or ''}".strip()
    q_tokens = _tokenize(query or "")
    ctx_tokens = _tokenize(context or "")
    all_raw_tokens = list(dict.fromkeys(q_tokens + ctx_tokens))

    core_terms = [
        t for t in all_raw_tokens
        if (len(t) >= 3 or t in {"ui", "ux", "db", "ci", "cd", "pr", "ai", "qa", "js", "ts"})
        and t not in FUNCTION_STOPWORDS
    ]

    expanded: list[str] = list(core_terms)
    seen_exp = set(expanded)

    def _add_exp(words: tuple[str, ...] | list[str]) -> None:
        for w in words:
            for sub in _tokenize(w):
                if sub not in seen_exp and sub not in FUNCTION_STOPWORDS:
                    seen_exp.add(sub)
                    expanded.append(sub)

    low_combined = "".join(ch for ch in unicodedata.normalize("NFKD", combined_raw.casefold()) if not unicodedata.combining(ch))
    for phrase, targets in MULTIWORD_EXPANSIONS:
        if phrase in low_combined:
            _add_exp(targets)

    normalized_query = f" {' '.join(q_tokens)} "
    normalized_context = f" {' '.join(ctx_tokens)} "
    for phrase, targets in ITALIAN_PHRASE_EXPANSIONS.items():
        if f" {phrase} " in normalized_query or f" {phrase} " in normalized_context:
            _add_exp(targets)

    for tok in core_terms:
        if tok in BILINGUAL_EXPANSIONS:
            _add_exp(BILINGUAL_EXPANSIONS[tok])

    # Score canonical domains; context tokens receive a 1.25x multiplier when explicitly supplied
    ctx_set = set(ctx_tokens)
    domain_scores: dict[str, float] = {}
    for domain, weights in DOMAIN_TAXONOMY.items():
        score = 0.0
        stemmed_weights = _STEMMED_DOMAIN_WEIGHTS[domain]
        for term in expanded:
            w = weights.get(term)
            if w is None:
                w = stemmed_weights.get(_stem_lite(term), 0.0) * 0.85
            if w:
                mult = 1.25 if term in ctx_set else 1.0
                score += w * mult
        if score >= 1.8:
            domain_scores[domain] = round(score, 3)

    ordered_domains = sorted(domain_scores.items(), key=lambda kv: (-kv[1], kv[0]))
    if ordered_domains:
        top_score = ordered_domains[0][1]
        primary_domains = [
            (d, s) for d, s in ordered_domains[:3]
            if s >= max(2.0, top_score * 0.45)
        ]
    else:
        primary_domains = []

    raw_stems = _stem_set(all_raw_tokens)
    mentioned_anchors = {
        anc for anc in VERTICAL_ANCHORS
        if anc in raw_stems or anc in all_raw_tokens or re.search(r'(?<![\w-])' + re.escape(anc) + r'(?![\w-])', low_combined)
    }

    intent_actions = {t for t in expanded if _stem_lite(t) in _ACTION_STEMS}
    intent_modalities = _detect_modalities(expanded)

    has_tech = bool(primary_domains or mentioned_anchors or len(intent_actions) >= 1)
    return TaskContext(
        raw_query=query or "",
        context=context or "",
        core_terms=core_terms,
        expanded_terms=expanded,
        primary_domains=primary_domains,
        intent_actions=intent_actions,
        intent_modalities=intent_modalities,
        mentioned_anchors=mentioned_anchors,
        has_technical_signal=has_tech,
    )


def specific_context_concepts(task_ctx: TaskContext, excluded=()) -> set[str]:
    """Reuse the classified bilingual expansion; count each normalized stem once."""
    stop = FUNCTION_STOPWORDS | LOW_SPECIFICITY_TOKENS | frozenset(excluded)
    stop_stems = {_stem_lite(token) for token in stop}
    return {
        _stem_lite(token)
        for token in task_ctx.expanded_terms
        if token not in stop and _stem_lite(token) not in stop_stems
    }


def _flatten_strings(*values: Any) -> list[str]:
    out: list[str] = []
    for val in values:
        if isinstance(val, str) and val.strip():
            out.append(val.strip())
        elif isinstance(val, (list, tuple, set)):
            for item in val:
                if isinstance(item, str) and item.strip():
                    out.append(item.strip())
    return out


def _infer_profile_domains(text_tokens: set[str], raw_domains: list[str]) -> list[str]:
    combined = set(text_tokens)
    for d in raw_domains:
        combined.update(_tokenize(d))
    scores: dict[str, float] = {}
    for dom, weights in DOMAIN_TAXONOMY.items():
        sc = 0.0
        for tok in combined:
            if tok in weights:
                sc += weights[tok]
        if sc >= 2.4:
            scores[dom] = sc
    ordered = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    if not ordered:
        return []
    top = ordered[0][1]
    return [d for d, s in ordered[:3] if s >= max(2.4, top * 0.5)]


def build_semantic_profile(
    name: str,
    summary: str = "",
    domains: list[str] | None = None,
    aliases: list[str] | None = None,
    when_to_use: list[str] | str = "",
    when_not_to_use: list[str] | str = "",
    capabilities: list[str] | str = "",
    source_path: str = "",
) -> dict[str, Any]:
    """Build compact structured semantic profile stored per WikiIndex page."""
    raw_domains = _flatten_strings(domains)
    alias_list = _flatten_strings(aliases)
    wtu_text = " ".join(_flatten_strings(when_to_use))[:900]
    wntu_text = " ".join(_flatten_strings(when_not_to_use))[:500]
    cap_text = " ".join(_flatten_strings(capabilities))[:900]
    sum_text = (summary or "").strip()[:600]

    slug_tokens = set(_tokenize(name))
    path_low = (source_path or "").replace("\\", "/").casefold()
    path_segments = set(_tokenize("/".join(path_low.split("/")[-4:])))
    # Ignore generic container directory names when detecting vertical path anchors
    container_noise = {
        "users", "gemini", "antigravity", "config", "plugins", "skills", "cold",
        "awesome", "claude", "codex", "cache", "openai", "curated", "remote", "agents",
        "builtin", "skill", "md",
    }
    meaningful_path_tokens = path_segments - container_noise
    core_profile_tokens = set(_tokenize(f"{name} {sum_text} {wtu_text} {' '.join(raw_domains)}"))

    # Slug/path anchors represent true vertical lock-in; summary/domain anchors also qualify
    # for ecosystem tools like obsidian/notebooklm/colab/makepad/supabase when explicitly declared
    explicit_ecosystem_anchors = {
        "obsidian", "notebooklm", "nlm", "colab", "makepad", "artcraft", "hyperframes", "sentry",
        "postman", "apify", "base44", "coderabbit",
    }
    anchors = sorted(
        anc for anc in VERTICAL_ANCHORS
        if anc in slug_tokens
        or (anc in meaningful_path_tokens and anc in {"lyric", "artcraft", "makepad", "upstash", "shopify", "unity", "postman", "base44", "apify"})
        or (anc in core_profile_tokens and anc in explicit_ecosystem_anchors)
    )

    canonical_domains = _infer_profile_domains(core_profile_tokens, raw_domains)
    slug_modalities = sorted(_detect_modalities(slug_tokens))
    intent_modalities = sorted(_detect_modalities(slug_tokens | set(_tokenize(f"{sum_text} {wtu_text}"))))

    return {
        "summary": sum_text,
        "raw_domains": raw_domains[:12],
        "canonical_domains": canonical_domains,
        "aliases": alias_list[:12],
        "when_to_use": wtu_text,
        "when_not_to_use": wntu_text,
        "capabilities": cap_text,
        "anchor_terms": anchors,
        "slug_modalities": slug_modalities,
        "intent_modalities": intent_modalities,
    }


def score_candidate(task_ctx: TaskContext, item: dict[str, Any]) -> tuple[float, str | None, str]:
    """Compute composite contextual utility score (higher = better), matched_domain, and concise reason."""
    name = item.get("name") or ""
    raw_bm25 = float(item.get("score") or 0.0)
    # FTS5 bm25() is negative (more negative = stronger lexical hit). Clamp to [0, 32] then scale.
    lexical_base = min(32.0, max(0.0, -raw_bm25)) * 0.55

    tier = int(item.get("client_tier", 5))
    is_active = item.get("is_active_in_prompt")
    if is_active is None:
        is_active = tier in (0, 1, 2)
    kind = item.get("kind", "skill")
    discovery_boost = (
        NON_SKILL_RESOURCE_PENALTY
        if kind != "skill"
        else (0.0 if is_active else NON_ACTIVE_DISCOVERY_BOOST)
    )

    profile = item.get("semantic_profile")
    if not isinstance(profile, dict):
        desc = ""
        matches = (item.get("resolution") or {}).get("matches") or []
        if matches and isinstance(matches[0], dict):
            desc = matches[0].get("description") or ""
        profile = build_semantic_profile(name=name, summary=desc)

    name_tokens = _stem_set(_tokenize(name))
    alias_tokens = _stem_set(_tokenize(" ".join(profile.get("aliases") or [])))
    wtu_tokens = _stem_set(_tokenize(profile.get("when_to_use") or ""))
    sum_tokens = _stem_set(_tokenize(profile.get("summary") or ""))
    cap_tokens = _stem_set(_tokenize(profile.get("capabilities") or ""))
    wntu_tokens = _stem_set(_tokenize(profile.get("when_not_to_use") or ""))
    all_skill_tokens = name_tokens | alias_tokens | wtu_tokens | sum_tokens | cap_tokens

    # 1. Multi-concept coverage on core terms (primary weight) + expanded terms (secondary weight)
    core_set = set(task_ctx.core_terms)
    concept_terms = [t for t in task_ctx.expanded_terms if len(t) >= 2]
    specific_hits = 0.0
    specific_total = 0.0
    core_matched_count = 0
    wtu_hits = 0
    name_hits: list[str] = []
    for term in concept_terms:
        st = _stem_lite(term)
        is_core = term in core_set
        base_w = 1.0 if is_core else 0.45
        weight = base_w * (0.35 if term in LOW_SPECIFICITY_TOKENS else 1.0)
        specific_total += weight
        if st in all_skill_tokens or term in all_skill_tokens:
            specific_hits += weight
            if is_core and term not in LOW_SPECIFICITY_TOKENS:
                core_matched_count += 1
            if st in wtu_tokens or st in sum_tokens:
                wtu_hits += 1
            if (st in name_tokens or st in alias_tokens) and term not in LOW_SPECIFICITY_TOKENS:
                name_hits.append(term)

    coverage_ratio = (specific_hits / specific_total) if specific_total > 0 else 0.0
    coverage_boost = (
        coverage_ratio * 15.0
        + min(10.0, core_matched_count * 3.0)
        + min(7.0, wtu_hits * 1.5)
        + min(6.0, len(name_hits) * 2.2)
    )

    # Exact / near-exact slug match bonus (including phrase-triggered canonical skill slugs)
    expanded_hyphen_blob = " ".join(task_ctx.expanded_terms)
    raw_q_low = f"{task_ctx.raw_query} {task_ctx.context}".casefold()
    slug_low = name.casefold()
    slug_parts = [p for p in slug_low.split("-") if len(p) >= 2]
    exact_slug_boost = 0.0
    if len(slug_low) >= 4 and slug_low in raw_q_low:
        exact_slug_boost = 10.0
    elif len(slug_parts) >= 2:
        expanded_stems = _stem_set(task_ctx.expanded_terms)
        if all(_stem_lite(part) in expanded_stems for part in slug_parts):
            exact_slug_boost = 7.5

    # 2. Domain alignment vs cross-domain mismatch
    cand_domains = set(profile.get("canonical_domains") or [])
    matched_domain: str | None = None
    domain_delta = 0.0
    if task_ctx.primary_domains:
        top_dom, top_dom_w = task_ctx.primary_domains[0]
        task_dom_map = dict(task_ctx.primary_domains)
        shared = [d for d, _ in task_ctx.primary_domains if d in cand_domains]
        if shared:
            matched_domain = shared[0]
            share_ratio = task_dom_map[matched_domain] / max(top_dom_w, 1.0)
            domain_delta += 9.5 * share_ratio + (2.0 if len(shared) >= 2 else 0.0)
        elif cand_domains:
            incompat = INCOMPATIBLE_DOMAINS.get(top_dom, frozenset())
            if cand_domains.issubset(incompat) or (cand_domains & incompat and top_dom not in cand_domains):
                domain_delta -= 14.0
            else:
                domain_delta -= 4.5

    # 3. Anti-Hijack Vendor / Vertical Anchor Gate
    anchors = set(profile.get("anchor_terms") or [])
    slug_anchors = {anc for anc in anchors if anc in name_tokens}
    anchor_delta = 0.0
    if anchors:
        matched_anchors = anchors & task_ctx.mentioned_anchors
        if matched_anchors:
            # Explicit specialist match! Overrides cold tier handicap while still letting multi-concept fit decide among siblings.
            anchor_delta += 12.5 + min(4.0, (len(matched_anchors) - 1) * 3.0)
        elif slug_anchors:
            # Unrequested vendor/product/vertical lock-in in the skill slug -> decisive anti-hijack exclusion
            anchor_delta -= 32.0
        else:
            anchor_delta -= 12.0

    # 4. Negative trigger (`when_not_to_use`) conflict
    wntu_penalty = 0.0
    if wntu_tokens:
        core_stems = {_stem_lite(t) for t in task_ctx.core_terms if t not in LOW_SPECIFICITY_TOKENS}
        if len(core_stems & wntu_tokens) >= 2 and not (anchors & task_ctx.mentioned_anchors):
            wntu_penalty = -6.0

    # 5. Single-token name-only match penalty (stops 1 generic word in any title from hijacking multi-word tasks)
    single_word_penalty = 0.0
    if len(task_ctx.core_terms) >= 2 and specific_hits <= 1.05 and not (anchors & task_ctx.mentioned_anchors):
        single_word_penalty = -7.5

    # 6. Universal Intent Modality Gate (produce vs publish vs ingest_analyze vs debug_audit vs ops_deploy)
    modality_delta = 0.0
    if task_ctx.intent_modalities:
        raw_slug_mods = profile.get("slug_modalities")
        raw_cand_mods = profile.get("intent_modalities")
        cand_slug_mods = set(raw_slug_mods) if raw_slug_mods is not None else _detect_modalities(name_tokens)
        cand_mods = set(raw_cand_mods) if raw_cand_mods is not None else _detect_modalities(name_tokens | sum_tokens | wtu_tokens)

        disallowed: set[str] = set()
        for tm in task_ctx.intent_modalities:
            disallowed.update(INCOMPATIBLE_MODALITIES.get(tm, frozenset()))
        disallowed -= task_ctx.intent_modalities

        slug_conflicts = cand_slug_mods & disallowed
        body_conflicts = cand_mods & disallowed
        shared_mods = cand_mods & task_ctx.intent_modalities

        if slug_conflicts and not (anchors & task_ctx.mentioned_anchors):
            modality_delta -= 16.0
        elif body_conflicts and not shared_mods and not (anchors & task_ctx.mentioned_anchors):
            modality_delta -= 9.5
        elif shared_mods:
            modality_delta += 5.5

    total_utility = (
        lexical_base
        + discovery_boost
        + coverage_boost
        + exact_slug_boost
        + domain_delta
        + anchor_delta
        + wntu_penalty
        + single_word_penalty
        + modality_delta
    )

    # Build concise, honest Italian reason for UI / Markdown surfaces
    reason_parts: list[str] = []
    if matched_domain:
        reason_parts.append(f"Dominio: {DOMAIN_LABELS_IT.get(matched_domain, matched_domain)}")
    if anchors & task_ctx.mentioned_anchors:
        anc_txt = ", ".join(sorted(anchors & task_ctx.mentioned_anchors)[:2])
        reason_parts.append(f"specialista {anc_txt}")
    elif wtu_hits >= 2:
        reason_parts.append("match su scopo/when_to_use")
    elif name_hits:
        reason_parts.append(f"concetti ({', '.join(name_hits[:3])})")
    else:
        reason_parts.append("rilevanza contestuale FTS5")

    return round(total_utility, 4), matched_domain, " · ".join(reason_parts)


def memory_candidate_compatible(task_ctx: TaskContext, item: dict[str, Any]) -> bool:
    """Conservative recall gate using existing semantic profile and Stage-2 utility."""
    profile = item.get("semantic_profile") or build_semantic_profile(
        name=item.get("name", ""), summary=item.get("description", "")
    )
    task_domains = {d for d, _ in task_ctx.primary_domains}
    candidate_domains = set(profile.get("canonical_domains") or [])
    if task_domains and candidate_domains and not task_domains & candidate_domains:
        return False
    anchors = set(profile.get("anchor_terms") or [])
    matched_anchors = anchors & task_ctx.mentioned_anchors
    if anchors and not matched_anchors:
        return False
    if task_ctx.intent_modalities and not matched_anchors:
        disallowed = set().union(
            *(INCOMPATIBLE_MODALITIES.get(m, frozenset()) for m in task_ctx.intent_modalities)
        ) - task_ctx.intent_modalities
        slug_mods = set(profile.get("slug_modalities") or [])
        body_mods = set(profile.get("intent_modalities") or [])
        if slug_mods & disallowed or (body_mods & disallowed and not body_mods & task_ctx.intent_modalities):
            return False
    core = {_stem_lite(t) for t in task_ctx.core_terms if t not in LOW_SPECIFICITY_TOKENS}
    excluded = _stem_set(_tokenize(profile.get("when_not_to_use") or ""))
    if len(core & excluded) >= 2 and not matched_anchors:
        return False
    utility, _, _ = score_candidate(task_ctx, {**item, "semantic_profile": profile})
    return utility > 0


def rerank_candidates(task_ctx: TaskContext, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rerank candidate dicts best-first. Sets negative `score` (lower = better) for FTS5 compatibility."""
    if not candidates:
        return []
    scored_items: list[tuple[float, int, str, dict[str, Any]]] = []
    for item in candidates:
        out = dict(item)
        utility, matched_dom, reason = score_candidate(task_ctx, out)
        out["rerank_utility"] = utility
        out["score"] = round(-utility, 4)
        if matched_dom:
            out["matched_domain"] = matched_dom
        else:
            out.setdefault("matched_domain", None)
        out["reason"] = reason
        is_active = bool(out.get("is_active_in_prompt", int(out.get("client_tier", 5)) in (0, 1, 2)))
        cid = str(out.get("canonical_id") or out.get("name") or "")
        # On exact score tie, prefer non-active skills first (is_active=False -> 0 < True -> 1)
        scored_items.append((utility, 0 if not is_active else 1, cid, out))

    scored_items.sort(key=lambda tup: (-tup[0], tup[1], tup[2]))
    return [tup[3] for tup in scored_items]
