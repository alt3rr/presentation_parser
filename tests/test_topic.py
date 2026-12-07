import json
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import ANY, patch

from src.export import to_html, to_markdown
from src.main import main
from src.keywords import topic_patterns
from src.topic import parse_topic, refresh_previews
from src.web_discovery import document_matches


class TopicTest(unittest.TestCase):
    def test_incidental_match_late_in_deck_does_not_count_as_the_topic(self):
        patterns = topic_patterns("first man in space")
        deck = {
            "title": "Game Theory",
            "slides": [
                {"content": "Game theory"}, {"content": "Strategic games"},
                {"content": "First, let us define the policy space."},
                {"content": "First, consider a second policy space."},
            ],
        }
        self.assertFalse(document_matches(deck, patterns))

    def test_full_topic_repeated_on_body_slides_can_still_match(self):
        patterns = topic_patterns("renewable energy storage")
        deck = {
            "title": "Energy systems",
            "slides": [
                {"content": "Course plan"}, {"content": "Goals"},
                {"content": "Renewable energy storage with hydrogen"},
                {"content": "Discussion of batteries for renewable energy storage"},
            ],
        }
        self.assertTrue(document_matches(deck, patterns))
        deck["slides"].pop()
        self.assertFalse(document_matches(deck, patterns))

    def test_upgrades_cached_text_only_deck_and_reuses_the_updated_payload(self):
        url = "https://theslide.ru/ekonomika/dengi"
        cached = {"source_url": url, "format": "theslide", "slides": [{"order": 1, "content": "Деньги"}]}
        refreshed = {**cached, "slides": [{**cached["slides"][0], "preview_url": "https://theslide.ru/img/thumbs/a.jpg"}]}
        with (
            patch("src.topic.parse_presentation", return_value=refreshed) as parse,
            patch("src.topic.catalog.index_presentation") as save,
        ):
            self.assertEqual(refresh_previews(url, cached, lambda _: None), refreshed)
            self.assertEqual(refresh_previews(url, refreshed, lambda _: None), refreshed)
        parse.assert_called_once_with(url)
        save.assert_called_once_with(refreshed)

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
                on_partial=ANY,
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
            collect.assert_called_once_with(1, "Kotlin", exclude={local["url"]}, on_partial=ANY)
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
        index.assert_called_once_with("Kotlin", 1, exclude={cached_url}, on_partial=ANY)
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
        index.assert_called_once_with("history of Russia", 1, exclude={candidate["url"]}, log=ANY, on_partial=ANY)
        self.assertTrue(any("Пропущено:" in message for message in messages))
        self.assertIn("Ищем в интернете. Нужно ещё: 1.", messages)

    def test_ranks_parsed_partial_results_and_omits_them_when_the_topic_matches(self):
        def deck(slug, title, content):
            return {
                "source_url": f"https://example.org/{slug}.pptx", "title": title,
                "slides": [{"order": 1, "content": content, "images": []}],
            }

        weaker = deck("america", "Colonial America", "This lecture covers colonial America.")
        closer = deck("colonial", "Colonial America", "Colonial America and European settlement.")
        unrelated = deck("wikimedia", "North America Wikimedia", "Future of Wikimedia in North America.")
        exact = deck("exact", "History of early colonial America", "History of early colonial America and trade.")

        def web(topic, limit, *, exclude, on_partial):
            for candidate in (weaker, unrelated, closer, closer):
                on_partial(candidate)
            return []

        with (
            patch("src.topic.catalog.DATABASE") as database,
            patch("src.topic.catalog.index_web", side_effect=web),
            patch("src.topic.catalog.index_catalog", return_value={"errors": [], "discovered": []}) as platform,
        ):
            database.is_file.return_value = False
            report = parse_topic("history of early colonial European America", 2)
            platform.return_value["discovered"] = [
                {"url": exact["source_url"], "title": exact["title"], "presentation": exact},
            ]
            exact_report = parse_topic("history of early colonial European America", 2)

        self.assertEqual(report["results"], [])
        self.assertEqual([item["presentation"] for item in report["related_presentations"]], [closer, weaker])
        self.assertEqual(report["related_presentations"][0]["matched_terms"], ["colonial", "european", "america"])
        self.assertEqual(report["related_presentations"][0]["matches"][0]["order"], 1)
        self.assertIn("## Похожие презентации", to_markdown(report))
        self.assertIn('href="#related-1-slide-1"', to_html(report))
        self.assertNotIn("related_presentations", exact_report)

    def test_alternate_formulation_produces_related_slides(self):
        deck = {
            "title": "История радио",
            "source_url": "https://example.org/radio.pptx",
            "slides": [{"order": 1, "content": "История радио и первые радиопередачи."}],
        }

        def web(topic, limit, *, exclude, on_partial):
            self.assertTrue(on_partial(deck))
            return []

        with (
            patch("src.topic.catalog.DATABASE") as database,
            patch("src.keywords.english_topic", return_value="invention of radio"),
            patch("src.topic.catalog.index_web", side_effect=web),
            patch("src.topic.catalog.index_catalog", return_value={"errors": [], "discovered": []}),
        ):
            database.is_file.return_value = False
            report = parse_topic("изобретение радио", 3)

        self.assertEqual(report["results"], [])
        item, = report["related_presentations"]
        self.assertEqual(item["matched_terms"], ["история", "радио"])
        self.assertEqual(item["matches"][0]["order"], 1)
