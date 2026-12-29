import pytest

from capwiki.core.contextual_discovery import (
    TaskAnalysis,
    analyze_request,
    build_contextual_queries,
    build_subagent_skill_brief,
    check_subagent_coverage,
    is_trivial_task,
)


def test_analyze_request_extracts_domains_without_inventing_stack():
    analysis = analyze_request(
        "Pianifica un redesign della CLI per agenti con output strutturato e test di integrazione",
        context="TypeScript Node.js",
    )
    assert "TypeScript" in analysis.stack
    assert "Node.js" in analysis.stack
    assert "Rust" not in analysis.stack
    assert "design" in analysis.phases
    assert "verify" in analysis.phases
    batches = build_contextual_queries(analysis, max_batches=3)
    assert len(batches) >= 2
    areas = {b["area"] for b in batches}
    assert "Documentation & Developer Experience" in areas or "Testing & Quality Assurance" in areas


def test_trivial_task_skips_capwiki_discovery():
    assert is_trivial_task("ciao") is True
    assert is_trivial_task("git status") is True
    assert is_trivial_task("Pianifica un audit di sicurezza OWASP") is False


def test_subagent_coverage_short_circuit_and_gap_queries():
    provided = [
        {
            "name": "mcp-builder",
            "canonical_id": "skill::mcp-builder",
            "state": "loaded",
            "description": "Create MCP server architecture, protocol tool contracts, and schema validation",
        },
        {
            "name": "agent-evaluation",
            "canonical_id": "skill::agent-evaluation",
            "state": "candidate",
            "description": "Behavioral testing and reliability evaluation for agents",
        },
    ]
    brief_ok = build_subagent_skill_brief(
        role="MCP Architecture Audit",
        task_objective="Audit MCP server contracts",
        required_competencies=["mcp server architecture", "schema validation"],
        provided_skills=provided,
        stack=["Python", "FastMCP"],
    )
    assert brief_ok["coverage"]["is_fully_covered"] is True
    assert brief_ok["coverage"]["skip_redundant_search"] is True
    assert brief_ok["missing_competency_queries"] == []

    brief_gap = build_subagent_skill_brief(
        role="Testing & CLI Reliability",
        task_objective="Test CLI output and agent reliability",
        required_competencies=[
            "mcp server architecture",
            "behavioral testing agent evaluation",
            "structured terminal cli discoverability",
        ],
        provided_skills=provided,
        stack=["TypeScript"],
    )
    cov = brief_gap["coverage"]
    assert "mcp server architecture" in cov["covered"]
    assert "behavioral testing agent evaluation" in cov["stale_or_unloaded"]
    assert "structured terminal cli discoverability" in cov["missing"]
    assert cov["needs_autonomous_search"] is True
    assert cov["needs_skill_load"] is True
    assert len(brief_gap["missing_competency_queries"]) == 1
    assert "cli" in brief_gap["missing_competency_queries"][0]["query"]


def test_subagent_coverage_flags_unloaded_and_missing():
    provided = [
        {
            "name": "mcp-builder",
            "canonical_id": "skill::mcp-builder",
            "state": "candidate",
            "competencies": ["mcp server architecture"],
        },
    ]
    res = check_subagent_coverage(
        ["mcp server architecture", "cli integration testing"], provided
    )
    assert "cli integration testing" in res["missing"]
    assert "mcp server architecture" in res["stale_or_unloaded"]


@pytest.mark.parametrize(
    "objective,context,stack,skills,expected,forbidden",
    [
        ("Design MCP server", "Python FastMCP", ["Python", "FastMCP"], ["mcp server architecture", "schema validation", "mcp contract testing"], ["mcp", "schema", "contract"], ["album-dashboard", "seo"]),
        ("Redesign agent CLI", "TypeScript CLI", ["TypeScript", "Node.js"], ["agent cli design", "terminal interaction design", "cli integration testing"], ["cli", "terminal", "testing"], ["album-dashboard", "makepad"]),
        ("Security audit", "REST API OAuth2", ["Node.js", "PostgreSQL"], ["security audit", "owasp vulnerability analysis", "auth threat modeling"], ["security", "owasp", "auth"], ["album-dashboard", "artcraft"]),
        ("TypeScript refactor", "ESM strict", ["TypeScript", "Vitest"], ["typescript refactoring", "code quality review", "regression testing"], ["typescript", "refactor", "regression"], ["album-dashboard", "seo"]),
        ("UI design system", "React Tailwind", ["React", "Tailwind"], ["ui design system", "accessibility a11y", "visual verification"], ["ui", "accessibility", "visual"], ["album-dashboard", "makepad"]),
        ("Multi-agent workflow", "Orchestration", ["Python", "MCP"], ["multi-agent workflow planning", "subagent orchestration", "agent evaluation"], ["agent", "subagent", "evaluation"], ["album-dashboard", "artcraft"]),
        ("Technical debugging", "Python asyncio", ["Python", "asyncio"], ["systematic debugging", "reliability engineering", "performance profiling"], ["debug", "reliability", "performance"], ["album-dashboard", "seo"]),
        ("Tech research", "RAG backend", ["Python", "SQL"], ["deep research evaluation", "database architecture", "benchmark comparison"], ["research", "database", "benchmark"], ["album-dashboard", "makepad"]),
    ],
)
def test_eight_contextual_scenarios(objective, context, stack, skills, expected, forbidden):
    analysis = TaskAnalysis(objective=objective, context=context, stack=stack, required_skills=skills, phases=["design", "verify"])
    batches = build_contextual_queries(analysis, max_batches=3, default_limit=3)
    assert 1 <= len(batches) <= 3
    combined = " ".join(f"{q['area']} {q['context']} {q['query']}" for q in batches).lower()
    for term in expected:
        assert term.lower() in combined
    for term in forbidden:
        assert term.lower() not in combined
