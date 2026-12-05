import subprocess
import unittest
from unittest.mock import patch

from src.parser import parse_presentation


URL = "https://speakerdeck.com/author/demo"
ROOT = "https://files.speakerdeck.com/presentations/demo"


class OcrTest(unittest.TestCase):
    def test_only_reads_missing_text_and_preserves_partial_success(self):
        deck = {
            "source_url": URL,
            "title": "Слайды",
            "slides": [
                {"content": "Existing text", "images": [ROOT + "/covered.jpg"]},
                {"content": "", "images": ["https://example.com/outside.png", ROOT + "/first.jpg"]},
                {"content": "", "images": [ROOT + "/second.jpg"]},
                {"content": "", "images": [ROOT + "/third.jpg"]},
            ],
        }
        with (
            patch("src.parser.speakerdeck.parse", return_value=deck),
            patch("src.ocr.sys.platform", "win32"),
            patch("src.ocr.shutil.which", return_value="powershell.exe"),
            patch("src.ocr.MAX_SLIDES", 2),
            patch("src.ocr.recognize", side_effect=[subprocess.TimeoutExpired("ocr", 30), "Распознано"]) as recognize,
        ):
            result = parse_presentation(URL)

        self.assertEqual(result["slides"][0]["content"], "Existing text")
        self.assertEqual(result["slides"][1]["content"], "")
        self.assertEqual(result["slides"][2]["text_source"], "ocr")
        self.assertEqual(result["slides"][2]["content"], "Распознано")
        self.assertEqual(result["slides"][3]["content"], "")
        self.assertEqual(result["ocr"], {"eligible": 3, "attempted": 2, "recognized": 1, "failed": 1})
        self.assertEqual([call.args for call in recognize.call_args_list], [
            (ROOT + "/first.jpg", "powershell.exe", "ru"),
            (ROOT + "/second.jpg", "powershell.exe", "ru"),
        ])

    def test_parse_succeeds_when_engine_cannot_be_started(self):
        deck = {"title": "Demo", "source_url": URL, "slides": [{"content": "", "images": [ROOT + "/slide.jpg"]}]}
        with (
            patch("src.parser.speakerdeck.parse", return_value=deck),
            patch("src.ocr.shutil.which", return_value=None),
        ):
            result = parse_presentation(URL)
        self.assertTrue(result["ocr"]["unavailable"])
        self.assertEqual(result["slides"][0]["content"], "")
