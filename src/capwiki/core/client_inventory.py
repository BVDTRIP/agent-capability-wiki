"""Read only the client configuration fields used as evidence by the router."""
import json
import shutil
import tomllib
from pathlib import Path
from capwiki.core.source_policy_superpowers import excluded_identifier

DEFAULT_CLI_NAMES = ("codex", "opencode", "agy", "obsidian", "git", "python", "uv", "node", "fastsh")


def _project(table):
    if not isinstance(table, dict):
        return {}
    result = {}
    for name, config in table.items():
        if isinstance(config, dict):
            enabled = config.get("enabled")
            result[name] = (
                "ENABLED" if enabled is True else "DISABLED" if enabled is False else "CONFIGURED"
            )
    return result


def _scan_cli(cli_names=DEFAULT_CLI_NAMES):
    return {name: "INSTALLED" for name in cli_names if shutil.which(name)}


def _scan_named_files(dirs, suffix=".md"):
    found = {}
    for directory in dirs or ():
        path = Path(directory)
        if not path.is_dir():
            continue
        for item in sorted(path.glob(f"*{suffix}")):
            if item.is_file():
                found[item.stem] = "INSTALLED"
    return found


def _scan_manifests(plugins_dir):
    found = {}
    if plugins_dir is None:
        return found
    base = Path(plugins_dir)
    if not base.is_dir():
        return found
    for manifest_name in ("plugin.json", ".claude-plugin/plugin.json"):
        for item in sorted(base.glob(f"*/{manifest_name}")):
            if item.is_file():
                found[item.parents[len(Path(manifest_name).parts) - 1].name] = "INSTALLED"
    return found


def load_codex_catalog(path, cli_names=DEFAULT_CLI_NAMES):
    catalog = {
        "status": "UNKNOWN",
        "client": "codex",
        "plugins": {},
        "mcp_servers": {},
        "cli": _scan_cli(cli_names),
        "agents": {},
        "workflows": {},
        "manifests": {},
    }
    try:
        with Path(path).open("rb") as file:
            config = tomllib.load(file)
    except FileNotFoundError:
        return {**catalog, "status": "MISSING"}
    except (OSError, ValueError):
        return {**catalog, "status": "UNREADABLE"}
    return {
        **catalog,
        "status": "CONFIGURED",
        "plugins": _project(config.get("plugins")),
        "mcp_servers": _project(config.get("mcp_servers")),
    }


def load_antigravity_catalog(
    mcp_config_path=None,
    plugins_dir=None,
    agents_dirs=None,
    workflows_dirs=None,
    cli_names=DEFAULT_CLI_NAMES,
):
    home = Path.home()
    if mcp_config_path is not None:
        mcp_path = Path(mcp_config_path)
    else:
        primary = home / ".gemini/config/mcp_config.json"
        mcp_path = primary if primary.is_file() else home / ".gemini/antigravity/mcp_config.json"
    p_dir = Path(plugins_dir) if plugins_dir is not None else home / ".gemini/config/plugins"
    a_dirs = agents_dirs if agents_dirs is not None else [home / ".gemini/config/agents"]
    w_dirs = workflows_dirs if workflows_dirs is not None else [home / ".gemini/antigravity/global_workflows"]

    mcp_servers = {}
    status = "MISSING"
    if mcp_path.is_file():
        try:
            raw = json.loads(mcp_path.read_text(encoding="utf-8-sig"))
            servers = raw.get("mcpServers", {}) if isinstance(raw, dict) else {}
            if isinstance(servers, dict):
                for name, cfg in servers.items():
                    if isinstance(cfg, dict):
                        disabled = cfg.get("disabled")
                        mcp_servers[name] = "DISABLED" if disabled is True else "CONFIGURED"
            status = "CONFIGURED"
        except (OSError, ValueError):
            status = "UNREADABLE"

    manifests = _scan_manifests(p_dir)
    agents = _scan_named_files(a_dirs, ".md")
    workflows = _scan_named_files(w_dirs, ".md")
    cli = _scan_cli(cli_names)
    if status == "MISSING" and (manifests or agents or workflows or cli):
        status = "CONFIGURED"

    return {
        "status": status,
        "client": "antigravity",
        "plugins": {k: "INSTALLED" for k in manifests},
        "mcp_servers": mcp_servers,
        "cli": cli,
        "agents": agents,
        "workflows": workflows,
        "manifests": manifests,
    }


def _extract_mcp_servers_from_json(raw: dict, keys=("mcp", "mcpServers")) -> dict[str, str]:
    mcp_servers: dict[str, str] = {}
    for key in keys:
        servers = raw.get(key)
        if not isinstance(servers, dict):
            continue
        for name, cfg in servers.items():
            if not isinstance(cfg, dict):
                continue
            enabled = cfg.get("enabled")
            disabled = cfg.get("disabled")
            if enabled is False or disabled is True:
                mcp_servers[name] = "DISABLED"
            elif enabled is True:
                mcp_servers[name] = "ENABLED"
            else:
                mcp_servers[name] = "CONFIGURED"
    return mcp_servers


def load_opencode_catalog(config_dir=None, cli_names=DEFAULT_CLI_NAMES):
    base = Path(config_dir) if config_dir is not None else Path.home() / ".config/opencode"
    mcp_servers: dict[str, str] = {}
    status = "MISSING"
    parsed_any_config = False
    unreadable_config = False

    for cfg_name in ("opencode.json", "config.json"):
        cfg_path = base / cfg_name
        if not cfg_path.is_file():
            continue
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                unreadable_config = True
                continue
            mcp_servers.update(_extract_mcp_servers_from_json(raw))
            parsed_any_config = True
        except (OSError, ValueError):
            unreadable_config = True

    manifests = _scan_manifests(base / "plugins")
    agents = _scan_named_files([base / "agents"], ".md")
    workflows = _scan_named_files([base / "commands", base / "workflows"], ".md")
    cli = _scan_cli(cli_names)

    if parsed_any_config:
        status = "CONFIGURED"
    elif unreadable_config:
        status = "UNREADABLE"
    elif manifests or agents or workflows:
        status = "CONFIGURED"
    elif base.is_dir() and cli:
        status = "CONFIGURED"

    return {
        "status": status,
        "client": "opencode",
        "plugins": {k: "INSTALLED" for k in manifests},
        "mcp_servers": mcp_servers,
        "cli": cli,
        "agents": agents,
        "workflows": workflows,
        "manifests": manifests,
    }


def load_claude_code_catalog(config_dir=None, cli_names=DEFAULT_CLI_NAMES):
    base = Path(config_dir) if config_dir is not None else Path.home() / ".claude"
    mcp_servers: dict[str, str] = {}
    plugins: dict[str, str] = {}
    status = "MISSING"
    parsed_any_config = False
    unreadable_config = False

    for cfg_name in ("settings.json", ".mcp.json"):
        cfg_path = base / cfg_name
        if not cfg_path.is_file():
            continue
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                unreadable_config = True
                continue
            mcp_servers.update(_extract_mcp_servers_from_json(raw, keys=("mcpServers",)))
            enabled_plugins = raw.get("enabledPlugins")
            if isinstance(enabled_plugins, dict):
                for name, flag in enabled_plugins.items():
                    if isinstance(flag, bool):
                        plugins[name] = "ENABLED" if flag else "DISABLED"
            parsed_any_config = True
        except (OSError, ValueError):
            unreadable_config = True

    manifests = _scan_manifests(base / "plugins")
    for k in manifests:
        plugins.setdefault(k, "INSTALLED")
    agents = _scan_named_files([base / "agents"], ".md")
    workflows = _scan_named_files([base / "commands"], ".md")
    cli = _scan_cli(cli_names)

    if parsed_any_config:
        status = "CONFIGURED"
    elif unreadable_config:
        status = "UNREADABLE"
    elif manifests or agents or workflows:
        status = "CONFIGURED"
    elif base.is_dir() and cli:
        status = "CONFIGURED"

    return {
        "status": status,
        "client": "claude-code",
        "plugins": plugins,
        "mcp_servers": mcp_servers,
        "cli": cli,
        "agents": agents,
        "workflows": workflows,
        "manifests": manifests,
    }


def plugin_enablement(catalog, plugin, marketplace):
    if not plugin or not marketplace:
        return "UNKNOWN"
    return catalog["plugins"].get(f"{plugin}@{marketplace}", "UNKNOWN")


def codex_skill_enablement(catalog, record, cache):
    path = Path(record["path"])
    try:
        marketplace, plugin, version, directory, *_ = path.relative_to(cache).parts
    except ValueError:
        return "UNKNOWN"
    if (plugin, version, directory) != (record.get("plugin"), record.get("version"), "skills"):
        return "UNKNOWN"
    return plugin_enablement(catalog, plugin, marketplace)


RESOURCE_TABLES = {
    "plugin": "plugins",
    "mcp": "mcp_servers",
    "cli": "cli",
    "agent": "agents",
    "workflow": "workflows",
    "manifest": "manifests",
}


def resource_kind(request):
    prefix, separator, identifier = request.partition(":")
    if separator and identifier and prefix.casefold() in RESOURCE_TABLES:
        return prefix.casefold()
    return None


def resolve_resource(request, catalog):
    kind = resource_kind(request)
    if kind is None:
        return None
    result = {"requested": request, "kind": kind, "matches": [], "status": "UNKNOWN"}
    if excluded_identifier(request):
        return {**result, "status": "NOT_FOUND"}
    if catalog is None or catalog["status"] != "CONFIGURED":
        return result
    table_name = RESOURCE_TABLES[kind]
    table = catalog.get(table_name, {})
    identifier = request.split(":", 1)[1]
    evidence = f"{catalog.get('client', 'codex')}_config" if kind in ("plugin", "mcp") else f"{kind}_inventory"
    matches = [
        {
            "identifier": key,
            "enablement": enablement,
            "activation": "NOT_VERIFIED",
            "evidence": evidence,
        }
        for key, enablement in sorted(table.items())
        if key.casefold() == identifier.casefold()
        or (kind == "plugin" and "@" not in identifier and key.split("@", 1)[0].casefold() == identifier.casefold())
    ]
    result["status"] = "NOT_FOUND" if not matches else "FOUND" if len(matches) == 1 else "AMBIGUOUS"
    result["matches"] = matches
    return result
