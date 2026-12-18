"""Bind Phase 0 documentation to independently registered source locations."""

from collections import Counter
import hashlib
import json
from pathlib import Path

from capwiki.core.source_policy_superpowers import excluded_record
from capwiki.core.registry import normalized


def current_revision(path, expected):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest() == expected
    except OSError:
        return False


class CanonicalInventory:
    def __init__(self, path):
        items = []
        if path is not None and path.is_file():
            items = json.loads(path.read_text(encoding="utf-8-sig"))["items"]
        items = [item for item in items if not excluded_record(item)]
        counts = Counter(item["canonical_id"] for item in items)
        self.duplicate_ids = sorted(cid for cid, count in counts.items() if count > 1)
        self.items = {item["canonical_id"]: item for item in items
                      if counts[item["canonical_id"]] == 1}

    @classmethod
    def for_directory(cls, directory):
        directory = Path(directory).resolve()
        if directory.parts[-3:-1] == ("wiki", "entities"):
            return cls(directory.parents[2] / "output/phase0-canonical-inventory.json")
        return cls(None)

    def match_card(self, fields):
        item = self.items.get(fields.get("canonical_id"))
        if item and (
            fields.get("registry_id") == item["canonical_id"]
            and fields.get("kind") == item["kind"]
            and normalized(str(fields.get("capability", ""))) == item["key"]
            and fields.get("namespace") == item["namespace"]
            and fields.get("source_revision") == item["digest"]
            and fields.get("source_path") == item["source_path"]
        ):
            return item
        return None

    def skill_matches(self, registry, fields):
        item = self.match_card(fields)
        if not item or item["kind"] != "skill":
            return []
        rows = registry.resolve([item["key"]])[0]["matches"]
        bindings = []
        for row in rows:
            if row["digest"] != item["digest"] or item["source_path"] not in row["locations"]:
                continue
            if row["path"] != item["source_path"] and not current_revision(item["source_path"], item["digest"]):
                continue
            bindings.append({**row, "canonical_id": item["canonical_id"]})
        return bindings
