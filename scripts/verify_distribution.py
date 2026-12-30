"""Verify the shipped wheel, then install and exercise it outside the checkout."""
from __future__ import annotations

import argparse
import asyncio
import configparser
import hashlib
import json
import os
from email.parser import BytesParser
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile


BUNDLE = "capwiki/assets/ui/index.html"
REQUIRED_ASSETS = (
    BUNDLE,
    "capwiki/assets/skills/capwiki-router/SKILL.md",
    "capwiki/assets/llm-wiki/skills/llm-wiki/SKILL.md",
    "capwiki/core/workflows.json",
)
ENTRYPOINTS = {
    "capwiki": "capwiki.cli.main:main",
    "capwiki-mcp": "capwiki.mcp.server:main",
}
APP_URI = "ui://capability-wiki/app.html"
QUERY = "accessibility keyboard navigation aria"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def validate_wheel(wheel: Path, expected_bundle: bytes) -> dict:
    """Check independent packaging invariants before executing the artifact."""
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        require(len(names) == len(set(names)), "duplicate wheel members")
        for asset in REQUIRED_ASSETS:
            require(asset in names, f"missing runtime asset: {asset}")
            require(bool(archive.read(asset)), f"empty runtime asset: {asset}")
        require(bool(expected_bundle), "empty expected bundle")
        require(archive.read(BUNDLE) == expected_bundle, "packaged UI bundle differs from build")
        metadata = [n for n in names if n.endswith(".dist-info/METADATA")]
        require(len(metadata) == 1, "missing or ambiguous distribution metadata")
        message = BytesParser().parsebytes(archive.read(metadata[0]))
        require(message.get("Name") == "capwiki", "unexpected package name")
        require(bool(message.get("Version")), "missing package version")
        entry = metadata[0].removesuffix("METADATA") + "entry_points.txt"
        require(entry in names, "missing console entrypoints")
        config = configparser.ConfigParser(interpolation=None)
        config.read_string(archive.read(entry).decode("utf-8"))
        require(config.has_section("console_scripts"), "missing console entrypoints")
        for name, target in ENTRYPOINTS.items():
            require(config["console_scripts"].get(name) == target, f"invalid entrypoint: {name}")
    return {"version": message["Version"], "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest()}


def run(args: list[str], cwd: Path, env: dict[str, str], *, timeout: int = 120) -> str:
    proc = subprocess.run(args, cwd=cwd, env=env, check=False, text=True,
                          encoding="utf-8", capture_output=True, timeout=timeout)
    if proc.returncode:
        print(proc.stdout, file=sys.stderr)
        print(proc.stderr, file=sys.stderr)
        proc.check_returncode()
    return proc.stdout


async def probe_stdio(executable: Path, cwd: Path, env: dict[str, str], bundle: bytes) -> None:
    import anyio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=str(executable), args=[], cwd=cwd, env=env)
    with anyio.fail_after(60):
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                tools = await session.list_tools()
                advertised = {tool.name: tool for tool in tools.tools}
                expected_tool_hints = {
                    "search_skills": {
                        "readOnlyHint": True,
                        "destructiveHint": False,
                        "idempotentHint": True,
                        "openWorldHint": False,
                    },
                    "read_skill": {
                        "readOnlyHint": True,
                        "destructiveHint": False,
                        "idempotentHint": True,
                        "openWorldHint": False,
                    },
                    "read_skill_resource": {
                        "readOnlyHint": True,
                        "destructiveHint": False,
                        "idempotentHint": True,
                        "openWorldHint": False,
                    },
                    "record_skill_feedback": {
                        "readOnlyHint": False,
                        "destructiveHint": False,
                        "idempotentHint": False,
                        "openWorldHint": False,
                    },
                }
                for name, expected_hints in expected_tool_hints.items():
                    require(name in advertised, f"missing MCP tool: {name}")
                    annotations = advertised[name].annotations
                    require(annotations is not None, f"missing MCP tool annotations: {name}")
                    hints = annotations.model_dump(by_alias=True, exclude_none=True)
                    require(all(hints.get(key) is expected for key, expected in expected_hints.items()),
                            f"unexpected MCP tool annotations for {name}: {hints}")
                found = (await session.call_tool("search_skills", {
                    "query": QUERY, "client": "codex", "scope": "task",
                })).model_dump(by_alias=True)
                require(not found.get("isError"), "MCP search failed")
                items = found["structuredContent"]["run"]["items"]
                require(bool(items) and items[0]["name"] == "aria-audit", "unexpected MCP ranking")
                cid = items[0]["canonicalId"]
                require(bool(cid), "missing canonical identity")
                read = (await session.call_tool("read_skill", {
                    "identifier": cid, "client": "codex",
                })).model_dump(by_alias=True)
                require(not read.get("isError"), "MCP canonical read failed")
                require(any("Check tab order and visible focus" in part.get("text", "")
                            for part in read["content"]), "wrong skill body")
                resource = await session.read_resource(APP_URI)
                expected = bundle.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
                require(len(resource.contents) == 1 and getattr(resource.contents[0], "text", None) == expected,
                        "MCP resource differs from packaged UI")


def smoke(wheel: Path, bundle: bytes, constraints: Path, fixture: Path) -> dict:
    uv = shutil.which("uv")
    require(uv is not None, "uv is required for distribution smoke")
    with tempfile.TemporaryDirectory(prefix="capwiki distribution ") as temporary:
        # macOS temp paths may start under /var, an alias of /private/var.
        # Authorize the real synthetic root; never weaken source policy.
        root = Path(temporary).resolve()
        home, instance, bin_dir, tool_dir = (root / name for name in
                                             ("home", "instance", "tool bin", "tools"))
        shutil.copytree(fixture, home)
        env = dict(os.environ)
        for key in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT",
                    "CAPWIKI_INSTANCE", "ACW_CLIENT"):
            env.pop(key, None)
        env.update(UV_TOOL_DIR=str(tool_dir), UV_TOOL_BIN_DIR=str(bin_dir))
        # A separate tool environment; the checkout is not the package under test.
        run([uv, "tool", "install", "--no-config", "--python", sys.executable,
             "--constraints", str(constraints), str(wheel)], root, env, timeout=300)
        suffix = ".exe" if os.name == "nt" else ""
        cli, mcp_exe = (bin_dir / (name + suffix) for name in ENTRYPOINTS)
        require(cli.is_file() and mcp_exe.is_file(), "installed console entrypoints missing")
        env.update(HOME=str(home), USERPROFILE=str(home), XDG_DATA_HOME=str(home / "data"),
                   XDG_CONFIG_HOME=str(home / "config"), APPDATA=str(home / "appdata"),
                   LOCALAPPDATA=str(home / "localappdata"), CAPWIKI_INSTANCE=str(instance),
                   CAPABILITY_WIKI_NO_TELEMETRY="1", PYTHONNOUSERSITE="1", PYTHONPATH="",
                   PYTHONIOENCODING="utf-8")
        env["PATH"] = (str(Path(os.environ["SystemRoot"]) / "System32") if os.name == "nt"
                       else "/usr/bin:/bin")
        command = [str(cli), "--instance", str(instance)]
        run(command + ["init", "--yes", "--home", str(home)], root, env)
        for query, name in [(QUERY, "aria-audit"), ("PostgreSQL query plans indexes", "postgres-index-review")]:
            result = json.loads(run(command + ["search", query, "--client", "codex", "--json"], root, env))
            require(bool(result["items"]) and result["items"][0]["name"] == name, "unexpected CLI ranking")
        asyncio.run(probe_stdio(mcp_exe, root, env, bundle))
        return {"uv_tool_install": "pass", "isolated_cli_search": "pass",
                "mcp_stdio_search_read": "pass", "mcp_ui_resource": "pass"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--constraints", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    args = parser.parse_args()
    wheels = list(args.dist.resolve().glob("capwiki-*.whl"))
    require(len(wheels) == 1, "expected exactly one CapWiki wheel")
    bundle = args.bundle.read_bytes()
    result = validate_wheel(wheels[0], bundle)
    result.update(smoke(wheels[0], bundle, args.constraints.resolve(), args.fixture.resolve()))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
