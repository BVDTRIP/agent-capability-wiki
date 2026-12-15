import tempfile
import unittest
from pathlib import Path

from capwiki.core.registry import Registry
from capwiki.core.retrieval import route


class RetrievalTests(unittest.TestCase):
    def test_wiki_evidence_changes_ranking_and_stale_claim_is_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / "SKILL.md"
            skill.write_text("---\nname: evidence-check\ndescription: Check evidence\n---\n")
            registry = Registry()
            self.addCleanup(registry.close)
            registry.scan([("warm", root)])
            record = registry.resolve(["evidence-check"])[0]["matches"][0]
            wiki = root / "pages"
            wiki.mkdir()
            page = wiki / "check.md"
            note = (
                "---\ncapability: evidence-check\n"
                f"registry_id: {record['identity']}\nsource_revision: {{revision}}\n"
                "summary: Verifica prove riproducibili\naliases: [verifica-prove]\n---\n"
            )
            page.write_text(note.format(revision=record["digest"]), encoding="utf-8")
            self.assertEqual(route(registry, wiki, "riproducibili")["recommendations"][0]["name"], "evidence-check")
            self.assertEqual(route(registry, wiki, "Usa verifica-prove")["requested"][0]["matches"][0]["name"], "evidence-check")
            def missing_backend(*args):
                raise FileNotFoundError("wiki_search.py")

            fallback = route(
                registry, wiki, "Usa evidence-check", native_vault=root,
                native_search=missing_backend,
            )
            self.assertEqual(fallback["requested"][0]["status"], "FOUND")
            self.assertEqual(fallback["diagnostics"][0]["status"], "NATIVE_SEARCH_UNAVAILABLE")
            page.write_text(note.format(revision="stale"), encoding="utf-8")
            output = route(registry, wiki, "riproducibili")
            self.assertEqual(output["recommendations"], [])
            self.assertEqual(output["diagnostics"][0]["status"], "STALE_SOURCE")

    def test_requests_keep_order_and_exclude_negations(self):
        registry = Registry()
        self.addCleanup(registry.close)
        output = route(registry, None, "Usa first-tool, second-tool e third-tool, senza fourth-tool.")
        self.assertEqual([x["requested"] for x in output["requested"]], ["first-tool", "second-tool", "third-tool"])
        self.assertTrue(all(x["status"] == "NOT_FOUND" for x in output["requested"]))

