import unittest

from capwiki.evaluation.benchmark import ranking_metrics


class BenchmarkTests(unittest.TestCase):
    def test_duplicates_cannot_inflate_relevance(self):
        result = ranking_metrics(["Writing_Plans", "writing-plans", "other"], ["writing-plans"])
        self.assertEqual(result["precision_at_5"], 0.2)
        self.assertEqual(result["recall_at_5"], 1)
        self.assertEqual(result["reciprocal_rank"], 1)

    def test_empty_labels_measure_abstention(self):
        result = ranking_metrics([], [])
        self.assertIsNone(result["recall_at_5"])
        self.assertTrue(result["abstained"])

    def test_graph_augmentation_accepts_only_indexed_paths_and_preserves_explicit_requests(self):
        import tempfile
        from pathlib import Path
        from capwiki.evaluation.benchmark import augment_with_graph
        from capwiki.core.registry import Registry

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("extra", "weak"):
                folder = root / name
                folder.mkdir()
                (folder / "SKILL.md").write_text(f"---\nname: {name}\n---\n")
            registry = Registry()
            self.addCleanup(registry.close)
            registry.scan([("warm", root)])
            base = {"requested": [{"requested": "missing", "status": "NOT_FOUND"}],
                    "recommendations": [{"name": "first"}, {"name": "middle"}, {"name": "tail"}]}
            graph = {"exit_code": 0, "output": {"selected_skills": [
                {"confidence": "HIGH", "skill_md_path": str(root / "absent/SKILL.md")},
                {"confidence": "LOW", "skill_md_path": str(root / "weak/SKILL.md")},
                {"confidence": "HIGH", "skill_md_path": str(root / "extra/SKILL.md")},
            ]}}
            result = augment_with_graph(registry, base, graph, limit=3)
            self.assertEqual(result["requested"], base["requested"])
            self.assertEqual([x["name"] for x in result["recommendations"]], ["first", "middle", "extra"])
