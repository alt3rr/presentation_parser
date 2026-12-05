from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.catalog import index_url, search_index
from src.parser import parse_presentation


URL = "https://demo.github.io/deck"
FINAL_URL = URL + "/"
PAGE = """
<title>Demo &amp; examples</title>
<section>Not a slide</section>
<div class="reveal"><div class="slides">
  <section><h2>First</h2><img data-src="first.png"><aside class="notes">private note</aside></section>
  <section>
    <section>Vertical second</section>
    <section data-visibility="hidden">Hidden third</section>
    <section>Vertical fourth <img src="https://demo.github.io/diagram.png"></section>
  </section>
  <section>Last</section>
</div></div>
"""


class RevealTest(unittest.TestCase):
    def test_extracts_visible_slides_in_order(self):
        with patch("src.adapters.reveal.fetch_document", return_value=(PAGE, FINAL_URL)) as fetch:
            deck = parse_presentation(URL)
        fetch.assert_called_once_with(URL, "Reveal.js", same_origin=True)
        self.assertEqual(deck["title"], "Demo & examples")
        self.assertEqual(deck["slides"], [
            {"order": 1, "content": "First", "images": [FINAL_URL + "first.png"]},
            {"order": 2, "content": "Vertical second", "images": []},
            {"order": 3, "content": "Vertical fourth", "images": ["https://demo.github.io/diagram.png"]},
            {"order": 4, "content": "Last", "images": []},
        ])

    def test_indexed_reveal_deck_is_searchable(self):
        with TemporaryDirectory() as directory:
            with (
                patch("src.catalog.DATABASE", Path(directory) / "index.sqlite3"),
                patch("src.adapters.reveal.fetch_document", return_value=(PAGE, FINAL_URL)),
            ):
                self.assertEqual(index_url(URL)["indexed"], 1)
                self.assertEqual(search_index("vertical", 3), [{"title": "Demo & examples", "url": URL}])

    def test_pages_without_reveal_markup_are_rejected(self):
        with patch("src.adapters.reveal.fetch_document", return_value=("<section>Article</section>", URL)):
            with self.assertRaisesRegex(ValueError, "No inline Reveal.js slides"):
                parse_presentation(URL)
