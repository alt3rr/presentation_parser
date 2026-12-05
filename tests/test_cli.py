import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.main import main


URL = "https://speakerdeck.com/author/example"


class CliTest(unittest.TestCase):
    def run_cli(self, output):
        args = ["parser", "parse", "--url", URL, "--output", str(output)]
        with patch("sys.argv", args), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
            return main(), errors

    def test_saves_json_with_unicode(self):
        presentation = {"source_url": URL, "title": "\u0421\u043b\u0430\u0439\u0434", "slides": []}
        with TemporaryDirectory() as directory:
            output = Path(directory) / "deck.json"
            output.write_text("old", encoding="utf-8")
            with patch("src.parser.speakerdeck.parse", return_value=presentation) as parse:
                status, errors = self.run_cli(output)
            self.assertEqual(status, 0, errors.getvalue())
            parse.assert_called_once_with(URL)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), presentation)
            self.assertEqual(list(Path(directory).iterdir()), [output])

    def test_fetch_failure_keeps_previous_output(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "deck.json"
            output.write_text("previous result", encoding="utf-8")
            with patch("src.parser.speakerdeck.parse", side_effect=OSError("download failed")):
                status, errors = self.run_cli(output)
            self.assertEqual(status, 1)
            self.assertIn("download failed", errors.getvalue())
            self.assertEqual(output.read_text(encoding="utf-8"), "previous result")

    def test_replace_failure_cleans_up_temporary_file(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "deck.json"
            output.mkdir()
            with patch("src.parser.speakerdeck.parse", return_value={"slides": []}):
                status, errors = self.run_cli(output)
            self.assertEqual(status, 1)
            self.assertIn("Error:", errors.getvalue())
            self.assertEqual(list(Path(directory).iterdir()), [output])
