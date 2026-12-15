import tempfile
import unittest
from pathlib import Path

from capwiki.core.native_retrieval import blend


class NativeRetrievalTests(unittest.TestCase):
    def test_only_live_validated_pages_participate_and_catalog_remains(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            page = "entities/capabilities/plans.md"
            docs = {"id": ({"name": "writing-plans"}, "summary", str(vault / "wiki" / page), [])}
            native = {"hits": [
                {"path": "../outside.md", "score": 999},
                {"path": "entities/capabilities/stale.md", "score": 100},
                {"path": page, "score": 2},
            ]}
            catalog = [{"name": "catalog-one"}, {"name": "writing-plans"}, {"name": "catalog-two"}]
            result = blend(vault, docs, catalog, native, 3)
            self.assertEqual([x["name"] for x in result], ["writing-plans", "catalog-one", "catalog-two"])
            self.assertEqual(result[0]["wiki_page"], str(vault / "wiki" / page))

    def test_no_valid_native_hits_keeps_catalog_order(self):
        catalog = [{"name": "one"}, {"name": "two"}]
        self.assertEqual(blend(Path.cwd(), {}, catalog, {"hits": []}, 2), catalog)
