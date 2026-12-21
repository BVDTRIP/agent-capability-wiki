import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from capwiki.core.knowledge_cache import SCHEMA_VERSION, KnowledgeCache
from capwiki.core.registry import Registry
from capwiki.core.retrieval import knowledge


class KnowledgeCacheTests(unittest.TestCase):
    def test_cold_process_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "output" / "knowledge-cache.sqlite"
            doc = root / "alpha.md"
            doc.write_text("hello world", encoding="utf-8")

            calls = 0

            def parse_fn(path: Path, raw: bytes) -> dict:
                nonlocal calls
                calls += 1
                return {"name": path.name, "text": raw.decode("utf-8")}

            with KnowledgeCache(db_path) as cache1:
                sha1, payload1 = cache1.get_or_parse(doc, parse_fn)
                self.assertEqual(calls, 1)
                self.assertEqual(payload1, {"name": "alpha.md", "text": "hello world"})
                self.assertEqual(cache1.stats()["misses"], 1)

            self.assertTrue(db_path.is_file())

            with KnowledgeCache(db_path) as cache2:
                sha2, payload2 = cache2.get_or_parse(doc, parse_fn)
                self.assertEqual(calls, 1)
                self.assertEqual(sha1, sha2)
                self.assertEqual(payload2, payload1)
                stats = cache2.stats()
                self.assertEqual(stats["hits"], 1)
                self.assertEqual(stats["misses"], 0)
                self.assertEqual(stats["file_entries"], 1)
                self.assertEqual(stats["parsed_entries"], 1)

    def test_mtime_and_size_invalidation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            doc = root / "item.md"
            doc.write_text("v1", encoding="utf-8")

            calls = 0

            def parse_fn(_path: Path, raw: bytes) -> dict:
                nonlocal calls
                calls += 1
                return {"body": raw.decode("utf-8")}

            with KnowledgeCache(":memory:") as cache:
                sha1, p1 = cache.get_or_parse(doc, parse_fn)
                sha2, p2 = cache.get_or_parse(doc, parse_fn)
                self.assertEqual(calls, 1)
                self.assertEqual(sha1, sha2)
                self.assertEqual(p1, p2)

                doc.write_text("v2 longer content", encoding="utf-8")
                sha3, p3 = cache.get_or_parse(doc, parse_fn)
                self.assertEqual(calls, 2)
                self.assertNotEqual(sha1, sha3)
                self.assertEqual(p3, {"body": "v2 longer content"})
                stats = cache.stats()
                self.assertEqual(stats["hits"], 1)
                self.assertEqual(stats["misses"], 2)

    def test_rename_and_duplicate_sha256_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = root / "original.md"
            duplicate = root / "duplicate.md"
            renamed = root / "renamed.md"
            content = "---\ntitle: Shared\n---\nIdentical body\n"
            original.write_text(content, encoding="utf-8")
            duplicate.write_text(content, encoding="utf-8")

            calls = 0

            def parse_fn(_path: Path, raw: bytes) -> dict:
                nonlocal calls
                calls += 1
                return {"len": len(raw), "body": raw.decode("utf-8")}

            with KnowledgeCache(root / "cache.sqlite") as cache:
                sha_orig, payload_orig = cache.get_or_parse(original, parse_fn)
                sha_dup, payload_dup = cache.get_or_parse(duplicate, parse_fn)
                self.assertEqual(calls, 1)
                self.assertEqual(sha_orig, sha_dup)
                self.assertEqual(payload_orig, payload_dup)

                original.rename(renamed)
                sha_ren, payload_ren = cache.get_or_parse(renamed, parse_fn)
                self.assertEqual(calls, 1)
                self.assertEqual(sha_ren, sha_orig)
                self.assertEqual(payload_ren, payload_orig)

                stats = cache.stats()
                self.assertGreaterEqual(stats["hash_dedup_hits"], 2)
                self.assertEqual(stats["parsed_entries"], 1)

    def test_gc_directory_prunes_deleted_and_orphan_docs_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dir_a = root / "pages"
            dir_a_sibling = root / "pages2"
            dir_b = root / "other"
            dir_a.mkdir()
            dir_a_sibling.mkdir()
            dir_b.mkdir()

            keep_a = dir_a / "keep.md"
            drop_orphan = dir_a / "drop_orphan.md"
            drop_shared = dir_a / "drop_shared.md"
            keep_sibling = dir_a_sibling / "sibling.md"
            keep_b = dir_b / "other.md"

            keep_a.write_text("unique keep", encoding="utf-8")
            drop_orphan.write_text("orphan only", encoding="utf-8")
            drop_shared.write_text("shared content", encoding="utf-8")
            keep_sibling.write_text("sibling content", encoding="utf-8")
            keep_b.write_text("shared content", encoding="utf-8")

            with KnowledgeCache(root / "gc.sqlite") as cache:
                for p in (keep_a, drop_orphan, drop_shared, keep_sibling, keep_b):
                    cache.get_or_parse(p, lambda _path, raw: {"body": raw.decode("utf-8")})
                self.assertEqual(cache.stats()["file_entries"], 5)
                self.assertEqual(cache.stats()["parsed_entries"], 4)

                deleted = cache.gc_directory(dir_a, {str(keep_a)})
                # drop_orphan + drop_shared from file_meta, and orphan only from parsed_docs
                self.assertEqual(deleted, 3)

                stats = cache.stats()
                self.assertEqual(stats["file_entries"], 3)
                self.assertEqual(stats["parsed_entries"], 3)

                # Ensure shared content from dir_b and dir_a_sibling remain cached without reparsing
                def fail_parse(_path, _raw):
                    raise AssertionError("parse_fn should not be called for retained entries")

                cache.get_or_parse(keep_b, fail_parse)
                cache.get_or_parse(keep_sibling, fail_parse)

    def test_operational_error_does_not_unlink_live_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "locked.sqlite"
            with KnowledgeCache(db_path):
                pass
            self.assertTrue(db_path.exists())
            with patch.object(
                KnowledgeCache,
                "_configure_and_migrate",
                side_effect=sqlite3.OperationalError("database is locked"),
            ):
                with self.assertRaises(sqlite3.OperationalError):
                    KnowledgeCache(db_path)
            self.assertTrue(db_path.exists())

    def test_corrupt_db_and_version_mismatch_auto_recover(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "corrupt.sqlite"
            db_path.write_bytes(b"not a valid sqlite database payload!!!")

            doc = root / "ok.md"
            doc.write_text("recovered", encoding="utf-8")

            with KnowledgeCache(db_path) as cache:
                self.assertEqual(cache.stats()["file_entries"], 0)
                sha, payload = cache.get_or_parse(doc, lambda _p, r: {"v": r.decode("utf-8")})
                self.assertEqual(payload, {"v": "recovered"})
                self.assertEqual(sha, hashlib.sha256(b"recovered").hexdigest())

            # Simulate schema_version mismatch
            conn = sqlite3.connect(db_path)
            conn.execute("UPDATE meta SET value = '999' WHERE key = 'schema_version'")
            conn.commit()
            conn.close()

            with KnowledgeCache(db_path) as cache2:
                stats = cache2.stats()
                self.assertEqual(stats["file_entries"], 0)
                self.assertEqual(stats["parsed_entries"], 0)

            conn2 = sqlite3.connect(db_path)
            version = conn2.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0]
            conn2.close()
            self.assertEqual(version, SCHEMA_VERSION)

    def test_get_file_sha256_removes_missing_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            doc = Path(tmp) / "ephemeral.md"
            doc.write_bytes(b"abc")
            with KnowledgeCache(":memory:") as cache:
                self.assertEqual(cache.get_file_sha256(doc), hashlib.sha256(b"abc").hexdigest())
                self.assertEqual(cache.stats()["file_entries"], 1)
                doc.unlink()
                with self.assertRaises(OSError):
                    cache.get_file_sha256(doc)
                self.assertEqual(cache.stats()["file_entries"], 0)

    def test_knowledge_uses_vault_persistent_sqlite_cache_and_gcs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "skills" / "demo" / "SKILL.md"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"---\nname: demo\ndescription: Demo skill\n---\nBody")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()

            registry = Registry()
            self.addCleanup(registry.close)
            registry.scan([("local", root / "skills")])

            cards = root / "wiki" / "entities" / "capabilities"
            cards.mkdir(parents=True)
            out_dir = root / "output"
            out_dir.mkdir()
            item = {
                "canonical_id": "skill::demo",
                "kind": "skill",
                "key": "demo",
                "namespace": "local",
                "source_path": str(source),
                "digest": digest,
            }
            (out_dir / "phase0-canonical-inventory.json").write_text(json.dumps({"items": [item]}))
            metadata = {
                "capability": "demo",
                "registry_id": "skill::demo",
                "source_revision": digest,
                "summary": "Demo summary",
                "canonical_id": "skill::demo",
                "kind": "skill",
                "namespace": "local",
                "source_path": str(source),
            }
            page1 = cards / "demo.md"
            page1.write_text("---\n" + yaml.safe_dump(metadata) + "---\n", encoding="utf-8")
            page2 = cards / "stale.md"
            page2.write_text("---\n" + yaml.safe_dump({**metadata, "summary": "Stale copy"}) + "---\n", encoding="utf-8")

            cache_db = out_dir / "knowledge-cache.sqlite"
            with patch("capwiki.core.retrieval.yaml.safe_load", wraps=yaml.safe_load) as spy:
                docs1, _ = knowledge(registry, cards)
                self.assertEqual(len(docs1), 1)
                self.assertTrue(cache_db.is_file())
                self.assertEqual(spy.call_count, 2)

                # Cold reopen via next knowledge() call hits persistent SQLite cache
                docs2, _ = knowledge(registry, cards)
                self.assertEqual(len(docs2), 1)
                self.assertEqual(spy.call_count, 2)

                # Delete page2 and confirm GC removes its file_meta + orphan parsed_docs
                page2.unlink()
                docs3, _ = knowledge(registry, cards)
                self.assertEqual(len(docs3), 1)
                self.assertEqual(spy.call_count, 2)

            with KnowledgeCache(cache_db) as cache:
                stats = cache.stats()
                # demo.md + source SKILL.md remain in file_meta; only demo.md remains in parsed_docs
                self.assertEqual(stats["file_entries"], 2)
                self.assertEqual(stats["parsed_entries"], 1)


if __name__ == "__main__":
    unittest.main()
