"""A chart grown to take its axis labels must stop above its caption, also above the caption's short second line."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from analysis.extraction.main_extractor import extractPDF

FIRST_LINE = 'Rys. 6.3. Profile predkosci zadanej oraz predkosci rzeczywistej, zmierzonej z enkoderow, podczas przejazdu'
SECOND_LINE = 'w trybie stop & go. Zrodlo: wlasne.'
AXIS_LABEL_BASELINE = 422


class CaptionBelowChartTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.cwd = os.getcwd()
        os.chdir(self.directory.name)

    def tearDown(self):
        os.chdir(self.cwd)
        self.directory.cleanup()

    def extract(self, gap, caption=(FIRST_LINE, SECOND_LINE)):
        with fitz.open() as thesis:
            page = thesis.new_page(width=595, height=842)
            for i in range(8):
                page.insert_text((71, 90 + i * 15), 'To jest zwykly akapit pracy dyplomowej, ktory wypelnia '
                                 'cala szerokosc kolumny tekstu.', fontsize=11)
            page.draw_rect(fitz.Rect(110, 250, 510, 400), color=(0, 0, 0))
            page.draw_polyline([(120, 390), (180, 270), (240, 390), (360, 270), (500, 390)], color=(0, 0, .4))
            page.insert_text((290, AXIS_LABEL_BASELINE), 'Czas [s]', fontsize=10)
            for i, line in enumerate(caption):
                page.insert_text((71, AXIS_LABEL_BASELINE + gap + i * 13), line, fontsize=9)
            thesis.save('thesis.pdf')
        images = extractPDF('thesis.pdf').pages[0].images
        self.assertEqual(len(images), 1)
        return images[0]

    def test_short_second_line_stays_in_the_caption(self):
        for gap in (14, 16, 18, 20, 24):
            with self.subTest(gap=gap):
                image = self.extract(gap)
                self.assertEqual(image.description, f'{FIRST_LINE} {SECOND_LINE}')
                # the axis label belongs to the figure, the caption (9 pt, top about 9 pt above its baseline) does not
                self.assertGreater(image.bbox[3], AXIS_LABEL_BASELINE)
                self.assertLessEqual(image.bbox[3], AXIS_LABEL_BASELINE + gap - 7)

    def test_third_short_line_stays_in_the_caption(self):
        image = self.extract(16, (FIRST_LINE, 'w trybie stop & go.', 'Zrodlo: wlasne.'))
        self.assertEqual(image.description, f'{FIRST_LINE} w trybie stop & go. Zrodlo: wlasne.')

    def test_caption_above_the_chart_is_still_found(self):
        with fitz.open() as thesis:
            page = thesis.new_page(width=595, height=842)
            page.insert_text((110, 235), 'Rys. 1. Przebieg sygnalu. Zrodlo: wlasne.', fontsize=9)
            page.draw_rect(fitz.Rect(110, 250, 510, 400), color=(0, 0, 0))
            page.draw_polyline([(120, 390), (180, 270), (500, 390)], color=(0, 0, .4))
            page.insert_text((290, AXIS_LABEL_BASELINE), 'Czas [s]', fontsize=10)
            thesis.save('thesis.pdf')
        image, = extractPDF('thesis.pdf').pages[0].images
        self.assertEqual(image.description, 'Rys. 1. Przebieg sygnalu. Zrodlo: wlasne.')
        self.assertGreater(image.bbox[3], AXIS_LABEL_BASELINE)


if __name__ == '__main__':
    unittest.main()
