"""Tests for bounded workspace context inference and skill glob matching."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from capwiki.core.inventory import ensure_fresh_inventory as real_ensure_fresh_inventory
from capwiki.core.workspace_context import _SKIP_DIRS, infer_workspace_context, match_skill_globs
from capwiki.mcp import server as mcp_server
from capwiki.mcp.server import _merge_context, search_skills


class WorkspaceContextTests(unittest.TestCase):
    def test_detects_rust_makepad(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                '[package]\nname = "demo"\n[dependencies]\nmakepad-widgets = "1.0"\n',
                encoding="utf-8",
            )
            info = infer_workspace_context(root)
            self.assertEqual(info["root"], str(root))
            self.assertEqual(info["markers"], ["Cargo.toml"])
            self.assertEqual(info["stack"], ["makepad", "rust"])
            self.assertEqual(info["context_hint"], "makepad rust")
            self.assertFalse(info["truncated"])

    def test_detects_python_pyproject_and_requirements(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text(
                '[project]\ndependencies = ["fastmcp>=2.0", "pydantic>=2.0"]\n',
                encoding="utf-8",
            )
            (root / "requirements.txt").write_text("pytest>=8.0\nfastapi\n", encoding="utf-8")
            info = infer_workspace_context(root)
            self.assertEqual(info["markers"], ["pyproject.toml", "requirements.txt"])
            self.assertEqual(info["stack"], ["fastapi", "fastmcp", "pydantic", "pytest", "python"])

    def test_detects_node_react_next_and_avoids_substring_false_positives(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = {
                "name": "context-invite-app",
                "dependencies": {"react": "^19.0.0", "next": "^15.0.0"},
                "devDependencies": {"typescript": "^5.0.0", "vitest": "^3.0.0"},
            }
            (root / "package.json").write_text(json.dumps(pkg), encoding="utf-8")
            info = infer_workspace_context(root)
            self.assertEqual(
                info["stack"],
                ["javascript", "next", "node", "react", "typescript", "vitest"],
            )

            # Verify 'context' and 'invite' alone do not trigger 'next' or 'vite'.
            (root / "package.json").write_text(
                json.dumps({"name": "context-invite", "dependencies": {}}),
                encoding="utf-8",
            )
            info_clean = infer_workspace_context(root)
            self.assertEqual(info_clean["stack"], ["javascript", "node"])

    def test_detects_obsidian_docker_remotion_and_prisma(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".obsidian").mkdir()
            (root / "Dockerfile").write_text("FROM python:3.14\n", encoding="utf-8")
            (root / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
            (root / "remotion.config.ts").write_text("export default {};\n", encoding="utf-8")
            prisma_dir = root / "prisma"
            prisma_dir.mkdir()
            (prisma_dir / "schema.prisma").write_text("datasource db {}\n", encoding="utf-8")

            info = infer_workspace_context(root)
            self.assertEqual(
                info["markers"],
                [".obsidian", "Dockerfile", "docker-compose.yml", "prisma/schema.prisma", "remotion.config.ts"],
            )
            self.assertEqual(
                info["stack"],
                ["database", "docker", "obsidian", "prisma", "remotion", "video"],
            )

    def test_reads_at_most_4kb_from_large_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Token placed strictly past 4096 bytes must NOT be detected.
            payload = ("# " + ("x" * 4100) + "\nfastmcp\n")
            (root / "requirements.txt").write_text(payload, encoding="utf-8")
            info = infer_workspace_context(root)
            self.assertEqual(info["stack"], ["python"])

    def test_skips_excluded_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for skip in sorted(_SKIP_DIRS):
                d = root / skip
                d.mkdir()
                (d / "Cargo.toml").write_text('[dependencies]\nmakepad = "1"\n', encoding="utf-8")
            info = infer_workspace_context(root)
            self.assertEqual(info["markers"], [])
            self.assertEqual(info["stack"], [])
            self.assertEqual(info["context_hint"], "")
            self.assertFalse(info["truncated"])

    def test_nonexistent_and_file_paths_return_empty_gracefully(self):
        missing = Path(tempfile.gettempdir()) / "capwiki-does-not-exist-xyz-123"
        info_missing = infer_workspace_context(missing)
        self.assertEqual(
            info_missing,
            {"root": str(missing), "markers": [], "stack": [], "context_hint": "", "truncated": False},
        )
        with tempfile.TemporaryDirectory() as tmp:
            file_path = Path(tmp) / "plain.txt"
            file_path.write_text("hi", encoding="utf-8")
            info_file = infer_workspace_context(file_path)
            self.assertEqual(info_file["markers"], [])
            self.assertEqual(info_file["stack"], [])
            self.assertFalse(info_file["truncated"])

    def test_max_depth_and_max_files_bounding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            deep = root / "a" / "b" / "c"
            deep.mkdir(parents=True)
            (deep / "Cargo.toml").write_text("[package]\nname = 'deep'\n", encoding="utf-8")
            shallow_sub = root / "a"
            (shallow_sub / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")

            bounded = infer_workspace_context(root, max_depth=1)
            self.assertEqual(bounded["markers"], ["a/Dockerfile"])
            self.assertEqual(bounded["stack"], ["docker"])
            self.assertTrue(bounded["truncated"])

            wider = infer_workspace_context(root, max_depth=3)
            self.assertIn("a/b/c/Cargo.toml", wider["markers"])
            self.assertIn("rust", wider["stack"])
            self.assertFalse(wider["truncated"])

            file_capped = infer_workspace_context(root, max_depth=3, max_files=1)
            self.assertTrue(file_capped["truncated"])

    def test_match_skill_globs_and_windows_paths(self):
        paths = [
            "a.py",
            r"src\a.py",
            r"src\nested\b.py",
            "README.md",
            r"app\page.tsx",
        ]
        self.assertEqual(
            match_skill_globs(paths, [r"**\*.py"]),
            ["a.py", "src/a.py", "src/nested/b.py"],
        )
        self.assertEqual(
            match_skill_globs(paths, ["src/**/*.py"]),
            ["src/a.py", "src/nested/b.py"],
        )
        self.assertEqual(match_skill_globs(paths, []), [])
        self.assertEqual(match_skill_globs([], ["*.py"]), [])

    def test_merge_context_deduplicates_case_insensitively(self):
        self.assertEqual(_merge_context("Next.js Prisma", ""), "Next.js Prisma")
        self.assertEqual(
            _merge_context("Rust desktop", "makepad rust"),
            "Rust desktop makepad",
        )

    def test_mcp_search_skills_with_workspace_root_single_and_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            ws.mkdir()
            (ws / "Cargo.toml").write_text(
                '[package]\nname = "app"\n[dependencies]\nmakepad-widgets = "1"\n',
                encoding="utf-8",
            )

            captured_payloads: list[dict] = []
            captured_mem_ctx: list[str] = []

            def fake_route(_reg, _wiki_dir, payload, limit=3, client_catalog=None, dedup=False, wiki_index=None):
                captured_payloads.append(dict(payload))
                return {"requested": [], "recommendations": [], "diagnostics": []}

            def fake_mem(_vault, _query, limit=1, context=""):
                captured_mem_ctx.append(context)
                return []

            vault = root / "vault"
            skills_root = root / "skills"
            skills_root.mkdir()

            def fake_ensure(v, *, roots=None, catalogs=None, force=False):
                return real_ensure_fresh_inventory(v, roots=[("cold", skills_root)], catalogs=[], force=force)

            with (
                patch.dict(os.environ, {"CAPABILITY_WIKI_NO_TELEMETRY": "1", "ACW_MEMORY_MODE": "legacy"}),
                patch.object(mcp_server, "VAULT", vault),
                patch.object(mcp_server, "ensure_fresh_inventory", side_effect=fake_ensure),
                patch.object(mcp_server, "load_antigravity_catalog", return_value={"client": "antigravity", "skills": []}),
                patch.object(mcp_server, "route_structured", side_effect=fake_route),
                patch.object(mcp_server, "recall_memory_skills", side_effect=fake_mem),
            ):
                # Single mode enriches context and deduplicates existing tokens
                search_skills(query="packaging installer", context="rust ui", workspace_root=str(ws))
                self.assertEqual(captured_payloads[-1]["context"], "rust ui makepad")
                self.assertEqual(captured_mem_ctx[-1], "rust ui makepad")

                # Batch mode enriches each slot once without losing caller context
                captured_payloads.clear()
                captured_mem_ctx.clear()
                search_skills(
                    queries=[
                        {"context": "ui", "query": "button widget"},
                        {"context": "", "query": "build release"},
                    ],
                    workspace_root=str(ws),
                )
                self.assertEqual(
                    [p["context"] for p in captured_payloads],
                    ["ui makepad rust", "makepad rust"],
                )
                self.assertEqual(captured_mem_ctx, ["ui makepad rust", "makepad rust"])

                # Default workspace_root=None skips infer_workspace_context completely
                with patch("capwiki.core.workspace_context.infer_workspace_context") as mock_infer:
                    search_skills(query="packaging installer", context="plain")
                    mock_infer.assert_not_called()

    def test_mcp_search_skills_workspace_root_end_to_end_real_routing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            ws.mkdir()
            (ws / "Cargo.toml").write_text(
                '[package]\nname = "demo"\n[dependencies]\nmakepad-widgets = "1.0"\n',
                encoding="utf-8",
            )
            vault = root / "vault"
            skills_root = root / "skills"
            for name, desc in [
                (
                    "makepad-deployment",
                    "Packaging, installer, and cross-platform distribution for Makepad Rust applications.",
                ),
                (
                    "generic-packaging",
                    "General packaging and installer checklist for software releases.",
                ),
            ]:
                d = skills_root / name
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text(
                    f"---\nname: {name}\ndescription: {desc}\n---\n# {name}\n",
                    encoding="utf-8",
                )

            def fake_ensure(v, *, roots=None, catalogs=None, force=False):
                return real_ensure_fresh_inventory(v, roots=[("cold", skills_root)], catalogs=[], force=force)

            with (
                patch.dict(os.environ, {"CAPABILITY_WIKI_NO_TELEMETRY": "1"}),
                patch.object(mcp_server, "VAULT", vault),
                patch.object(mcp_server, "ensure_fresh_inventory", side_effect=fake_ensure),
                patch.object(mcp_server, "load_antigravity_catalog", return_value={"client": "antigravity", "skills": []}),
            ):
                res = search_skills(
                    query="packaging installer cross-platform distribution",
                    scope="task",
                    workspace_root=str(ws),
                )
            top_names = [it["name"] for it in res.structured_content["run"]["items"]]
            self.assertIn("makepad-deployment", top_names)


if __name__ == "__main__":
    unittest.main()
