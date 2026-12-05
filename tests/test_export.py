import unittest

from src.export import to_html, to_markdown


class ExportTest(unittest.TestCase):
    def test_includes_sources_slides_and_partial_errors(self):
        deck = {
            "title": "Python <intro>",
            "source_url": "https://speakerdeck.com/demo/page",
            "slides": [
                {"order": 1, "content": "Classes and objects", "images": ["https://example.com/image (1).png"]},
                {"order": 2, "content": "", "images": []},
            ],
        }
        report = {"topic": "ООП", "results": [
            {"presentation": deck},
            {"title": "Missing", "url": "https://speakerdeck.com/demo/missing", "error": "HTTP 404"},
        ], "warning": "Partial results"}
        text = to_markdown(report)
        self.assertIn("# ООП\n", text)
        self.assertIn(r"## Python \<intro\>", text)
        self.assertIn("### Слайд 1\n\nClasses and objects", text)
        self.assertIn("https://example.com/image%20%281%29.png", text)
        self.assertIn("### Слайд 2\n\nТекст недоступен.", text)
        self.assertIn("Ошибка: HTTP 404", text)
        self.assertIn("Предупреждение: Partial results", text)

    def test_handles_an_empty_report_and_escapes_slide_markup(self):
        self.assertIn("Презентации не найдены.", to_markdown({"topic": "ООП", "results": []}))
        deck = {"title": "Demo", "source_url": "https://speakerdeck.com/demo/page", "slides": [
            {"order": 1, "content": "1. <iframe>", "images": []},
        ]}
        self.assertIn(r"1\. \<iframe\>", to_markdown(deck))

    def test_html_report_is_self_contained_and_links_to_the_matching_slide(self):
        deck = {
            "title": "Object <oriented>",
            "source_url": "https://speakerdeck.com/demo/page",
            "slides": [
                {"order": 1, "content": "<script>alert(1)</script>", "images": ["https://example.com/image.jpg"]},
            ],
        }
        html = to_html({"topic": "ООП", "results": [
            {"presentation": deck, "matches": [{"order": 1, "excerpt": "Example"}]},
            {"title": "Missing", "url": "javascript:alert(1)", "error": "HTTP 404"},
        ]})
        self.assertIn('href="#deck-1-slide-1"', html)
        self.assertIn('id="deck-1-slide-1"', html)
        self.assertIn("Object &lt;oriented&gt;", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertIn('href="https://example.com/image.jpg"', html)
        self.assertIn("Ошибка: HTTP 404", html)
        self.assertNotIn("<script>", html)
        self.assertNotIn("<img", html)
        self.assertNotIn('href="javascript:', html)
