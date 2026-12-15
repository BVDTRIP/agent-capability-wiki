"""Regression tests for identity resolution invariants (Cases A, B, C) and registry access boundaries."""
import os
import tempfile
import unittest
from pathlib import Path

from capwiki.core.registry import Registry
from capwiki.core.retrieval import route_structured


def _write_skill(root: Path, rel: str, name: str, desc: str = "desc") -> Path:
    p = root / rel / "SKILL.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"---\nname: {name}\ndescription: {desc}\n---\nbody\n", encoding="utf-8")
    return p


class IdentityAndBoundaryTests(unittest.TestCase):
    def test_case_a_nonexistent_namespace_is_not_found_never_ambiguous(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            p1 = _write_skill(root, "ns1/browser-automation", "browser-automation", "NS1 browser")
            p2 = _write_skill(root, "ns2/browser-automation", "browser-automation", "NS2 browser")
            cat = Path(tmp) / "INDEX.md"
            cat.write_text(
                f"| ns1/browser-automation | {p1} | web | NS1 |\n"
                f"| ns2/browser-automation | {p2} | web | NS2 |\n",
                encoding="utf-8",
            )
            reg = Registry()
            reg.scan([("cold", root)])
            reg.ingest_catalogs([("cold", cat)])
            res = reg.resolve(["namespace-che-non-esiste/browser-automation"])[0]
            self.assertEqual(res["status"], "NOT_FOUND")
            self.assertEqual(res["matches"], [])

    def test_case_b_alias_exclusion_conflicts_with_requested(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            p = _write_skill(root, "visual-skills-video", "video", "Video editing skill")
            cat = Path(tmp) / "INDEX.md"
            cat.write_text(
                f"| visual-skills-video | {p} | media | Video |\n",
                encoding="utf-8",
            )
            reg = Registry()
            reg.scan([("cold", root)])
            reg.ingest_catalogs([("cold", cat)])
            out = route_structured(
                reg,
                None,
                {
                    "task": "Edit video",
                    "requested": ["visual-skills-video"],
                    "excluded": ["video"],
                    "discover_additional": False,
                },
            )
            self.assertEqual(len(out["requested"]), 1)
            self.assertEqual(out["requested"][0]["status"], "CONFLICT")
            self.assertEqual(out["requested"][0]["matches"], [])
            self.assertTrue(any(d.get("status") == "EXCLUSION_CONFLICT" for d in out["diagnostics"]))

    def test_case_c_discover_additional_false_suppresses_workflow(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            _write_skill(root, "writing-plans", "writing-plans", "Plan things")
            reg = Registry()
            reg.scan([("active", root)])
            out = route_structured(
                reg,
                None,
                {
                    "task": "Make a plan",
                    "requested": ["writing-plans"],
                    "excluded": [],
                    "discover_additional": False,
                },
            )
            self.assertEqual(out["requested"][0]["status"], "FOUND")
            self.assertEqual(out["recommendations"], [])
            self.assertNotIn("workflow", out)

    def test_catalog_ingestion_rejects_path_outside_authorized_bases(self):
        with tempfile.TemporaryDirectory() as tmp:
            allowed_root = Path(tmp) / "allowed_skills"
            allowed_root.mkdir()
            outside_dir = Path(tmp) / "outside_secret"
            outside_skill = _write_skill(outside_dir, "secret", "secret-skill", "Should not be read")
            cat = allowed_root / "INDEX.md"
            cat.write_text(
                f"| secret-skill | {outside_skill} | sec | Secret |\n",
                encoding="utf-8",
            )
            reg = Registry()
            reg.scan([("allowed", allowed_root)])
            summary = reg.ingest_catalogs([("allowed", cat)])
            self.assertEqual(summary["allowed"].get("outside_boundary", 0), 1)
            res = reg.resolve(["secret-skill"])[0]
            self.assertEqual(res["status"], "OUTSIDE_BOUNDARY")
            self.assertEqual(res["matches"], [])

    def test_antigravity_client_prefers_antigravity_namespace_over_codex_warm(self):
        vault = Path(__file__).resolve().parents[2]
        inv = vault / "output/inventory.sqlite"
        if not inv.is_file():
            self.skipTest("live inventory.sqlite not present")
        from capwiki.core.client_inventory import load_antigravity_catalog
        from capwiki.core.retrieval import route

        reg = Registry(inv)
        try:
            out = route(
                reg,
                vault / "wiki/entities/capabilities",
                "trasforma questo prompt con framework RISEN o RTF",
                limit=5,
                client_catalog=load_antigravity_catalog(),
            )
            recs = out.get("recommendations", [])
            self.assertTrue(recs, "expected at least one recommendation")
            top = recs[0]
            self.assertEqual(top["name"], "prompt-engineer")
            self.assertTrue(
                top["canonical_id"].startswith("skill::antigravity"),
                f"expected antigravity namespace first, got {top['canonical_id']}",
            )
            keys = [(r["kind"], r["name"].casefold()) for r in recs]
            self.assertEqual(len(keys), len(set(keys)), f"expected no duplicate skills in top-5: {keys}")
            self.assertEqual(len(recs), 5, "over-fetch should keep top-5 full after dedup")
        finally:
            reg.close()

    def test_codex_client_prefers_codex_namespace_and_dedups(self):
        vault = Path(__file__).resolve().parents[2]
        inv = vault / "output/inventory.sqlite"
        if not inv.is_file():
            self.skipTest("live inventory.sqlite not present")
        from capwiki.core.client_inventory import load_codex_catalog
        from capwiki.core.retrieval import route

        reg = Registry(inv)
        try:
            out = route(
                reg,
                vault / "wiki/entities/capabilities",
                "obsidian llm wiki memoria",
                limit=5,
                client_catalog=load_codex_catalog(Path.home() / ".codex/config.toml"),
            )
            recs = out.get("recommendations", [])
            self.assertTrue(recs)
            self.assertEqual(recs[0]["name"], "memoria-ia-locale")
            self.assertTrue(
                recs[0]["canonical_id"].startswith("skill::codex"),
                f"expected codex namespace first, got {recs[0]['canonical_id']}",
            )
            keys = [(r["kind"], r["name"].casefold()) for r in recs]
            self.assertEqual(len(keys), len(set(keys)))
        finally:
            reg.close()

    def test_no_dedup_flag_preserves_duplicate_namespaces(self):
        vault = Path(__file__).resolve().parents[2]
        inv = vault / "output/inventory.sqlite"
        if not inv.is_file():
            self.skipTest("live inventory.sqlite not present")
        from capwiki.core.client_inventory import load_antigravity_catalog
        from capwiki.core.retrieval import route

        reg = Registry(inv)
        try:
            out = route(
                reg,
                vault / "wiki/entities/capabilities",
                "trasforma questo prompt con framework RISEN o RTF",
                limit=5,
                client_catalog=load_antigravity_catalog(),
                dedup=False,
            )
            names = [r["name"].casefold() for r in out.get("recommendations", [])]
            self.assertGreater(len(names), len(set(names)), "expected duplicates when dedup=False")
        finally:
            reg.close()

    def test_explicit_qualified_requested_not_dropped_by_dedup(self):
        vault = Path(__file__).resolve().parents[2]
        inv = vault / "output/inventory.sqlite"
        if not inv.is_file():
            self.skipTest("live inventory.sqlite not present")
        from capwiki.core.client_inventory import load_antigravity_catalog
        from capwiki.core.retrieval import route

        reg = Registry(inv)
        try:
            out = route(
                reg,
                vault / "wiki/entities/capabilities",
                "memoria locale",
                explicit_names=["skill::codex_warm/memoria-ia-locale"],
                limit=5,
                client_catalog=load_antigravity_catalog(),
                dedup=True,
            )
            self.assertEqual(len(out["requested"]), 1)
            self.assertEqual(out["requested"][0]["status"], "FOUND")
        finally:
            reg.close()


if __name__ == "__main__":
    unittest.main()
