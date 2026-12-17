"""A chart whose grid reads as a table is a figure when the caption of a figure stands right below its labels."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from analysis.extraction.main_extractor import extractPDF

BODY = 'To jest zwykly akapit pracy dyplomowej, ktory wypelnia cala szerokosc kolumny tekstu.'
CAPTION = 'Rys. 3.1. Odsetek uczestnikow badania korzystajacych z wybranych technologii. Zrodlo: wlasne.'
CHART_HEIGHT = 120


def draw_chart(page, top):
    """Bars on a grid, axis numbers below it; returns the y of the last axis number's baseline."""
    left, right, bottom = 240, 440, top + CHART_HEIGHT
    page.draw_rect(fitz.Rect(left, top, right, bottom), color=(.7, .7, .7))
    for i in range(1, 5):
        page.draw_line((left + i * 40, top), (left + i * 40, bottom), color=(.7, .7, .7))
    for i in range(6):
        page.insert_text((left + i * 40 - 4, bottom + 12), str(i * 20), fontsize=9)
    for i, (name, value) in enumerate((('Czytnik ekranu', 67), ('Monitor brajlowski', 23), ('Notatnik', 17))):
        y = top + 15 + i * 35
        page.draw_rect(fitz.Rect(left, y, left + value * 2, y + 12), color=None, fill=(.2, .4, .8))
        page.insert_text((left + value * 2 + 4, y + 10), f'{value},8 procent', fontsize=9)
        page.insert_text((150, y + 10), name, fontsize=9)
    return bottom + 12


class ChartReadAsTableTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.cwd = os.getcwd()
        os.chdir(self.directory.name)

    def tearDown(self):
        os.chdir(self.cwd)
        self.directory.cleanup()

    def extract(self, draw):
        with fitz.open() as thesis:
            page = thesis.new_page(width=595, height=842)
            for i in range(6):
                page.insert_text((71, 90 + i * 15), BODY, fontsize=11)
            draw(page)
            for i in range(6):
                page.insert_text((71, 690 + i * 15), BODY, fontsize=11)
            thesis.save('thesis.pdf')
        return extractPDF('thesis.pdf').pages[0]

    def test_chart_above_a_figure_caption_is_a_figure_with_its_legend(self):
        def draw(page):
            y = draw_chart(page, 220)
            page.insert_text((290, y + 14), 'Odsetek [%]', fontsize=9)
            page.insert_text((300, y + 30), 'Sprzet brajlowski', fontsize=9)
            page.insert_text((71, y + 50), CAPTION, fontsize=9)
            self.legend = y + 30

        page = self.extract(draw)
        self.assertEqual(page.tables, [])
        self.assertEqual([image.description for image in page.images], [CAPTION])
        self.assertGreater(page.images[0].bbox[3], self.legend)

    def test_two_charts_over_one_caption_are_one_figure(self):
        def draw(page):
            y = draw_chart(page, 220)
            page.insert_text((260, y + 14), '(a) Komputery', fontsize=8)
            y = draw_chart(page, y + 24)
            page.insert_text((260, y + 14), '(b) Telefony', fontsize=8)
            page.insert_text((71, y + 34), CAPTION, fontsize=9)

        page = self.extract(draw)
        self.assertEqual(page.tables, [])
        self.assertEqual([image.description for image in page.images], [CAPTION])
        self.assertLess(page.images[0].bbox[1], 221)

    def test_grid_with_a_table_caption_stays_a_table(self):
        def draw(page):
            page.insert_text((71, 210), 'Tabela 1. Wyniki badania ankietowego', fontsize=9)
            y = draw_chart(page, 220)
            page.insert_text((71, y + 30), CAPTION, fontsize=9)

        page = self.extract(draw)
        self.assertEqual([table.description for table in page.tables], ['Tabela 1. Wyniki badania ankietowego'])

    def test_grid_followed_by_a_paragraph_stays_a_table(self):
        def draw(page):
            y = draw_chart(page, 220)
            for i in range(3):
                page.insert_text((71, y + 30 + i * 15), BODY, fontsize=11)
            page.insert_text((71, y + 90), CAPTION, fontsize=9)

        self.assertEqual(len(self.extract(draw).tables), 1)


if __name__ == '__main__':
    unittest.main()
