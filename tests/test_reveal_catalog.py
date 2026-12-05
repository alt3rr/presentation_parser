from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.catalog import index_site, search_index


SEED = "https://demo.github.io/course/index.html"
DECK_URL = "https://demo.github.io/course/deck.html"
BROKEN_URL = "https://demo.github.io/course/broken.html"
PAGE = """
<a href="https://elsewhere.github.io/external.html">External</a>
<a href="slides.pdf">Download</a>
<a href="deck.html">Duplicate deck link</a>
<iframe src="deck.html#/slide-1"></iframe>
<a href="broken.html">Unavailable</a>
"""
DECK = """
<title>Demo workshop</title><div class="reveal"><div class="slides">
<section>Recursion</section></div></div>
"""


class RevealCatalogTest(unittest.TestCase):
    def test_discovers_embedded_deck_once_and_keeps_partial_success(self):
        def fetch(url, source, *, same_origin):
            self.assertTrue(same_origin)
            if url == BROKEN_URL:
                raise OSError("page unavailable")
            return {SEED: PAGE, DECK_URL: DECK}[url], url

        with TemporaryDirectory() as directory:
            with (
                patch("src.catalog.DATABASE", Path(directory) / "index.sqlite3"),
                patch("src.reveal_catalog.fetch_document", side_effect=fetch) as loader,
            ):
                report = index_site(SEED, 2)
                self.assertEqual(report, {
                    "indexed": 1, "errors": [{"url": BROKEN_URL, "error": "page unavailable"}],
                })
                self.assertEqual(search_index("recursion", 2), [{"url": DECK_URL, "title": "Demo workshop"}])
                self.assertEqual(index_site(SEED, 2)["indexed"], 0)

        self.assertEqual([call.args[0] for call in loader.call_args_list], [
            SEED, DECK_URL, BROKEN_URL, SEED, BROKEN_URL,
        ])

    def test_non_supported_hosts_are_rejected_before_fetching(self):
        with TemporaryDirectory() as directory:
            with (
                patch("src.catalog.DATABASE", Path(directory) / "index.sqlite3"),
                patch("src.reveal_catalog.fetch_document") as loader,
            ):
                with self.assertRaises(ValueError):
                    index_site("https://example.com/catalog", 2)
        loader.assert_not_called()
