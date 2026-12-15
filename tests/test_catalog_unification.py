import tempfile
import unittest
from pathlib import Path

from capwiki.core.catalog_parser import parse_catalog_markdown
from capwiki.core.registry import Registry


class CatalogUnificationTests(unittest.TestCase):
    def test_parse_catalog_markdown_handles_namespaces_and_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            cat = Path(tmp) / "INDEX.md"
            cat.write_text(
                "| Nome | Path | Categoria | Descrizione |\n"
                "| --- | --- | --- | --- |\n"
                "| engineering/browser-automation | C:\\skills\\browser\\SKILL.md | Dev | Browser automation |\n"
                "| visual-skills-video | C:\\skills\\video\\SKILL.md | Video | Video gen |\n",
                encoding="utf-8",
            )
            rows = parse_catalog_markdown(cat, "cold_index")
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["catalog_name"], "engineering/browser-automation")
            self.assertEqual(rows[0]["namespace"], "engineering")
            self.assertEqual(rows[0]["short_name"], "browser-automation")
            self.assertEqual(rows[1]["catalog_name"], "visual-skills-video")

    def test_ingest_catalogs_represents_available_legacy_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            valid_dir = root / "video"
            valid_dir.mkdir(parents=True)
            (valid_dir / "SKILL.md").write_text(
                "---\nname: video\ndescription: Valid video skill\n---\nBody\n",
                encoding="utf-8",
            )
            legacy_dir = root / "animejs-animation"
            legacy_dir.mkdir(parents=True)
            (legacy_dir / "SKILL.md").write_text(
                "# AnimeJS Animation\nLegacy skill without YAML frontmatter.\n",
                encoding="utf-8",
            )
            missing_path = root / "ghost-skill" / "SKILL.md"

            cat = Path(tmp) / "INDEX.md"
            cat.write_text(
                "| Nome | Path | Categoria | Descrizione |\n"
                "| --- | --- | --- | --- |\n"
                f"| visual-skills-video | {valid_dir / 'SKILL.md'} | Video | Catalog video desc |\n"
                f"| animejs-animation | {legacy_dir / 'SKILL.md'} | Animation | Legacy animejs desc |\n"
                f"| ghost-skill | {missing_path} | Ghost | Missing skill |\n",
                encoding="utf-8",
            )

            reg = Registry(":memory:")
            try:
                reg.scan([("cold", root)])
                summary = reg.ingest_catalogs([("cold_index", cat)])
                self.assertEqual(summary["cold_index"]["total"], 3)
                self.assertEqual(summary["cold_index"]["available"], 1)
                self.assertEqual(summary["cold_index"]["legacy_non_standard"], 1)
                self.assertEqual(summary["cold_index"]["missing"], 1)

                # Resolve by catalog alias
                res_alias = reg.resolve(["visual-skills-video"])[0]
                self.assertEqual(res_alias["status"], "FOUND")
                self.assertEqual(res_alias["matches"][0]["name"], "video")

                # Resolve legacy non-standard skill via catalog fallback
                res_legacy = reg.resolve(["animejs-animation"])[0]
                self.assertEqual(res_legacy["status"], "FOUND")
                self.assertEqual(res_legacy["matches"][0]["compliance"], "LEGACY_NON_STANDARD")

                # Missing skill must NOT be FOUND, must be reported as MISSING
                res_missing = reg.resolve(["ghost-skill"])[0]
                self.assertEqual(res_missing["status"], "MISSING")
                self.assertEqual(res_missing["matches"], [])

                # Diagnostics are classified
                diag_summary = reg.diagnostic_summary()
                self.assertGreaterEqual(diag_summary.get("YAML_MISSING", 0), 1)
            finally:
                reg.close()


if __name__ == "__main__":
    unittest.main()
