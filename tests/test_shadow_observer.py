"""Tests for observational shadow mode logger."""
import json
import tempfile
import unittest
from pathlib import Path

from capwiki.core.shadow_observer import observe_shadow


class ShadowObserverTests(unittest.TestCase):
    def test_shadow_preserves_legacy_and_logs_non_secret_diff(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "shadow.jsonl"
            legacy_out = {"selected_skills": [{"name": "legacy-skill"}]}
            cand_out = {
                "requested": [{"requested": "writing-plans", "status": "FOUND"}],
                "excluded": ["impeccable"],
                "recommendations": [{"name": "systematic-debugging"}],
            }
            result, rec = observe_shadow(
                "Usa writing-plans senza impeccable",
                lambda q: legacy_out,
                lambda q: cand_out,
                log_path=log,
            )
            self.assertEqual(result, legacy_out)
            self.assertEqual(rec["legacy_selected"], ["legacy-skill"])
            self.assertEqual(rec["candidate_requested"], [{"requested": "writing-plans", "status": "FOUND"}])
            self.assertEqual(rec["candidate_excluded"], ["impeccable"])
            self.assertEqual(rec["candidate_recommendations"], ["systematic-debugging"])
            self.assertIsNone(rec["candidate_error"])
            logged = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(logged["legacy_selected"], ["legacy-skill"])
            self.assertNotIn("Usa writing-plans", log.read_text(encoding="utf-8"))

    def test_candidate_failure_never_breaks_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "shadow.jsonl"
            legacy_out = {"selected_skills": ["ok"]}

            def broken_candidate(_):
                raise RuntimeError("candidate boom")

            result, rec = observe_shadow("query", lambda q: legacy_out, broken_candidate, log_path=log)
            self.assertEqual(result, legacy_out)
            self.assertIn("RuntimeError: candidate boom", rec["candidate_error"])

    def test_shadow_timeout_and_disable_toggle_preserve_legacy(self):
        import os
        import time

        legacy_out = {"selected_skills": ["ok"]}

        def slow_candidate(_):
            time.sleep(0.3)
            return {}

        t0 = time.perf_counter()
        result, rec = observe_shadow("query", lambda q: legacy_out, slow_candidate, timeout_s=0.05)
        elapsed = time.perf_counter() - t0
        self.assertEqual(result, legacy_out)
        self.assertIn("TimeoutError", rec["candidate_error"])
        self.assertTrue(rec.get("timed_out"))
        self.assertLess(elapsed, 0.2, f"Shadow timeout blocked for {elapsed:.3f}s instead of returning near 0.05s")

        prev = os.environ.get("ACW_SHADOW")
        os.environ["ACW_SHADOW"] = "0"
        try:
            result2, rec2 = observe_shadow("query", lambda q: legacy_out, slow_candidate)
            self.assertEqual(result2, legacy_out)
            self.assertTrue(rec2["disabled"])
        finally:
            if prev is None:
                os.environ.pop("ACW_SHADOW", None)
            else:
                os.environ["ACW_SHADOW"] = prev

    def test_shadow_subprocess_timeout_terminates_cleanly(self):
        import sys
        import time

        legacy_out = {"selected_skills": [{"skill_id": "graphify-router"}]}
        cmd = [sys.executable, "-c", "import time; time.sleep(2.0)"]
        t0 = time.perf_counter()
        result, rec = observe_shadow(
            "query",
            lambda q: legacy_out,
            None,
            candidate_cmd=cmd,
            timeout_s=0.08,
            client="antigravity",
            mode="graph",
            backend_used="legacy",
        )
        elapsed = time.perf_counter() - t0
        self.assertEqual(result, legacy_out)
        self.assertTrue(rec.get("timed_out"))
        self.assertIn("TimeoutError", rec["candidate_error"])
        self.assertLess(elapsed, 0.5, f"Subprocess shadow blocked for {elapsed:.3f}s")
        self.assertEqual(rec["client"], "antigravity")
        self.assertEqual(rec["mode"], "graph")
        self.assertEqual(rec["backend_used"], "legacy")
        self.assertEqual(rec["legacy_selected"], ["graphify-router"])

    def test_shadow_telemetry_extracts_skill_router_and_sanitizes_errors(self):
        import time

        def slow_legacy(_):
            time.sleep(0.02)
            return {"results": [{"name": "alpha-skill"}, {"id": "beta-skill"}]}

        def leaky_candidate(q):
            raise ValueError(f"failed for prompt={q} api_key=sk-secret1234567890")

        result, rec = observe_shadow(
            "my secret prompt",
            slow_legacy,
            leaky_candidate,
            client="codex",
            mode="lookup",
            backend_used="capability-wiki",
        )
        self.assertGreater(rec["legacy_ms"], 5.0)
        self.assertEqual(rec["legacy_selected"], ["alpha-skill", "beta-skill"])
        self.assertNotIn("my secret prompt", rec["candidate_error"])
        self.assertNotIn("sk-secret1234567890", rec["candidate_error"])
        self.assertIn("ValueError", rec["candidate_error"])


if __name__ == "__main__":
    unittest.main()
