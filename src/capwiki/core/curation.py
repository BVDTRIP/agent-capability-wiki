import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from datetime import datetime, timezone

from capwiki.core.retrieval import knowledge


def sha(data):
    return hashlib.sha256(data).hexdigest()


def apply_summary(registry, vault, capability, expected, summary, evidence):
    summary, evidence = summary.strip(), evidence.strip()
    if not summary or not evidence or any(c in summary + evidence for c in "\r\n"):
        raise ValueError("provide a single-line reviewed summary and evidence")
    directory = vault / "wiki/entities/capabilities"
    documents, _ = knowledge(registry, directory)
    matches = [
        Path(page) for record, _, page, _ in documents.values()
        if record["name"] == capability or any(
            x["variant_id"] == record["variant_id"]
            for x in registry.resolve([capability])[0]["matches"]
        )
    ]
    if len(matches) != 1:
        raise ValueError("capability must identify one validated page")
    path = matches[0]
    if path.resolve().parent != directory.resolve() or path.is_symlink():
        raise ValueError("page must be a regular file in the capability directory")
    old = path.read_bytes()
    if sha(old) != expected:
        raise ValueError("page revision changed; review its current contents")
    lines = old.splitlines(keepends=True)
    end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == b"---")
    summary_lines = [i for i in range(1, end) if re.fullmatch(rb"summary: [^\r\n]+[\r\n]*", lines[i])]
    if len(summary_lines) != 1:
        raise ValueError("expected one simple summary line")
    index = summary_lines[0]
    if index + 1 < end and lines[index + 1].startswith((b" ", b"\t")):
        raise ValueError("multiline summaries require manual review")
    newline = b"\r\n" if lines[index].endswith(b"\r\n") else b"\n"
    lines[index] = b"summary: " + json.dumps(summary, ensure_ascii=False).encode("utf-8") + newline
    replacement = b"".join(lines)
    if replacement == old:
        raise ValueError("summary is unchanged")
    history = vault / "output/curation"
    history.mkdir(parents=True, exist_ok=True)
    backup = history / f"{expected}.md"
    try:
        with backup.open("xb") as file:
            file.write(old)
    except FileExistsError:
        if backup.read_bytes() != old:
            raise OSError("history contains a nonmatching backup")
    timestamp = datetime.now(timezone.utc)
    result = {
        "page": path.relative_to(vault).as_posix(), "before": expected, "after": sha(replacement),
        "backup": str(backup), "review_evidence": evidence, "recorded_at": timestamp.isoformat(),
    }
    # Record the proposed transition before replacing the page. Hashes distinguish
    # a prepared entry from an applied one after an interrupted write.
    audit = history / f"{expected}-{result['after']}.json"
    try:
        with audit.open("x", encoding="utf-8") as file:
            json.dump(result, file, ensure_ascii=False, indent=2)
    except FileExistsError:
        if json.loads(audit.read_text(encoding="utf-8"))["after"] != result["after"]:
            raise OSError("history contains a nonmatching audit entry")
    fd, pending = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(replacement)
        if path.read_bytes() != old:
            raise ValueError("page changed while preparing the correction")
        os.replace(pending, path)
        with (vault / "wiki/log.md").open("a", encoding="utf-8") as file:
            file.write(f"\n## [{timestamp.date()}] update | {path.stem}\n\n")
            file.write(f"Reviewed summary revision: `{result['after']}`.\n")
    finally:
        Path(pending).unlink(missing_ok=True)
    return result
