"""A number with letters glued to it (802.11ad, 0.6B) or written in a code font is not a decimal to correct."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from unit_tests.linguistics.decimal_point.test_decimal_point_extractor import (
    detected, make_paragraph, run_blocks)


class GluedLetters(unittest.TestCase):
    def test_designations_are_skipped(self):
        for text in ("Układ WLAN standardu 802.11ad zbiera dane.", "Modele 0.6B oraz 4B są duże."):
            with self.subTest(text=text):
                self.assertEqual(detected(text), {})

    def test_real_values_are_still_reported(self):
        for text, number in (("Deska ma 3.5cm grubości.", "3.5"), ("Zasięg wynosi 0.5m od czujnika.", "0.5"),
                             ("Napięcie 2.5V na wyjściu.", "2.5"), ("Czas to 1.5ms na klatkę.", "1.5"),
                             ("Przyjęto próg 0.5 dla danych.", "0.5")):
            with self.subTest(text=text):
                self.assertIn(number, detected(text))


class CodeFont(unittest.TestCase):
    def test_number_in_a_code_font_is_skipped(self):
        for font in ("t1xtt", "CMTT10", "NimbusMonL-Regu"):
            block = make_paragraph("Funkcja zwraca wartość 0.0 dla pustych danych.")
            next(w for w in block.block.words if w.text == "0.0").font = font
            with self.subTest(font=font):
                self.assertEqual(run_blocks([block]), {})


if __name__ == "__main__":
    unittest.main()
