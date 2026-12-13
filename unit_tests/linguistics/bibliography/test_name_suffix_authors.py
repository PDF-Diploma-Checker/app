import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'src'))

from analysis.modules.linguistics.bibliography_check import extract_authors
from unit_tests.linguistics.bibliography.test_corporate_authors import bibliography_matches


class NameSuffixAuthorsTest(unittest.TestCase):
    """'Tidwell Jr. R. S.' is a surname with a suffix and initials, not a given name and a surname."""

    def test_suffix_after_surname_keeps_surname_initials_format(self):
        for text, author in (
                ('Tidwell Jr. R. S.: An Accelerometer-Based Gesture Recognition System. 2015.', 'Tidwell Jr. R. S.'),
                ('Smith Sr. J.: Title. 2010.', 'Smith Sr. J.'),
                ('King III M. L.: Title. 1963.', 'King III M. L.')):
            with self.subTest(text=text):
                self.assertEqual(extract_authors(text, text, set())[:2], (author, 'Nowak J.'))

    def test_suffix_is_not_a_surname_even_for_a_known_person(self):
        text = 'Tidwell Jr. R. S.: Title. 2015.'
        self.assertEqual(extract_authors(text, text, {'Tidwell Jr'})[1], 'Nowak J.')

    def test_plain_formats_unchanged(self):
        for text, fmt in (('Nowak J., Kowalski A.: Title. 2020.', 'Nowak J.'),
                          ('Jan Nowak: Title. 2020.', 'Jan Nowak')):
            with self.subTest(text=text):
                self.assertEqual(extract_authors(text, text, set())[1], fmt)

    def test_entry_with_suffix_is_coherent_with_initials_entries(self):
        entries = [
            'Zhang F., Bazarevsky V.: MediaPipe Hands: On-device Real-time Hand Tracking. arXiv preprint, 2020.',
            'Tidwell Jr. R. S.: An Accelerometer-Based Gesture Recognition System. Praca magisterska, 2015.',
            'Khatib O.: Real-Time Obstacle Avoidance for Manipulators and Mobile Robots. 1986.',
            'Reynolds C. W.: Flocks, herds and schools: A distributed behavioral model. 1987.',
        ]
        matches = bibliography_matches(entries)
        self.assertFalse([m for m in matches if m.category == 'AUTHOR_FORMAT_COHERENCE'])


if __name__ == '__main__':
    unittest.main()
