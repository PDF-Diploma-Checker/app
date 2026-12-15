"""How the text is split into paragraphs, list items, captions and titles, on invented layouts typeset with three
LaTeX compilers. The cases are in layout_cases.py; layout_<compiler>.pdf next to this file holds all of them,
bookmarked by name (made by generate_pdfs.py)."""
import re
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(HERE))

import pymupdf  # noqa: E402

from layout_cases import CASES  # noqa: E402

COMPILERS = ("pdflatex", "xelatex", "lualatex")

# not split as written, on purpose or not worth a rule of its own
KNOWN_GAPS = {
    # a short line with no full stop and space under it: a display formula leaves the same space
    ("krotki_bez_kropki_z_odstepem", "pdflatex"),
    ("krotki_bez_kropki_z_odstepem", "xelatex"),
    ("krotki_bez_kropki_z_odstepem", "lualatex"),
    # the forced line break leaves a short line before "3.", which then reads as a list
    ("falszywa_lista_liczba", "xelatex"),
}


def squeeze(text):
    """The letters only: compilers differ in ligatures, hyphens and the spaces they leave in a PDF."""
    text = text.replace("ﬁ", "fi").replace("ﬂ", "fl")
    return re.sub(r"[\s\-‐]+", "", text)


def split(path):
    """The units of the document (the text of every block, and of every item of a list) and its formulas."""
    from analysis.extraction.main_extractor import extractPDF
    from analysis.extraction.linguistics_conversion.converter_linguistics_clean import PDFMapper

    units = []
    document = PDFMapper().map_to_schema(extractPDF(str(path)))
    for block in document.logical_blocks:
        items = getattr(block, "items", None)
        if block.type == "list" and items:
            units.extend(item.text for item in items)
        else:
            units.append(getattr(block, "content", "") or "")
    formulas = [a.text for a in document.floating_elements.page_artifacts if a.type.startswith("math")]
    return units, formulas


def cut_cases(compiler, folder):
    """Saves the pages of every case as a document of its own: {case name: path}."""
    paths = {}
    with pymupdf.open(HERE / f"layout_{compiler}.pdf") as merged:
        bookmarks = merged.get_toc()
        ends = [page - 1 for _, _, page in bookmarks[1:]] + [merged.page_count]
        for (_, name, start), end in zip(bookmarks, ends):
            with pymupdf.open() as part:
                part.insert_pdf(merged, from_page=start - 1, to_page=end - 1)
                paths[name] = Path(folder) / f"{name}_{compiler}.pdf"
                part.save(paths[name])
    return paths


def is_unit(kind, start, end, units):
    start, end = squeeze(start), squeeze(end)
    for unit in map(squeeze, units):
        # an item may still carry its marker
        starts = unit.startswith(start) or (kind == "L" and start in unit[:len(start) + 3])
        if starts and unit.endswith(end):
            return True
    return False


class LayoutSplitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.paths = {compiler: cut_cases(compiler, folder.name) for compiler in COMPILERS}

    def test_every_case_is_split_as_expected(self):
        for name, (_, expected, options) in CASES.items():
            for compiler in COMPILERS:
                if (name, compiler) in KNOWN_GAPS:
                    continue
                with self.subTest(case=name, compiler=compiler):
                    units, formulas = split(self.paths[compiler][name])
                    missing = [f"{start} … {end}" for kind, start, end in expected
                               if not is_unit(kind, start, end, units)]
                    self.assertEqual(missing, [], "units found: " + repr([unit[:60] for unit in units]))
                    for fragment in options.get("formulas", []):
                        self.assertIn(fragment, squeeze("".join(formulas)), "not taken as a formula")
                        self.assertNotIn(fragment, squeeze(" ".join(units)), "formula left in the text")


if __name__ == "__main__":
    unittest.main()
