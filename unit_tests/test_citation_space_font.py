"""A "[n]" written in another font than the text around it (program code, italic) is not a citation."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from analysis.extraction.linguistics_conversion.converter_linguistics_clean import PDFMapper
from analysis.extraction.linguistics_conversion.schema import WordInfo

TEXT_FONT, CODE_FONT, ITALIC_FONT = "NimbusSanL-Regu", "t1xtt", "NimbusSanL-ReguItal"
REGULAR, CODE, ITALIC = (TEXT_FONT, False), (CODE_FONT, False), (ITALIC_FONT, True)


def flagged(*parts):
    """parts: (text, style) or (text, style, True) for a span glued to the word before it."""
    words, text = [], ""
    for i, (token, (font, italic), *glued) in enumerate(parts):
        glued = bool(glued and glued[0])
        if text and not glued:
            text += " "
        elif glued:
            text += " "            # the converter keeps a space between spans and marks the word as glued
        words.append(WordInfo(word_index=i, text=token, start_char=len(text), end_char=len(text) + len(token),
                              font=font, size=10.0, bold=False, italic=italic, bbox=[i, 0, i + 1, 10],
                              page_number=1, glued_to_prev=glued))
        text += token
    reference = SimpleNamespace(is_bibliography=True, items=[
        SimpleNamespace(marker_type="number", words=[SimpleNamespace(text="[1]", start_char=0, end_char=3,
                                                                     incorrect_bibliography=0)])])
    reference.items[0].text = ""
    block = SimpleNamespace(type="paragraph", content=text, words=words)
    PDFMapper._verify_bibliography_references(
        SimpleNamespace(logical_blocks=[block, reference], MONOSPACE_FONTS=PDFMapper.MONOSPACE_FONTS,
                        _flag_missing_space_before_citation=lambda *args: PDFMapper._flag_missing_space_before_citation(
                            SimpleNamespace(MONOSPACE_FONTS=PDFMapper.MONOSPACE_FONTS), *args)))
    return [w.text for w in words if w.missing_bib_space]


def regular(sentence):
    return [(token, REGULAR) for token in sentence.split()]


class CitationInAnotherFont(unittest.TestCase):
    def test_code_in_a_font_not_named_monospace(self):
        self.assertEqual(flagged(*regular("Szerokość obrazu daje"), ("img.shape[1]", CODE),
                                 *regular("oraz wysokość obrazu.")), [])

    def test_italic_index_in_regular_text(self):
        self.assertEqual(flagged(*regular("Wartość zmiennej"), ("points[1]", ITALIC),
                                 *regular("jest mniejsza od progu.")), [])

    def test_regular_citation_without_space_is_still_flagged(self):
        self.assertEqual(flagged(*regular("Opisano to w pracy[1] oraz dalej.")), ["pracy[1]"])

    def test_citation_after_an_italic_name_is_still_flagged(self):
        self.assertEqual(flagged(*regular("Użyto biblioteki"), ("Scrapy", ITALIC), ("[1]", REGULAR, True),
                                 *regular("do pobierania stron.")), ["[1]"])

    def test_all_italic_paragraph_is_still_flagged(self):
        self.assertEqual(flagged(*[(t, ITALIC) for t in "Opisano to w pracy[1] oraz dalej.".split()]), ["pracy[1]"])


if __name__ == "__main__":
    unittest.main()
