# -*- coding: utf-8 -*-
"""Regression tests for Chinese A-share news relevance in SearchService.

Two bugs fixed here:
  1. Tavily was always called with topic="news", which returns English/global
     newswire and tanks relevance for Chinese A-share queries. The news topic
     must only be used for non-Chinese (foreign/English) searches.
  2. Tavily's "general" topic returns relevant Chinese pages that are almost
     always UNDATED; the freshness hard-filter dropped them all -> 0 results.
     Chinese-relevance searches must keep undated results.

Uses stdlib unittest with a stubbed Tavily provider; no network.

Run: .venv/bin/python -m unittest tests.test_search_news_relevance -v
"""

import unittest

from src.search_service import (
    SearchService,
    SearchResponse,
    SearchResult,
    TavilySearchProvider,
)


def _make_service():
    # tavily_keys is enough to build exactly one TavilySearchProvider;
    # disable the keyless SearXNG public fallback so it's the only provider.
    return SearchService(
        tavily_keys=["dummy-key"],
        searxng_public_instances_enabled=False,
        news_max_age_days=3,
        news_strategy_profile="short",
    )


class _StubTavily:
    """Records the kwargs Tavily was called with and returns a canned set."""

    def __init__(self, results):
        self._results = results
        self.calls = []

    def __call__(self, query, max_results=5, days=7, topic=None):
        self.calls.append({"query": query, "topic": topic, "days": days})
        return SearchResponse(query=query, results=list(self._results), provider="Tavily", success=True)


class NewsTopicSelectionTests(unittest.TestCase):
    def setUp(self):
        self.service = _make_service()
        self.provider = next(
            p for p in self.service._providers if isinstance(p, TavilySearchProvider)
        )

    def test_chinese_query_does_not_use_news_topic_and_keeps_undated(self):
        # Relevant Chinese hits, all undated (the real-world case).
        undated = [
            SearchResult(title="三花智控：实控人等高管拟减持1020万股", snippet="", url="u1", source="中金在线", published_date=None),
            SearchResult(title="投资者追问集体减持，三花智控回应", snippet="", url="u2", source="搜狐", published_date=None),
        ]
        stub = _StubTavily(undated)
        self.provider.search = stub  # type: ignore[assignment]

        resp = self.service.search_stock_news("002050", "三花智控", max_results=5)

        self.assertTrue(resp.success)
        # Bug 1: news topic must NOT be used for Chinese queries.
        self.assertEqual(stub.calls[0]["topic"], None, stub.calls)
        # Bug 2: undated Chinese results must survive the freshness filter.
        self.assertGreater(len(resp.results), 0, "undated Chinese results were dropped")

    def test_foreign_query_uses_news_topic(self):
        from datetime import datetime

        today = datetime.now().date().isoformat()
        dated = [
            SearchResult(title="Apple unveils X", snippet="", url="u", source="Reuters", published_date=today),
        ]
        stub = _StubTavily(dated)
        self.provider.search = stub  # type: ignore[assignment]

        resp = self.service.search_stock_news("AAPL", "Apple", max_results=5)

        self.assertTrue(resp.success)
        self.assertEqual(stub.calls[0]["topic"], "news", stub.calls)


class FilterUndatedTests(unittest.TestCase):
    def test_keep_undated_retains_none_dates_but_still_drops_old(self):
        from datetime import datetime, timedelta

        service = _make_service()
        old = (datetime.now().date() - timedelta(days=400)).isoformat()
        resp = SearchResponse(
            query="q",
            results=[
                SearchResult("undated", "", "u1", "src", None),
                SearchResult("ancient", "", "u2", "src", old),
            ],
            provider="Tavily",
            success=True,
        )

        kept = service._filter_news_response(
            resp, search_days=3, max_results=5, log_scope="t", keep_undated=True
        )
        titles = [r.title for r in kept.results]
        self.assertIn("undated", titles)       # undated kept
        self.assertNotIn("ancient", titles)    # old still dropped

        dropped = service._filter_news_response(
            resp, search_days=3, max_results=5, log_scope="t", keep_undated=False
        )
        self.assertEqual(len(dropped.results), 0)  # default behavior unchanged


if __name__ == "__main__":
    unittest.main(verbosity=2)
