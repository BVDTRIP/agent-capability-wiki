"""Regression tests for independent audit findings (explicit_requests, abstention, incremental inventory)."""
import tempfile
import unittest
from pathlib import Path

from capwiki.core.inventory import refresh
from capwiki.core.registry import Registry
from capwiki.core.retrieval import route


class AuditRegressionTests(unittest.TestCase):
    def _fixture(self, root: Path):
        skills_root = root / "skills"
        specs = {
            "writing-plans": "Use when you have a spec or requirements for a multi-step task, before touching code.",
            "anti-slop-engineering": "Review an agent-generated patch for weakened assertions and slop.",
            "systematic-debugging": "Use when encountering any bug, test failure, or unexpected behavior. Indagine causale malfunzionamenti imprevisti.",
            "007": "Security audit, hardening, threat modeling (STRIDE/PASTA), Red/Blue Team, OWASP.",
            "security-bluebook-builder": "Build a minimal but real security policy for sensitive apps with a blue team checklist.",
        }
        for name, desc in specs.items():
            p = skills_root / name / "SKILL.md"
            p.parent.mkdir(parents=True)
            p.write_text(f"---\nname: {name}\ndescription: {desc}\n---\nBody for {name}\n", encoding="utf-8")
        reg = Registry()
        reg.scan([("warm", skills_root)])
        return reg

    def test_case_a_unknown_single_word_skill_is_preserved_as_not_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = self._fixture(Path(tmp))
            try:
                res = route(reg, None, "Usa writing-plans e skillinesistente")
                self.assertEqual([r["requested"] for r in res["requested"]], ["writing-plans", "skillinesistente"])
                self.assertEqual([r["status"] for r in res["requested"]], ["FOUND", "NOT_FOUND"])
            finally:
                reg.close()

    def test_case_b_multi_clause_italian_and_english_directives(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = self._fixture(Path(tmp))
            try:
                res_it = route(reg, None, "Prima analizza, poi usa writing-plans e anti-slop-engineering")
                self.assertEqual([r["requested"] for r in res_it["requested"]], ["writing-plans", "anti-slop-engineering"])
                self.assertEqual([r["status"] for r in res_it["requested"]], ["FOUND", "FOUND"])

                res_en = route(reg, None, "First inspect the logs, then use systematic-debugging and nonexistenttool for triage.")
                self.assertEqual([r["requested"] for r in res_en["requested"]], ["systematic-debugging", "nonexistenttool"])
                self.assertEqual([r["status"] for r in res_en["requested"]], ["FOUND", "NOT_FOUND"])

                # Negated directive must not trigger explicit requests
                res_neg = route(reg, None, "Non usare writing-plans per questo task")
                self.assertEqual(res_neg["requested"], [])
            finally:
                reg.close()

    def test_sky_blue_abstains_without_blocking_valid_queries(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = self._fixture(Path(tmp))
            try:
                res_neg = route(reg, None, "Why is the sky blue?")
                self.assertEqual(res_neg["recommendations"], [])

                res_pos = route(reg, None, "indagine causale malfunzionamenti")
                self.assertIn("systematic-debugging", [r["name"] for r in res_pos["recommendations"]])
            finally:
                reg.close()

    def test_incremental_inventory_detects_install_modify_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills_root = root / "skills"
            db = root / "inv.sqlite"
            p1 = skills_root / "alpha" / "SKILL.md"
            p1.parent.mkdir(parents=True)
            p1.write_text("---\nname: alpha\ndescription: Alpha v1\n---\nBody v1\n", encoding="utf-8")

            # Initial scan
            reg = Registry(db)
            reg.scan([("warm", skills_root)])
            d1 = reg.resolve(["alpha"])[0]["matches"][0]["digest"]
            reg.close()

            # Install beta + modify alpha
            p2 = skills_root / "beta" / "SKILL.md"
            p2.parent.mkdir(parents=True)
            p2.write_text("---\nname: beta\ndescription: Beta v1\n---\nBody\n", encoding="utf-8")
            p1.write_text("---\nname: alpha\ndescription: Alpha v2\n---\nBody v2\n", encoding="utf-8")
            reg = Registry(db)
            reg.scan([("warm", skills_root)])
            d2 = reg.resolve(["alpha"])[0]["matches"][0]["digest"]
            self.assertNotEqual(d1, d2)
            self.assertEqual(reg.resolve(["beta"])[0]["status"], "FOUND")
            reg.close()

            # Remove beta
            p2.unlink()
            reg = Registry(db)
            reg.scan([("warm", skills_root)])
            self.assertEqual(reg.resolve(["beta"])[0]["status"], "NOT_FOUND")
            reg.close()


if __name__ == "__main__":
    unittest.main()
