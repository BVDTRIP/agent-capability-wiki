import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys

from capwiki.core.registry import normalized


NATIVE = Path.home() / ".agents/cold-skills/engineering/llm-wiki/skills/llm-wiki/scripts/wiki_search.py"


def search(vault, query, limit):
    completed = subprocess.run(
        [sys.executable, "-B", str(NATIVE), "--vault", str(vault),
         f"--query={query}", "--limit", str(limit), "--json"],
        capture_output=True, check=True, encoding="utf-8", timeout=5,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    result = json.loads(completed.stdout)
    if not isinstance(result, dict) or not isinstance(result.get("hits"), list):
        raise ValueError("invalid native Wiki search response")
    return result


def blend(vault, documents, catalog, native, limit):
    if limit <= 0:
        return []
    wiki_root = vault / "wiki"
    eligible = {
        Path(page).relative_to(wiki_root).as_posix(): (record["name"], page)
        for record, _, page, _ in documents.values()
    }
    curated = {}
    for hit in native["hits"]:
        if not isinstance(hit, dict) or not isinstance(hit.get("path"), str):
            continue
        path = PurePosixPath(hit["path"].replace("\\", "/")).as_posix()
        if path not in eligible:
            continue
        name, page = eligible[path]
        curated.setdefault(normalized(name), {"name": name, "wiki_page": page, "native_rank": len(curated) + 1})
    source = iter(curated.values())
    fallback = iter(catalog)
    ranked = {}
    while len(ranked) < limit:
        first = next(source, None)
        second = next(fallback, None)
        if first is None and second is None:
            break
        for candidate in (first, second):
            if candidate is not None:
                ranked.setdefault(normalized(candidate["name"]), candidate)
            if len(ranked) == limit:
                break
    return list(ranked.values())
