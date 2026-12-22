"""Source rules for skills supplied by the standalone Superpowers plugin."""

from pathlib import Path

SUPERPOWERS_SKILLS = frozenset({
    "brainstorming", "diagnosing-superpowers", "dispatching-parallel-agents",
    "executing-plans", "finishing-a-development-branch", "receiving-code-review",
    "requesting-code-review", "subagent-driven-development", "superpowers-lab",
    "systematic-debugging", "test-driven-development", "using-git-worktrees",
    "using-superpowers", "verification-before-completion", "writing-plans", "writing-skills",
})


def _parts(value):
    return str(value or "").replace("\\", "/").casefold().split("/")


def excluded_path(path):
    if not path:
        return False

    def matches(value):
        parts = _parts(value)
        for i, part in enumerate(parts):
            if part == "superpowers":
                if i and parts[i - 1] == "plugins":
                    return True
                if any(parts[j:j + 3] == [".codex", "plugins", "cache"]
                       for j in (i - 3, i - 4) if j >= 0):
                    return True
        # CapWiki also inventories a standalone copy from the bundled cold catalogs.
        if len(parts) >= 3 and parts[-3:-1] in (["_cold", "writing-skills"], ["cold-skills", "writing-skills"]):
            return True
        if not SUPERPOWERS_SKILLS.intersection(parts[-2:]):
            return False
        return ("antigravity-awesome-skills" in parts
                or any(parts[i:i + 2] == ["opencode", "skills"] for i in range(len(parts) - 1)))

    return matches(path)


def excluded_link(path):
    if excluded_path(path):
        return True
    try:
        return excluded_path(Path(path).resolve())
    except (OSError, RuntimeError, ValueError):
        return False


def excluded_identifier(identifier):
    value = str(identifier or "").strip().casefold()
    if value.removeprefix("plugin::").removeprefix("plugin:").split("@", 1)[0] == "superpowers" and value.startswith("plugin:"):
        return True
    if value.startswith("skill::"):
        return "superpowers" in value.removeprefix("skill::").split("/")[:-1]
    namespace, sep, _ = value.partition(":")
    if sep:
        return namespace.split("@", 1)[0].split("/")[-1] == "superpowers"
    return False


def excluded_record(record):
    return (
        str(record.get("plugin") or "").casefold() == "superpowers"
        or excluded_identifier(record.get("canonical_id"))
        or any(excluded_path(record.get(key)) for key in ("path", "source_path", "resolved_path"))
    )


def excluded_legacy_feedback(identifier):
    value = str(identifier or "").strip().casefold()
    return excluded_identifier(value) or value in SUPERPOWERS_SKILLS
