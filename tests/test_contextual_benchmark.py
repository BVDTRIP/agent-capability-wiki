"""Controlled contextual benchmark; no dependency on a user's installed catalog."""
import pytest
from capwiki.core.context_reranker import build_semantic_profile, classify_task_context, rerank_candidates

CASES = [
    ("ui", "desktop ui frontend design visual verification dashboard", "", "ui-visual-validator", "frontend UI design layout visual verification dashboard components", "album-dashboard", "music album dashboard track progress lyrics"),
    ("design-system", "choose UI components layout styling theming design system", "", "design-system", "UI components layout styling themes design system tokens", "seo-authority-builder", "SEO site visual layout design authority"),
    ("database", "design relational database schema sql indexes and migrations", "", "database-design", "relational database design SQL schema indexes migrations", "obsidian-bases", "Obsidian database views schema indexes notes"),
    ("rls", "write database query and row level security policy", "Supabase PostgreSQL", "supabase-rls", "Supabase PostgreSQL row level security policies SQL query", "mongodb-search", "MongoDB database search query security policy"),
    ("packaging", "software productization packaging installer cross-platform distribution", "", "desktop-distribution", "cross-platform software packaging installer distribution", "makepad-deployment", "Makepad software packaging installer distribution"),
    ("specialist", "packaging installer cross-platform distribution", "Makepad Rust desktop app", "makepad-deployment", "Makepad Rust app packaging installer cross-platform distribution", "desktop-distribution", "general desktop packaging installer distribution"),
    ("verification", "source provenance release verification before claiming completion", "", "release-verification", "source provenance release verification evidence completion", "artcraft-qa", "ArtCraft creative output verification completion"),
    ("review", "independent code review against requirements before merging branch", "", "code-review", "independent code review requirements Git merging branch", "seo-review", "SEO content review requirements branch"),
    ("mcp", "build mcp server tool with interactive html ui app in side pane", "", "mcp-app-development", "MCP server interactive HTML UI app side pane tools", "upstash-vector-js", "Upstash vector JS MCP server tool"),
    ("a11y", "audit semantic html aria labels keyboard focus and color contrast", "", "a11y-debugging", "semantic HTML accessibility ARIA labels keyboard focus color contrast", "gsap-scrolltrigger", "GSAP visual HTML animation focus color"),
    ("perf", "debug slow page load largest contentful paint core web vitals", "", "web-perf", "debug slow page load largest contentful paint core web vitals LCP", "album-dashboard", "music album dashboard page load"),
    ("auth", "diagnose 401 redirect session expiration Set-Cookie SameSite", "", "cookie-debugging", "diagnose HTTP 401 redirect session expiration cookies SameSite authentication", "seo-authority-builder", "SEO HTTP redirects website authority"),
    ("memory", "heap snapshot comparison javascript OOM memory leak", "", "memory-leak-debugging", "javascript OOM heap snapshot comparison memory leak debugging", "obsidian-memory", "Obsidian notes memory vault snapshot"),
    ("security", "audit dependencies for supply chain vulnerabilities and security hardening", "", "dependency-audit", "audit dependency supply chain vulnerabilities security hardening", "seo-audit", "SEO audit website dependencies"),
    ("yagni", "smallest surgical code change without over-engineering or bloat", "", "minimal-code-change", "small surgical code changes YAGNI avoid over-engineering and bloat", "artcraft-qa", "ArtCraft production quality engineering code change"),
    ("docs", "fetch up-to-date official framework library api documentation and code examples", "", "library-documentation", "retrieve current official framework library API documentation code examples", "seo-authority-builder", "SEO documentation API examples authority"),
]

@pytest.mark.parametrize("case", CASES, ids=[case[0] for case in CASES])
def test_contextual_benchmark(case):
    _, query, context, good, good_desc, bad, bad_desc = case
    items = [
        {"name": bad, "canonical_id": "skill::"+bad, "score": -14.0, "client_tier": 0, "is_active_in_prompt": True,
         "semantic_profile": build_semantic_profile(bad, summary=bad_desc)},
        {"name": good, "canonical_id": "skill::"+good, "score": -12.0, "client_tier": 5, "is_active_in_prompt": False,
         "semantic_profile": build_semantic_profile(good, summary=good_desc)},
    ]
    assert rerank_candidates(classify_task_context(query, context), items)[0]["name"] == good

def test_anchor_requires_actual_mention():
    assert "rap" not in classify_task_context("wrap component in div").mentioned_anchors
    assert "supabase" not in classify_task_context("database RLS policy").mentioned_anchors
    assert "supabase" in classify_task_context("database RLS policy", "Supabase").mentioned_anchors
