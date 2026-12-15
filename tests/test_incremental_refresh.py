import tempfile
import unittest
from pathlib import Path

from capwiki.core.maintenance import doctor
from capwiki.core.registry import Registry
from capwiki.core.retrieval import knowledge


class IncrementalRefreshTests(unittest.TestCase):
    def test_add_modify_remove_separates_deterministic_from_semantic_wiki(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            vault = Path(tmp) / "vault"
            cap_dir = vault / "wiki/entities/capabilities"
            cap_dir.mkdir(parents=True)

            skill_dir = root / "alpha-skill"
            skill_dir.mkdir(parents=True)
            skill_file = skill_dir / "SKILL.md"
            skill_file.write_text("---\nname: alpha-skill\ndescription: Initial v1\n---\nBody v1\n", encoding="utf-8")

            reg = Registry(":memory:")
            try:
                # 1. Initial scan (ADD)
                reg.scan([("warm", root)])
                match = reg.resolve(["alpha-skill"])[0]["matches"][0]
                page = cap_dir / "alpha-skill.md"
                page.write_text(
                    f"---\ntitle: \"alpha-skill\"\ncategory: \"entity\"\nsummary: \"Alpha v1 curated summary\"\n"
                    f"capability: \"alpha-skill\"\nregistry_id: \"{match['identity']}\"\n"
                    f"source_revision: \"{match['digest']}\"\n---\n# alpha-skill\n",
                    encoding="utf-8",
                )
                rep1 = doctor(reg, vault)
                self.assertEqual(rep1["wiki_pages_accepted"], 1)
                self.assertEqual(rep1["wiki_diagnostics"], [])
                self.assertEqual(rep1["stale_sources"], [])

                # 2. Modify skill file on disk -> doctor detects deterministic stale source + semantic STALE_SOURCE
                skill_file.write_text("---\nname: alpha-skill\ndescription: Updated v2\n---\nBody v2 changed\n", encoding="utf-8")
                rep2 = doctor(reg, vault)
                self.assertEqual(len(rep2["stale_sources"]), 1)
                self.assertEqual(rep2["stale_sources"][0]["status"], "SOURCE_CHANGED")
                self.assertEqual(rep2["wiki_pages_accepted"], 0)
                self.assertEqual(rep2["wiki_diagnostics"][0]["status"], "STALE_SOURCE")

                # 3. Deterministic rescan updates inventory, while semantic wiki stays flagged STALE_SOURCE until curated
                reg.scan([("warm", root)])
                docs, diags = knowledge(reg, cap_dir)
                self.assertEqual(len(docs), 0)
                self.assertEqual(diags[0]["status"], "STALE_SOURCE")

                # 4. Remove skill file -> deterministic rescan removes it, doctor reports clean inventory & stale wiki
                skill_file.unlink()
                reg.scan([("warm", root)])
                self.assertEqual(reg.resolve(["alpha-skill"])[0]["status"], "NOT_FOUND")
            finally:
                reg.close()


if __name__ == "__main__":
    unittest.main()
