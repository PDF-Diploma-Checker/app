"""A bracket before a change of font ("DAgger (" + italic "Dataset Aggregation" + ")") is extracted once.

PyMuPDF's word "(Dataset" holds the bracket that ends the regular span; the bracket used to be added to the last word
of that span as well, "DAgger( (Dataset", and the contents entry no longer matched its heading (TOC_mismatch)."""
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "src"))

import pymupdf as fitz  # noqa: E402

from analysis.extraction.main_extractor import extractPDF  # noqa: E402
from analysis.extraction.raw_extraction.text_extractor import parse_text_block  # noqa: E402


def make_pdf(path):
    doc = fitz.open()
    page = doc.new_page()
    x, y, size = 72.0, 100.0, 11
    for text, font in (("Algorytm DAgger (", "helv"), ("Dataset Aggregation", "heit"), (")", "helv")):
        page.insert_text((x, y), text, fontname=font, fontsize=size)
        x += fitz.get_text_length(text, fontname=font, fontsize=size)
    doc.save(path)


class BracketBeforeItalicTest(unittest.TestCase):
    def test_the_bracket_is_not_doubled(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "bracket.pdf")
            make_pdf(path)
            doc = extractPDF(path)
        lines = [" ".join(span.text for span in line.spans)
                 for page in doc.pages for block in page.text_blocks for line in block.lines]
        text = " ".join(lines)
        self.assertIn("DAgger (Dataset Aggregation)", text)
        self.assertNotIn("DAgger(", text)


def raw_span(text, x0, x1, size=10.06, y0=418.16, y1=428.22):
    return {"text": text, "bbox": (x0, y0, x1, y1), "size": size, "font": "ArialMT", "flags": 0, "color": 0}


class BracketBeforeSmallerNameTest(unittest.TestCase):
    """The same font, but the model name is set slightly smaller than the brackets around it, so "(" is a span of its
    own and PyMuPDF's word "(multilingual-e5-large)," covers three spans. Positions as in a real thesis."""

    def test_the_bracket_is_not_doubled(self):
        line = {"bbox": (319.45, 418.16, 433.44, 428.22), "dir": (1, 0), "wmode": 0, "spans": [
            raw_span("e5", 319.45, 330.75), raw_span(" ", 330.75, 334.1), raw_span("(", 334.1, 337.48),
            raw_span("multilingual-e5-large", 337.53, 427.21, size=9.96, y0=418.23, y1=428.2),
            raw_span("),", 427.24, 433.44)]}
        block = {"number": 0, "type": 0, "bbox": line["bbox"], "lines": [line]}
        words = [(319.45, 418.16, 330.75, 428.22, "e5", 0, 0, 0),
                 (334.1, 418.16, 433.44, 428.22, "(multilingual-e5-large),", 0, 0, 1)]
        margins = {"left": 70.0, "right": 70.0, "top": 70.0, "bottom": 70.0}
        parsed = parse_text_block(block, words, 595.0, margins, 0.0, 0, [], False)[0]
        text = " ".join(span.text for row in parsed.lines for span in row.spans)
        self.assertEqual(text, "e5 (multilingual-e5-large),")


if __name__ == "__main__":
    unittest.main()
