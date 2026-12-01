"""A line leading into a formula at the foot of a page is no shoemaker, also when "gdzie:" follows on the next page."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from analysis.extraction.linguistics_conversion.schema import (
    FinalDocument,
    FloatingElements,
    PageArtifact,
    ParagraphBlock,
    ReferenceSections,
    WordInfo,
    is_szewc_func,
)
from analysis.modules.redaction.redaction_validator import RedactionValidator


def word(index, text, page, line, y):
    return WordInfo(word_index=index, text=text, start_char=0, end_char=len(text), font='Helvetica', size=11,
                    bold=False, italic=False, bbox=[71 + index * 40, y, 105 + index * 40, y + 11],
                    page_number=page, line=line)


def shoemakers(*artifacts):
    words = [word(0, 'wzór', 0, 1, 700), word(1, 'kamery:', 0, 1, 700), word(2, 'gdzie:', 1, 2, 80)]
    block = ParagraphBlock(block_id='b', content='wzór kamery: gdzie:', words=words, type='paragraph',
                           is_szewc=is_szewc_func(words))
    validator = RedactionValidator.__new__(RedactionValidator)
    validator.document_data = SimpleNamespace(get_most_common_font=lambda: 'Helvetica',
                                              get_most_common_font_size=lambda: 11.0)
    validator.document_data_linguistics = FinalDocument(
        metadata={}, logical_blocks=[block], reference_sections=ReferenceSections(),
        floating_elements=FloatingElements(page_artifacts=list(artifacts)))
    validator.errors, validator.language, validator.module = [], 'pl', 'redaction'
    validator._get_next_id = lambda: 'ERR_1'
    validator.check_szewce()
    return [error.text for error in validator.errors]


def artifact(kind, page, y):
    return PageArtifact(artifact_id='a', type=kind, page_number=page, text='d = f W / w', bbox=[250, y, 520, y + 30])


class ShoemakerBeforeFormulaTest(unittest.TestCase):
    def test_line_without_a_formula_below_is_a_shoemaker(self):
        self.assertEqual(shoemakers(), ['wzór kamery:'])

    def test_formula_below_the_line_is_no_shoemaker(self):
        for kind in ('math_formula', 'math_1', 'math_3'):
            with self.subTest(kind=kind):
                self.assertEqual(shoemakers(artifact(kind, 0, 720)), [])

    def test_formula_above_the_line_or_on_another_page_changes_nothing(self):
        self.assertEqual(shoemakers(artifact('math_formula', 0, 640)), ['wzór kamery:'])
        self.assertEqual(shoemakers(artifact('math_formula', 1, 720)), ['wzór kamery:'])

    def test_page_number_below_the_line_changes_nothing(self):
        self.assertEqual(shoemakers(artifact('nr strony (tymczasowo uproszczone)', 0, 780)), ['wzór kamery:'])


if __name__ == '__main__':
    unittest.main()
