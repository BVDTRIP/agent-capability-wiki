"""Bounded local MCP activation probe; never execute commands read from host config."""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

from capwiki.config.paths import InstancePaths
from capwiki.integrations.manager import IntegrationManager, resolve_mcp_command

APP_URI = "ui://capability-wiki/app.html"
REQUIRED_TOOLS = {"search_skills", "read_skill", "read_skill_resource", "record_skill_feedback"}


@dataclass(frozen=True)
class ActivationReport:
    runtime: str
    status: str
    reason: str
    checked_at: str
    package_version: str
    command: tuple[str, ...] = ()
    host_activation: str = "unverified"
    hook_configured: bool = False
    tools: tuple[str, ...] = ()
    ui_resource_verified: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


async def _probe(command: list[str], runtime: str, paths: InstancePaths, timeout_s: float) -> tuple[str, ...]:
    import anyio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    bundle = Path(__file__).resolve().parents[1] / "assets/ui/index.html"
    expected = bundle.read_text(encoding="utf-8")
    if not expected.strip():
        raise ValueError("empty packaged UI")
    params = StdioServerParameters(
        command=command[0], args=command[1:],
        cwd=paths.root,
        env={"CAPWIKI_INSTANCE": str(paths.root), "ACW_CLIENT": runtime,
             "CAPABILITY_WIKI_NO_TELEMETRY": "1", "PYTHONNOUSERSITE": "1", "PYTHONPATH": ""},
    )
    with anyio.fail_after(timeout_s):
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                if not REQUIRED_TOOLS <= names:
                    raise ValueError("missing MCP tools")
                resource = await session.read_resource(APP_URI)
                if len(resource.contents) != 1 or getattr(resource.contents[0], "text", None) != expected:
                    raise ValueError("MCP UI resource differs from installed bundle")
                return tuple(sorted(names))


def verify_integration(paths: InstancePaths, *, runtime: str, home: Path,
                       timeout_s: float = 10.0) -> ActivationReport:
    if not 0 < timeout_s <= 60:
        raise ValueError("timeout must be between 0 and 60 seconds")
    common = {"runtime": runtime, "checked_at": datetime.now(timezone.utc).isoformat(),
              "package_version": version("capwiki")}
    try:
        command = resolve_mcp_command()
        inspected = IntegrationManager(paths.backups_dir).inspect_launch(
            runtime, home=home, command=command, env={"CAPWIKI_INSTANCE": str(paths.root)})
    except KeyError:
        return ActivationReport(**common, status="unsupported", reason="unknown_runtime")
    except (FileExistsError, ValueError):
        return ActivationReport(**common, status="conflict", reason="ownership_or_config_conflict")
    except (OSError, RuntimeError) as exc:
        return ActivationReport(**common, status="error", reason=type(exc).__name__)
    common.update(command=tuple(command), hook_configured=inspected.get("hook_configured", False))
    if inspected.get("reason") != "owned_launch_matches":
        return ActivationReport(**common, status=inspected["status"],
                                reason=inspected.get("reason", "no_managed_integration"))
    try:
        # Metadata only: no user inventory reads, search, or synthetic feedback.
        tools = asyncio.run(_probe(command, runtime, paths, timeout_s))
    except Exception as exc:
        return ActivationReport(**common, status="error", reason=f"stdio_probe_failed:{type(exc).__name__}")
    return ActivationReport(**common, status="mcp_verified", reason="local_stdio_and_resource_verified",
                            tools=tools, ui_resource_verified=True)
