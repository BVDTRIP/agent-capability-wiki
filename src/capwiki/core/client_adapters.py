import hashlib
from pathlib import Path


SUPPORTED_CLIENTS = {"antigravity", "codex", "opencode", "claude-code", "locally-uncensored"}


def _check(record, client, include_instructions):
    path = Path(record["path"])
    result = {"client": client, "path": str(path), "enablement": record.get("enablement", "UNKNOWN")}
    if client not in SUPPORTED_CLIENTS:
        return {**result, "status": "UNKNOWN", "reason": "No observed client session"}
    try:
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != record["digest"]:
            return {**result, "status": "SOURCE_CHANGED"}
        instructions = content.decode("utf-8-sig")
    except FileNotFoundError:
        return {**result, "status": "MISSING"}
    except (OSError, UnicodeError) as exc:
        return {**result, "status": "UNREADABLE", "reason": str(exc)}
    if include_instructions:
        return {**result, "status": "INSTRUCTIONS_READ", "instructions": instructions}
    return {**result, "status": "FILE_READABLE"}


def inspect_file(record, client):
    return _check(record, client, False)


def read_instructions(record, client):
    return _check(record, client, True)
