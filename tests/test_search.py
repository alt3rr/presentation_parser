from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.catalog import cached_presentation, catalog_page, index_catalog, index_topics, open_index, save_deck
from contextlib import closing
from src.search import search_presentations


class SearchTest(unittest.TestCase):
    def test_batch_collection_keeps_going_when_a_provider_fails(self):
        stages = []
        with (
            patch("src.catalog.saved_urls", return_value={"https://example.org/old"}),
            patch("src.catalog.index_web", side_effect=[OSError("unavailable"), [{}, {}]]) as web,
            patch("src.catalog.index_catalog", return_value={"indexed": 1, "errors": []}) as platform,
        ):
            report = index_topics(["Python", "Python", "Linear algebra"], 2, progress=stages.append)
        self.assertEqual(report, {
            "indexed": 3,
            "topics": [{"topic": "Python", "indexed": 1}, {"topic": "Linear algebra", "indexed": 2}],
            "errors": [{"topic": "Python", "error": "unavailable"}],
        })
        self.assertEqual(stages, ["collecting:1/2", "collecting:2/2"])
        self.assertEqual(web.call_count, 2)
        platform.assert_called_once_with(2, "Python", skip_cached=True)

    def test_indexes_deck_links_and_searches_local_slide_content(self):
        html = """
            <a class="deck-preview-link" href="/author/example">Deck</a>
            <a class="deck-preview-link" href="/author/example/">Duplicate</a>
            <a class="deck-preview-link" href="https://example.com/author/other">Other site</a>
        """
        deck = {"title": "Design", "slides": [{"content": "Инкапсуляция в Python"}]}
        with TemporaryDirectory() as directory:
            with (
                patch("src.catalog.DATABASE", Path(directory) / "index.sqlite3"),
                patch("src.catalog.fetch_text", return_value=html) as fetch,
                patch("src.catalog.speakerdeck.parse", return_value=deck) as parse,
            ):
                self.assertEqual(index_catalog(5)["indexed"], 1)
                self.assertEqual(index_catalog(5)["indexed"], 1)
                self.assertEqual(search_presentations("Что такое инкапсуляция?"), [
                    {"title": "Design", "url": "https://speakerdeck.com/author/example"},
                ])
                self.assertEqual(search_presentations("Kotlin"), [])
                self.assertEqual(parse.call_count, 2)
                self.assertEqual(fetch.call_count, 2)

    def test_missing_index_explains_how_to_fill_it(self):
        with TemporaryDirectory() as directory:
            with patch("src.catalog.DATABASE", Path(directory) / "missing.sqlite3"):
                with self.assertRaisesRegex(ValueError, "python -m src.main index"):
                    search_presentations("Python")

    def test_oop_query_collects_and_finds_an_english_deck(self):
        url = "https://speakerdeck.com/author/oop"
        html = '<a class="deck-preview-link" href="/author/oop">OOP</a>'
        deck = {
            "source_url": url,
            "title": "Object-Oriented Programming",
            "slides": [{"content": "Classes and objects"}],
        }
        with TemporaryDirectory() as directory:
            with (
                patch("src.catalog.DATABASE", Path(directory) / "index.sqlite3"),
                patch("src.catalog.fetch_text", return_value=html) as fetch,
                patch("src.catalog.speakerdeck.parse", return_value=deck),
            ):
                index_catalog(3, "что такое ООП")
                self.assertEqual(search_presentations("что такое ООП"), [
                    {"url": url, "title": deck["title"]},
                ])
                self.assertEqual(cached_presentation(url), deck)
                self.assertIn("q=object-oriented+programming", fetch.call_args.args[0])

    def test_collection_follows_next_page_after_duplicates_and_failed_download(self):
        first = """
            <a class="deck-preview-link" href="/author/excluded">Excluded</a>
            <a class="deck-preview-link" href="/author/failed">Failed</a>
            <a rel="next" href="?q=python&amp;page=2">Next</a>
        """
        second = """
            <a class="deck-preview-link" href="/author/failed">Duplicate</a>
            <a class="deck-preview-link" href="/author/working">Working</a>
        """
        deck = {"source_url": "https://speakerdeck.com/author/working", "title": "Working",
                "slides": [{"content": "Python"}]}
        with TemporaryDirectory() as directory:
            with (
                patch("src.catalog.DATABASE", Path(directory) / "index.sqlite3"),
                patch("src.catalog.fetch_text", side_effect=[first, second]) as fetch,
                patch("src.catalog.speakerdeck.parse", side_effect=[OSError("download failed"), deck]) as parse,
            ):
                report = index_catalog(1, "Python", exclude={"https://speakerdeck.com/author/excluded"})
        self.assertEqual(report["indexed"], 1)
        self.assertEqual(report["errors"][0]["error"], "download failed")
        self.assertEqual(fetch.call_args.args[0], "https://speakerdeck.com/search?q=python&page=2")
        self.assertEqual(parse.call_count, 2)

    def test_complete_match_ranks_above_a_partial_match_in_the_title(self):
        root = "https://speakerdeck.com/author/"
        with TemporaryDirectory() as directory:
            with patch("src.catalog.DATABASE", Path(directory) / "index.sqlite3"):
                with closing(open_index()) as database:
                    save_deck(database, root + "partial", {"title": "Python", "slides": []})
                    save_deck(database, root + "full", {
                        "title": "Workshop", "slides": [{"content": "We cover Python and recursion."}],
                    })
                results = search_presentations("Python recursion", 2)
                page = catalog_page(0, limit=1, topic="Python recursion")
                self.assertEqual(page["total"], 2)
                self.assertEqual(page["items"][0]["url"], root + "full")
                self.assertIn("recursion", page["items"][0]["excerpt"])
                self.assertFalse(page["items"][0]["partial"])
                partial = catalog_page(1, limit=1, topic="Python recursion")["items"][0]
                self.assertEqual(partial["url"], root + "partial")
                self.assertTrue(partial["partial"])
        self.assertEqual([item["url"] for item in results], [root + "full", root + "partial"])

    def test_collection_adds_new_decks_and_catalog_pages_saved_reports(self):
        root = "https://speakerdeck.com/author/"
        html = """
            <a class="deck-preview-link" href="/author/first">First</a>
            <a class="deck-preview-link" href="/author/second">Second</a>
        """
        first = {"source_url": root + "first", "title": "First", "slides": []}
        second = {"source_url": root + "second", "title": "Second", "slides": []}
        with TemporaryDirectory() as directory:
            with (
                patch("src.catalog.DATABASE", Path(directory) / "index.sqlite3"),
                patch("src.catalog.fetch_text", return_value=html),
                patch("src.catalog.speakerdeck.parse", side_effect=[first, second]) as parse,
            ):
                index_catalog(1, skip_cached=True)
                index_catalog(1, skip_cached=True)
                self.assertEqual(index_catalog(1, skip_cached=True)["indexed"], 0)
                self.assertEqual(catalog_page(1, limit=1), {
                    "total": 2, "items": [{"title": "First", "url": root + "first", "cached": True}],
                })
                self.assertEqual(cached_presentation(root + "second"), second)
        self.assertEqual([call.args[0] for call in parse.call_args_list], [root + "first", root + "second"])
