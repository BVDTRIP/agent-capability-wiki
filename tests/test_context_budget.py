from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from capwiki.core.context_budget import (
    apply_discovery_budget,
    decay_weight,
    estimate_tokens,
    redact_paths,
)
from capwiki.mcp.server import search_skills

EXPECTED_BUDGET_KEYS = {
    "rendered_chars",
    "uncapped_chars",
    "rendered_tokens",
    "uncapped_tokens",
    "omitted_count",
    "pinned_count",
    "max_chars",
}


class ContextBudgetTests(unittest.TestCase):
    def setUp(self):
        self._prev = os.environ.get("CAPABILITY_WIKI_NO_TELEMETRY")
        os.environ["CAPABILITY_WIKI_NO_TELEMETRY"] = "1"

    def tearDown(self):
        if self._prev is None:
            os.environ.pop("CAPABILITY_WIKI_NO_TELEMETRY", None)
        else:
            os.environ["CAPABILITY_WIKI_NO_TELEMETRY"] = self._prev

    def test_estimate_tokens_math(self):
        self.assertEqual(estimate_tokens(""), 0)
        self.assertEqual(estimate_tokens("hi"), 0)
        self.assertEqual(estimate_tokens("abc"), 1)
        self.assertEqual(estimate_tokens("abcd"), 1)
        self.assertEqual(estimate_tokens("a" * 40), 10)
        self.assertEqual(estimate_tokens("a" * 42), round(42 / 4))

    def test_decay_weight(self):
        self.assertAlmostEqual(decay_weight(0.0), 1.0)
        self.assertAlmostEqual(decay_weight(30.0), 0.5)
        self.assertAlmostEqual(decay_weight(60.0), 0.25)
        self.assertAlmostEqual(decay_weight(-15.0), 1.0)
        self.assertAlmostEqual(decay_weight(10.0, half_life_days=10.0), 0.5)
        with self.assertRaises(ValueError):
            decay_weight(10.0, half_life_days=0.0)
        with self.assertRaises(ValueError):
            decay_weight(10.0, half_life_days=-5.0)

    def test_redact_paths_strips_local_paths_and_preserves_ids(self):
        samples = [
            (
                r"Loaded C:\Users\alice\.agents\skills\foo\SKILL.md for skill::cold/foo",
                "skill::cold/foo",
                "C:\\Users",
            ),
            (
                "Read D:/workspace/capwiki/src/capwiki/mcp/server.py (skill::cold/bar) ok",
                "skill::cold/bar",
                "D:/workspace",
            ),
            (
                "Seen in /Users/alice/projects/x/SKILL.md and /home/bob/skills/y.md; FTS5/BM25 match",
                "FTS5/BM25 match",
                "/Users/alice",
            ),
            (
                "Found via file:///C:/Users/alice/dev/SKILL.md keeping skill::hot/baz",
                "skill::hot/baz",
                "C:/Users",
            ),
        ]
        for raw, must_keep, must_strip in samples:
            out = redact_paths(raw)
            self.assertIn(must_keep, out)
            self.assertNotIn(must_strip, out)
            self.assertNotIn("/home/bob", out)

        # Preserve URLs and non-path slash tokens
        self.assertEqual(
            redact_paths("FTS5/BM25 su nome (skill::cold/foo)"),
            "FTS5/BM25 su nome (skill::cold/foo)",
        )
        self.assertEqual(
            redact_paths("See https://example.com/home/docs for details"),
            "See https://example.com/home/docs for details",
        )

    def test_apply_discovery_budget_pins_explicit_items_and_counts_omitted(self):
        items = [
            {
                "name": "req-skill",
                "status": "FOUND",
                "canonicalId": "skill::hot/req-skill",
                "reason": r"Explicit from C:\Users\alice\skills\req\SKILL.md",
            },
            {
                "name": "sel-skill",
                "state": "selected",
                "reason": "Selected skill for active task",
            },
            {
                "name": "cand-1",
                "canonicalId": "skill::cold/cand-1",
                "reason": "Candidate one description " + ("x" * 100),
            },
            {
                "name": "cand-2",
                "reason": "Candidate two description " + ("y" * 100),
            },
        ]
        snapshot = [dict(it) for it in items]

        kept, budget = apply_discovery_budget(items, max_chars=90, per_item_reason_limit=40)

        # Original input dicts must not be mutated
        self.assertEqual(items, snapshot)

        kept_names = [it["name"] for it in kept]
        self.assertIn("req-skill", kept_names)
        self.assertIn("sel-skill", kept_names)
        self.assertEqual(budget["pinned_count"], 2)
        self.assertEqual(budget["omitted_count"], 2)
        self.assertEqual(set(budget.keys()), EXPECTED_BUDGET_KEYS)
        self.assertEqual(budget["max_chars"], 90)
        self.assertGreater(budget["uncapped_chars"], budget["rendered_chars"])
        self.assertEqual(budget["rendered_tokens"], round(budget["rendered_chars"] / 4))
        self.assertEqual(budget["uncapped_tokens"], round(budget["uncapped_chars"] / 4))

        # Path redacted and attribution populated
        req = next(it for it in kept if it["name"] == "req-skill")
        sel = next(it for it in kept if it["name"] == "sel-skill")
        self.assertNotIn("C:\\Users", req["reason"])
        self.assertEqual(req["attribution"], "verified_inventory")
        self.assertEqual(sel["attribution"], "skill_frontmatter")

    def test_apply_discovery_budget_preserves_trigger_clause_on_truncation(self):
        long_reason = (
            "A very verbose preamble explaining background history, architecture, and unrelated context. "
            "Use when auditing React accessibility."
        )
        items = [
            {
                "name": "a11y-audit",
                "canonicalId": "skill::cold/a11y-audit",
                "reason": long_reason,
            }
        ]
        kept, budget = apply_discovery_budget(items, max_chars=80, per_item_reason_limit=55)
        self.assertEqual(len(kept), 1)
        self.assertEqual(budget["omitted_count"], 0)
        self.assertIn("Use when auditing React accessibility.", kept[0]["reason"])
        self.assertLessEqual(len(kept[0]["reason"]), 55)

    def test_apply_discovery_budget_preserves_existing_attribution(self):
        items = [{"name": "x", "canonicalId": "skill::cold/x", "reason": "ok", "attribution": "custom_src"}]
        kept, _ = apply_discovery_budget(items, max_chars=500)
        self.assertEqual(kept[0]["attribution"], "custom_src")

    def test_apply_discovery_budget_empty_input(self):
        kept, budget = apply_discovery_budget([], max_chars=4000)
        self.assertEqual(kept, [])
        self.assertEqual(
            budget,
            {
                "rendered_chars": 0,
                "uncapped_chars": 0,
                "rendered_tokens": 0,
                "uncapped_tokens": 0,
                "omitted_count": 0,
                "pinned_count": 0,
                "max_chars": 4000,
            },
        )

    def test_mcp_search_skills_emits_budget_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills_root = root / "skills"
            for name, desc in [
                ("a11y-audit", "Accessibility a11y aria keyboard contrast audit tool."),
                ("pg-migrate", "Postgres sql schema migrations and indexing helper."),
            ]:
                d = skills_root / name
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n# {name}\n", encoding="utf-8")
            vault = root / "vault"
            vault.mkdir()
            roots = [("cold", skills_root)]
            with (
                patch("capwiki.mcp.server.VAULT", vault),
                patch("capwiki.core.inventory.ROOTS", roots),
                patch("capwiki.core.inventory.CATALOGS", []),
                patch("capwiki.core.wiki_index.ROOTS", roots),
                patch("capwiki.mcp.server.recall_memory_skills", return_value=[]),
            ):
                res = search_skills(query="accessibility a11y aria keyboard contrast", scope="task")
                run = res.structured_content["run"]
                self.assertIn("budget", run)
                budget = run["budget"]
                self.assertEqual(set(budget.keys()), EXPECTED_BUDGET_KEYS)
                self.assertEqual(budget["max_chars"], 4000)
                self.assertIsInstance(budget["rendered_chars"], int)
                self.assertIsInstance(budget["uncapped_chars"], int)
                self.assertIsInstance(budget["rendered_tokens"], int)
                self.assertIsInstance(budget["uncapped_tokens"], int)
                self.assertIsInstance(budget["omitted_count"], int)
                self.assertIsInstance(budget["pinned_count"], int)

                res_empty_batch = search_skills(queries=[{"context": "blank", "query": "   "}], scope="task")
                empty_budget = res_empty_batch.structured_content["run"]["budget"]
                self.assertEqual(set(empty_budget.keys()), EXPECTED_BUDGET_KEYS)
                self.assertEqual(empty_budget["rendered_chars"], 0)
                self.assertEqual(empty_budget["omitted_count"], 0)

                res_batch = search_skills(
                    queries=[
                        {"context": "a11y", "query": "accessibility aria keyboard contrast"},
                        {"context": "db", "query": "postgres sql schema migrations"},
                    ],
                    scope="task",
                )
                batch_run = res_batch.structured_content["run"]
                items_by_key = {(it.get("canonicalId", ""), it.get("name", "")): it for it in batch_run["items"]}
                for grp in batch_run["groups"]:
                    for git_item in grp["items"]:
                        key = (git_item.get("canonicalId", ""), git_item.get("name", ""))
                        self.assertIn(key, items_by_key)
                        self.assertEqual(git_item.get("attribution"), items_by_key[key].get("attribution"))
                        self.assertEqual(git_item.get("reason"), items_by_key[key].get("reason"))


if __name__ == "__main__":
    unittest.main()
