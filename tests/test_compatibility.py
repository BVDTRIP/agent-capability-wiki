import unittest
from unittest.mock import patch

from capwiki.core.compatibility import shadow


class ShadowTests(unittest.TestCase):
    def test_keeps_legacy_route_and_invokes_once(self):
        original = {"selected_skills": [{"skill_id": "core::gitnexus"}]}
        with patch("capwiki.core.compatibility.probe", return_value={"requested": []}) as probe:
            output = shadow(original, ["graph", "--client", "codex", "--task", "debug"])
        self.assertEqual(output["selected_skills"], original["selected_skills"])
        self.assertEqual(output["capability_wiki"], {"requested": []})
        self.assertNotIn("capability_wiki", original)
        probe.assert_called_once_with("debug", "codex", None, 5)

    def test_candidate_failure_keeps_legacy_output(self):
        with patch("capwiki.core.compatibility.probe", side_effect=OSError):
            result = shadow({"tier1_local": []}, ["lookup", "--client", "codex", "--task", "missing"])
        self.assertEqual(result["tier1_local"], [])
        self.assertEqual(result["capability_wiki"]["status"], "UNAVAILABLE")

    def test_non_json_and_doctor_are_excluded(self):
        original = {"status": "legacy"}
        with patch("capwiki.core.compatibility.probe") as probe:
            self.assertEqual(shadow(original, ["doctor", "--client", "codex"]), original)
            self.assertEqual(shadow(original, ["graph", "--client", "codex", "--format", "dense"]), original)
            probe.assert_not_called()
