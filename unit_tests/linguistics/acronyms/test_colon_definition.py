'''
Tests that an acronym followed by its expansion after a colon, as in the title of a work
("HGIC: A Hand Gesture Based Interactive Control System [3]"), counts as defined.

Run:
    uv run python -m unittest unit_tests/linguistics/acronyms/test_colon_definition.py -v
'''
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "src"))

from unit_tests.linguistics.acronyms.test_names_and_described_acronyms import reported


class TestColonDefinition(unittest.TestCase):

    def test_title_of_a_work_defines_the_acronym(self):
        text = "Pierwszą metodą jest ta zaproponowana w pracy HGIC: A Hand Gesture Based Interactive Control System [3]."
        self.assertNotIn("HGIC", reported([text]))

    def test_later_use_after_the_colon_definition(self):
        first = "Pierwszą metodą jest ta zaproponowana w pracy HGIC: A Hand Gesture Based Interactive Control System [3]."
        later = "W przypadku systemu HGIC odrzucono nie samą bibliotekę MediaPipe, lecz oparte na niej sieci."
        self.assertNotIn("HGIC", reported([first, later]))

    def test_colon_without_matching_initials_is_not_a_definition(self):
        text = "Najważniejszy jest moduł IMU: Dane z czujnika trafiają do filtru Kalmana."
        self.assertIn("IMU", reported([text]))


if __name__ == '__main__':
    unittest.main()
