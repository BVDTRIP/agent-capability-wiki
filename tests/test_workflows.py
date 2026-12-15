import unittest
from pathlib import Path

from capwiki.config.paths import InstancePaths
from capwiki.core.registry import Registry
from capwiki.core.retrieval import suggest_workflow, validate_workflows


class WorkflowCatalogTests(unittest.TestCase):
    def test_all_workflow_skills_exist_in_real_inventory(self):
        inv = InstancePaths.resolve().inventory_db
        if not inv.is_file():
            self.skipTest("Instance inventory.sqlite not present")
        reg = Registry(inv)
        try:
            check = validate_workflows(reg)
            self.assertTrue(check["valid"], f"Missing workflow skills: {check['missing_skills']}")
            self.assertGreaterEqual(check["workflow_count"], 6)
        finally:
            reg.close()

    def test_suggest_workflow_matches_it_and_en_queries_and_respects_exclusions(self):
        wf_it = suggest_workflow([], [], set(), query="crea un video mp4 con hyperframes e color grade")
        self.assertIsNotNone(wf_it)
        self.assertEqual(wf_it["pattern"], "video-production-pipeline")
        self.assertEqual(wf_it["max_skills_per_step"], 1)

        wf_en = suggest_workflow(
            [{"requested": "systematic-debugging"}],
            [],
            {"verification-before-completion"},
            query="investigate test failure root cause",
        )
        self.assertIsNotNone(wf_en)
        self.assertEqual(wf_en["pattern"], "debugging-and-regression")
        self.assertNotIn("verification-before-completion", wf_en["complementary"])
        self.assertIn("test-driven-development", wf_en["complementary"])


if __name__ == "__main__":
    unittest.main()
