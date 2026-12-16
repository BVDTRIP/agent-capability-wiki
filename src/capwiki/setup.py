"""Consent-first onboarding using the existing engine and integration manager."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
from typing import Literal

from capwiki.adapters.registry import ALL_ADAPTERS, detect_all_runtimes
from capwiki.config.paths import InstancePaths
from capwiki.config.settings import CapWikiConfig
from capwiki.core.engine import CapWikiEngine
from capwiki.integrations.manager import IntegrationManager, resolve_mcp_command
from capwiki.integrations.hooks import Mode, SUPPORTED_ASSIST
from capwiki.obsidian.vault import init_obsidian_vault


def initial_config(paths: InstancePaths, home: Path) -> CapWikiConfig:
    cfg = CapWikiConfig.load(paths.config_file)
    if not paths.config_file.exists():
        cfg.sources = [source for adapter in ALL_ADAPTERS for source in adapter.discover_sources(home)]
        cfg.semantic.provider = "local_hash"
    return cfg


def initialize_instance(paths: InstancePaths, home: Path, cfg: CapWikiConfig, *,
                        save_existing: bool = True) -> dict:
    paths.ensure_dirs()
    init_obsidian_vault(paths)
    if save_existing or not paths.config_file.exists():
        cfg.save(paths.config_file)
    return CapWikiEngine(paths, config=cfg).scan_and_sync(home=home)


@dataclass(frozen=True)
class SetupPlan:
    instance: str
    home: str
    detected_clients: tuple[str, ...]
    selected_clients: tuple[str, ...]
    mode: Mode
    sources: tuple[dict, ...]
    exclusions: tuple[str, ...]
    integration_previews: dict
    existing_config_digest: str | None
    plan_digest: str


@dataclass(frozen=True)
class SetupResult:
    status: Literal["configured", "needs_input", "partial", "conflict", "error"]
    client_results: dict
    scan_summary: dict
    next_actions: tuple[str, ...]


def _config_digest(paths: InstancePaths) -> str | None:
    try:
        return hashlib.sha256(paths.config_file.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def _build_setup(paths: InstancePaths, *, home: Path, clients: tuple[str, ...], mode: Mode = "manual") -> tuple[SetupPlan, CapWikiConfig]:
    if mode not in {"manual", "assist"}:
        raise ValueError("Invalid discovery mode")
    home = home.resolve()
    before = _config_digest(paths)
    cfg = initial_config(paths, home)
    detected = tuple(rt.name for rt in detect_all_runtimes(home))
    clients = tuple(dict.fromkeys(clients))
    manager = IntegrationManager(paths.backups_dir)
    previews = {}
    for runtime in clients:
        if runtime not in detected:
            previews[runtime] = {"status": "not_detected"}
            continue
        try:
            preview = manager.install(runtime, home=home, command=resolve_mcp_command(),
                                      env={"CAPWIKI_INSTANCE": str(paths.root)}, dry_run=True,
                                      mode=mode if runtime in SUPPORTED_ASSIST else "manual")
            previews[runtime] = {"status": "preview", **preview}
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            previews[runtime] = {"status": "conflict", "error_type": type(exc).__name__}
    if _config_digest(paths) != before:
        raise RuntimeError("Instance configuration changed during preview")
    data = dict(instance=str(paths.root), home=str(home), detected_clients=detected,
                selected_clients=clients, mode=mode, sources=tuple(src.model_dump() for src in cfg.sources),
                exclusions=tuple(cfg.exclusions), integration_previews=previews,
                existing_config_digest=before)
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest()
    return SetupPlan(**data, plan_digest=digest), cfg


def plan_setup(paths: InstancePaths, *, home: Path, clients: tuple[str, ...], mode: Mode = "manual") -> SetupPlan:
    plan, _ = _build_setup(paths, home=home, clients=clients, mode=mode)
    return plan


def apply_setup(plan: SetupPlan, *, approve_sources: bool,
                mode: Mode | None = None) -> SetupResult:
    if not approve_sources:
        return SetupResult("needs_input", {}, {}, ("Review and approve the source and integration preview.",))
    if mode is not None and mode != plan.mode:
        return SetupResult("needs_input", {}, {}, ("Discovery mode changed; review a new plan.",))
    paths = InstancePaths.resolve(plan.instance)
    home = Path(plan.home)
    try:
        current, cfg = _build_setup(paths, home=home, clients=plan.selected_clients, mode=plan.mode)
        if current.plan_digest != plan.plan_digest:
            return SetupResult("conflict", {}, {}, ("Configuration changed; review a new plan.",))
        if any(p["status"] != "preview" for p in current.integration_previews.values()):
            return SetupResult("conflict", current.integration_previews, {},
                               ("Resolve the integration conflict or choose another client.",))
        if _config_digest(paths) != current.existing_config_digest:
            return SetupResult("conflict", {}, {}, ("Instance configuration changed; review a new plan.",))
        summary = initialize_instance(paths, home, cfg, save_existing=False)
    except (OSError, ValueError, RuntimeError) as exc:
        return SetupResult("error", {}, {}, (f"Initialization failed ({type(exc).__name__}); run doctor.",))
    if not summary["scan_complete"]:
        return SetupResult("partial", {}, summary, ("Inspect scan errors and run capwiki sync before integration.",))
    results = {}
    manager = IntegrationManager(paths.backups_dir)
    for runtime in current.selected_clients:
        try:
            command = resolve_mcp_command()
            env = {"CAPWIKI_INSTANCE": str(paths.root)}
            effective_mode = current.mode if runtime in SUPPORTED_ASSIST else "manual"
            preview = manager.install(runtime, home=home, command=command, env=env, dry_run=True, mode=effective_mode)
            if preview.get("preview_fingerprint") != current.integration_previews[runtime].get("preview_fingerprint"):
                results[runtime] = {"status": "conflict"}
                continue
            result = manager.install(runtime, home=home, command=command, env=env, dry_run=False, mode=effective_mode)
            results[runtime] = {"status": "configured" if result.get("applied") else "error", **result}
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            results[runtime] = {"status": "error", "error_type": type(exc).__name__}
    actions = ["Run capwiki doctor."]
    if results:
        actions.append("Reload the selected client, review native hook trust, then verify the MCP tool inventory.")
    else:
        actions.append("No client integrated; run capwiki setup again to select a detected agent.")
    if not summary["skills_indexed"]:
        actions.append("No skills indexed. Add authorized skills or use the isolated public beta fixture.")
    status = "partial" if any(r["status"] != "configured" for r in results.values()) else "configured"
    return SetupResult(status, results, summary, tuple(actions))


def run_setup_cli(paths: InstancePaths, args) -> int:
    import sys

    home = Path(args.home) if args.home else Path.home()
    clients = tuple(args.client or ())
    interactive = not args.plan and not args.apply and not args.as_json and sys.stdin.isatty()
    if interactive and not args.client:
        detected = [rt.name for rt in detect_all_runtimes(home.resolve())]
        print("Detected agents: " + (", ".join(detected) or "(none)"))
        selected = input("Select agents (comma-separated), or press Enter for standalone setup: ").strip()
        clients = tuple(name.strip() for name in selected.split(",") if name.strip())
    try:
        plan = plan_setup(paths, home=home, clients=clients, mode=args.mode)
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({"status": "error", "error_type": type(exc).__name__}))
        return 1
    if not args.as_json:
        print(json.dumps(asdict(plan), indent=2))
    if args.plan or not (args.apply or interactive):
        if args.as_json:
            print(json.dumps(asdict(plan), indent=2))
        return 0
    approved = args.accept_detected_sources
    if interactive:
        approved = input("Apply this source and integration plan? [y/N] ").strip().lower() in {"y", "yes"}
    if args.expect_plan and args.expect_plan != plan.plan_digest:
        result = SetupResult("conflict", {}, {}, ("Preview changed; obtain a new plan.",))
    else:
        result = apply_setup(plan, approve_sources=approved, mode=args.mode)
    payload = asdict(result)
    if args.as_json:
        payload["plan"] = asdict(plan)
    print(json.dumps(payload, indent=2))
    return 0 if result.status == "configured" else 1
