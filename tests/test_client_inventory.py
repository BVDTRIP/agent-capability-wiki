import tempfile
import unittest
from pathlib import Path

from capwiki.core.client_inventory import load_codex_catalog, plugin_enablement


class ClientInventoryTests(unittest.TestCase):
    def test_only_projected_fields_and_exact_marketplace(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text(
                "[plugins.'sample@store']\nenabled = false\n"
                "[plugins.'sample@other']\nenabled = true\n"
                "[mcp_servers.tool]\ncommand = 'tool'\n"
                "[mcp_servers.tool.env]\nTOKEN = 'must-not-be-exported'\n",
                encoding="utf-8",
            )
            catalog = load_codex_catalog(config)
            self.assertNotIn("must-not-be-exported", repr(catalog))
            self.assertEqual(plugin_enablement(catalog, "sample", "store"), "DISABLED")
            self.assertEqual(plugin_enablement(catalog, "sample", "third"), "UNKNOWN")
            self.assertEqual(catalog["mcp_servers"]["tool"], "CONFIGURED")
            self.assertEqual(catalog["status"], "CONFIGURED")

    def test_invalid_or_missing_config_does_not_assert_enablement(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            self.assertEqual(load_codex_catalog(config)["status"], "MISSING")
            config.write_text("[bad", encoding="utf-8")
            self.assertEqual(load_codex_catalog(config)["status"], "UNREADABLE")


    def test_explicit_mixed_resources_preserve_order_and_client_status(self):
        from capwiki.core.registry import Registry
        from capwiki.core.retrieval import route

        registry = Registry()
        self.addCleanup(registry.close)
        catalog = {
            "status": "CONFIGURED",
            "mcp_servers": {"Graphify": "DISABLED"},
            "plugins": {"example@store": "ENABLED", "example@other": "DISABLED"},
        }
        output = route(
            registry, None, "Usa mcp:Graphify, plugin:example@store, missing-skill e plugin:example.",
            limit=0, client_catalog=catalog,
        )
        items = output["requested"]
        self.assertEqual([x["requested"] for x in items],
                         ["mcp:Graphify", "plugin:example@store", "missing-skill", "plugin:example"])
        self.assertEqual([x["status"] for x in items], ["FOUND", "FOUND", "NOT_FOUND", "AMBIGUOUS"])
        self.assertEqual(items[0]["matches"][0]["enablement"], "DISABLED")
        self.assertEqual(items[1]["matches"][0]["enablement"], "ENABLED")
        self.assertEqual(items[1]["matches"][0]["activation"], "NOT_VERIFIED")
        unknown = route(registry, None, "mcp:Graphify", limit=0)["requested"][0]
        self.assertEqual(unknown["status"], "UNKNOWN")
