import tempfile
import unittest
from pathlib import Path

from capwiki.core.feedback import (
    advisory_report,
    list_stage,
    propose_hypothesis,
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


if __name__ == "__main__":
    unittest.main()
