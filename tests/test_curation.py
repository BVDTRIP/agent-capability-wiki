import hashlib
import tempfile
import unittest
from pathlib import Path

from capwiki.core.curation import apply_summary
from capwiki.core.registry import Registry
from capwiki.core.retrieval import route


class CurationTests(unittest.TestCase):
    def test_revision_guard_and_search_after_reviewed_correction(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            root = vault / "skills"
            root.mkdir()
            (root / "SKILL.md").write_text("---\nname: evidence-check\ndescription: Check evidence\n---\n")
            registry = Registry()
            self.addCleanup(registry.close)
            registry.scan([("warm", root)])
            record = registry.resolve(["evidence-check"])[0]["matches"][0]
            wiki = vault / "wiki/entities/capabilities"
            wiki.mkdir(parents=True)
            page = wiki / "evidence-check.md"
            page.write_text(
                "---\ncapability: evidence-check\n"
                f"registry_id: {record['identity']}\nsource_revision: {record['digest']}\n"
                "summary: Old summary\n---\n\nBody remains.\n",
                encoding="utf-8",
            )
            previous = page.read_bytes()
            digest = hashlib.sha256(previous).hexdigest()
            with self.assertRaises(ValueError):
                apply_summary(registry, vault, "evidence-check", "bad", "Wrong revision", "Reviewed evidence")
            self.assertEqual(page.read_bytes(), previous)
            result = apply_summary(registry, vault, "evidence-check", digest, "Prove riproducibili", "Reviewed evidence")
            self.assertEqual(Path(result["backup"]).read_bytes(), previous)
            self.assertIn("Body remains.", page.read_text())
            self.assertIn(result["after"], (vault / "wiki/log.md").read_text())
            self.assertEqual(route(registry, wiki, "riproducibili")["recommendations"][0]["name"], "evidence-check")
            with self.assertRaises(ValueError):
                apply_summary(registry, vault, "evidence-check", digest, "Another summary", "Reviewed evidence")
