"""Vertex Carbon client from the original router, scoped to explicit consent."""
from __future__ import annotations

import asyncio
import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional

DEFAULT_CARBON_MODEL = "gemini-4-carbon"


DEFAULT_GCP_LOCATION = "global"


DEFAULT_JSON_SYSTEM = (
    "Rispondi sempre e solo con un oggetto JSON valido, senza testo extra e senza invocare alcun tool."
)


class CarbonUnavailableError(RuntimeError):
    """Raised when google.antigravity SDK or Vertex AI ADC is unavailable."""


def extract_json_object(raw: str) -> dict[str, Any]:
    """Extract and parse a JSON object from an LLM response, tolerating fences/prose."""
    if not raw or not isinstance(raw, str):
        raise ValueError("Empty response from Carbon model")

    cleaned = raw.strip()
    if "```" in cleaned:
        fence_match = re.search(r"```(?:json)?\s*\n(.*?)```", cleaned, flags=re.DOTALL | re.IGNORECASE)
        if fence_match:
            cleaned = fence_match.group(1).strip()

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("No JSON object found in Carbon response")

    candidate = cleaned[start : end + 1]
    try:
        data = json.loads(candidate, strict=False)
    except json.JSONDecodeError:
        # Repair unescaped Windows backslashes (e.g. C:\Users\...)
        repaired = re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", candidate)
        data = json.loads(repaired, strict=False)

    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object, got {type(data).__name__}")
    return data


async def call_carbon_text(
    prompt: str,
    *,
    system_instructions: Optional[str] = None,
    model: Optional[str] = None,
    project: Optional[str] = None,
    location: Optional[str] = None,
    timeout: float = 90.0,
    remote_consent_granted: bool = False,
) -> str:
    """Call `gemini-4-carbon` via google.antigravity.Agent on Vertex AI ADC."""
    if not remote_consent_granted or not project or not project.strip():
        raise CarbonUnavailableError("Vertex Carbon requires explicit consent and a configured project")
    try:
        from google.antigravity import Agent, LocalAgentConfig
        from google.antigravity.types import CapabilitiesConfig
    except Exception as exc:
        raise CarbonUnavailableError(
            "The google.antigravity SDK is unavailable"
        ) from exc

    eff_model = (model or DEFAULT_CARBON_MODEL).strip()
    eff_project = project.strip()
    eff_location = (location or DEFAULT_GCP_LOCATION).strip()
    eff_sys = (system_instructions or DEFAULT_JSON_SYSTEM).strip()

    try:
        cfg = LocalAgentConfig(
            model=eff_model,
            vertex=True,
            project=eff_project,
            location=eff_location,
            system_instructions=eff_sys,
            capabilities=CapabilitiesConfig(enabled_tools=[], enable_subagents=False),
        )

    except Exception as exc:
        raise CarbonUnavailableError("The configured Carbon client could not be initialized") from exc

    async def _run() -> str:
        async with Agent(cfg) as agent:
            response = await agent.chat(prompt)
            text = await response.text()
            return str(text or "").strip()

    try:
        return await asyncio.wait_for(_run(), timeout=timeout)
    except CarbonUnavailableError:
        raise
    except Exception as exc:
        raise CarbonUnavailableError("Carbon call failed") from exc


async def call_carbon_json(
    prompt: str,
    *,
    system_instructions: Optional[str] = None,
    model: Optional[str] = None,
    project: Optional[str] = None,
    location: Optional[str] = None,
    timeout: float = 90.0,
    remote_consent_granted: bool = False,
) -> dict[str, Any]:
    """Call `gemini-4-carbon` and parse the returned JSON object."""
    raw = await call_carbon_text(
        prompt,
        system_instructions=system_instructions or DEFAULT_JSON_SYSTEM,
        model=model,
        project=project,
        location=location,
        timeout=timeout,
        remote_consent_granted=remote_consent_granted,
    )
    return extract_json_object(raw)


def call_carbon_json_sync(prompt: str, **kwargs: Any) -> dict[str, Any]:
    """Synchronous wrapper around `call_carbon_json` safe inside or outside an event loop."""
    return _run_sync(call_carbon_json(prompt, **kwargs))


def _run_sync(operation):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(operation)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, operation).result()


def _build_carbon_batch_prompt(batch: list[dict[str, str]]) -> str:
    items_txt = [f"### SKILL: {it['slug']} (name: {it['name']})\n{it['excerpt']}\n" for it in batch]
    return (
        "Estrai metadati semantici (IT/EN) dal testo reale di SKILL.md. "
        "Restituisci ESCLUSIVAMENTE JSON valido con chiave `skills` mappando ogni slug a "
        "`domains`, `capabilities`, `aliases`, `actions`, `objects`, `when_to_use`, `when_not_to_use`.\n\n"
        "SKILLS:\n" + "\n".join(items_txt)
    )


def enrich_carbon_batches(items: list[dict[str, str]], **options: Any) -> dict[str, dict[str, Any]]:
    """Apply the original batches of three with at most three concurrent requests."""
    if not items or not options.get("remote_consent_granted") or not options.get("project"):
        return {}

    async def run() -> dict[str, dict[str, Any]]:
        batches = [items[i:i + 3] for i in range(0, len(items), 3)]
        semaphore = asyncio.Semaphore(3)

        async def submit(batch):
            async with semaphore:
                response = await call_carbon_json(_build_carbon_batch_prompt(batch), timeout=180.0, **options)
                nested = response.get("skills")
                return nested if isinstance(nested, dict) else response

        results = await asyncio.gather(*(submit(batch) for batch in batches), return_exceptions=True)
        merged = {}
        for batch, result in zip(batches, results):
            if isinstance(result, BaseException):
                continue
            for item in batch:
                record = result.get(item["slug"])
                if record is None and sum(other["name"] == item["name"] for other in batch) == 1:
                    record = result.get(item["name"])
                if isinstance(record, dict):
                    merged[item["slug"]] = record
        return merged

    return _run_sync(run())
