import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import yaml

from capwiki.core.registry import Registry
from capwiki.core.retrieval import knowledge


class Phase0RetrievalTest(unittest.TestCase):
    def test_canonical_card_requires_registered_path_and_current_bytes(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "skills/demo/SKILL.md"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"---\nname: demo\ndescription: Example skill\n---\nOriginal instructions")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            registry = Registry()
            self.addCleanup(registry.close)
            registry.scan([("local", root / "skills")])
            cards = root / "wiki/entities/capabilities"
            cards.mkdir(parents=True)
            (root / "output").mkdir()
            item = dict(canonical_id="skill::demo", kind="skill", key="demo", namespace="local",
                        source_path=str(source), digest=digest)
            (root / "output/phase0-canonical-inventory.json").write_text(json.dumps({"items": [item]}))
            metadata = dict(capability="demo", registry_id="skill::demo", source_revision=digest,
                            summary="Example summary", **{k: item[k] for k in
                            ("canonical_id", "kind", "namespace", "source_path")})
            page = cards / "demo.md"
            page.write_text("---\n" + yaml.safe_dump(metadata) + "---\n")
            docs, issues = knowledge(registry, cards)
            self.assertEqual(issues, [])
            self.assertEqual(len(docs), 1)
            source.write_bytes(b"Modified instructions")
            docs, issues = knowledge(registry, cards)
            self.assertFalse(docs)
            self.assertEqual(issues[0]["status"], "STALE_SOURCE")

    def test_incremental_cycle_tracks_install_edit_remove_and_reinstall(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch

        from capwiki.core.phase0_batch import main
        from capwiki.core.wiki_index import WikiIndex

        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "skills/demo/SKILL.md"
            source.parent.mkdir(parents=True)
            roots = [("local", root / "skills")]
            with patch("capwiki.core.inventory.ROOTS", roots), patch("capwiki.core.inventory.CATALOGS", []), patch(
                "capwiki.core.wiki_index.ROOTS", roots
            ), redirect_stdout(StringIO()):
                def sync():
                    self.assertEqual(main(["sync-incremental", "--vault", str(root)]), 0)

                def search(word):
                    registry = Registry(root / "output/inventory.sqlite")
                    index = WikiIndex(root, registry)
                    try:
                        return index.search([word], 5)
                    finally:
                        index.close()
                        registry.close()

                source.write_text("---\nname: demo\ndescription: first description\n---\n\n## Examples\noldexample\n")
                sync()
                self.assertEqual(search("oldexample")[0]["canonical_id"], "skill::demo")
                source.write_text("---\nname: demo\ndescription: revised description\n---\n\n## Examples\nnewexample\n")
                self.assertEqual(search("oldexample"), [])
                sync()
                self.assertEqual(search("newexample")[0]["canonical_id"], "skill::demo")
                source.unlink()
                sync()
                self.assertEqual(search("newexample"), [])
                self.assertTrue((root / "wiki/entities/capabilities/demo.md").is_file())
                source.write_text("---\nname: demo\ndescription: revised description\n---\n\n## Examples\nnewexample\n")
                sync()
                self.assertEqual(search("newexample")[0]["canonical_id"], "skill::demo")

    def test_homonym_id_survives_revision_sort_order_change(self):
        from capwiki.core.phase0_inventory import build_canonical_inventory

        with TemporaryDirectory() as temp:
            root = Path(temp)
            out = root / "output"
            out.mkdir()
            registry = Registry(out / "inventory.sqlite")
            try:
                sources = [root / "skills" / directory / "SKILL.md" for directory in ("alpha", "beta")]
                for number, path in enumerate(sources):
                    path.parent.mkdir(parents=True)
                    path.write_text(f"---\nname: duplicate\ndescription: Resource {number}\n---\n")
                locations = [("local", root / "skills")]
                registry.scan(locations)
                baseline = build_canonical_inventory(root)
                (out / "phase0-canonical-inventory.json").write_text(json.dumps(baseline))
                previous = {item["source_path"]: item for item in baseline["items"]}
                first = next(item for item in baseline["items"] if "@" not in item["canonical_id"])
                digest_limit = next(item["digest"] for item in baseline["items"] if "@" in item["canonical_id"])
                contents = next(
                    data for number in range(1000)
                    if hashlib.sha256(data := f"---\nname: duplicate\ndescription: Update {number}\n---\n".encode()).hexdigest() > digest_limit
                )
                Path(first["source_path"]).write_bytes(contents)
                registry.scan(locations)
                updated = build_canonical_inventory(root)
                self.assertEqual(
                    {path: item["canonical_id"] for path, item in previous.items()},
                    {item["source_path"]: item["canonical_id"] for item in updated["items"]},
                )
            finally:
                registry.close()
