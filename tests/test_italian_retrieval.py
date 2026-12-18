import unicodedata

import pytest

from capwiki.core.context_reranker import classify_task_context
from capwiki.core.registry import Registry
from capwiki.core.retrieval import recommendations, route_structured


@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_italian_accents_are_folded_before_expansion(form):
    query = unicodedata.normalize(form, "Accessibilità da tastiera")
    terms = classify_task_context(query).expanded_terms
    assert {"accessibilita", "accessibility", "keyboard"} <= set(terms)


@pytest.mark.parametrize(("query", "expected"), [
    ("sottotitolo e montaggio", {"subtitles", "editing"}),
    ("sottotitoli e montare", {"subtitles", "editing"}),
    ("etichetta e caratteri tipografici", {"labels", "typography"}),
    ("etichette e tipografia", {"labels", "typography"}),
    ("rilasci e immagini di contenitori", {"release", "images", "container"}),
    ("validare richieste e rotte", {"validation", "request", "endpoint"}),
    ("prove unitarie e copertura del codice", {"unit", "tests", "coverage"}),
    ("delega attività concorrenti", {"delegation", "parallel", "tasks"}),
])
def test_italian_inflections_and_phrases_expand(query, expected):
    assert expected <= set(classify_task_context(query).expanded_terms)


@pytest.fixture
def registry(tmp_path):
    skills = {
        "film-editor": "Video editing subtitles timeline transitions",
        "audio-engineer": "Audio music compression vocals mixing",
        "sheet-charts": "Charts spreadsheet data visualization pivot tables",
        "sql-tuner": "Database SQL indexes query tuning schema design",
        "python-qa": "Python pytest fixtures unit tests coverage",
        "fixture-template": "Fixture templates for configuring fixtures",
    }
    for name, description in skills.items():
        path = tmp_path / name / "SKILL.md"
        path.parent.mkdir()
        path.write_text(f"---\nname: {name}\ndescription: {description}\n---\n", encoding="utf-8")
    reg = Registry(":memory:")
    try:
        reg.scan([("warm", tmp_path)])
        yield reg
    finally:
        reg.close()


@pytest.mark.parametrize(("query", "expected"), [
    ("montare i sottotitoli", "film-editor"),
    ("comprimi le voci musicali", "audio-engineer"),
    ("diagrammi in fogli di calcolo", "sheet-charts"),
    ("scrivi una fixture pytest", "python-qa"),
    ("test pytest", "python-qa"),
    ("write a fixture for pytest", "python-qa"),
    ("edit video subtitles", "film-editor"),
    ("modifica fixture e fixtures", None),
    ("la voce del dizionario", None),
    ("l’indice di questo libro", None),
    ("come cuocere la pizza", None),
])
def test_routes_against_english_skill_descriptions(registry, query, expected):
    result = route_structured(registry, None, {"task": query}, limit=3)
    names = [item["name"] for item in result["recommendations"]]
    assert (names[0] if names else None) == expected


@pytest.mark.parametrize(("name", "description", "query", "expected"), [
    ("message-broker", "NATS message routing", "nat routing", []),
    ("backup-manager", "Create a new archive and retain old backups", "news archive", []),
    ("publisher-tool", "Build a new news syndication pipeline", "new news feed", ["publisher-tool"]),
    ("api-guard", "Cookies require validation", "cookie validation", ["api-guard"]),
    ("invalidate-tool", "Caches and invalidation", "cache invalidation", ["invalidate-tool"]),
    ("request-state", "Cookie headers and cookies", "cookie cookies", []),
])
def test_recommendations_respect_exact_words_and_common_plural_pairs(
    tmp_path, name, description, query, expected
):
    skill = tmp_path / name / "SKILL.md"
    skill.parent.mkdir()
    skill.write_text(f"---\nname: {name}\ndescription: {description}\n---\n", encoding="utf-8")
    registry = Registry(":memory:")
    try:
        registry.scan([("warm", tmp_path)])
        hits = recommendations(registry, {}, query, limit=3)
        assert [hit["name"] for hit in hits] == expected
    finally:
        registry.close()
