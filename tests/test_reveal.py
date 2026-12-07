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

    def test_extracts_inline_markdown_and_preserves_surrounding_html_slides(self):
        page = """
        <div class="reveal"><div class="slides">
          <section>Opening</section>
          <section data-markdown><textarea data-template>
          # Recursion
          ![Flowchart](flow.png)
          ~~~
          ---
          ~~~
          Note: Private notes
          ---
          ## Base case
          </textarea></section>
          <section data-markdown><script type="text/template" data-template>
          # Conclusion
          </script></section>
        </div></div>
        """
        with patch("src.adapters.reveal.fetch_document", return_value=(page, FINAL_URL)):
            deck = parse_presentation(URL)
        slides = deck["slides"]
        self.assertEqual([slide["order"] for slide in slides], [1, 2, 3, 4])
        self.assertEqual(slides[1]["content"], "Recursion Flowchart ~~~ --- ~~~")
        self.assertEqual(slides[1]["images"], [FINAL_URL + "flow.png"])
        self.assertEqual(slides[2]["content"], "Base case")
        self.assertEqual(slides[3]["content"], "Conclusion")

    def test_external_markdown_and_embedded_deck(self):
        wrapper = '<iframe data-src="talk.html"></iframe>'
        page = """<div class="reveal"><div class="slides">
          <section data-markdown="assets/slides.md" data-separator-vertical="--"></section>
          <section data-markdown="https://elsewhere.test/skip.md"></section>
        </div></div>"""
        embedded = FINAL_URL + "talk.html"
        markdown = FINAL_URL + "assets/slides.md"
        responses = {
            URL: (wrapper, FINAL_URL),
            embedded: (page, embedded),
            markdown: ("# One\n![Diagram](figure.png)\n--\n# Two", markdown),
        }
        with patch("src.adapters.reveal.fetch_document", side_effect=lambda url, *args, **kwargs: responses[url]) as fetch:
            deck = parse_presentation(URL)
        self.assertEqual(deck["embedded_from"], URL)
        self.assertEqual(deck["source_url"], embedded)
        self.assertEqual([slide["content"] for slide in deck["slides"]], ["One Diagram", "Two"])
        self.assertEqual(deck["slides"][0]["images"], [FINAL_URL + "assets/figure.png"])
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [URL, embedded, markdown])
