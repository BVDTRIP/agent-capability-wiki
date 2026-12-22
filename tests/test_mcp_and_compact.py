import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from capwiki.mcp.server import MAX_SKILL_BYTES, _default_client, _telemetry_enabled, read_skill, read_skill_resource, search_skills

ROUTER_CLI = Path(os.environ["CAPWIKI_LEGACY_ROUTER_CLI"]) if os.environ.get("CAPWIKI_LEGACY_ROUTER_CLI") else None


class McpAndCompactTests(unittest.TestCase):
    def setUp(self):
        self._prev = os.environ.get("CAPABILITY_WIKI_NO_TELEMETRY")
        os.environ["CAPABILITY_WIKI_NO_TELEMETRY"] = "1"

    def tearDown(self):
        if self._prev is None:
            os.environ.pop("CAPABILITY_WIKI_NO_TELEMETRY", None)
        else:
            os.environ["CAPABILITY_WIKI_NO_TELEMETRY"] = self._prev

    def test_search_skills_scope_task_vs_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills_root = root / "skills"
            for name, desc in [
                ("writing-plans", "Write detailed implementation plan before editing code"),
                ("executing-plans", "Execute implementation plan step by step"),
                ("verification-before-completion", "Verify tests before claiming completion"),
            ]:
                d = skills_root / name
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n# {name}\n", encoding="utf-8")
            vault = root / "vault"
            vault.mkdir()
            roots = [("antigravity_active", skills_root)]
            with patch("capwiki.mcp.server.VAULT", vault), patch("capwiki.core.inventory.ROOTS", roots), patch("capwiki.core.inventory.CATALOGS", []), patch("capwiki.core.wiki_index.ROOTS", roots):
                q = "render video mp4 with hyperframes and color grade"
                res_task = search_skills(query=q, scope="task")
                md_task = res_task.content[0].text
                self.assertLessEqual(len(res_task.structured_content["run"]["items"]), 3)
                self.assertNotIn("Workflow `", md_task)
                self.assertNotIn("workflow", res_task.structured_content["run"])
                self.assertNotIn("Match:", md_task)

                res_plan = search_skills(query=q, scope="plan")
                md_plan = res_plan.content[0].text
                self.assertLessEqual(len(res_plan.structured_content["run"]["items"]), 5)
                self.assertIn("Workflow `video-production-pipeline`", md_plan)
                self.assertIn("creazione-video: `make-a-video`", md_plan)
                self.assertIn("workflow", res_plan.structured_content["run"])

    def test_read_skill_and_resource_safety(self):
        bad1 = read_skill("../etc/passwd")
        self.assertTrue(bad1.is_error)
        bad2 = read_skill(r"C:\Windows\win.ini")
        self.assertTrue(bad2.is_error)

        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "demo-skill"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text("---\nname: demo-skill\ndescription: demo\n---\n# demo-skill\n", encoding="utf-8")
            (skill_dir / "references").mkdir()
            (skill_dir / "references" / "notes.md").write_text("Reference guide for demo-skill.\n", encoding="utf-8")
            (skill_dir / "assets").mkdir()
            (skill_dir / "assets" / "icon.bin").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")

            import hashlib
            source = skill_dir / "SKILL.md"
            verified_match = {"path": str(source), "digest": hashlib.sha256(source.read_bytes()).hexdigest()}
            with patch("capwiki.mcp.server._resolve_skill_entry", return_value=(verified_match, "skill::demo-skill", None)):
                ok = read_skill("demo-skill")
                self.assertFalse(ok.is_error)
                self.assertIn("## Resources", ok.content[0].text)
                self.assertIn("references/notes.md", ok.content[0].text)

                res_ok = read_skill_resource("demo-skill", "references/notes.md")
                self.assertFalse(res_ok.is_error)
                self.assertIn("demo-skill", res_ok.content[0].text)

                res_bad = read_skill_resource("demo-skill", "../../.ssh/id_rsa")
                self.assertTrue(res_bad.is_error)
                res_abs = read_skill_resource("demo-skill", "/etc/passwd")
                self.assertTrue(res_abs.is_error)

                res_bin = read_skill_resource("demo-skill", "assets/icon.bin")
                self.assertTrue(res_bin.is_error)
                self.assertIn("Binary resource blocked", res_bin.content[0].text)

                # Multi-byte UTF-8 boundary truncation test (> MAX_SKILL_BYTES)
                big_text = ("a" * (MAX_SKILL_BYTES - 1)) + "àèìòù" * 20
                (skill_dir / "references" / "big.md").write_text(big_text, encoding="utf-8")
                res_big = read_skill_resource("demo-skill", "references/big.md")
                self.assertFalse(res_big.is_error)
                self.assertIn("[TRUNCATED:", res_big.content[0].text)

    def test_default_client_env_var(self):
        with patch.dict(os.environ, {"ACW_CLIENT": "codex"}):
            self.assertEqual(_default_client(None), "codex")
        with patch.dict(os.environ, {"ACW_CLIENT": "cursor"}):
            self.assertEqual(_default_client(None), "cursor")
        with patch.dict(os.environ, {"ACW_CLIENT": "unknown_client"}):
            self.assertEqual(_default_client(None), "generic")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ACW_CLIENT", None)
            self.assertEqual(_default_client(None), "generic")

    def test_search_skills_includes_real_memory_recalls(self):
        mem = [{"name": "simple-helper", "tier": "MEM", "reason": "Memory: used 3x in last 30d"}]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills_root = root / "skills"
            d = skills_root / "simple-helper"
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text("---\nname: simple-helper\ndescription: simple yagni code\n---\n", encoding="utf-8")
            vault = root / "vault"
            vault.mkdir()
            roots = [("antigravity_active", skills_root)]
            with patch("capwiki.mcp.server.VAULT", vault), patch("capwiki.core.inventory.ROOTS", roots), patch("capwiki.core.inventory.CATALOGS", []), patch("capwiki.core.wiki_index.ROOTS", roots), patch("capwiki.mcp.server.recall_memory_skills", return_value=mem):
                res = search_skills(query="simple yagni code", scope="task")
        items = res.structured_content["run"]["items"]
        self.assertEqual(items[0]["name"], "simple-helper")
        self.assertEqual(items[0]["provenance"], "MEM")
        self.assertEqual(items[0]["state"], "memory_recall")
        self.assertEqual(items[0]["canonicalId"], "skill::antigravity_active/simple-helper")
        self.assertNotIn("canonicalSource", items[0])
        self.assertIsNone(items[0]["contentSha256"])
        self.assertIn("simple-helper", res.content[0].text)

    def test_telemetry_guard(self):
        os.environ["CAPABILITY_WIKI_NO_TELEMETRY"] = "1"
        self.assertFalse(_telemetry_enabled())
        os.environ["CAPABILITY_WIKI_NO_TELEMETRY"] = "0"
        self.assertTrue(_telemetry_enabled())

    def test_cli_compact_vs_full_and_scope(self):
        if ROUTER_CLI is None or not ROUTER_CLI.is_file():
            self.skipTest("External legacy router CLI not configured")
        env = dict(os.environ, CAPABILITY_WIKI_NO_TELEMETRY="1")
        q = "write detailed implementation plan"
        p_task = subprocess.run(
            [sys.executable, "-B", str(ROUTER_CLI), "route", "--client", "antigravity", "--task", q, "--scope", "task"],
            capture_output=True, text=True, encoding="utf-8", env=env, check=True,
        )
        p_full = subprocess.run(
            [sys.executable, "-B", str(ROUTER_CLI), "route", "--client", "antigravity", "--task", q, "--full"],
            capture_output=True, text=True, encoding="utf-8", env=env, check=True,
        )
        self.assertLess(len(p_task.stdout), len(p_full.stdout))
        d_task = json.loads(p_task.stdout)
        self.assertLessEqual(len(d_task["recommendations"]), 3)
        self.assertNotIn("workflow", d_task)
        m0 = d_task["recommendations"][0]["resolution"]["matches"][0]
        self.assertNotIn("locations", m0)
        self.assertIn("description", m0)


if __name__ == "__main__":
    unittest.main()
