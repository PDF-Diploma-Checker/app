"""LaTeX draws the accent of a capital letter as a separate span above it: "˙" + "Zeby" is "Żeby"."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from analysis.extraction.raw_extraction.bare_struct import TextBlock, TextLine, TextSpan
from analysis.extraction.raw_extraction.text_extractor import post_process_block


def texts(*parts):
    """parts: (text, x0, x1) of the spans of one line."""
    spans = [TextSpan(span_id=i, text=text, font="NimbusSanL-Regu", size=10.0, color=0, bold=False,
                      italic=False, bbox=(x0, 100.0, x1, 110.0)) for i, (text, x0, x1) in enumerate(parts)]
    line = TextLine(spans=spans, bbox=(0, 100, 500, 110), baseline=0)
    block = post_process_block(TextBlock(block_id=1, lines=[line], bbox=(0, 100, 500, 110)))
    return [span.text for span in block.lines[0].spans]


class AccentOverCapital(unittest.TestCase):
    def test_dot_over_z(self):
        self.assertEqual(texts(("obiektu.", 237.7, 272.6), ("˙", 277.0, 280.3), ("Zeby", 275.6, 297.6)),
                         ["obiektu.", "Żeby"])

    def test_acute_over_s_with_a_space_span_before_the_letter(self):
        self.assertEqual(texts(("´", 319.4, 322.7), (" ", 317.0, 317.7), ("Swiat", 317.7, 342.1)),
                         [" ", "Świat"])

    def test_mark_that_is_not_over_the_letter_stays(self):
        self.assertEqual(texts(("´", 100.0, 103.3), ("Swiat", 120.0, 145.0)), ["´", "Swiat"])

    def test_accent_inside_one_span_still_works(self):
        self.assertEqual(texts(("uchroni´c", 300.6, 338.3)), ["uchronić"])


if __name__ == "__main__":
    unittest.main()
