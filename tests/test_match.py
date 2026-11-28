import unittest
from dataclasses import dataclass

from edupage_api.utils import MatchUtil


@dataclass
class Person:
    name: str


class MatchUtilTests(unittest.TestCase):
    def setUp(self):
        self.people = [
            Person("Mgr. Anna Nováková"),
            Person("Mgr. Jan Novák"),
            Person("Petra Svobodová"),
        ]

    def test_normalize_ignores_case_accents_and_extra_whitespace(self):
        self.assertEqual(MatchUtil.normalize("  Nováková  "), "novakova")
        self.assertEqual(MatchUtil.normalize("Řeřicha"), "rericha")

    def test_exact_match_wins_over_partial_match(self):
        match = MatchUtil.best_match(self.people, "Jan Novák", ("name",))
        self.assertEqual(match.name, "Mgr. Jan Novák")

    def test_partial_and_accent_insensitive_match(self):
        match = MatchUtil.best_match(self.people, "novakova", ("name",))
        self.assertEqual(match.name, "Mgr. Anna Nováková")

    def test_surname_only_matches(self):
        match = MatchUtil.best_match(self.people, "svobodova", ("name",))
        self.assertEqual(match.name, "Petra Svobodová")

    def test_unknown_name_returns_none(self):
        self.assertIsNone(MatchUtil.best_match(self.people, "Dvořák", ("name",)))

    def test_empty_query_returns_none(self):
        self.assertIsNone(MatchUtil.best_match(self.people, "   ", ("name",)))


if __name__ == "__main__":
    unittest.main()