import importlib.util
from io import BytesIO
import unittest
from unittest.mock import patch

from src.adapters.pdf import parse_bytes
from src.web_discovery import web_presentations


def pdf_document(width, height, title="Course material"):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    writer.add_metadata({"/Title": title})
    for text in ("Python classes", "Objects and methods"):
        page = writer.add_blank_page(width=width, height=height)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        content = DecodedStreamObject()
        content.set_data(f"BT /F1 20 Tf 40 100 Td ({text}) Tj ET".encode())
        page.replace_contents(content)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


@unittest.skipUnless(importlib.util.find_spec("pypdf"), "PDF dependency is not installed")
class PdfTest(unittest.TestCase):
    def test_extracts_landscape_pages_in_order_with_page_links(self):
        deck = parse_bytes(pdf_document(960, 540), "https://example.org/course.pdf#page=2")
        self.assertTrue(deck["presentation_like"])
        self.assertEqual(deck["title"], "Course material")
        self.assertEqual([slide["content"] for slide in deck["slides"]], ["Python classes", "Objects and methods"])
        self.assertEqual(deck["slides"][1]["page_url"], "https://example.org/course.pdf#page=2")

    def test_automatic_discovery_rejects_regular_portrait_pdf(self):
        url = "https://example.org/course.pdf"
        document = parse_bytes(pdf_document(595, 842), url)
        self.assertFalse(document["presentation_like"])
        other = "https://example.org/deck"
        deck = {"source_url": other, "title": "Python", "slides": [{"content": "Python classes"}]}
        with (
            patch("src.web_discovery.bing_candidates", return_value=[url, other]),
            patch("src.web_discovery.github_candidates", return_value=[]),
            patch("src.web_discovery.course_candidates", return_value=[]),
            patch("src.web_discovery.commons_candidates", return_value=[]),
            patch("src.web_discovery.parse_presentation", side_effect=[document, deck]),
        ):
            self.assertEqual(web_presentations("Python", 1), [deck])

    def test_portrait_powerpoint_handout_is_recognized_from_its_title(self):
        data = pdf_document(595, 842, title="Microsoft PowerPoint - Lecture 01")
        deck = parse_bytes(data, "https://example.org/course.pdf")
        self.assertTrue(deck["presentation_like"])
