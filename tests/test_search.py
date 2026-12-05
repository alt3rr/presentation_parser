import json
import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from src.search import search_presentations


class SearchTest(unittest.TestCase):
    def test_keeps_unique_presentation_urls_in_search_order(self):
        payload = {"web": {"results": [
            {"title": "First", "url": "https://speakerdeck.com/author/first?ref=search"},
            {"title": "Duplicate", "url": "https://speakerdeck.com/author/first/"},
            {"title": "Profile", "url": "https://speakerdeck.com/author"},
            {"title": "Other site", "url": "https://example.com/author/unsupported"},
            {"title": "Second", "url": "https://speakerdeck.com/author/second"},
            {"title": "Third", "url": "https://speakerdeck.com/author/third"},
        ]}}
        with patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": "test-key"}):
            with patch("src.search.fetch_text", return_value=json.dumps(payload)) as fetch:
                results = search_presentations("Python basics", limit=2)

        self.assertEqual(results, [
            {"title": "First", "url": "https://speakerdeck.com/author/first"},
            {"title": "Second", "url": "https://speakerdeck.com/author/second"},
        ])
        request, source = fetch.call_args.args
        self.assertEqual(source, "Brave Search")
        self.assertEqual(request.get_header("X-subscription-token"), "test-key")
        self.assertEqual(
            parse_qs(urlsplit(request.full_url).query)["q"],
            ["Python basics (site:speakerdeck.com)"],
        )

    def test_missing_key_fails_before_network_request(self):
        with patch.dict(os.environ, {"BRAVE_SEARCH_API_KEY": ""}):
            with patch("src.search.fetch_text") as fetch:
                with self.assertRaisesRegex(ValueError, "BRAVE_SEARCH_API_KEY"):
                    search_presentations("Python basics")
        fetch.assert_not_called()
