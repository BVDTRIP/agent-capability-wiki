import tempfile
import unittest
from pathlib import Path

from capwiki.core.registry import Registry


class InventoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "inventory.sqlite"
        self.registry = Registry(self.db)
        self.addCleanup(self.registry.close)

    def skill(self, folder, body="---\nname: example\ndescription: Purpose\n---\n"):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "SKILL.md"
        path.write_text(body, encoding="utf-8")
        return path

    def test_mirrors_versions_and_unknown_cache_status(self):
        cache = self.root / "cache"
        cold = self.root / "cold"
        self.skill(cold / "example")
        for version in ("1", "2"):
            self.skill(cache / "market" / "plugin" / version / "skills" / "example")
        self.registry.scan([("cold", cold), ("plugin_cache", cache)])
        matches = self.registry.resolve(["plugin:example"])[0]["matches"]
        self.assertEqual({m["version"] for m in matches}, {"1", "2"})
        self.assertTrue(all(m["enablement"] == "UNKNOWN" for m in matches))
        self.assertTrue(all(len(m["locations"]) == 2 for m in matches))

    def test_refresh_reuses_records_and_publishes_to_existing_reader(self):
        cold = self.root / "cold"
        path = self.skill(cold / "example")
        self.registry.scan([("cold", cold)])
        reader = Registry(self.db)
        self.addCleanup(reader.close)
        old_id = reader.resolve(["example"])[0]["matches"][0]["identity"]
        self.registry.scan([("cold", cold)])
        self.assertEqual(self.registry.reused, 1)
        self.skill(path.parent, "---\nname: example\ndescription: Changed\n---\n")
        self.registry.scan([("cold", cold)])
        match = reader.resolve(["example"])[0]["matches"][0]
        self.assertEqual(match["identity"], old_id)
        self.assertEqual(match["description"], "Changed")
        with self.assertRaises(OSError):
            self.registry.scan([("cold", self.root / "absent")], strict=True)
        self.assertEqual(reader.resolve(["example"])[0]["matches"][0], match)

    def test_metadata_diagnostics_are_retained(self):
        cold = self.root / "cold"
        self.skill(cold / "legacy", "# old")
        self.skill(cold / "broken", "---\nname: [\n---\n")
        self.registry.scan([("cold", cold)])
        reader = Registry(self.db)
        self.addCleanup(reader.close)
        self.assertEqual(len(reader.errors), 2)
        self.assertEqual({Path(row["path"]).parent.name for row in reader.errors}, {"legacy", "broken"})

    def test_same_plugin_and_version_in_distinct_marketplaces(self):
        cache = self.root / "cache"
        for market in ("one", "two"):
            self.skill(cache / market / "plugin" / "1" / "skills" / "example")
        self.registry.scan([("plugin_cache", cache)])
        unqualified, qualified = self.registry.resolve(["plugin:example", "one/plugin@1:example"])
        self.assertEqual(unqualified["status"], "AMBIGUOUS")
        self.assertEqual(len({m["variant_id"] for m in unqualified["matches"]}), 2)
        self.assertEqual(qualified["status"], "FOUND")
        self.assertEqual(qualified["matches"][0]["marketplace"], "one")

    def test_divergent_plugin_copies_keep_separate_variants(self):
        cache = self.root / "cache"
        base = cache / "one" / "plugin" / "1" / "skills"
        self.skill(base / "original")
        self.skill(base / "fork", "---\nname: example\ndescription: Divergent\n---\n")
        self.registry.scan([("plugin_cache", cache)])
        result = self.registry.resolve(["plugin:example"])[0]
        self.assertEqual(result["status"], "AMBIGUOUS")
        self.assertEqual(len({m["variant_id"] for m in result["matches"]}), 2)
