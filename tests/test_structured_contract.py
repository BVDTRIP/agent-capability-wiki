"""Tests for structured intent contract, exclusion filtering in recommendations, and fallback parser fixes."""
import tempfile
import unittest
from pathlib import Path

from capwiki.core.registry import Registry
from capwiki.core.retrieval import route, route_structured


class StructuredContractTests(unittest.TestCase):
    def _fixture(self, root: Path):
        skills_root = root / "skills"
        specs = {
            "writing-plans": "Use when you have a spec or requirements for a multi-step task, before touching code.",
            "systematic-debugging": "Use when encountering any bug, test failure, or unexpected behavior.",
            "impeccable": "Frontend design, responsive layout, accessibility and UI polish.",
        }
        for name, desc in specs.items():
            p = skills_root / name / "SKILL.md"
            p.parent.mkdir(parents=True)
            p.write_text(f"---\nname: {name}\ndescription: {desc}\n---\nBody for {name}\n", encoding="utf-8")
        reg = Registry()
        reg.scan([("warm", skills_root)])
        return reg

    def test_structured_contract_honors_requested_excluded_and_discover_additional(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = self._fixture(Path(tmp))
            try:
                res = route_structured(
                    reg,
                    None,
                    {
                        "requested": ["writing-plans"],
                        "excluded": ["impeccable"],
                        "task": "Frontend design responsive layout accessibility UI polish",
                        "discover_additional": True,
                        "client": "antigravity",
                    },
                )
                self.assertEqual([r["requested"] for r in res["requested"]], ["writing-plans"])
                self.assertEqual(res["excluded"], ["impeccable"])
                rec_names = [r["name"] for r in res["recommendations"]]
                self.assertNotIn("impeccable", rec_names)

                res_no_disc = route_structured(
                    reg,
                    None,
                    {
                        "requested": ["writing-plans"],
                        "excluded": [],
                        "task": "Frontend design responsive layout",
                        "discover_additional": False,
                        "client": "antigravity",
                    },
                )
                self.assertEqual(res_no_disc["recommendations"], [])
                self.assertEqual([r["requested"] for r in res_no_disc["requested"]], ["writing-plans"])
            finally:
                reg.close()

    def test_fallback_parser_audit_cases_and_exclusion_in_recommendations(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = self._fixture(Path(tmp))
            try:
                # 1. Title-case multi-word skill names
                r1 = route(reg, None, "Usa Systematic Debugging e Writing Plans")
                self.assertEqual([r["requested"] for r in r1["requested"]], ["systematic-debugging", "writing-plans"])
                self.assertEqual([r["status"] for r in r1["requested"]], ["FOUND", "FOUND"])

                # 2. ", poi correggi il bug" -> poi is NOT a skill
                r2 = route(reg, None, "Usa writing-plans, poi correggi il bug")
                self.assertEqual([r["requested"] for r in r2["requested"]], ["writing-plans"])

                # 3. "e correggi il bug" -> correggi is NOT a skill
                r3 = route(reg, None, "Usa writing-plans e correggi il bug")
                self.assertEqual([r["requested"] for r in r3["requested"]], ["writing-plans"])

                # 4. "senza impeccable" -> excluded from recommendations too!
                r4 = route(reg, None, "Usa writing-plans senza impeccable per frontend design responsive UI")
                self.assertEqual([r["requested"] for r in r4["requested"]], ["writing-plans"])
                self.assertIn("impeccable", r4["excluded"])
                self.assertNotIn("impeccable", [r["name"] for r in r4["recommendations"]])
            finally:
                reg.close()


if __name__ == "__main__":
    unittest.main()
