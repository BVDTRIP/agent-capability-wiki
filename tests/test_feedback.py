import tempfile
import unittest
from pathlib import Path

from capwiki.core.feedback import (
    advisory_report,
    lifecycle_usage_record,
    list_stage,
    propose_hypothesis,
    recall_memory_skills,
    record_lifecycle_event,
    record_raw_feedback,
    record_usage_event,
    validate_knowledge,
)


class FeedbackLoopTests(unittest.TestCase):
    def test_separates_raw_hypotheses_and_validated_knowledge(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            raw = record_raw_feedback(vault, "MISSING_SKILL", "my-custom-skill", "Requested during debugging")
            self.assertEqual(raw["stage"], "RAW")
            hyp = propose_hypothesis(vault, "hyp-1", "Add alias for my-custom-skill", [raw["id"]])
            self.assertEqual(hyp["stage"], "HYPOTHESIS")
            val = validate_knowledge(vault, "hyp-1", "human-review", "Confirmed alias mapping")
            self.assertEqual(val["stage"], "VALIDATED")

            self.assertEqual(len(list_stage(vault, "RAW")), 1)
            self.assertEqual(len(list_stage(vault, "HYPOTHESIS")), 1)
            self.assertEqual(len(list_stage(vault, "VALIDATED")), 1)

    def test_usage_telemetry_separates_recommended_from_selected_and_advises_promotions(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            # Skill recommended 10 times but ignored -> must NOT be promoted
            for _ in range(10):
                record_usage_event(vault, "noisy-cold-skill", "recommended", tier="cold")
            record_usage_event(vault, "noisy-cold-skill", "selected", tier="cold", outcome="ignored")

            # Cold skill actually used 5 times -> advised for promotion to Hot
            for _ in range(5):
                record_usage_event(vault, "useful-cold-skill", "selected", tier="cold", outcome="used")

            # Hot skill used once vs hot skill never used
            record_usage_event(vault, "active-hot", "selected", tier="hot", outcome="useful")

            report = advisory_report(vault, days=30, promote_threshold=5, hot_skills=["active-hot", "stale-hot"])
            self.assertEqual(report["mode"], "advisory_only")
            self.assertEqual([x["skill"] for x in report["promote_to_hot"]], ["useful-cold-skill"])
            self.assertEqual(report["archive_from_hot"], ["stale-hot"])

    def test_loaded_event_tracked_separately_from_used_and_bytes_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            record_usage_event(vault, "demo-cold", "recommended", tier="cold", task="demo task")
            rec_with_bytes = record_usage_event(
                vault, "demo-cold", "loaded", tier="cold", task="read_skill:demo-cold", bytes_read=1234
            )
            rec_legacy = record_usage_event(vault, "demo-cold", "loaded", tier="cold", task="read_skill:demo-cold")
            rec_neg = record_usage_event(
                vault, "demo-cold", "loaded", tier="cold", task="read_skill:demo-cold", bytes_read=-5
            )
            rec_bool = record_usage_event(
                vault, "demo-cold", "loaded", tier="cold", task="read_skill:demo-cold", bytes_read=True
            )
            self.assertEqual(rec_with_bytes["bytes_read"], 1234)
            self.assertNotIn("bytes_read", rec_legacy)
            self.assertNotIn("bytes_read", rec_neg)
            self.assertNotIn("bytes_read", rec_bool)

            record_lifecycle_event(
                vault,
                {
                    "canonical_id": "skill::cold/demo-lifecycle",
                    "event": "loaded",
                    "query": "read_skill:demo-lifecycle",
                    "content_sha256": "abc",
                    "provenance": "observed",
                    "timestamp": rec_with_bytes["recorded_at"],
                    "bytes_read": 512,
                },
                tier="cold",
            )

            report = advisory_report(vault, days=30, promote_threshold=1)
            bucket = next(s for s in report["skills"] if s["skill"] == "demo-cold")
            self.assertEqual(bucket["recommended"], 1)
            self.assertEqual(bucket["loaded"], 4)
            self.assertEqual(bucket["loaded_bytes"], 1234)
            self.assertEqual(bucket["selected_used"], 0)
            self.assertEqual(report["promote_to_hot"], [])
            self.assertEqual(recall_memory_skills(vault, "demo task"), [])

            lc_bucket = next(s for s in report["skills"] if s["skill"] == "skill::cold/demo-lifecycle")
            self.assertEqual(lc_bucket["loaded"], 1)
            self.assertEqual(lc_bucket["loaded_bytes"], 512)
            self.assertEqual(lc_bucket["selected_used"], 0)

            record_usage_event(vault, "demo-cold", "selected", tier="cold", outcome="used", task="demo task")
            report_used = advisory_report(vault, days=30, promote_threshold=1)
            bucket_used = next(s for s in report_used["skills"] if s["skill"] == "demo-cold")
            self.assertEqual(bucket_used["selected_used"], 1)
            self.assertEqual([s["skill"] for s in report_used["promote_to_hot"]], ["demo-cold"])


if __name__ == "__main__":
    unittest.main()
