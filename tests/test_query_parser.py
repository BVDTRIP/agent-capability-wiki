"""Tests for capwiki.core.query_parser and retrieval.excluded_requests integration."""

import unittest

from capwiki.core.query_parser import (
    ParsedQuery,
    fuzzy_token_score,
    parse_query_operators,
    split_multi_intent,
)
from capwiki.core.retrieval import excluded_requests


class QueryParserTests(unittest.TestCase):
    def test_extracts_domain_tier_and_negations(self):
        parsed = parse_query_operators(
            'Domain:Frontend tier:Warm audit contrast -distractor -"seo audit" domain:Frontend'
        )
        self.assertIsInstance(parsed, ParsedQuery)
        self.assertEqual(parsed.domains, ("Frontend",))
        self.assertEqual(parsed.tiers, ("Warm",))
        self.assertEqual(parsed.excluded, ("distractor", "seo audit"))
        self.assertEqual(parsed.clean_query, "audit contrast")
        self.assertEqual(parsed.sub_queries, ("audit contrast",))

    def test_preserves_urls_paths_canonical_ids_and_hyphenated_tokens(self):
        query = (
            r"Check https://example.com/domain:web C:\Users\dev\tier:cold "
            r"skill::cold/my-skill cross-platform a11y-debugging --strict"
        )
        parsed = parse_query_operators(query)
        self.assertEqual(parsed.domains, ())
        self.assertEqual(parsed.tiers, ())
        self.assertEqual(parsed.excluded, ())
        self.assertEqual(parsed.clean_query, query)
        self.assertEqual(parsed.sub_queries, (query,))

    def test_domain_and_tier_quoted_values(self):
        parsed = parse_query_operators('domain:"web perf" tier:"plugin cache" debug lcp')
        self.assertEqual(parsed.domains, ("web perf",))
        self.assertEqual(parsed.tiers, ("plugin cache",))
        self.assertEqual(parsed.clean_query, "debug lcp")

    def test_negation_ignores_embedded_hyphens_and_strips_trailing_punctuation(self):
        parsed = parse_query_operators('fix a11y-debugging -legacy-tool, -"slow build".')
        self.assertEqual(parsed.excluded, ("legacy-tool", "slow build"))
        self.assertEqual(parsed.clean_query, "fix a11y-debugging , .")

    def test_fuzzy_token_score(self):
        self.assertEqual(fuzzy_token_score("Postgres", "postgres"), 1.0)
        self.assertEqual(fuzzy_token_score("post", "postgres"), 0.9)
        self.assertEqual(fuzzy_token_score("po", "postgres"), 0.0)
        self.assertAlmostEqual(fuzzy_token_score("postgrs", "postgres"), 0.875)
        self.assertEqual(fuzzy_token_score("cat", "elephants"), 0.0)
        self.assertEqual(fuzzy_token_score("", "postgres"), 0.0)
        self.assertEqual(fuzzy_token_score("postgres", ""), 0.0)
        self.assertEqual(fuzzy_token_score("ab", "ac"), 0.0)
        self.assertEqual(fuzzy_token_score("alpha", "omega"), 0.0)

    def test_split_multi_intent(self):
        self.assertEqual(split_multi_intent(""), [])
        self.assertEqual(split_multi_intent("   "), [])
        self.assertEqual(split_multi_intent("debug login flow"), ["debug login flow"])
        self.assertEqual(
            split_multi_intent("audit a11y; fix contrast"),
            ["audit a11y", "fix contrast"],
        )
        self.assertEqual(
            split_multi_intent("audit a11y + fix contrast"),
            ["audit a11y", "fix contrast"],
        )
        self.assertEqual(
            split_multi_intent("audit a11y and then fix contrast"),
            ["audit a11y", "fix contrast"],
        )
        self.assertEqual(
            split_multi_intent("analizza bug e poi scrivi test"),
            ["analizza bug", "scrivi test"],
        )
        # Do not split when either side has fewer than 2 content chars or inside C++
        self.assertEqual(split_multi_intent("a; fix contrast"), ["a; fix contrast"])
        self.assertEqual(split_multi_intent("learn C++ memory"), ["learn C++ memory"])

    def test_parse_operators_populates_sub_queries_from_clean_query(self):
        parsed = parse_query_operators("domain:web audit a11y; tier:warm fix contrast -seo")
        self.assertEqual(parsed.domains, ("web",))
        self.assertEqual(parsed.tiers, ("warm",))
        self.assertEqual(parsed.excluded, ("seo",))
        self.assertEqual(parsed.clean_query, "audit a11y; fix contrast")
        self.assertEqual(parsed.sub_queries, ("audit a11y", "fix contrast"))

    def test_excluded_requests_merges_operators_and_regex(self):
        query = (
            'audit a11y without old-tool -distractor -"seo audit" '
            "cross-platform https://example.com skill::cold/my-skill -distractor"
        )
        self.assertEqual(
            excluded_requests(query),
            ["old-tool", "distractor", "seo audit"],
        )

    def test_excluded_requests_preserves_canonical_id_negation(self):
        self.assertEqual(
            excluded_requests("find skill -skill::cold/my-skill"),
            ["skill::cold/my-skill"],
        )


if __name__ == "__main__":
    unittest.main()
