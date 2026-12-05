import unittest

from src.export import to_html, to_markdown
from src.highlights import slide_highlights


def result(name, excerpts, title="Example"):
    url = f"https://example.org/{name}.pdf"
    slides = [
        {"order": order, "content": excerpt, "images": [], "page_url": f"{url}#page={order}"}
        for order, excerpt in enumerate(excerpts, start=1)
    ]
    return {
        "title": title,
        "url": url,
        "presentation": {"title": title, "source_url": url, "slides": slides},
        "matches": [{"order": slide["order"], "excerpt": slide["content"]} for slide in slides],
    }


class HighlightsTest(unittest.TestCase):
    def test_selects_distinct_excerpts_and_prefers_diverse_sources(self):
        duplicate = "Probability measures how likely an event occurs under given conditions."
        first = result("first", [duplicate, "Joint distributions describe several random variables at once."])
        second = result("second", [duplicate, "Bayesian inference updates beliefs using evidence from repeated observations."])
        third = result("third", ["Conditional independence simplifies comparisons between random events under shared evidence."])
        highlights = slide_highlights([first, second, third])
        self.assertEqual([(x["url"], x["order"]) for x in highlights], [
            (first["url"], 1), (third["url"], 1), (first["url"], 2), (second["url"], 2),
        ])
        self.assertEqual(highlights[0]["excerpt"], duplicate)
        self.assertEqual(highlights[0]["source_url"], first["url"] + "#page=1")

    def test_skips_titles_and_omits_summary_when_no_excerpt_has_context(self):
        title = "An introduction to probability and discrete random variables"
        self.assertEqual(slide_highlights([result("source", ["Probability", title], title)]), [])

    def test_exports_excerpts_with_slide_references(self):
        source = result("source", ["Bayesian inference updates beliefs using evidence from repeated observations."])
        report = {"topic": "Probability", "results": [source], "highlights": slide_highlights([source])}
        markdown = to_markdown(report)
        html = to_html(report)
        self.assertIn("Ключевые фрагменты", markdown)
        self.assertIn("> Bayesian inference updates beliefs", markdown)
        self.assertIn("source.pdf#page=1", markdown)
        self.assertIn('href="#deck-1-slide-1"', html)
        self.assertIn("<blockquote>Bayesian inference", html)
