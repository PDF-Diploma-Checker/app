"""The literature review as a section of the introduction."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


try:
    from analysis.modules.llm.run_sota import literature_sections
except ImportError as e:     # the build of the CI has no AI libraries
    raise unittest.SkipTest(f"AI libraries are not available: {e}")


class LiteratureSection(unittest.TestCase):
    def test_section_of_the_introduction_is_found_with_its_subsections(self):
        blocks = [SimpleNamespace(type=kind, content=text) for kind, text in (
            ("heading", "1. WSTĘP I CEL PRACY"),
            ("heading", "1.1. Przegląd literatury"),
            ("heading", "1.1.1. Systemy wspomagania"),
            ("paragraph", "Opis istniejących rozwiązań [1]."),
            ("heading", "1.2. Cel i zakres pracy"),
            ("paragraph", "Celem jest budowa pojazdu."))]

        sections = literature_sections(SimpleNamespace(logical_blocks=blocks), 5)

        self.assertEqual([(s.id, s.title) for s in sections], [(5, "1.1. Przegląd literatury")])
        self.assertIn("rozwiązań [1]", sections[0].content)
        self.assertNotIn("budowa pojazdu", sections[0].content)


if __name__ == "__main__":
    unittest.main()
