import unittest

from src.export import to_markdown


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
