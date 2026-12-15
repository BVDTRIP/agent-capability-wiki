import unittest

from capwiki.core.retrieval import route


class _FakeRegistry:
    def __init__(self, mapping):
        self.mapping = mapping

    def resolve(self, names):
        out = []
        for name in names:
            matches = list(self.mapping.get(name, []))
            status = "NOT_FOUND" if not matches else ("FOUND" if len(matches) == 1 else "AMBIGUOUS")
            out.append({"requested": name, "status": status, "matches": matches})
        return out


class TestExplicitPluginDisambiguation(unittest.TestCase):
    def _match(self, name, source, path, plugin=""):
        return {
            "name": name,
            "key": name,
            "source": source,
            "plugin": plugin,
            "path": path,
            "identity": f"id-{source}-{name}",
            "locations": [path],
        }

    def test_plugin_beats_cold_mirror(self):
        reg = _FakeRegistry({
            "writing-plans": [
                self._match("writing-plans", "plugin_cache", r"C:\Users\demo\.codex\plugins\cache\superpowers\skills\writing-plans\SKILL.md", plugin="superpowers"),
                self._match("writing-plans", "antigravity_warm", r"C:\Users\demo\.gemini\config\skills\_cold\awesome\writing-plans\SKILL.md"),
            ]
        })
        res = route(reg, None, "piano", explicit_names=["writing-plans"], discover_additional=False, client_catalog={"client": "antigravity"})
        req = res["requested"][0]
        self.assertEqual(req["status"], "FOUND")
        self.assertEqual(req["matches"][0]["source"], "plugin_cache")

    def test_hot_beats_plugin_warm_builtin_cold(self):
        reg = _FakeRegistry({
            "demo-skill": [
                self._match("demo-skill", "antigravity_active", r"C:\Users\demo\.gemini\config\skills\demo-skill\SKILL.md"),
                self._match("demo-skill", "plugin_cache", r"C:\Users\demo\.gemini\config\plugins\p\skills\demo-skill\SKILL.md", plugin="p"),
                self._match("demo-skill", "shared_warm", r"C:\Users\demo\.agents\skills\demo-skill\SKILL.md"),
                self._match("demo-skill", "builtin", r"C:\Users\demo\.gemini\antigravity\builtin\skills\demo-skill\SKILL.md"),
                self._match("demo-skill", "cold_index", r"C:\Users\demo\.agents\cold-skills\demo-skill\SKILL.md"),
            ]
        })
        res = route(reg, None, "demo", explicit_names=["demo-skill"], discover_additional=False, client_catalog={"client": "antigravity"})
        req = res["requested"][0]
        self.assertEqual(req["status"], "FOUND")
        self.assertEqual(req["matches"][0]["source"], "antigravity_active")

    def test_warm_and_builtin_beat_cold(self):
        reg = _FakeRegistry({
            "warm-skill": [
                self._match("warm-skill", "shared_warm", r"C:\Users\demo\.agents\skills\warm-skill\SKILL.md"),
                self._match("warm-skill", "cold_index", r"C:\Users\demo\.agents\cold-skills\warm-skill\SKILL.md"),
            ],
            "builtin-skill": [
                self._match("builtin-skill", "builtin", r"C:\Users\demo\.gemini\antigravity\builtin\skills\builtin-skill\SKILL.md"),
                self._match("builtin-skill", "cold_mirror", r"C:\Users\demo\.agents\cold-skills\builtin-skill\SKILL.md"),
            ],
            "cold-only": [
                self._match("cold-only", "cold_index", r"C:\Users\demo\.agents\cold-skills\cold-only\SKILL.md"),
            ],
        })
        res = route(
            reg, None, "test",
            explicit_names=["warm-skill", "builtin-skill", "cold-only"],
            discover_additional=False,
            client_catalog={"client": "antigravity"},
        )
        self.assertEqual([r["status"] for r in res["requested"]], ["FOUND", "FOUND", "FOUND"])
        self.assertEqual(res["requested"][0]["matches"][0]["source"], "shared_warm")
        self.assertEqual(res["requested"][1]["matches"][0]["source"], "builtin")
        self.assertEqual(res["requested"][2]["matches"][0]["source"], "cold_index")

    def test_same_tier_remains_ambiguous(self):
        reg = _FakeRegistry({
            "dup-plugin": [
                self._match("dup-plugin", "plugin_cache", r"C:\plugins\a\skills\dup-plugin\SKILL.md", plugin="a"),
                self._match("dup-plugin", "plugin_cache", r"C:\plugins\b\skills\dup-plugin\SKILL.md", plugin="b"),
            ]
        })
        res = route(reg, None, "dup", explicit_names=["dup-plugin"], discover_additional=False, client_catalog={"client": "antigravity"})
        self.assertEqual(res["requested"][0]["status"], "AMBIGUOUS")


if __name__ == "__main__":
    unittest.main()
