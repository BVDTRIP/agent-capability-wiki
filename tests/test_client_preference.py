from contextlib import closing

import pytest

from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig, SourceRoot
from capwiki.core.engine import CapWikiEngine
from capwiki.core.inventory import open_inventory
from capwiki.core.wiki_index import WikiIndex

QUERY = "build react frontend components"
NATIVE = "component-workbench"
FOREIGN = "component-cookbook"
SPECIALIST = "zustand-store-migration"


@pytest.fixture
def indexed(tmp_path, monkeypatch):
    def build(skills, *, declare_clients=True, native_tier="warm"):
        for namespace, entries in skills.items():
            source = tmp_path / namespace
            for name, description in entries:
                folder = source / name
                folder.mkdir(parents=True)
                (folder / "SKILL.md").write_text(
                    f"---\nname: {name}\ndescription: {description}\n---\n", encoding="utf-8"
                )
        roots = [
            SourceRoot(
                name=namespace, path=str(tmp_path / namespace),
                tier=native_tier if namespace == "codex_warm" else "warm",
                client=namespace.split("_")[0] if declare_clients else None,
            )
            for namespace in skills
        ]
        monkeypatch.setattr("capwiki.core.client_inventory.Path.home", lambda: tmp_path / "home")
        engine = CapWikiEngine(InstancePaths.resolve(tmp_path / "instance"), config=CapWikiConfig(sources=roots))
        assert engine.scan_and_sync()["skills_indexed"] == sum(map(len, skills.values()))
        return engine

    return build


@pytest.fixture
def frontend(indexed):
    return indexed({
        "codex_warm": [(NATIVE, "Build React frontend components")],
        "antigravity_warm": [
            (FOREIGN, "Build React frontend components"),
            (SPECIALIST, "Migrate React Zustand stores"),
        ],
    })


def _names(engine, query=QUERY, **options):
    result = engine.route_discovery(query, requested=[], limit=1, **options)
    return [item["name"] for item in result["recommendations"]]


@pytest.mark.parametrize("dedup", [True, False])
def test_codex_prefers_verified_native_skill_at_limit_one(frontend, dedup):
    assert _names(frontend, client="codex", dedup=dedup) == [NATIVE]


def test_generic_client_keeps_matching_foreign_skill_first(frontend):
    assert _names(frontend, client="generic") == [FOREIGN]


def test_codex_uses_verified_namespace_when_source_client_is_unspecified(indexed):
    engine = indexed({
        "codex_warm": [(NATIVE, "Build React frontend components")],
        "antigravity_warm": [(FOREIGN, "Build React frontend components")],
    }, declare_clients=False)
    assert _names(engine, client="codex") == [NATIVE]


def test_codex_keeps_stronger_foreign_specialist(frontend):
    assert _names(frontend, "react zustand store migration", client="codex") == [SPECIALIST]


@pytest.mark.parametrize("declare_clients", [True, False])
def test_configured_cold_tier_takes_priority_over_warm_namespace(indexed, declare_clients):
    engine = indexed({
        "codex_warm": [(NATIVE, "Build React frontend components")],
        "antigravity_warm": [(FOREIGN, "Build React frontend components")],
    }, declare_clients=declare_clients, native_tier="cold")
    assert _names(engine, client="codex") == [FOREIGN]


def test_excluded_native_skill_is_not_promoted(frontend):
    assert _names(frontend, client="codex", excluded=[NATIVE]) == [FOREIGN]


@pytest.mark.parametrize("dedup", [True, False])
def test_foreign_card_does_not_supply_native_utility(indexed, dedup):
    engine = indexed({
        "codex_warm": [("workbench", "React frontend widget catalog")],
        "antigravity_warm": [
            ("workbench", "Build React frontend components"),
            (FOREIGN, "Build React frontend components"),
        ],
    })
    assert _names(engine, client="codex", dedup=dedup) == [FOREIGN]


@pytest.mark.parametrize(
    ("native_utility", "native_domain", "expected"),
    [(15.99, "ui-design", FOREIGN), (16, "ui-design", NATIVE), (24, "data", FOREIGN)],
)
def test_preference_requires_two_thirds_contextual_utility_in_the_same_domain(
    native_utility, native_domain, expected,
):
    foreign = {"canonical_id": f"skill::{FOREIGN}", "wiki_page": "foreign.md", "matched_domain": "ui-design",
               "name": FOREIGN, "score": -24}
    native = {"canonical_id": f"skill::{NATIVE}", "wiki_page": "native.md", "matched_domain": native_domain,
              "name": NATIVE, "score": -native_utility}
    evidence = {
        WikiIndex._preference_key(foreign): ("antigravity", 24),
        WikiIndex._preference_key(native): ("codex", native_utility),
    }
    results = [foreign, native]
    WikiIndex._prefer_codex_skills(results, evidence)
    assert results[0]["name"] == expected


@pytest.mark.parametrize("ranking_reason", ["hybrid_rrf", "hybrid_weighted_linear"])
def test_stronger_fused_result_keeps_its_rank(frontend, ranking_reason):
    def rank(_index, candidates, _allowed, _limit):
        return [
            {**item, "score": -score, "ranking_score": score, "ranking_reason": ranking_reason}
            for score, name in [(0.8, FOREIGN), (0.2, NATIVE)]
            for item in candidates if item["name"] == name
        ]

    with (
        closing(open_inventory(frontend.paths.root, config=frontend.config)) as registry,
        closing(WikiIndex(frontend.paths.root, registry, {"client": "codex"})) as index,
    ):
        index.ensure()
        items = index.search(QUERY.split(), 2, rank_candidates=rank, query=QUERY)
    assert [(item["name"], item["ranking_score"]) for item in items] == [(FOREIGN, 0.8), (NATIVE, 0.2)]
