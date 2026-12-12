"""The last line of a sentence made mostly of numbers and brackets is text, not a formula. Dropped as a formula it
glued the unfinished sentence to the next paragraph and a missing comma was reported there."""
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

import pymupdf as fitz  # noqa: E402

CLOSING = "(81,25) i model-x-2.5B (79,10)."


def extract(line_x, line=CLOSING, before="the best results were given only by two larger models: model-x-7B"):
    from analysis.extraction.main_extractor import extractPDF
    from analysis.extraction.linguistics_conversion.converter_linguistics_clean import PDFMapper
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "closing.pdf")
        doc = fitz.open()
        page = doc.new_page()
        for x, y, text in (
            (72, 80, "Ordinary text of the thesis which fills the whole line of the page and is long enough,"),
            (72, 101, before),
            (line_x, 130, line),
            (108, 160, "Because every task holds pages in many languages, both results matter here."),
        ):
            page.insert_text((x, y), text, fontsize=11, fontname="helv")
        doc.save(path)
        doc.close()
        return PDFMapper().map_to_schema(extractPDF(path))


def texts(mapped):
    return [block.content for block in mapped.logical_blocks]


def formulas(mapped):
    return [a.text for a in mapped.floating_elements.page_artifacts if a.type.startswith("math")]


class NumericClosingLineTest(unittest.TestCase):
    def test_the_line_stays_at_the_end_of_its_sentence(self):
        mapped = extract(72)
        self.assertTrue(any("model-x-7B " + CLOSING in text for text in texts(mapped)), texts(mapped))
        self.assertFalse(any("model-x-7B Because" in text for text in texts(mapped)), texts(mapped))
        self.assertEqual(formulas(mapped), [])

    def test_a_centred_line_is_still_a_formula(self):
        self.assertEqual(formulas(extract(220)), [CLOSING])

    def test_a_line_with_an_operator_is_still_a_formula(self):
        line = "(81,25) + x (79,10) = 160,35."
        self.assertEqual(formulas(extract(72, line)), [line])

    def test_a_line_after_a_finished_sentence_is_still_a_formula(self):
        self.assertEqual(formulas(extract(72, before="The results are listed below.")), [CLOSING])


if __name__ == "__main__":
    unittest.main()
