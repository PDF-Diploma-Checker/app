"""Lines of a long footnote which look like ordinary text (a list of addresses starting with capital letters) are
footnotes when they stand under the footnote rule and its number is used in the text of the page."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

import pymupdf as fitz  # noqa: E402

NOTES = ("Alfa (2) - first address,", "Beta (3) - second address,", "Gamma (1) - third address.")


def extract(marker="1", rule=True, table_border=False, below_size=8, below=NOTES, gap=0):
    from analysis.extraction.main_extractor import extractPDF
    with tempfile.TemporaryDirectory() as tmp:
        cwd = os.getcwd()
        os.chdir(tmp)       # the extraction writes the images next to the current folder
        try:
            doc = fitz.open()
            page = doc.new_page()
            for i in range(14):
                page.insert_text((72, 90 + 20 * i), "Ordinary text of the thesis which fills the line of the page "
                                                    "and is long enough here.", fontsize=11)
            page.insert_text((72, 400), "Tests were made on eight sites", fontsize=11)
            page.insert_text((225, 395), marker, fontsize=7)
            if rule:
                page.draw_line((72, 640), (230, 640), width=0.4)
            if table_border:
                page.draw_line((230, 620), (230, 660), width=0.4)
            page.insert_text((84, 650), "1", fontsize=6)
            page.insert_text((88, 654), "Start pages of the search:", fontsize=8)
            for i, line in enumerate(below):
                page.insert_text((72, 672 + gap + 18 * i), line, fontsize=below_size)
            page.insert_text((295, 800), "12", fontsize=11)
            doc.save("footnote.pdf")
            doc.close()
            data = extractPDF("footnote.pdf")
        finally:
            os.chdir(cwd)
    return {" ".join(s.text for line in b.lines for s in line.spans).strip(): b.block_type
            for b in data.pages[0].text_blocks}


def footnotes(blocks, lines=NOTES):
    return [blocks[line] == "footnote" for line in lines]


class FootnoteRuleTest(unittest.TestCase):
    def test_all_lines_under_the_rule_are_footnotes(self):
        blocks = extract()
        self.assertEqual(footnotes(blocks), [True, True, True])
        self.assertNotEqual(blocks["12"], "footnote")

    def test_without_the_rule_nothing_changes(self):
        self.assertEqual(footnotes(extract(rule=False)), [False, False, False])

    def test_the_number_must_be_used_in_the_text(self):
        self.assertEqual(footnotes(extract(marker="7")), [False, False, False])

    def test_a_border_of_a_table_is_not_the_rule(self):
        self.assertEqual(footnotes(extract(table_border=True)), [False, False, False])

    def test_larger_text_and_captions_below_are_not_footnotes(self):
        self.assertEqual(footnotes(extract(below_size=11)), [False, False, False])
        caption = ("Tabela 2.1. Wyniki",)
        self.assertEqual(footnotes(extract(below=caption), caption), [False])


class FloatBelowFootnotesTest(unittest.TestCase):
    def test_small_text_after_a_wider_gap_is_not_a_footnote(self):
        # LaTeX puts a table of the page bottom under the footnotes
        self.assertEqual(footnotes(extract(gap=30)), [False, False, False])


if __name__ == "__main__":
    unittest.main()
