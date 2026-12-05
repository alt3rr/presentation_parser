import json
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src.main import main
from src.topic import parse_topic


class TopicTest(unittest.TestCase):
    def run_topic(self, candidates, outcomes, expected_status):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            args = ["parser", "parse-topic", "Python basics", "--limit", "3", "--output", str(output)]
            with (
                patch.object(sys, "argv", args),
                patch("src.topic.catalog.DATABASE") as database,
                patch("src.topic.catalog.cached_presentation", return_value=None),
                patch("src.topic.catalog.index_web", return_value=[]),
                patch("src.topic.catalog.index_catalog", return_value={"errors": [], "discovered": []}) as index,
                patch("src.topic.search_presentations", return_value=candidates) as search,
                patch("src.topic.parse_presentation", side_effect=outcomes) as parse,
            ):
                database.is_file.return_value = bool(candidates)
                self.assertEqual(main(), expected_status)
            if candidates:
                search.assert_called_once_with("Python basics", 20)
            else:
                search.assert_not_called()
            index.assert_called_once_with(
                3 - sum(not isinstance(outcome, Exception) for outcome in outcomes),
                "Python basics",
                exclude={item["url"] for item in candidates},
            )
            self.assertEqual([call.args[0] for call in parse.call_args_list],
                             [candidate["url"] for candidate in candidates])
            return json.loads(output.read_text(encoding="utf-8"))

    def test_continues_after_one_presentation_fails(self):
        candidates = [
            {"title": "Failed", "url": "https://speakerdeck.com/demo/failed"},
            {"title": "Success", "url": "https://speakerdeck.com/demo/success"},
        ]
        slides = {"slides": [{"order": 1, "content": "Python basics", "images": []}]}
        report = self.run_topic(candidates, [OSError("download failed"), slides], 1)
        self.assertEqual(report, {"topic": "Python basics", "results": [
            {**candidates[0], "error": "download failed"},
            {**candidates[1], "presentation": slides, "matches": [{"order": 1, "excerpt": "Python basics"}]},
        ]})

    def test_no_candidates_produces_an_empty_report(self):
        self.assertEqual(self.run_topic([], [], 0), {"topic": "Python basics", "results": []})

    def test_all_candidates_succeed(self):
        candidate = {"title": "Success", "url": "https://speakerdeck.com/demo/success"}
        presentation = {"slides": [{"order": 1, "content": "Python basics", "images": []}]}
        report = self.run_topic([candidate], [presentation], 0)
        self.assertEqual(report["results"], [
            {**candidate, "presentation": presentation, "matches": [{"order": 1, "excerpt": "Python basics"}]},
        ])

    def test_supplements_local_hits_and_preserves_provider_matches(self):
        local = {"title": "Local", "url": "https://speakerdeck.com/demo/local"}
        remote = {
            "title": "Remote",
            "url": "https://speakerdeck.com/demo/remote",
            "presentation": {"slides": []},
        }
        with (
            patch("src.topic.catalog.DATABASE") as database,
            patch("src.topic.search_presentations", return_value=[local]),
            patch("src.topic.catalog.cached_presentation", return_value={"title": "Kotlin", "slides": []}),
            patch("src.topic.catalog.index_web", return_value=[]),
            patch("src.topic.catalog.index_catalog", return_value={"errors": [], "discovered": [remote]}) as collect,
        ):
            database.is_file.return_value = True
            report = parse_topic("Kotlin", 2)
            collect.assert_called_once_with(1, "Kotlin", exclude={local["url"]})
            collect.side_effect = OSError("network unavailable")
            partial = parse_topic("Kotlin", 2)

        self.assertEqual(report["results"], [{**local, "presentation": {"title": "Kotlin", "slides": []}}, remote])
        self.assertEqual(partial["results"], [{**local, "presentation": {"title": "Kotlin", "slides": []}}])
        self.assertEqual(partial["warning"], "network unavailable")

    def test_new_only_excludes_saved_presentations_without_reading_local_results(self):
        cached_url = "https://speakerdeck.com/demo/old"
        remote = {
            "title": "Fresh lecture",
            "url": "https://courses.example.org/fresh.pdf",
            "presentation": {"slides": [{"order": 1, "content": "Kotlin functions"}]},
        }
        with (
            patch("src.topic.search_presentations") as local,
            patch("src.topic.catalog.saved_urls", return_value={cached_url}),
            patch("src.topic.catalog.index_web", return_value=[remote]) as index,
            patch("src.topic.catalog.index_catalog") as fallback,
        ):
            report = parse_topic("Kotlin", 1, new_only=True)
        local.assert_not_called()
        fallback.assert_not_called()
        index.assert_called_once_with("Kotlin", 1, exclude={cached_url})
        self.assertEqual(report["results"][0]["url"], remote["url"])

    def test_loose_catalog_hits_do_not_block_web_search(self):
        candidate = {"url": "https://speakerdeck.com/demo/unrelated", "title": "Computer history"}
        deck = {
            "title": "Computer history", "source_url": candidate["url"],
            "slides": [
                {"order": 1, "content": "The history of hardware begins with early mechanical computers."},
                {"order": 2, "content": "See the workshop schedule in Russia."},
            ],
        }
        messages = []
        with (
            patch("src.topic.catalog.DATABASE") as database,
            patch("src.topic.search_presentations", return_value=[candidate]),
            patch("src.topic.catalog.cached_presentation", return_value=deck),
            patch("src.topic.catalog.index_web", return_value=[]) as index,
            patch("src.topic.catalog.index_catalog", return_value={"errors": [], "discovered": []}),
        ):
            database.is_file.return_value = True
            report = parse_topic("history of Russia", 1, log=messages.append)
        self.assertEqual(report["results"], [])
        index.assert_called_once_with("history of Russia", 1, exclude={candidate["url"]}, log=unittest.mock.ANY)
        self.assertTrue(any("Пропущено:" in message for message in messages))
        self.assertIn("Ищем в интернете. Нужно ещё: 1.", messages)
