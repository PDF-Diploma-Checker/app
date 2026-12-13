'''A compound with a hyphen broken once more at a line end ("bge-re-" / "ranker") loses the line-end hyphen only
when the word without it is written elsewhere in the document.

Run:
    uv run python -m unittest unit_tests/extraction/hyphenated_words/test_compound_hyphen.py -v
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
        path = str(Path(tmp) / "compound.pdf")
        doc = fitz.open()
        doc.new_page().insert_textbox(fitz.Rect(72, 90, 523, 300), text, fontsize=11, fontname="Times-Roman")
        doc.save(path)
        doc.close()
        return " ".join(block.content for block in PDFMapper().map_to_schema(extractPDF(path)).logical_blocks)


class CompoundHyphenTest(unittest.TestCase):

    def test_hyphen_removed_when_the_word_is_written_elsewhere(self):
        text = extract("The models are named by short names, for example BGE (bge-re-\n"
                       "ranker) and Jina. Later the text uses the name bge-reranker again\n"
                       "so that it looks like a real paragraph of a thesis.")
        self.assertNotIn("bge-re-ranker", text)
        self.assertEqual(text.count("bge-reranker"), 2)

    def test_hyphen_of_an_unknown_compound_stays(self):
        text = extract("The method which is described in this paragraph is a state-of-the-\n"
                       "art solution and then the paragraph simply goes on with ordinary\n"
                       "text so that it looks like a real paragraph of a thesis.")
        self.assertIn("state-of-the-", text)
        self.assertNotIn("theart", text)


if __name__ == "__main__":
    unittest.main()
