'''
Foreign names and declined surnames must not be reported as typos, other misspelled capitalized words still must.

Run:
    uv run python -m unittest unit_tests/linguistics/typos/test_foreign_names.py -v
'''
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "src"))

from analysis.modules.linguistics.foreign_names import (bibliography_surnames, introduced_abbreviations,
                                                        is_bibliography_surname, is_name_with_particle)


def in_name(text, word):
    return is_name_with_particle(text, text.index(word), len(word))


class TestNameWithParticle(unittest.TestCase):

    def test_name_and_particle(self):
        text = "Stażyści z Politecnico di Torino (PoliTo) wzięli udział."
        for word in ("Politecnico", "di", "Torino"):
            with self.subTest(word=word):
                self.assertTrue(in_name(text, word))

    def test_two_particles(self):
        self.assertTrue(in_name("Metoda Jana van der Waalsa działa.", "Waalsa"))

    def test_typo_without_particle_reported(self):
        self.assertFalse(in_name("Badania w mieście Warszwa trwały rok.", "Warszwa"))

    def test_polish_preposition_is_not_a_particle(self):
        self.assertFalse(in_name("Przejazd z Gdańska do Warszwy trwał.", "Warszwy"))

    def test_punctuation_breaks_the_name(self):
        self.assertFalse(in_name("Opisał to Kowalsky, de Facto później.", "Kowalsky"))

    def test_small_letter_before_particle(self):
        self.assertFalse(in_name("Kopia plików de Gaulle.", "plików"))


class TestBibliographySurname(unittest.TestCase):

    def setUp(self):
        def block(text, is_bibliography):
            return SimpleNamespace(block=SimpleNamespace(is_bibliography=is_bibliography), contents=text)
        self.surnames = bibliography_surnames([
            block("O. KHATIB, M. Zaharia, J. Joyce, A. Smith. Efficient search, 2020.", True),
            block("Warszwa to miasto.", False),
        ])

    def test_declined_forms(self):
        for word in ("Khatib", "Khatiba", "Khatibowi", "Khatibem", "Zaharii", "Joyce'a", "Joyce’a", "Smitha"):
            with self.subTest(word=word):
                self.assertTrue(is_bibliography_surname(word, self.surnames))

    def test_typos_reported(self):
        for word in ("Khatbi", "Khatibx", "khatiba", "Warszwa"):
            with self.subTest(word=word):
                self.assertFalse(is_bibliography_surname(word, self.surnames))


class TestIntroducedAbbreviation(unittest.TestCase):

    def found(self, text):
        return introduced_abbreviations([SimpleNamespace(contents=text)])

    def test_abbreviations_after_their_names(self):
        text = ("Uczelnie: Aristotle University of Thessaloniki (AUTh), TU Dortmund, Politecnico di Torino "
                "(PoliTo), Universidade de Brasília (UnB), TU Wien.")
        self.assertEqual(self.found(text), {"AUTh", "PoliTo", "UnB"})

    def test_capitals_not_matching_the_name_reported(self):
        self.assertEqual(self.found("Biblioteka Google (TensorFlwo) działa."), set())

    def test_one_capital_is_a_word_not_an_abbreviation(self):
        self.assertEqual(self.found("Stolica Polski (Warszwa) leży nad Wisłą."), set())

    def test_the_previous_item_is_not_a_part_of_the_name(self):
        self.assertEqual(self.found("Uniwersytet, miasto (UnM)."), set())


if __name__ == "__main__":
    unittest.main()
