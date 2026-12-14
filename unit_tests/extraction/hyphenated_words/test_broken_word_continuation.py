"""A word broken at the line end stays one word also when the rest of it is in a list item next to a symbol
("trans-" / "akcji β,") or behind a figure on the next page ("in-" / figure, caption, source / "strumentu")."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "src"))

import pymupdf as fitz  # noqa: E402

ARIAL = r"C:\Windows\Fonts\arial.ttf"

BODY = ("Ordinary text of the thesis which fills the whole line of the page and is long enough,",
        "and then it goes on through the next line of the same paragraph without any break.")


def extract(build):
    from analysis.extraction.main_extractor import extractPDF
    from analysis.extraction.linguistics_conversion.converter_linguistics_clean import PDFMapper
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "broken.pdf")
        doc = fitz.open()
        build(doc)
        doc.save(path)
        doc.close()
        return PDFMapper().map_to_schema(extractPDF(path))


def put(page, x, y, text, font="helv"):
    page.insert_text((x, y), text, fontsize=11, fontname=font)


def body(page, y):
    for i, line in enumerate(BODY):
        put(page, 72, y + 21 * i, line)


class ListContinuationTest(unittest.TestCase):
    def test_the_rest_of_a_word_next_to_a_symbol_stays_in_the_list_item(self):
        def build(doc):
            page = doc.new_page()
            body(page, 80)
            put(page, 90, 160, "1. Dane i ticker spolki, okres danych i rodzaj ceny,")
            put(page, 90, 181, "2. Portfel i gotowka, liczba posiadanych akcji oraz dzienny limit trans-")
            put(page, 103, 202, "akcji")
            put(page, 133, 202, "b,", font="symb")
            put(page, 90, 223, "3. Model i horyzont, liczba filtrow i parametr.")

        mapped = extract(build)
        block = next(b for b in mapped.logical_blocks if b.type == "list")
        self.assertEqual(len(block.items), 3)
        self.assertIn("limit transakcji", block.items[1].text)
        self.assertNotIn("trans-", block.content)
        for word in block.items[1].words:
            if word.text == "transakcji":
                self.assertEqual(len(word.extra_boxes), 1)
                break
        else:
            self.fail("the broken word was not joined")


def figure(page):
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 300, 150), False)
    pix.clear_with(120)
    page.insert_image(fitz.Rect(140, 80, 440, 230), pixmap=pix)


def split_by_figure(first_line_end, source=True):
    def build(doc):
        page = doc.new_page()
        body(page, 700)
        put(page, 72, 742, "the best length differs between companies, so the values chosen for one " + first_line_end)
        put(page, 295, 800, "11")
        page = doc.new_page()
        figure(page)
        put(page, 130, 260, "Rys. 2.1. Sygnaly transakcyjne wynikajace z przeciecia ceny ze srednia")
        if source:
            put(page, 230, 281, "Source: own elaboration.")
        put(page, 72, 310, "strumentu do not carry over to the others. The study also leaves out the costs,")
        put(page, 72, 331, "which in practice lower the profit from frequent transactions.")
    return build


class FigureBetweenTest(unittest.TestCase):
    def check_joined(self, mapped):
        paragraph = next(b for b in mapped.logical_blocks if "the best length" in b.content)
        self.assertIn("chosen for one instrumentu do not carry over", paragraph.content)
        word = next(w for w in paragraph.words if w.text == "instrumentu")
        self.assertEqual(paragraph.content[word.start_char:word.end_char], "instrumentu")
        self.assertEqual([box[0] for box in word.extra_boxes], [word.page_number + 1])
        for w in paragraph.words:
            self.assertEqual(paragraph.content[w.start_char:w.end_char], w.text)
        self.assertEqual([w.word_index for w in paragraph.words], list(range(len(paragraph.words))))
        self.assertFalse(any("strumentu" in b.content for b in mapped.logical_blocks if b is not paragraph))

    def test_the_word_is_joined_over_a_figure_with_a_caption_and_a_source(self):
        mapped = extract(split_by_figure("in-"))
        self.check_joined(mapped)
        contents = [b.content.strip() for b in mapped.logical_blocks]
        self.assertIn("Source: own elaboration.", contents)
        self.assertTrue(any(c.startswith("Rys. 2.1.") for c in contents))

    @unittest.skipUnless(Path(ARIAL).exists(), "needs a font with Polish letters")
    def test_a_polish_source_line_does_not_take_the_rest_of_the_word(self):
        def build(doc):
            page = doc.new_page()
            body(page, 700)
            put(page, 72, 742, "the best length differs between companies, so the values chosen for one in-")
            # helv has no Polish letters
            page = doc.new_page()
            figure(page)
            put(page, 130, 260, "Rys. 2.1. Sygnaly transakcyjne wynikajace z przeciecia ceny ze srednia")
            page.insert_text((230, 281), "Źródło: opracowanie własne.", fontsize=11, fontname="ar", fontfile=ARIAL)
            put(page, 72, 310, "strumentu do not carry over to the others. The study also leaves out the costs,")
            put(page, 72, 331, "which in practice lower the profit from frequent transactions.")

        mapped = extract(build)
        self.check_joined(mapped)
        self.assertIn("Źródło: opracowanie własne.", [b.content.strip() for b in mapped.logical_blocks])

    def test_the_word_is_joined_over_a_caption_without_a_source(self):
        self.check_joined(extract(split_by_figure("in-", source=False)))

    def test_a_paragraph_not_broken_in_a_word_stays_apart(self):
        mapped = extract(split_by_figure("one."))
        paragraph = next(b for b in mapped.logical_blocks if "the best length" in b.content)
        self.assertNotIn("strumentu", paragraph.content)

    def test_the_word_is_joined_after_an_unlabelled_caption_fragment(self):
        def build(doc):
            page = doc.new_page()
            body(page, 700)
            put(page, 72, 742, "the best length differs between companies, so the values chosen for one to-")
            put(page, 295, 800, "11")
            page = doc.new_page()
            pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 300, 150), False)
            pix.clear_with(120)
            pix.set_pixel(0, 0, (0, 0, 0))
            page.insert_image(fitz.Rect(140, 80, 440, 230), pixmap=pix)
            put(page, 130, 260, "Rys. 2.1. Sygnaly transakcyjne wynikajace z przeciecia ceny ze srednia")
            page.insert_text((286, 274), "Sinogram [8]", fontsize=9, fontname="helv")
            put(page, 72, 310, "mografii komputerowej uses a set of measurements to build the image,")
            put(page, 72, 331, "which continues across the next line of the same paragraph.")

        mapped = extract(build)
        paragraph = next(b for b in mapped.logical_blocks if "the best length" in b.content)
        self.assertIn("chosen for one tomografii komputerowej", paragraph.content)
        word = next(w for w in paragraph.words if w.text == "tomografii")
        self.assertEqual(paragraph.content[word.start_char:word.end_char], "tomografii")
        self.assertEqual([box[0] for box in word.extra_boxes], [word.page_number + 1])
        self.assertTrue(any("Sinogram [8]" in b.content for b in mapped.logical_blocks))
        self.assertFalse(any("mografii" in b.content for b in mapped.logical_blocks if b is not paragraph))


class PageBreakTest(unittest.TestCase):
    def test_a_word_is_joined_across_a_page_break_without_a_figure(self):
        def build(doc):
            page = doc.new_page()
            body(page, 700)
            put(page, 72, 742, "The sequence is created by generowa-")
            put(page, 295, 800, "11")
            page = doc.new_page()
            put(page, 72, 80, "nia output connections, and the paragraph continues.")
            put(page, 72, 101, "This second line keeps the continuation in body text.")

        mapped = extract(build)
        paragraph = next(b for b in mapped.logical_blocks if "sequence is created" in b.content)
        self.assertIn("generowania output connections", paragraph.content)
        word = next(w for w in paragraph.words if w.text == "generowania")
        self.assertEqual(paragraph.content[word.start_char:word.end_char], "generowania")
        self.assertEqual([box[0] for box in word.extra_boxes], [word.page_number + 1])


def split_by_source_lines(lines, font="helv"):
    """The broken paragraph, a figure with a caption, source lines given as (x, size, text, gap above), the rest."""
    def build(doc):
        page = doc.new_page()
        body(page, 700)
        put(page, 72, 742, "the best length differs between companies, so the values chosen for one in-")
        put(page, 295, 800, "11")
        page = doc.new_page()
        figure(page)
        put(page, 130, 260, "Rys. 2.1. Sygnaly transakcyjne wynikajace z przeciecia ceny ze srednia")
        y = 267
        for x, size, text, gap in lines:
            y += gap
            if font == "helv":
                page.insert_text((x, y), text, fontsize=size, fontname=font)
            else:
                page.insert_text((x, y), text, fontsize=size, fontname="ar", fontfile=ARIAL)
        put(page, 72, y + 29, "strumentu do not carry over to the others. The study also leaves out the costs,")
        put(page, 72, y + 50, "which in practice lower the profit from frequent transactions.")
    return build


class MultiLineSourceTest(unittest.TestCase):
    FIRST = "Source: own elaboration based on Smith et al."
    SECOND = "and the data of the exchange."

    check_joined = FigureBetweenTest.check_joined

    def paragraph(self, mapped):
        return next(b for b in mapped.logical_blocks if "the best length" in b.content)

    def check_source_kept_out(self, mapped):
        """Whether or not the word gets joined, no part of the source goes into the paragraph."""
        content = self.paragraph(mapped).content
        for fragment in ("Source", "Smith", "the data", "exchange", "inand"):
            self.assertNotIn(fragment, content)

    def test_two_lines_with_a_period_only_at_the_end(self):
        mapped = extract(split_by_source_lines([(180, 11, "Source: own elaboration based on the data", 14),
                                                (180, 11, "published by the exchange.", 14)]))
        self.check_joined(mapped)
        self.assertIn("Source: own elaboration based on the data published by the exchange.",
                      [b.content.strip() for b in mapped.logical_blocks])

    def test_an_abbreviation_at_the_end_of_a_centred_line_does_not_end_the_source(self):
        for size in (11, 9):
            with self.subTest(size=size):
                mapped = extract(split_by_source_lines([(180, size, self.FIRST, 14), (200, size, self.SECOND, 14)]))
                self.check_joined(mapped)
                self.assertIn(f"{self.FIRST} {self.SECOND}", [b.content.strip() for b in mapped.logical_blocks])

    def test_an_abbreviation_in_a_source_set_at_the_margin(self):
        for size in (11, 9):
            with self.subTest(size=size):
                mapped = extract(split_by_source_lines([(72, size, self.FIRST, 14), (72, size, self.SECOND, 14)]))
                self.check_source_kept_out(mapped)

    def test_source_lines_far_apart_are_not_joined_to_the_paragraph(self):
        for x, size in ((200, 11), (200, 9), (72, 9)):
            with self.subTest(x=x, size=size):
                mapped = extract(split_by_source_lines([(x, size, self.FIRST, 14), (x, size, self.SECOND, 30)]))
                self.check_source_kept_out(mapped)

    def test_two_source_lines(self):
        mapped = extract(split_by_source_lines([(180, 11, "Source: own elaboration.", 14),
                                                (180, 11, "Source: data of the exchange.", 14)]))
        self.check_joined(mapped)

    @unittest.skipUnless(Path(ARIAL).exists(), "needs a font with Polish letters")
    def test_a_polish_abbreviation_at_the_end_of_a_line(self):
        for x in (72, 180):
            with self.subTest(x=x):
                mapped = extract(split_by_source_lines(
                    [(x, 11, "Źródło: opracowanie własne na podstawie danych z 2024 r.", 14),
                     (x, 11, "oraz raportu giełdy.", 14)], font="ar"))
                content = self.paragraph(mapped).content
                for fragment in ("Źródło", "oraz raportu", "inoraz"):
                    self.assertNotIn(fragment, content)


def facing_pages(margin, lines, source_x=200, font="helv", gap=29):
    """Like split_by_source_lines, but the page with the figure has another left margin (a two-sided thesis)."""
    def build(doc):
        page = doc.new_page()
        body(page, 700)
        put(page, 72, 742, "the best length differs between companies, so the values chosen for one in-")
        put(page, 295, 800, "11")
        page = doc.new_page()
        figure(page)
        put(page, 130, 260, "Rys. 2.1. Sygnaly transakcyjne wynikajace z przeciecia ceny ze srednia")
        y = 267
        for text in lines:
            y += 14
            if font == "helv":
                put(page, source_x, y, text)
            else:
                page.insert_text((source_x, y), text, fontsize=11, fontname="ar", fontfile=ARIAL)
        put(page, margin, y + gap, "strumentu do not carry over to the others. The study also leaves out the costs,")
        put(page, margin, y + gap + 21, "which in practice lower the profit from frequent transactions.")
    return build


class FacingPagesTest(unittest.TestCase):
    check_joined = FigureBetweenTest.check_joined
    MARGINS = (55, 60, 72, 88, 100)

    def test_a_one_line_source_with_another_margin_on_the_next_page(self):
        for margin in self.MARGINS:
            with self.subTest(margin=margin):
                self.check_joined(extract(facing_pages(margin, ["Source: own elaboration."])))

    @unittest.skipUnless(Path(ARIAL).exists(), "needs a font with Polish letters")
    def test_a_polish_one_line_source_with_another_margin(self):
        for margin in self.MARGINS:
            with self.subTest(margin=margin):
                self.check_joined(extract(facing_pages(margin, ["Źródło: opracowanie własne."], font="ar")))


class SourceLineBreakTest(unittest.TestCase):
    """After an abbreviation the line break is suppressed only for a line which clearly is not body text."""

    def decide(self, source, size, x0):
        from analysis.extraction.linguistics_conversion.converter_linguistics_clean import PDFMapper
        mapper = PDFMapper()
        word = SimpleNamespace(bbox=[72, 700, 90, 712], size=11)
        mapper.logical_blocks = [SimpleNamespace(type="paragraph", content="chosen for one in-", words=[word])]
        mapper.paragraph_buffer = []
        return mapper._source_line_break(source, "strumentu", size, x0, 72)

    def test_zones(self):
        abbreviation = "Source: own elaboration based on Smith et al."
        for size, x0, expected in ((11, 72, None), (11, 88, None), (11, 55, None), (11, 200, False), (9, 72, False)):
            with self.subTest(size=size, x0=x0):
                self.assertIs(self.decide(abbreviation, size, x0), expected)
        for size, x0, expected in ((11, 72, True), (11, 88, None), (11, 200, None), (9, 72, None)):
            with self.subTest(size=size, x0=x0):
                self.assertIs(self.decide("Source: own elaboration.", size, x0), expected)


if __name__ == "__main__":
    unittest.main()
