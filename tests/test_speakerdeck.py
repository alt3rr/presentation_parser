import ssl
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from src.adapters import speakerdeck


DECK_ID = "0123456789abcdef0123456789abcdef"
URL = "https://speakerdeck.com/author/example"
IMAGE_ROOT = f"https://files.speakerdeck.com/presentations/{DECK_ID}"


def page(html):
    result = speakerdeck.DeckPage()
    result.feed(html)
    result.close()
    return result


class SpeakerDeckTest(unittest.TestCase):
    def test_explains_download_failures(self):
        for error, message in (
            (HTTPError(URL, 404, "Not Found", None, None), "HTTP 404"),
            (URLError(TimeoutError()), "Timed out"),
            (TimeoutError(), "Timed out"),
            (URLError(ssl.SSLCertVerificationError("expired")), "TLS certificate"),
        ):
            with self.subTest(error=error):
                with patch("src.http.urlopen", side_effect=error), patch("src.http.sleep"), patch("src.http.WINDOWS", False):
                    with self.assertRaisesRegex(OSError, message):
                        speakerdeck.fetch_page(URL)

    def test_orders_slides_and_keeps_slides_without_transcript(self):
        deck = page(f"""
            <meta property="og:title" content="Example &amp; demo">
            <div class="speakerdeck-embed" data-id="{DECK_ID}"></div>
            <div class="slide-transcript">
                <h3><a href="{IMAGE_ROOT}/slide_0.jpg">Heading</a></h3>
                Rest of the text
            </div>
        """)
        player = page(f"""
            <div data-url="{IMAGE_ROOT}/slide_1.jpg?123"></div>
            <div data-url="{IMAGE_ROOT}/slide_0.jpg?122"></div>
        """)

        with patch.object(speakerdeck, "fetch_page", side_effect=[deck, player]):
            result = speakerdeck.parse(URL)

        self.assertEqual(result["title"], "Example & demo")
        self.assertEqual(
            result["slides"],
            [
                {
                    "order": 1,
                    "content": "Heading Rest of the text",
                    "images": [f"{IMAGE_ROOT}/slide_0.jpg?122"],
                },
                {
                    "order": 2,
                    "content": "",
                    "images": [f"{IMAGE_ROOT}/slide_1.jpg?123"],
                },
            ],
        )

    def test_reports_a_missing_slide_in_the_player(self):
        deck = page(f"""
            <meta property="og:title" content="Example">
            <div class="speakerdeck-embed" data-id="{DECK_ID}"></div>
        """)
        player = page(f"""
            <div data-url="{IMAGE_ROOT}/slide_0.jpg"></div>
            <div data-url="{IMAGE_ROOT}/slide_2.jpg"></div>
        """)

        with patch.object(speakerdeck, "fetch_page", side_effect=[deck, player]):
            with self.assertRaisesRegex(ValueError, "contiguous slide list"):
                speakerdeck.parse(URL)
