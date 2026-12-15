"""Tests for extended resource classes (CLI, agent, workflow, manifest, Antigravity) and explicit-first."""
import json
import tempfile
import unittest
from pathlib import Path

from capwiki.core.client_inventory import (
    load_antigravity_catalog,
    resolve_resource,
)
from capwiki.core.inventory import refresh
from capwiki.core.registry import Registry
from capwiki.core.retrieval import route


class ExtendedInventoryAndExplicitTests(unittest.TestCase):
    def test_antigravity_catalog_projects_mcp_plugins_agents_workflows_cli_without_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mcp_cfg = root / "mcp_config.json"
            mcp_cfg.write_text(
                json.dumps({
                    "mcpServers": {
                        "context7": {"command": "npx", "env": {"API_KEY": "SECRET_123"}},
                        "disabled-srv": {"command": "node", "disabled": True},
                    }
                }),
                encoding="utf-8",
            )
            plugins_dir = root / "plugins"
            (plugins_dir / "superpowers").mkdir(parents=True)
            (plugins_dir / "superpowers" / "plugin.json").write_text(
                json.dumps({"name": "superpowers", "version": "1.0.0"}), encoding="utf-8"
            )
            agents_dir = root / "agents"
            agents_dir.mkdir()
            (agents_dir / "prompt-auditor.md").write_text("---\nname: prompt-auditor\n---\n", encoding="utf-8")
            workflows_dir = root / "workflows"
            workflows_dir.mkdir()
            (workflows_dir / "wrap-up.md").write_text("# Wrap up\n", encoding="utf-8")

            catalog = load_antigravity_catalog(
                mcp_config_path=mcp_cfg,
                plugins_dir=plugins_dir,
                agents_dirs=[agents_dir],
                workflows_dirs=[workflows_dir],
                cli_names=["python"],
            )
            self.assertEqual(catalog["status"], "CONFIGURED")
            self.assertEqual(catalog["mcp_servers"]["context7"], "CONFIGURED")
            self.assertEqual(catalog["mcp_servers"]["disabled-srv"], "DISABLED")
            self.assertNotIn("SECRET_123", json.dumps(catalog))
            self.assertIn("superpowers", catalog["manifests"])
            self.assertIn("prompt-auditor", catalog["agents"])
            self.assertIn("wrap-up", catalog["workflows"])
            # cli:python should be resolved via PATH lookup
            res_cli = resolve_resource("cli:python", catalog)
            self.assertIsNotNone(res_cli)
            self.assertEqual(res_cli["kind"], "cli")
            self.assertEqual(res_cli["status"], "FOUND")
            self.assertEqual(res_cli["matches"][0]["activation"], "NOT_VERIFIED")

            res_agent = resolve_resource("agent:prompt-auditor", catalog)
            self.assertEqual(res_agent["status"], "FOUND")
            res_wf = resolve_resource("workflow:wrap-up", catalog)
            self.assertEqual(res_wf["status"], "FOUND")
            res_mf = resolve_resource("manifest:superpowers", catalog)
            self.assertEqual(res_mf["status"], "FOUND")

    def test_explicit_natural_language_mixed_and_negations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills_root = root / "skills"
            for name in ("writing-plans", "systematic-debugging", "impeccable"):
                p = skills_root / name / "SKILL.md"
                p.parent.mkdir(parents=True)
                p.write_text(f"---\nname: {name}\ndescription: {name} skill\n---\nBody\n", encoding="utf-8")
            reg = Registry()
            reg.scan([("warm", skills_root)])
            try:
                catalog = {
                    "status": "CONFIGURED",
                    "plugins": {"superpowers@local": "ENABLED"},
                    "mcp_servers": {"graphify": "CONFIGURED", "n8n-mcp": "DISABLED"},
                    "cli": {"git": "INSTALLED"},
                    "agents": {"prompt-auditor": "INSTALLED"},
                    "workflows": {"wrap-up": "INSTALLED"},
                    "manifests": {"superpowers": "INSTALLED"},
                }
                # Mid-sentence Italian directive with mixed resources and negation
                res = route(
                    reg,
                    None,
                    "Per favore usa writing-plans, mcp:graphify e cli:git, ma senza impeccable",
                    client_catalog=catalog,
                )
                req_names = [r["requested"] for r in res["requested"]]
                self.assertEqual(req_names, ["writing-plans", "mcp:graphify", "cli:git"])
                self.assertEqual([r["status"] for r in res["requested"]], ["FOUND", "FOUND", "FOUND"])

                # Disabled resource is preserved with DISABLED enablement, never substituted
                res_dis = route(
                    reg,
                    None,
                    "Usa mcp:n8n-mcp e systematic-debugging",
                    client_catalog=catalog,
                )
                self.assertEqual([r["requested"] for r in res_dis["requested"]], ["mcp:n8n-mcp", "systematic-debugging"])
                self.assertEqual(res_dis["requested"][0]["matches"][0]["enablement"], "DISABLED")
            finally:
                reg.close()


if __name__ == "__main__":
    unittest.main()
