import unittest

from capwiki.core.graph_solver import (
    GraphEdge,
    PlanResolution,
    personalized_pagerank,
    resolve_capability_plan,
)


class GraphSolverTests(unittest.TestCase):
    def test_topological_order_requires_chain(self):
        edges = [
            GraphEdge(source="C", target="B", relation="requires"),
            GraphEdge(source="B", target="A", relation="requires"),
        ]
        plan = resolve_capability_plan(["C"], edges)
        self.assertIsInstance(plan, PlanResolution)
        self.assertEqual(plan.ordered_ids, ("A", "B", "C"))
        self.assertEqual(plan.conflicts, ())
        self.assertEqual(plan.cycles, ())
        self.assertEqual(plan.fallbacks, {})

    def test_cycle_detection_terminates_cleanly(self):
        edges = [
            GraphEdge(source="A", target="B", relation="requires"),
            GraphEdge(source="B", target="A", relation="requires"),
        ]
        plan = resolve_capability_plan(["A"], edges)
        self.assertEqual(plan.ordered_ids, ())
        self.assertEqual(plan.cycles, (("A", "B", "A"),))

    def test_self_cycle_detection(self):
        edges = [GraphEdge(source="A", target="A", relation="requires")]
        plan = resolve_capability_plan(["A"], edges)
        self.assertEqual(plan.ordered_ids, ())
        self.assertEqual(plan.cycles, (("A", "A"),))

    def test_cycle_with_dependent_node_reports_only_cycle_scc(self):
        edges = [
            GraphEdge(source="C", target="B", relation="requires"),
            GraphEdge(source="B", target="A", relation="requires"),
            GraphEdge(source="A", target="B", relation="requires"),
        ]
        plan = resolve_capability_plan(["C"], edges)
        self.assertEqual(plan.ordered_ids, ())
        self.assertEqual(plan.cycles, (("A", "B", "A"),))

    def test_conflicts_with_diagnostic_emission_symmetric_and_deduplicated(self):
        edges = [
            GraphEdge(source="A", target="B", relation="requires"),
            GraphEdge(
                source="B",
                target="A",
                relation="conflicts_with",
                provenance="policy/runtime-matrix.md",
            ),
            GraphEdge(
                source="A",
                target="B",
                relation="conflicts_with",
                provenance="policy/runtime-matrix.md",
            ),
            GraphEdge(
                source="A",
                target="X",
                relation="complements",
                weight=2.0,
            ),
            GraphEdge(
                source="X",
                target="B",
                relation="conflicts_with",
                provenance="policy/external-conflict.md",
            ),
        ]
        plan = resolve_capability_plan(["A"], edges)
        self.assertEqual(len(plan.conflicts), 1)
        conflict = plan.conflicts[0]
        self.assertEqual(conflict["a"], "A")
        self.assertEqual(conflict["b"], "B")
        self.assertIn("A", conflict["reason"])
        self.assertIn("B", conflict["reason"])
        self.assertEqual(conflict["provenance"], "policy/runtime-matrix.md")
        # Conflicting nodes (both in-plan and external conflict `X`) must be excluded from ranked_related.
        related_ids = {item["id"] for item in plan.ranked_related}
        self.assertNotIn("A", related_ids)
        self.assertNotIn("B", related_ids)
        self.assertNotIn("X", related_ids)

    def test_unavailable_seed_fallback_via_alternatives(self):
        edges = [
            GraphEdge(source="legacy", target="modern-low", relation="alternatives", weight=0.5),
            GraphEdge(source="legacy", target="modern-best", relation="alternatives", weight=2.0),
            GraphEdge(source="modern-best", target="base", relation="requires"),
        ]
        plan = resolve_capability_plan(["legacy"], edges, unavailable={"legacy"})
        self.assertEqual(plan.fallbacks, {"legacy": "modern-best"})
        self.assertEqual(plan.ordered_ids, ("base", "modern-best"))
        related_ids = {item["id"] for item in plan.ranked_related}
        self.assertNotIn("legacy", related_ids)
        self.assertNotIn("modern-best", related_ids)

    def test_unavailable_dependency_fallback(self):
        edges = [
            GraphEdge(source="app", target="old-db", relation="requires"),
            GraphEdge(source="old-db", target="new-db", relation="alternatives", weight=1.0),
        ]
        plan = resolve_capability_plan(["app"], edges, unavailable={"old-db"})
        self.assertEqual(plan.fallbacks, {"old-db": "new-db"})
        self.assertEqual(plan.ordered_ids, ("new-db", "app"))

    def test_bi_temporal_filtering(self):
        edge = GraphEdge(
            source="A",
            target="B",
            relation="requires",
            valid_from="2026-03-01",
            valid_until="2026-06-30",
        )
        self.assertTrue(edge.is_active(None))
        self.assertFalse(edge.is_active("2026-02-28"))
        self.assertTrue(edge.is_active("2026-03-01"))
        self.assertTrue(edge.is_active("2026-06-30"))
        self.assertTrue(edge.is_active("2026-06-30T18:00:00Z"))
        self.assertFalse(edge.is_active("2026-07-01"))

        edges = [
            edge,
            GraphEdge(
                source="A",
                target="C",
                relation="conflicts_with",
                valid_from="2026-07-01",
                provenance="future-policy",
            ),
            GraphEdge(
                source="A",
                target="D",
                relation="alternatives",
                valid_until="2026-02-01",
            ),
        ]
        # Before window: no `requires` A->B, no future conflict A<->C, expired alt A->D not active.
        before = resolve_capability_plan(["A", "C"], edges, as_of="2026-02-15")
        self.assertEqual(before.ordered_ids, ("A", "C"))
        self.assertEqual(before.conflicts, ())

        during = resolve_capability_plan(["A", "C"], edges, as_of="2026-04-15")
        self.assertEqual(during.ordered_ids, ("B", "A", "C"))
        self.assertEqual(during.conflicts, ())

        after = resolve_capability_plan(["A", "C"], edges, as_of="2026-08-01")
        self.assertEqual(after.ordered_ids, ("A", "C"))
        self.assertEqual(len(after.conflicts), 1)
        self.assertEqual(after.conflicts[0]["provenance"], "future-policy")

        fallback_expired = resolve_capability_plan(["A"], edges, unavailable={"A"}, as_of="2026-02-15")
        self.assertEqual(fallback_expired.fallbacks, {})

    def test_personalized_pagerank_anti_hub_property(self):
        hub_neighbors = [f"noise_{i}" for i in range(20)]
        nodes = ["seed", "focused", "focused_target", "hub", *hub_neighbors]
        edges = [
            GraphEdge(source="seed", target="focused", relation="complements", weight=1.0),
            GraphEdge(source="seed", target="hub", relation="complements", weight=1.0),
            GraphEdge(source="focused", target="focused_target", relation="complements", weight=1.0),
            *[
                GraphEdge(source="hub", target=neighbor, relation="complements", weight=1.0)
                for neighbor in hub_neighbors
            ],
            GraphEdge(source="hub", target="seed", relation="conflicts_with", weight=10.0),
        ]
        scores = personalized_pagerank(nodes, edges, ["seed"])
        self.assertAlmostEqual(sum(scores.values()), 1.0, places=6)
        self.assertGreater(scores["focused_target"], scores["noise_0"] * 10.0)

        plan = resolve_capability_plan(["seed"], edges, max_related=3)
        ranked_ids = [item["id"] for item in plan.ranked_related]
        self.assertIn("focused_target", ranked_ids)
        self.assertLess(ranked_ids.index("focused_target"), len(ranked_ids))
        for item in plan.ranked_related:
            self.assertNotIn(item["id"], {"seed"})

    def test_personalized_pagerank_empty_and_dangling_mass_conservation(self):
        self.assertEqual(personalized_pagerank([], [], []), {})
        self.assertEqual(personalized_pagerank(["A", "B"], [], []), {"A": 0.0, "B": 0.0})
        self.assertEqual(personalized_pagerank(["A", "B"], [], ["Z"]), {"A": 0.0, "B": 0.0})

        dangling_edges = [GraphEdge(source="A", target="B", relation="complements")]
        scores = personalized_pagerank(["A", "B"], dangling_edges, ["A"])
        self.assertAlmostEqual(sum(scores.values()), 1.0, places=6)
        self.assertGreater(scores["A"], scores["B"])


if __name__ == "__main__":
    unittest.main()
