import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from capwiki.mcp import server as mcp_server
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

    def test_read_skill_logs_loaded_bytes_and_emits_security_fields(self):
        import hashlib

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            vault.mkdir()
            skill_dir = root / "demo-load"
            skill_dir.mkdir()
            skill_file = skill_dir / "SKILL.md"
            raw = b"---\nname: demo-load\ndescription: demo loader\n---\n# Demo\nSafe instructions.\n"
            skill_file.write_bytes(raw)
            digest = hashlib.sha256(raw).hexdigest()
            verified_match = {"name": "demo-load", "source": "cold", "path": str(skill_file), "digest": digest}
            with (
                patch.object(mcp_server, "VAULT", vault),
                patch.object(mcp_server, "_resolve_skill_entry", return_value=(verified_match, "skill::cold/demo-load", None)),
                patch.object(mcp_server, "_safe_log_usage") as mock_log,
            ):
                res = read_skill("demo-load")
            self.assertFalse(res.is_error)
            sc = res.structured_content
            self.assertEqual(sc["event"], "skill_loaded")
            self.assertEqual(sc["skill"], "demo-load")
            self.assertEqual(sc["canonicalId"], "skill::cold/demo-load")
            self.assertEqual(sc["bytes"], len(raw))
            self.assertFalse(sc["truncated"])
            self.assertEqual(sc["trustLevel"], "external_untrusted")
            self.assertEqual(sc["securityWarnings"], [])
            mock_log.assert_called_once_with(
                "demo-load",
                "loaded",
                tier="cold",
                task="read_skill:demo-load",
                bytes_read=len(raw),
            )

    def test_search_skills_exposes_bounded_sanitized_related_and_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            vault.mkdir()
            skills_root = root / "skills"
            alpha = skills_root / "alpha-skill"
            alpha.mkdir(parents=True)
            (alpha / "SKILL.md").write_text("---\nname: alpha-skill\ndescription: alpha widget tool\n---\nAlpha body\n", encoding="utf-8")

            fake_raw = {
                "requested": [{"requested": "alpha-skill", "status": "FOUND", "matches": [{"name": "alpha-skill", "canonical_id": "skill::cold/alpha-skill", "source": "cold", "description": "alpha widget tool"}]}],
                "recommendations": [{"name": "alpha-skill", "canonical_id": "skill::cold/alpha-skill", "score": -10.0}],
                "workflow_candidates": [
                    {"source": "skill::cold/alpha-skill", "target": "skill::cold/alpha-skill", "name": "alpha-skill", "wiki_page": "/abs/path/wiki/entities/a.md"},
                    {"source": "skill::cold/alpha-skill", "target": "skill::cold/n1", "name": "neighbor-one", "wiki_page": "/abs/path/wiki/entities/n1.md"},
                    {"source": "skill::cold/alpha-skill", "target": "skill::cold/n1", "name": "neighbor-one", "wiki_page": "/abs/path/wiki/entities/n1.md"},
                    {"source": "skill::cold/alpha-skill", "target": "skill::cold/blocked", "name": "blocked-skill", "wiki_page": "wiki/entities/b.md"},
                    {"source": "skill::cold/alpha-skill", "target": "skill::cold/unverified", "name": "unverified-skill", "wiki_page": "u.md", "status": "NOT_FOUND"},
                    {"source": "skill::cold/alpha-skill", "target": "skill::cold/n2", "name": "neighbor-two", "wiki_page": str(root / "n2.md")},
                    {"source": "skill::cold/alpha-skill", "target": "skill::cold/n3", "name": "neighbor-three", "wiki_page": "n3.md"},
                    {"source": "skill::cold/alpha-skill", "target": "skill::cold/n4", "name": "neighbor-four", "wiki_page": "n4.md"},
                ],
                "excluded": [],
                "diagnostics": [],
            }
            roots = [("cold", skills_root)]
            with (
                patch.object(mcp_server, "VAULT", vault),
                patch("capwiki.core.inventory.ROOTS", roots),
                patch("capwiki.core.inventory.CATALOGS", []),
                patch("capwiki.core.wiki_index.ROOTS", roots),
                patch.object(mcp_server, "route_structured", return_value=fake_raw),
                patch.object(mcp_server, "recall_memory_skills", return_value=[]),
            ):
                res = search_skills(query="alpha widget", scope="task", excluded=["blocked-skill"])
                run = res.structured_content["run"]
                self.assertIn("budget", run)
                self.assertEqual(
                    run["related"],
                    [
                        {"name": "neighbor-one", "canonicalId": "skill::cold/n1", "sourceCanonicalId": "skill::cold/alpha-skill", "wikiPage": "wiki/entities/n1.md"},
                        {"name": "neighbor-two", "canonicalId": "skill::cold/n2", "sourceCanonicalId": "skill::cold/alpha-skill", "wikiPage": "n2.md"},
                        {"name": "neighbor-three", "canonicalId": "skill::cold/n3", "sourceCanonicalId": "skill::cold/alpha-skill", "wikiPage": "n3.md"},
                    ],
                )
                with patch.object(mcp_server, "route_structured", return_value={**fake_raw, "workflow_candidates": []}):
                    res_empty = search_skills(query="alpha widget", scope="task")
                self.assertNotIn("related", res_empty.structured_content["run"])

    def test_search_skills_forwards_workspace_root_hints(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = root / "vault"
            vault.mkdir()
            ws = root / "ws"
            ws.mkdir()
            (ws / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
            with (
                patch.object(mcp_server, "VAULT", vault),
                patch.object(mcp_server, "_search_activity", return_value=({"excluded": [], "workflow_candidates": []}, {"items": [], "state": "empty", "workflow": None, "diagnostics": []})) as mock_search,
            ):
                search_skills(query="pytest unit tests", context="FastAPI", workspace_root=str(ws))
            called_ctx = mock_search.call_args.args[1]
            self.assertIn("FastAPI", called_ctx)


if __name__ == "__main__":
    unittest.main()
