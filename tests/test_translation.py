from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.catalog import catalog_page, index_web, open_index, save_deck, web_query
from src.matches import matching_slides
from src.query_planning import alternate_formulations
from src.translation import english_topic


QUERY = "условная вероятность"
TRANSLATION = "Conditional probability"


class TranslationTest(unittest.TestCase):
    def test_alternate_queries_preserve_compound_subjects(self):
        self.assertEqual(alternate_formulations("изобретение радио"), ("история радио", "развитие радио"))
        self.assertEqual(
            alternate_formulations("влияние загрязнения воздуха на здоровье"),
            ("последствия загрязнения воздуха на здоровье", "эффекты загрязнения воздуха на здоровье"),
        )
        self.assertEqual(alternate_formulations("машинное обучение"), ())

    def test_external_query_keeps_core_terms_and_preserves_short_topics(self):
        self.assertEqual(web_query("History of American origin", concise=True), "history american")
        self.assertEqual(web_query("Origins of life", concise=True), "origins life")
    def test_local_search_combines_original_and_translated_concepts(self):
        slides = [{"order": 1, "content": "Conditional probability under independence"}]
        with TemporaryDirectory() as directory:
            with (
                patch("src.catalog.DATABASE", Path(directory) / "index.sqlite3"),
                patch("src.keywords.english_topic", return_value=TRANSLATION),
                patch("src.catalog.web_presentations") as web,
            ):
                english = {"title": "Lecture", "slides": slides}
                russian = {"title": "Лекция", "slides": [{"content": "Условная вероятность событий"}]}
                with closing(open_index()) as database:
                    save_deck(database, "https://example.org/en", english)
                    save_deck(database, "https://example.org/ru", russian)
                page = catalog_page(0, topic=QUERY)
                self.assertEqual(page["query_translation"], TRANSLATION)
                self.assertEqual({item["url"] for item in page["items"]}, {
                    "https://example.org/en", "https://example.org/ru",
                })
                self.assertEqual(matching_slides(QUERY, english), [
                    {"order": 1, "excerpt": "Conditional probability under independence"},
                ])
                web.assert_not_called()

    def test_online_search_passes_both_formulations(self):
        with TemporaryDirectory() as directory:
            with (
                patch("src.catalog.DATABASE", Path(directory) / "index.sqlite3"),
                patch("src.keywords.english_topic", return_value=TRANSLATION),
                patch("src.catalog.web_presentations", return_value=[]) as search,
            ):
                index_web(QUERY, 2)
        search.assert_called_once_with("conditional probability", 2, exclude=(), localized_query=QUERY)

    def test_missing_model_leaves_query_unchanged(self):
        english_topic.cache_clear()
        try:
            with patch("src.translation.load_model", return_value=None):
                self.assertIsNone(english_topic("вне словаря"))
        finally:
            english_topic.cache_clear()
