"""Opt-in compatibility entrypoint for evaluating the Wiki alongside legacy routing."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from capwiki.core.router import VAULT


LEGACY = Path.home() / ".graphify/runtime/scripts/agent_skill_router.py"


def probe(query, client, explicit, limit):
    command = [
        sys.executable, "-B", "-m", "capwiki.core.router", "--client", client,
        "--limit", str(limit),
    ]
    for name in explicit or ():
        command.extend(("--explicit", name))
    command.extend(("--", query))
    process = subprocess.run(
        command, cwd=VAULT, capture_output=True, encoding="utf-8", timeout=10,
        check=True,
    )
    return json.loads(process.stdout)


def shadow(original, argv, explicit=None):
    if not argv:
        return original
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("mode")
    parser.add_argument("--format", default="json")
    parser.add_argument("--task")
    parser.add_argument("--client")
    parser.add_argument("--top", type=int, default=5)
    options, _ = parser.parse_known_args(argv)
    if options.mode not in {"graph", "lookup"} or options.format != "json" or not options.task:
        return original
    try:
        extra = probe(options.task, options.client, explicit, options.top)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        extra = {"status": "UNAVAILABLE", "reason": type(exc).__name__}
    return {**original, "capability_wiki": extra}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # Wrapper flags are recognized only before the original argument list.
    command = [sys.executable, "-B", str(LEGACY)]
    if not argv or argv[0] != "--wiki-shadow":
        return subprocess.call([*command, *argv])
    argv.pop(0)
    explicit = []
    while argv and argv[0].startswith("--wiki-explicit="):
        explicit.append(argv.pop(0).split("=", 1)[1])
    process = subprocess.run(
        [*command, *argv], capture_output=True,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    sys.stderr.buffer.write(process.stderr)
    if process.returncode:
        sys.stdout.buffer.write(process.stdout)
        return process.returncode
    try:
        original = json.loads(process.stdout)
    except (ValueError, UnicodeError):
        sys.stdout.buffer.write(process.stdout)
        return 0
    if isinstance(original, dict):
        enriched = shadow(original, argv, explicit or None)
        if enriched is not original:
            print(json.dumps(enriched, ensure_ascii=True, indent=2))
            return 0
    sys.stdout.buffer.write(process.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
