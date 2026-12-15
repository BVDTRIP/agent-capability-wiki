"""Tests for natural-language negative-control abstention and explicit-first immunity."""
import tempfile
import unittest
from pathlib import Path

from capwiki.core.registry import Registry
from capwiki.core.retrieval import route


class AbstentionTests(unittest.TestCase):
    def _build_fixture(self, root: Path):
        skills_root = root / "skills"
        specs = {
            "systematic-debugging": "Use when encountering any bug, test failure, or unexpected behavior. Indagine causale malfunzionamenti imprevisti.",
            "writing-plans": "Use when you have a spec or requirements for a multi-step task, before touching code. Create a step-by-step implementation plan.",
            "calendar-helper": "Genera un riepilogo come guida per gli utenti di Google Calendar.",
        }
        for name, desc in specs.items():
            p = skills_root / name / "SKILL.md"
            p.parent.mkdir(parents=True)
            p.write_text(f"---\nname: {name}\ndescription: {desc}\n---\nBody for {name}\n", encoding="utf-8")
        reg = Registry()
        reg.scan([("warm", skills_root)])
        return reg

    def test_off_domain_natural_language_and_nonsense_abstain_while_valid_and_explicit_succeed(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = self._build_fixture(Path(tmp))
            try:
                # 1. Off-domain Italian natural-language query sharing only stopwords or weak overlap
                res_off = route(reg, None, "Spiega come un calendario segna gli anni bisestili.")
                self.assertEqual(res_off["recommendations"], [])

                # 2. Nonsense query
                res_nonsense = route(reg, None, "qxzrrv skglpx")
                self.assertEqual(res_nonsense["recommendations"], [])

                # 3. Valid short Italian technical query still finds target
                res_valid = route(reg, None, "indagine causale malfunzionamenti")
                names = [r["name"] for r in res_valid["recommendations"]]
                self.assertIn("systematic-debugging", names)

                # 4. Explicit request is immune even if recommendations abstain
                res_exp = route(reg, None, "Usa writing-plans per spiegare gli anni bisestili")
                self.assertEqual([r["requested"] for r in res_exp["requested"]], ["writing-plans"])
                self.assertEqual(res_exp["requested"][0]["status"], "FOUND")
            finally:
                reg.close()


if __name__ == "__main__":
    unittest.main()
