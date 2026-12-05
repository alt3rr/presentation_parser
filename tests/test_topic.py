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
                search.assert_called_once_with("Python basics", 3)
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
            patch("src.topic.catalog.cached_presentation", return_value={"slides": []}),
            patch("src.topic.catalog.index_web", return_value=[]),
            patch("src.topic.catalog.index_catalog", return_value={"errors": [], "discovered": [remote]}) as collect,
        ):
            database.is_file.return_value = True
            report = parse_topic("Kotlin", 2)
            collect.assert_called_once_with(1, "Kotlin", exclude={local["url"]})
            collect.side_effect = OSError("network unavailable")
            partial = parse_topic("Kotlin", 2)

        self.assertEqual(report["results"], [{**local, "presentation": {"slides": []}}, remote])
        self.assertEqual(partial["results"], [{**local, "presentation": {"slides": []}}])
        self.assertEqual(partial["warning"], "network unavailable")
