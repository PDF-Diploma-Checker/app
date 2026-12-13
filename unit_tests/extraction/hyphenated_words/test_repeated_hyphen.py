'''A compound broken at its hyphen may have the hyphen written again on the next line ("bge-" / "-reranker"). That
line is the rest of the word, not an item of a dash list.

Run:
    uv run python -m unittest unit_tests/extraction/hyphenated_words/test_repeated_hyphen.py -v
'''
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "src"))

import pymupdf as fitz  # noqa: E402

from analysis.extraction.main_extractor import extractPDF  # noqa: E402
from analysis.extraction.linguistics_conversion.converter_linguistics_clean import PDFMapper  # noqa: E402


def extract(text):
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "repeated_hyphen.pdf")
        doc = fitz.open()
        doc.new_page().insert_textbox(fitz.Rect(72, 90, 523, 300), text, fontsize=11, fontname="Times-Roman")
        doc.save(path)
        doc.close()
        return PDFMapper().map_to_schema(extractPDF(path)).logical_blocks


def extract_lines(*lines):
    '''Every line is a text block of its own, as in some PDF files.'''
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "repeated_hyphen_lines.pdf")
        doc = fitz.open()
        page = doc.new_page()
        for number, line in enumerate(lines):
            page.insert_text((72, 100 + 18 * number), line,
                             fontsize=11, fontname="Times-Roman")
        doc.save(path)
        doc.close()
        return PDFMapper().map_to_schema(extractPDF(path)).logical_blocks


class RepeatedHyphenTest(unittest.TestCase):

    def test_lines_in_separate_blocks_are_not_split(self):
        blocks = extract_lines("The models are named by short names, for example BGE (bge-",
                               "-reranker-v2-m3) and Jina, and LaBSE keeps its full name here.")
        self.assertEqual(len(blocks), 1)
        self.assertIn("BGE (bge-reranker-v2-m3) and", blocks[0].content)

    def test_the_paragraph_is_not_split(self):
        blocks = extract("The models are named by short names, for example BGE (bge-\n"
                         "-reranker-v2-m3) and Jina, and the rest of this paragraph goes on\n"
                         "with ordinary text so that it looks like a paragraph of a thesis.")
        self.assertEqual(len(blocks), 1)
        self.assertIn("BGE (bge-reranker-v2-m3) and", blocks[0].content)
        for word in blocks[0].words:
            self.assertEqual(blocks[0].content[word.start_char:word.end_char], word.text)

    def test_a_list_item_is_not_split(self):
        blocks = extract("The system has the following parts which are listed below:\n"
                         "- a crawler of the pages,\n"
                         "- a ranking model called bge-\n"
                         "-reranker which orders the pages,\n"
                         "- a comparison of the courses.")
        items = [item.text for block in blocks if block.type == "list" for item in block.items]
        self.assertEqual(len(items), 3)
        self.assertIn("called bge-reranker which", items[1])

    def test_a_dash_list_stays_a_list(self):
        blocks = extract("The system has the following parts which are listed below:\n"
                         "- a crawler of the pages,\n"
                         "- a ranking model.")
        self.assertEqual([len(block.items) for block in blocks if block.type == "list"], [2])

    def test_what_counts_as_a_repeated_hyphen(self):
        self.assertTrue(PDFMapper._is_repeated_hyphen("the model (bge-", "-reranker)"))
        self.assertTrue(PDFMapper._is_repeated_hyphen("the model e5-", "-large"))
        self.assertFalse(PDFMapper._is_repeated_hyphen("the parts -", "-crawler"))
        self.assertFalse(PDFMapper._is_repeated_hyphen("the model (bge-", "- a crawler"))
        self.assertFalse(PDFMapper._is_repeated_hyphen("the parts:", "-crawler"))


if __name__ == "__main__":
    unittest.main()
