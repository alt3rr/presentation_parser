import unittest

from src.matches import matching_slides


class MatchTest(unittest.TestCase):
    def test_excerpts_require_enough_concepts_close_together(self):
        deck = {"slides": [
            {"order": 1, "content": "Python workshop"},
            {"order": 2, "content": "Python recursion example"},
            {"order": 3, "content": "Pythonesque introduction"},
            {"order": 4, "content": "Recursion in data structures"},
            {"order": 5, "content": "Python " + ("unrelated words " * 10) + "recursion"},
        ]}
        self.assertEqual([match["order"] for match in matching_slides("Python recursion", deck)], [2])

    def test_recognizes_oop_phrase_and_keeps_excerpt_near_hit(self):
        prefix = "A description from a preceding part of the slide. " * 8
        deck = {"slides": [
            {"order": 1, "content": "Loop and pool are unrelated to the requested acronym."},
            {"order": 2, "content": prefix + "Object-oriented programming uses classes. " + prefix},
        ]}
        matches = matching_slides("что такое ООП", deck)
        self.assertEqual([match["order"] for match in matches], [2])
        self.assertIn("Object-oriented programming", matches[0]["excerpt"])
        self.assertLessEqual(len(matches[0]["excerpt"]), 182)
