"""False remarks found in the report of one thesis."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from analysis.modules.linguistics.bibliography_check import extract_fields
from analysis.modules.linguistics.iso_and_bibtex_check import date_formats_match

try:
    from analysis.modules.llm.linguistic_review import repeated_terms
except ImportError:     # the build of the CI has no AI libraries
    repeated_terms = None



def _formats(found):
    return [next(iter(date.values())) for date in found]


class BibliographyDates(unittest.TestCase):
    def test_visited_on_is_the_access_date(self):
        fields = extract_fields("OPENCV. Detection of ArUco Markers [online]. (visited on 2026-10-30). "
                                "Available from: https://example.org/aruco.html.")
        self.assertEqual(next(iter(fields["access_date"][2])), "2026-10-30")

    def test_year_and_month_agree_with_the_full_iso_date(self):
        fields = extract_fields("TEAM. Safety Report [online]. 2021 -02. (visited on 2026-11-03).")
        self.assertEqual(_formats(fields["date"]), ["yyyy-mm"])
        self.assertTrue(date_formats_match("yyyy-mm", "yyyy-mm-dd"))


@unittest.skipIf(repeated_terms is None, "AI libraries are not available")
class RepeatedTerms(unittest.TestCase):
    def test_a_word_used_in_many_places_is_a_term(self):
        words = ["progowanie", "progowaniu", "progowania", "czworokątu", "czworokątu"]
        matches = [SimpleNamespace(content=word, category="TYPOS") for word in words]
        self.assertEqual(repeated_terms(matches), {"progowan"})


if __name__ == "__main__":
    unittest.main()
