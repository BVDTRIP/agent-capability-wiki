import unittest

from capwiki.core.context_reranker import (
    build_semantic_profile,
    classify_task_context,
    rerank_candidates,
)


class ContextRerankerUnitTests(unittest.TestCase):
    def test_classifies_design_database_and_bilingual_queries(self):
        c_ui = classify_task_context("desktop ui frontend design visual verification dashboard")
        self.assertEqual(c_ui.primary_domains[0][0], "ui-design")

        c_db = classify_task_context("ottimizza query sql indici e migrazione schema postgres")
        self.assertEqual(c_db.primary_domains[0][0], "database")
        self.assertIn("database", c_db.expanded_terms)
        self.assertIn("migration", c_db.expanded_terms)

        c_a11y = classify_task_context("controlla contrasto colori navigazione da tastiera e label aria")
        self.assertIn("accessibility", c_a11y.expanded_terms)
        self.assertIn("a11y", c_a11y.expanded_terms)

        c_par = classify_task_context("esegui piu task indipendenti in parallelo con subagenti separati")
        self.assertIn("parallel", c_par.expanded_terms)
        self.assertIn("subagents", c_par.expanded_terms)

    def test_anti_hijack_demotes_album_dashboard_on_ui_design_query(self):
        ctx = classify_task_context("desktop ui frontend design visual verification dashboard")
        album = {
            "name": "album-dashboard",
            "canonical_id": "skill::album-dashboard",
            "score": -15.0,
            "client_tier": 5,
            "is_active_in_prompt": False,
            "semantic_profile": build_semantic_profile(
                name="album-dashboard",
                summary="Shows a structured progress dashboard for an album with percentage complete per track and lyrics",
                domains=["music", "lyrics"],
                source_path=r"C:\Users\example\.gemini\config\skills\_cold\lyric-writer\skills\album-dashboard\SKILL.md",
            ),
        }
        cold_ui_specialist = {
            "name": "ui-visual-validator",
            "canonical_id": "skill::cold/ui-visual-validator",
            "score": -14.5,
            "client_tier": 5,
            "is_active_in_prompt": False,
            "semantic_profile": build_semantic_profile(
                name="ui-visual-validator",
                summary="Frontend UI design, layout polish, visual verification, dashboard and component aesthetics",
                domains=["frontend", "ui", "design"],
                when_to_use=["When designing or verifying frontend UI, dashboards, and visual hierarchy"],
                source_path=r"C:\Users\example\.gemini\config\skills\_cold\ui-visual-validator\SKILL.md",
            ),
        }
        ranked = rerank_candidates(ctx, [album, cold_ui_specialist])
        self.assertEqual(ranked[0]["name"], "ui-visual-validator")
        self.assertEqual(ranked[0]["matched_domain"], "ui-design")

    def test_discovery_prefers_non_active_specialist_over_already_active_prompt_skill(self):
        ctx = classify_task_context("design relational database schema sql indexes and migrations")
        active_generic = {
            "name": "active-db-helper",
            "canonical_id": "skill::antigravity_active/active-db-helper",
            "score": -18.0,
            "client_tier": 0,
            "is_active_in_prompt": True,
            "semantic_profile": build_semantic_profile(
                name="active-db-helper",
                summary="Design relational database schema sql indexes and migrations",
                domains=["database", "sql"],
                when_to_use=["When designing relational database schema and migrations"],
                source_path=r"C:\Users\example\.gemini\config\skills\active-db-helper\SKILL.md",
            ),
        }
        cold_specialist = {
            "name": "postgres-schema-architect",
            "canonical_id": "skill::cold/postgres-schema-architect",
            "score": -18.0,
            "client_tier": 5,
            "is_active_in_prompt": False,
            "semantic_profile": build_semantic_profile(
                name="postgres-schema-architect",
                summary="Design relational database schema sql indexes and migrations",
                domains=["database", "sql"],
                when_to_use=["When designing relational database schema and migrations"],
                source_path=r"C:\Users\example\.gemini\config\skills\_cold\postgres-schema-architect\SKILL.md",
            ),
        }
        ranked = rerank_candidates(ctx, [active_generic, cold_specialist])
        self.assertEqual(
            ranked[0]["name"],
            "postgres-schema-architect",
            "Skill recovery must prioritize non-active skills over skills already active in the prompt",
        )

    def test_specialist_anchor_wins_when_explicitly_mentioned_in_query_or_context(self):
        makepad = {
            "name": "makepad-deployment",
            "canonical_id": "skill::makepad-deployment",
            "score": -27.0,
            "client_tier": 5,
            "semantic_profile": build_semantic_profile(
                name="makepad-deployment",
                summary="Use for Makepad packaging, installer and cross-platform deployment",
                domains=["makepad", "packaging"],
                source_path=r"C:\Users\example\.gemini\config\skills\_cold\awesome\makepad-deployment\SKILL.md",
            ),
        }
        general_pkg = {
            "name": "release-packaging",
            "canonical_id": "skill::antigravity_warm/release-packaging",
            "score": -18.0,
            "client_tier": 2,
            "semantic_profile": build_semantic_profile(
                name="release-packaging",
                summary="Cross-platform software packaging, installer creation, and release distribution",
                domains=["devops", "packaging", "distribution"],
                when_to_use=["When packaging desktop or CLI software for cross-platform distribution"],
            ),
        }
        ctx_general = classify_task_context("software productization packaging installer cross-platform distribution")
        self.assertEqual(rerank_candidates(ctx_general, [makepad, general_pkg])[0]["name"], "release-packaging")

        ctx_makepad = classify_task_context(
            "packaging installer cross-platform distribution",
            context="Rust Makepad desktop app",
        )
        self.assertEqual(
            rerank_candidates(ctx_makepad, [dict(makepad), dict(general_pkg)])[0]["name"],
            "makepad-deployment",
        )

    def test_schema_migration_rebuilds_existing_6col_fts5_table(self):
        import hashlib
        import json
        import sqlite3
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import yaml

        from capwiki.core.registry import Registry
        from capwiki.core.wiki_index import WikiIndex

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_path = root / "skills" / "ui-polish" / "SKILL.md"
            skill_path.parent.mkdir(parents=True)
            skill_path.write_text(
                "---\nname: ui-polish\ndescription: Design responsive frontend components and themes\n---\nBody\n",
                encoding="utf-8",
            )
            digest = hashlib.sha256(skill_path.read_bytes()).hexdigest()
            (root / "output").mkdir()
            reg = Registry(root / "output/inventory.sqlite")
            try:
                reg.scan([("local", root / "skills")])

                item = {
                    "canonical_id": "skill::ui-polish",
                    "kind": "skill",
                    "key": "ui-polish",
                    "name": "ui-polish",
                    "namespace": "local",
                    "source_path": str(skill_path),
                    "digest": digest,
                }
                (root / "output/phase0-canonical-inventory.json").write_text(
                    json.dumps({"items": [item]}), encoding="utf-8"
                )
                cards = root / "wiki/entities/capabilities"
                cards.mkdir(parents=True)
                fm = {
                    "title": "ui-polish",
                    "capability": "ui-polish",
                    "registry_id": "skill::ui-polish",
                    "canonical_id": "skill::ui-polish",
                    "kind": "skill",
                    "namespace": "local",
                    "source_path": str(skill_path),
                    "source_revision": digest,
                    "summary": "Design responsive frontend components and themes",
                }
                (cards / "ui-polish.md").write_text("---\n" + yaml.safe_dump(fm) + "---\nBody\n", encoding="utf-8")

                # Seed legacy 6-column FTS5 table first
                legacy_db = sqlite3.connect(root / "output/phase0-retrieval.sqlite")
                legacy_db.executescript("""
                    CREATE TABLE pages (id INTEGER PRIMARY KEY, path TEXT UNIQUE, stamp TEXT NOT NULL, canonical_id TEXT NOT NULL, kind TEXT NOT NULL, metadata TEXT NOT NULL);
                    CREATE TABLE aliases (alias TEXT NOT NULL, id INTEGER NOT NULL, PRIMARY KEY(alias,id));
                    CREATE TABLE state (generation TEXT NOT NULL);
                    INSERT INTO state VALUES ('["legacy"]');
                    CREATE VIRTUAL TABLE search USING fts5(name, aliases, summary, body, carbon, graph);
                """)
                legacy_db.close()

                with patch("capwiki.core.wiki_index.ROOTS", [("local", root / "skills")]):
                    idx = WikiIndex(root, reg)
                    try:
                        idx.ensure()
                        cols = [r[1] for r in idx.db.execute("PRAGMA table_info(search)")]
                        self.assertEqual(
                            cols,
                            ["name", "aliases", "summary", "when_to_use", "domains", "capabilities", "body", "carbon", "graph"],
                        )
                        hits = idx.search(["designing"], 5, query="designing frontend themes")
                        self.assertTrue(hits, "expected Porter stem match on 'designing'")
                        self.assertEqual(hits[0]["name"], "ui-polish")
                        self.assertIn("reason", hits[0])
                    finally:
                        idx.close()
            finally:
                reg.close()

    def test_fts5_special_tokens_do_not_raise_operational_error(self):
        import hashlib
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import yaml

        from capwiki.core.registry import Registry
        from capwiki.core.wiki_index import WikiIndex

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_path = root / "skills" / "obsidian-bases" / "SKILL.md"
            skill_path.parent.mkdir(parents=True)
            skill_path.write_text(
                "---\nname: obsidian-bases\ndescription: Create .base views in Next.js or Obsidian\n---\nBody\n",
                encoding="utf-8",
            )
            digest = hashlib.sha256(skill_path.read_bytes()).hexdigest()
            (root / "output").mkdir()
            reg = Registry(root / "output/inventory.sqlite")
            try:
                reg.scan([("local", root / "skills")])
                item = {
                    "canonical_id": "skill::obsidian-bases",
                    "kind": "skill",
                    "key": "obsidian-bases",
                    "name": "obsidian-bases",
                    "namespace": "local",
                    "source_path": str(skill_path),
                    "digest": digest,
                }
                (root / "output/phase0-canonical-inventory.json").write_text(
                    json.dumps({"items": [item]}), encoding="utf-8"
                )
                cards = root / "wiki/entities/capabilities"
                cards.mkdir(parents=True)
                fm = {
                    "title": "obsidian-bases",
                    "capability": "obsidian-bases",
                    "registry_id": "skill::obsidian-bases",
                    "canonical_id": "skill::obsidian-bases",
                    "kind": "skill",
                    "namespace": "local",
                    "source_path": str(skill_path),
                    "source_revision": digest,
                    "summary": "Create .base views in Next.js or Obsidian",
                }
                (cards / "obsidian-bases.md").write_text("---\n" + yaml.safe_dump(fm) + "---\nBody\n", encoding="utf-8")

                with patch("capwiki.core.wiki_index.ROOTS", [("local", root / "skills")]):
                    idx = WikiIndex(root, reg)
                    try:
                        idx.ensure()
                        hits = idx.search(
                            ["Next.js", ".base", "a11y-debugging", "AND", "OR", "NOT", 'quote"test', "NEAR/2"],
                            5,
                            query='Next.js .base AND OR NOT "quote" obsidian',
                        )
                        self.assertEqual(hits[0]["name"], "obsidian-bases")
                    finally:
                        idx.close()
            finally:
                reg.close()


if __name__ == "__main__":
    unittest.main()
