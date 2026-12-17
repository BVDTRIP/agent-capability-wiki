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

    def test_video_production_excludes_publish_and_url_scan_skills(self):
        ctx = classify_task_context("video production")
        self.assertIn("produce", ctx.intent_modalities)
        self.assertNotIn("publish", ctx.intent_modalities)
        self.assertNotIn("ingest_analyze", ctx.intent_modalities)

        pub_prof = build_semantic_profile(
            name="video-publisher",
            summary="Publish and upload video production exports to social channels",
            when_to_use="When publishing or distributing videos online",
        )
        scan_prof = build_semantic_profile(
            name="video-url-scanner",
            summary="Scan web video URLs, extract transcripts, and summarize online videos",
            when_to_use="When understanding or transcribing a video from a web URL",
        )
        prod_prof = build_semantic_profile(
            name="motion-editing-studio",
            summary="Produce, edit, composite, and render motion videos with FFmpeg",
            when_to_use="When creating or editing video productions",
        )
        self.assertIn("publish", pub_prof["slug_modalities"])
        self.assertIn("ingest_analyze", scan_prof["slug_modalities"])
        self.assertIn("produce", prod_prof["intent_modalities"])

        cands = [
            {"name": "video-publisher", "score": -24.0, "semantic_profile": pub_prof},
            {"name": "video-url-scanner", "score": -24.0, "semantic_profile": scan_prof},
            {"name": "motion-editing-studio", "score": -8.0, "semantic_profile": prod_prof},
        ]
        ranked = rerank_candidates(ctx, cands)
        self.assertEqual(ranked[0]["name"], "motion-editing-studio")
        self.assertGreater(ranked[0]["rerank_utility"] - ranked[1]["rerank_utility"], 8.0)

    def test_explicit_video_url_summarize_prefers_ingest_analyze(self):
        ctx = classify_task_context("understand web video url transcript summary")
        cands = [
            {
                "name": "video-production-editing",
                "score": -12.0,
                "semantic_profile": build_semantic_profile(
                    name="video-production-editing",
                    summary="Produce, edit, composite, and render motion videos with FFmpeg",
                ),
            },
            {
                "name": "web-video-url-summarizer",
                "score": -10.0,
                "semantic_profile": build_semantic_profile(
                    name="web-video-url-summarizer",
                    summary="Fetch web video URL, extract transcript, and summarize video content",
                ),
            },
        ]
        ranked = rerank_candidates(ctx, cands)
        self.assertEqual(ranked[0]["name"], "web-video-url-summarizer")

    def test_cross_domain_modality_gate_applies_to_docs_and_ui(self):
        docs_ctx = classify_task_context("write technical documentation guide")
        docs_cands = [
            {
                "name": "docs-web-scraper",
                "score": -13.0,
                "semantic_profile": build_semantic_profile(
                    name="docs-web-scraper",
                    summary="Crawl and scrape documentation URLs from the web",
                ),
            },
            {
                "name": "technical-docs-authoring",
                "score": -10.0,
                "semantic_profile": build_semantic_profile(
                    name="technical-docs-authoring",
                    summary="Write and structure clear technical documentation guides",
                ),
            },
        ]
        ranked_docs = rerank_candidates(docs_ctx, docs_cands)
        self.assertEqual(ranked_docs[0]["name"], "technical-docs-authoring")

        ui_ctx = classify_task_context("build react ui components design")
        ui_cands = [
            {
                "name": "web-ui-scraper",
                "score": -13.0,
                "semantic_profile": build_semantic_profile(
                    name="web-ui-scraper",
                    summary="Scrape and extract UI DOM elements from web URLs",
                ),
            },
            {
                "name": "react-ui-components",
                "score": -10.0,
                "semantic_profile": build_semantic_profile(
                    name="react-ui-components",
                    summary="Build and design accessible React UI components",
                ),
            },
        ]
        ranked_ui = rerank_candidates(ui_ctx, ui_cands)
        self.assertEqual(ranked_ui[0]["name"], "react-ui-components")

    def test_modality_gate_across_backend_database_and_italian_queries(self):
        # Backend API authoring must exclude URL scraper / social publisher even with higher BM25
        api_ctx = classify_task_context("sviluppa rest api endpoints authentication")
        self.assertIn("produce", api_ctx.intent_modalities)
        api_cands = [
            {
                "name": "api-url-scraper",
                "score": -24.0,
                "semantic_profile": build_semantic_profile(
                    name="api-url-scraper",
                    summary="Scrape and crawl REST API URLs to extract JSON endpoints",
                ),
            },
            {
                "name": "rest-api-builder",
                "score": -9.0,
                "semantic_profile": build_semantic_profile(
                    name="rest-api-builder",
                    summary="Develop and implement REST API endpoints and authentication middleware",
                ),
            },
        ]
        self.assertEqual(rerank_candidates(api_ctx, api_cands)[0]["name"], "rest-api-builder")

        # Database design must exclude web scraper / newsletter publisher
        db_ctx = classify_task_context("crea database schema sql tables")
        self.assertIn("produce", db_ctx.intent_modalities)
        db_cands = [
            {
                "name": "web-table-scraper",
                "score": -24.0,
                "semantic_profile": build_semantic_profile(
                    name="web-table-scraper",
                    summary="Scrape HTML tables from web URLs and extract data",
                ),
            },
            {
                "name": "sql-schema-designer",
                "score": -9.0,
                "semantic_profile": build_semantic_profile(
                    name="sql-schema-designer",
                    summary="Design and model relational SQL database schemas and tables",
                ),
            },
        ]
        self.assertEqual(rerank_candidates(db_ctx, db_cands)[0]["name"], "sql-schema-designer")

        # DevOps release/deploy must exclude scraping and marketing publishers
        ops_ctx = classify_task_context("rilascia docker deployment pipeline")
        self.assertIn("ops_deploy", ops_ctx.intent_modalities)
        ops_cands = [
            {
                "name": "release-social-publisher",
                "score": -24.0,
                "semantic_profile": build_semantic_profile(
                    name="release-social-publisher",
                    summary="Publish release announcements and promote launches on social channels",
                ),
            },
            {
                "name": "docker-release-pipeline",
                "score": -9.0,
                "semantic_profile": build_semantic_profile(
                    name="docker-release-pipeline",
                    summary="Deploy and package Docker container releases in CI/CD pipelines",
                ),
            },
        ]
        self.assertEqual(rerank_candidates(ops_ctx, ops_cands)[0]["name"], "docker-release-pipeline")

if __name__ == "__main__":
    unittest.main()
