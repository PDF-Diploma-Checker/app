"""
Struct with methods converting converter_json's json into
a form better suited for linguistics and LLM
"""

import logging
import re
import statistics
from collections import Counter
import unicodedata

logger = logging.getLogger(__name__)


from analysis.extraction.linguistics_conversion.schema import (
    FinalDocument,
    ParagraphBlock,
    ListBlock,
    ListItem,
    WordInfo,
    VisualElement,
    FloatingElements,
    ReferenceSections,
    classify_block_content,
    strip_list_marker,
    AcronymItem,
)

from analysis.extraction.main_extractor import (
    DocumentData,
    extractPDF,
    GeometryClassifier
)
from analysis.extraction.linguistics_conversion.schema import (
    PageArtifact,
    _LINK,
    is_acronym,
    is_index,
    ends_with_link,
    is_widow_func,
    is_bekart_func,
    is_szewc_func,
)

from dataclasses import dataclass, replace as dataclass_replace

@dataclass
class LineGeom:
    """
    Geometric layout properties of a single rendered text line,
    used for paragraph break detection and list continuation heuristics.
    """
    x0: float
    x1: float
    y0: float
    y1: float
    first_word_w: float
    pitch: float | None
    ends_hyphen: bool
    font_size: float | None = None
    style: str = ""     # "bold" or "mono" when the whole line is set so


class PDFMapper:
    USE_GEOMETRY_HEURISTICS = True
    USE_NESTED_LISTS = True

    EQ_NUM_RE = re.compile(r"^\(\s*\d+(?:[.,]\s*\d+)*\s*\)$")
    MATH_FONTS = ("math", "cmmi", "cmr", "cmsy", "cmex", "symbol", "msbm")
    MONOSPACE_FONTS = ("courier", "consolas", "mono", "code", "typewriter")
    # a figure in an appendix is numbered with its letter: Tabela A.3
    IMG_PATTERN = re.compile(
        r"^(rysunek|rys\.|fot\.|schemat|figure|fig\.|image|scheme|diagram|wykres|chart|plot)\s*(?:\d+|[A-Z]\.\d+|[IVX]+)",
        re.IGNORECASE,
    )
    TAB_PATTERN = re.compile(
        r"^(tabela\.?|tab\.|table\.?)\s*(?:\d+|[A-Z]\.\d+|[IVX]+)", re.IGNORECASE
    )
    # "Źródło: ..." / "Source: ..." line under a figure or a table
    SOURCE_PATTERN = re.compile(r"^(źródło|zródło|zrodlo|source)\s*:", re.IGNORECASE)
    # abbreviations (and initials) whose dot may end a line in the middle of a source
    ENDING_ABBREVIATION = re.compile(
        r"(?<!\w)(?:et al|al|in|inn|r|s|ss|str|tj|np|por|vol|nr|red|oprac|rys|tab|[A-ZĄĆĘŁŃÓŚŹŻ])\.$")
    BODY_EDGE_TOLERANCE = 4.0     # pt
    MAX_MARGIN_SHIFT = 40.0       # pt, between the left margins of two pages

    # how far (pt) from the edge of a figure its caption and sub-captions "(a)", "(b)" may lie
    FIGURE_CAPTION_MAX_GAP = 40.0

    def _is_figure_caption_fragment(self, words) -> bool:
        """
        True when every word is set smaller than the body text and lies directly under (or above) a figure, in the
        horizontal range of its image. Such text is a caption or a sub-caption "(a) ...", "(b) ..." (which has no
        "Rys. N" prefix and whose lines may be split into separate blocks), not a paragraph of the text.
        """
        if not words:
            return False
        body_size = getattr(self, "main_font_size", None)
        boxes_by_page = getattr(self, "page_image_bboxes", {})
        gap = self.FIGURE_CAPTION_MAX_GAP
        for w in words:
            if body_size and w.size >= body_size - 0.5:
                return False
            cx = (w.bbox[0] + w.bbox[2]) / 2
            near_figure = any(
                b[0] - 2 <= cx <= b[2] + 2
                and (
                    b[3] - 2 <= w.bbox[1] <= b[3] + gap      # below the image
                    or b[1] - gap <= w.bbox[3] <= b[1] + 2    # above the image
                )
                for b in boxes_by_page.get(w.page_number, [])
            )
            if not near_figure:
                return False
        return True

    # label that opens a sub-caption of a multi-part figure: "(a) ...", "(b) ..."
    SUBCAPTION_RE = re.compile(r"^\(\s*[a-zA-Z]\s*\)(?:\s|$)")

    @staticmethod
    def _block_text(block) -> str:
        return " ".join(span.text for line in block.lines for span in line.spans).strip()

    def _merge_subcaption_blocks(self, page):
        """
        PyMuPDF returns one block per line, and in the reading order the second lines of sub-captions that stand side
        by side ("(a) ...", "(b) ...") come after the first lines of all of them. Left alone, those second lines are
        glued into one paragraph. Here every sub-caption gets its lines back: a block set smaller than the body text,
        directly under the previous line of the sub-caption and inside its horizontal range, continues that
        sub-caption. The same goes for a "Rys. N" caption that stops in the middle of a sentence (a formula in its
        first line splits it). Returns the blocks of the page in which each such caption is a single block.
        """
        blocks = list(page.text_blocks)
        body_size = getattr(self, "main_font_size", None)
        images = [image.bbox for image in page.images]
        if not blocks or not images:
            return blocks
        gap_max = self.FIGURE_CAPTION_MAX_GAP

        def is_small(block):
            sizes = [span.size for line in block.lines for span in line.spans]
            return bool(sizes) and (not body_size or max(sizes) < body_size - 0.5)

        def near_figure(block):
            x0, y0, x1, y1 = block.bbox
            cx = (x0 + x1) / 2
            return any(
                b[0] - 2 <= cx <= b[2] + 2
                and (b[3] - 2 <= y0 <= b[3] + gap_max or b[1] - gap_max <= y1 <= b[1] + 2)
                for b in images
            )

        def is_plain(block):
            text = self._block_text(block)
            return not (self.IMG_PATTERN.match(text) or self.TAB_PATTERN.match(text) or self.SUBCAPTION_RE.match(text))

        text_width = max((b.bbox[2] - b.bbox[0] for b in blocks), default=0)

        def centred_under(cand, last):
            """The next line of a centred caption set in the size of the body text."""
            sizes = [span.size for part in (cand, last) for line in part.lines for span in line.spans]
            return (
                bool(sizes) and max(sizes) - min(sizes) < 0.5
                and abs((cand.bbox[0] + cand.bbox[2]) - (last.bbox[0] + last.bbox[2])) <= 8.0
                and cand.bbox[2] - cand.bbox[0] < 0.9 * text_width      # not a full line of running text
                and -3.0 <= cand.bbox[1] - last.bbox[3] <= 6.0
            )

        starts = [
            i for i, b in enumerate(blocks)
            if getattr(b, "block_type", "text") == "text" and near_figure(b)
            and (self.IMG_PATTERN.match(self._block_text(b))
                 or (is_small(b) and self.SUBCAPTION_RE.match(self._block_text(b))))
        ]
        if not starts:
            return blocks

        taken = {}          # index of a continuation block -> index of the block that opens its sub-caption
        chains = {i: [i] for i in starts}
        for start in starts:
            last = blocks[start]
            is_figure_caption = bool(self.IMG_PATTERN.match(self._block_text(blocks[start])))
            progressed = True
            while progressed:
                progressed = False
                if is_figure_caption and self._ends_sentence(self._block_text(last)):
                    break
                for j, cand in enumerate(blocks):
                    if j in taken or j in chains or getattr(cand, "block_type", "text") != "text":
                        continue
                    if not is_plain(cand):
                        continue
                    lx0, _, lx1, ly1 = last.bbox
                    cx0, cy0, cx1, _ = cand.bbox
                    inside = is_small(cand) and -3.0 <= cy0 - ly1 <= 6.0 and cx0 >= lx0 - 3.0 and cx1 <= lx1 + 3.0
                    if inside or (is_figure_caption and centred_under(cand, last)):
                        taken[j] = start
                        chains[start].append(j)
                        last = cand
                        progressed = True
                        break
        if not taken:
            return blocks

        merged = []
        for i, block in enumerate(blocks):
            if i in taken:
                continue
            if i in chains and len(chains[i]) > 1:
                parts = [blocks[k] for k in chains[i]]
                lines = [line for part in parts for line in part.lines]
                bbox = (
                    min(part.bbox[0] for part in parts), min(part.bbox[1] for part in parts),
                    max(part.bbox[2] for part in parts), max(part.bbox[3] for part in parts),
                )
                block = dataclass_replace(block, lines=lines, bbox=bbox)
            merged.append(block)
        return merged

    def _use_geom(self) -> bool:
        """
        Determines whether geometry-based heuristics should be applied.
        Disabled within the bibliography section.
        """
        return self.USE_GEOMETRY_HEURISTICS and not getattr(self, "in_bibliography_section", False)
    
    PITCH_TOL = 0.15
    SPACE_W = 3.0
    EARLY_SLACK = 4.0
    
    TOP_MARGIN_THRESH = 70
    BOTTOM_MARGIN_OFFSET = 75
    MARGIN_INDENT_THRESH = 20
    MIN_VERTICAL_GAP = 11.5
    ACRONYM_THRESH = 0.6
    LIST_CONT_MAX_X_DIFF = 10
    TABLE_INTERSECT_THRESH = 0.8
    MIN_VERTICAL_GAP_LIST = 50

    BIB_HEADINGS = (
        "BIBLIOGRAFIA",
        "LITERATURA",
        "REFERENCES",
        "WYKAZ LITERATURY",
        "PIŚMIENNICTWO",
        "ŹRÓDŁA",
        "BIBLIOGRAPHY",
        "WORKS CITED",
        "CITED REFERENCES",
        "SPIS LITERATURY",
        "WYKAZ BIBLIOGRAFICZNY",
        "WYKAZ ŹRÓDEŁ",
        "LITERATURE",
    )
    AFTER_BIB_HEADING_RE = re.compile(
        r"^(DODATEK\b|ZAŁĄCZNIK\b|ZALACZNIK\b|APPENDIX\b|ANEKS\b|SPIS\s|WYKAZ\s|LIST\b|OŚWIADCZENIE\b|OSWIADCZENIE\b|ABSTRACT\b|STRESZCZENIE\b)", re.IGNORECASE
    )
    HEADING_NUM_RE = re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?|[A-Z]\.|[IVXLC]+\.)\s+")
    SPLIT_POLISH_SIGNS_RE = re.compile(
        r"(?:(?<=[a-ząćęłńóśźż])|(?<=(?<!\S)[A-ZĄĆĘŁŃÓŚŹŻ])) (?=[ąęĄĘ])"
        r"|(?<=[A-ZĄĆĘŁŃÓŚŹŻ]) (?=[ĄĘ])")

    LEGEND_START_RE = re.compile(r"^\s*(?:gdzie|where)\b", re.IGNORECASE)
    LEGEND_INTRO_RE = re.compile(r'(?:^|[\s.,;])(?:gdzie|where)\s*:\s*$', re.IGNORECASE)
    LEGEND_LOOKBACK = 3
    LEGEND_STUB_MAX_CHARS = 60

    @staticmethod
    def _strip_heading_number(text: str) -> str:
        """
        Removes a leading section number (e.g. '5. ', '2.1 ', 'A. ') from a heading
        and returns the upper-cased remainder. Falls back to the whole text if nothing remains.
        """
        cleaned = PDFMapper.HEADING_NUM_RE.sub("", text, count=1).strip().upper()
        return cleaned or text.strip().upper()

    @staticmethod
    def _is_bib_heading_line(text: str) -> bool:
        """
        True if a single line is exactly a bibliography heading (optionally numbered,
        e.g. '9. REFERENCES', 'Bibliografia:'). Used for headings that sit in one PDF block
        together with the bibliography entries and are not bold / larger than body text.
        """
        text = text.strip()
        if not text or len(text) >= 80:
            return False
            
        if re.match(r"^\s*\d+\.\d+", text):
            return False
            
        key = PDFMapper._strip_heading_number(text).rstrip(":. ")
        return key in PDFMapper.BIB_HEADINGS

    @staticmethod
    def _is_after_bib_heading_line(text: str) -> bool:
        """
        True if a single line is exactly a heading that ends the bibliography 
        (e.g. 'ABSTRACT', 'SPIS RYSUNKÓW').
        """
        text = text.strip()
        if not text or len(text) >= 80:
            return False
        key = PDFMapper._strip_heading_number(text).rstrip(":. ")
        return bool(PDFMapper.AFTER_BIB_HEADING_RE.match(key))

    @staticmethod
    def _pitch_matches(pitch: float | None, ref_pitch: float | None, tol: float = 0.15) -> bool:
        """
        Checks whether the line pitch matches the reference pitch within tolerance.
        """
        if pitch is None or ref_pitch is None or ref_pitch <= 0:
            return True            
        return abs(pitch - ref_pitch) <= tol * ref_pitch

    @staticmethod
    def _ended_early(prev: LineGeom, next_first_word_w: float, content_right: float) -> bool:
        """
        Checks whether the previous line ended with sufficient room for the next word.
        """
        if prev.ends_hyphen:
            return False
        free = content_right - prev.x1
        return free > next_first_word_w + PDFMapper.SPACE_W + PDFMapper.EARLY_SLACK

    @staticmethod
    def _indent_vs_block(line_x0: float, block_line_x0s: list[float], thresh: float = 10) -> bool:
        """
        Checks whether a line is indented relative to the median left margin of the block.
        """
        others = sorted(block_line_x0s)
        median_x0 = others[len(others)//2]
        return line_x0 - median_x0 > thresh

    @classmethod
    def _is_spans_monospace(cls, spans) -> bool:
        """
        Determines whether any span uses a monospace font family.
        """
        return any(
            any(mono in (getattr(s, "font", "") or "").lower() for mono in cls.MONOSPACE_FONTS)
            for s in spans
        )

    @staticmethod
    def _block_text(b) -> str:
        """
        Extracts concatenated text from all spans across all lines in a text block.
        """
        return " ".join(s.text.strip() for l in b.lines for s in l.spans if s.text.strip())

    def _math_like(self, b) -> bool:
        """
        Heuristically determines whether a text block represents a mathematical formula.
        """
        txt = self._block_text(b)
        if not txt:
            return False
        spans = [s for l in b.lines for s in l.spans if s.text.strip()]
        if not spans:
            return False
        mf = sum(any(m in (getattr(s, "font", "") or "").lower() for m in self.MATH_FONTS) for s in spans) / len(spans)
        letters = sum(c.isalpha() for c in txt)
        words = txt.split()
        short_tokens = sum(len(w) <= 2 for w in words) / len(words) if words else 0.0
        return mf > 0.4 or (len(txt) < 40 and short_tokens > 0.7) or letters / max(len(txt), 1) < 0.35

    def _formula_regions(self, page, content_right: float | None):
        """
        Identifies bounding rectangles of formulas based on equation numbers and adjacent math blocks.
        """
        regions = []
        for b in page.text_blocks:
            t = self._block_text(b)
            is_right_side = (content_right is None) or (b.bbox[0] > content_right - 80) or (b.bbox[2] > content_right - 50)
            if self.EQ_NUM_RE.match(t) and is_right_side:
                y0, y1 = b.bbox[1] - 8, b.bbox[3] + 8
                changed = True
                while changed:
                    changed = False
                    for c in page.text_blocks:
                        if c is b:
                            continue
                        if self.LEGEND_START_RE.match(self._block_text(c)):
                            continue

                        vertically_aligned = (c.bbox[3] >= y0 - 6 and c.bbox[1] <= y1 + 6)
                        if vertically_aligned and (self._math_like(c) or c.bbox[2] < b.bbox[0]):
                            ny0, ny1 = min(y0, c.bbox[1]), max(y1, c.bbox[3])
                            if (ny0, ny1) != (y0, y1):
                                y0, y1, changed = ny0, ny1, True
                regions.append((y0, y1))
        return regions

    EQ_NUM_TAIL_RE = re.compile(r"\(\s*\d+(?:[.,]\s*\d+)*\s*\)\s*$")

    def _carry_formula_period(self, math_text):
        if not self.paragraph_buffer or self.list_buffer:
            return
        text = (math_text or "").strip()
        m = self.EQ_NUM_TAIL_RE.search(text)
        if not m:
            return
        formula = text[: m.start()].rstrip()
        if not formula.endswith(".") or formula.endswith(".."):
            return
        last = self.paragraph_buffer[-1]
        content = last["content"].rstrip()
        if not content or content[-1] in ".,!?:;-" or self._ends_sentence(content):
            return
        words = last.get("words") or []
        if not words or getattr(words[-1], "is_index", False):
            return
        last["formula_period"] = True

    def __init__(self):
        # Stan wewnętrzny
        self.current_page = None
        self.content_rights = {}
        self.logical_blocks = []
        self.paragraph_buffer = []
        self.list_buffer = []
        self.curr_line = 0
        self._last_extracted_y0 = None
        self.last_y1 = None
        self.in_bibliography_section = False
        self._line_is_monospace = False
        self.list_stack = []
        self._block_seq = 0

    def _classify_block_content(self, text: str, active_marker: str = None):
        """
        Classifies block content while taking monospace font and bibliography state into account.
        """
        block_type, marker_type = classify_block_content(
            text,
            active_marker=active_marker,
            in_bibliography=getattr(self, "in_bibliography_section", False),
        )
        if marker_type == "listing" and active_marker != "listing":
            if not getattr(self, "_line_is_monospace", False):
                return "paragraph", None
        return block_type, marker_type

    @staticmethod
    def is_continuation(last_item_bbox: list, current_block_bbox: list) -> bool:
        """
        Checks if a block is a continuation of the previous list item
        based on its horizontal (X-axis) alignment.

        Args:
            last_item_bbox (list): Bounding box of the last list item [x0, y0, x1, y1].
            current_block_bbox (list): Bounding box of the current text block [x0, y0, x1, y1].

        Returns:
            bool: True if the current block aligns with or is indented further than the last item, False otherwise.
        """
        last_x0 = last_item_bbox[0]
        curr_x0 = current_block_bbox[0]
        return (
            abs(last_x0 - curr_x0) < PDFMapper.LIST_CONT_MAX_X_DIFF or curr_x0 > last_x0
        )
        
    TERMINAL = (".", "!", "?", ":", ";", ",")

    def _line_ends_unit(
        self,
        prev_geom,
        prev_text,
        next_first_word_w,
        content_right,
        is_justified,
        next_text="",
    ):
        """
        Determines whether the previous line terminated a grammatical or semantic unit
        based on terminal punctuation and early right-margin ending.
        """
        if prev_geom.ends_hyphen:
            return False
        first_clean_char = next((c for c in next_text.strip() if c.isalnum()), "")
        if first_clean_char and first_clean_char.islower():
            return False
        ended_early = self._ended_early(prev_geom, next_first_word_w, content_right)
        ends_punct = prev_text.rstrip().endswith(self.TERMINAL)
        return ended_early and ends_punct

    def _short_line_ends_paragraph(self, full_text, next_text, geom, prev_geom, content_right):
        """
        A line that finishes a sentence and leaves room for the next word is the last line of its paragraph, also when
        the next one has no indent (the same rule as for list items). Not after ":" or ",", after which the text goes
        on, nor before a lower-case letter (an abbreviation). Captions and the bibliography have rules of their own.
        """
        if not self._use_geom() or geom is None or getattr(self, "in_bibliography_section", False):
            return False
        previous = full_text.strip()
        if not previous and self.paragraph_buffer:
            previous = self.paragraph_buffer[-1]["content"].strip()
        first_char = next((c for c in next_text if c.isalnum()), "")
        # code begins with a lower-case letter too
        if not previous or not first_char or (first_char.islower() and geom.style != "mono"):
            return False
        if self.IMG_PATTERN.match(previous) or self.TAB_PATTERN.match(previous):
            return False
        # a closing quote or bracket may follow the full stop
        ends_sentence = previous.rstrip("\"'”’“»)]").endswith((".", "!", "?"))
        # a bold title or a line of code is a line of its own, with no full stop needed
        style_change = prev_geom is not None and geom.style != prev_geom.style and (
            prev_geom.style == "bold" or "mono" in (geom.style, prev_geom.style))
        spaced = prev_geom is not None and self._is_spaced(geom, prev_geom)
        if not (ends_sentence or style_change):
            return False

        if prev_geom is not None:
            # a fragment of the same printed line (next to a formula) is not a new line; the boxes of two
            # successive lines may overlap a little (LuaLaTeX, tall fonts)
            if prev_geom.ends_hyphen or geom.y0 < (prev_geom.y0 + prev_geom.y1) / 2 or (
                    geom.x0 >= prev_geom.x1 and geom.y0 < prev_geom.y1 - 2):
                return False
            # more space than between the lines of a paragraph: the last line may then be a full one
            if spaced:
                return True
            end, right = prev_geom.x1, content_right
        else:
            # first line of a page: the previous line is on another page, which may have other margins (two-sided)
            words = self.paragraph_buffer[-1]["words"] if self.paragraph_buffer else []
            if not words or words[-1].page_number == self.current_page:
                return False
            end, right = words[-1].bbox[2], self.content_rights.get(words[-1].page_number)

        # a line may be a single span, so the width of its first word is estimated from the font size
        next_word_w = len(next_text.split()[0]) * 0.55 * (geom.font_size or 10.0)
        return right is not None and right - end > next_word_w + self.SPACE_W + self.EARLY_SLACK

    def _is_spaced(self, geom, prev_geom):
        """True when the line stands lower under the previous one than the lines of running text on this page do."""
        pitch = getattr(self, "line_pitches", {}).get(round(geom.font_size or 0))
        if not pitch:
            return False
        step = geom.y0 - prev_geom.y0
        return step > pitch + max(4.0, 0.35 * (geom.font_size or 10.0))

    @staticmethod
    def _usual_line_pitches(page):
        """
        The line spacing of the running text per font size: the median distance from the top of a long line to the
        top of the next one of the same size. Footnotes, tables and captions are set tighter and must not count.
        """
        lines = sorted(
            (line.bbox[1], line.bbox[2] - line.bbox[0], round(line.spans[0].size))
            for block in page.text_blocks for line in block.lines if line.spans
        )
        widest = max((width for _, width, _ in lines), default=0)
        steps = {}
        for (top, width, size), (next_top, _, next_size) in zip(lines, lines[1:]):
            if size == next_size and width >= 0.7 * widest and 6.0 < next_top - top < 3 * size:
                steps.setdefault(size, []).append(next_top - top)
        return {size: sorted(found)[(len(found) - 1) // 2] for size, found in steps.items() if len(found) >= 2}

    def _line_style(self, spans):
        """"bold" or "mono" when every span of the line is set so, otherwise empty."""
        fonts = [(getattr(s, "font", "") or "").lower() for s in spans if s.text.strip()]
        if not fonts:
            return ""
        if all(any(mono in font for mono in self.MONOSPACE_FONTS) or "lmmono" in font or "lmtt" in font
               for font in fonts):
            return "mono"
        if all("bold" in font or "cmbx" in font for font in fonts):
            return "bold"
        return ""

    @staticmethod
    def _is_formula_remnant(line, next_line, x0_margin):
        """
        A denominator that PyMuPDF puts into one block with the paragraph under the formula: a few symbols in a math
        font, set far from the margin, above a line that goes back to it.
        """
        spans = [s for s in line.spans if s.text.strip()]
        return (
            bool(spans)
            and all(any(name in (s.font or "").lower() for name in ("math", "cmmi", "cmsy", "cmex", "msbm"))
                    for s in spans)
            and sum(len(s.text.strip()) for s in spans) <= 6
            and line.bbox[0] > x0_margin + 60
            and next_line.bbox[0] < line.bbox[0] - 60
            and next_line.bbox[1] >= (line.bbox[1] + line.bbox[3]) / 2
        )

    def _is_item_continuation(
        self,
        geom,
        prev_geom,
        item,
        ref_pitch,
        content_right,
        line_text,
        prev_text="",
        is_justified=False,
    ):
        """
        Determines whether the current line continues the active list item
        using geometric layout, indent alignment, pitch, and punctuation checks.
        """
        if not self._use_geom():
            return PDFMapper.is_continuation(item.bbox, [geom.x0, geom.y0, geom.x1, geom.y1])

        first_clean_char = next((c for c in line_text.strip() if c.isalnum()), "")
        is_lowercase_continuation = bool(first_clean_char and first_clean_char.islower())

        if line_text.strip().isdigit():
            result = False
        elif (self._classify_block_content(line_text, None)[0] == "list"
              and not self._is_repeated_hyphen(prev_text or item.text, line_text)):
            result = False
        elif item.words and getattr(geom, "font_size", None) and (geom.font_size < statistics.median(w.size for w in item.words) - 1.2):
            result = False
        elif prev_geom and prev_geom.ends_hyphen:
            result = True
        elif not any(
            abs(geom.x0 - cx) <= 8
            for cx in ([item.bbox[0]] + ([item.words[0].bbox[0]] if item.words else []) + ([item.words[1].bbox[0]] if len(item.words) > 1 else []))
        ):
            result = False
        elif (
            ref_pitch is not None
            and not self._pitch_matches(geom.pitch, ref_pitch, self.PITCH_TOL)
            and not is_lowercase_continuation
        ):
            result = False
        elif prev_geom and self._line_ends_unit(
            prev_geom,
            prev_text or item.text,
            geom.first_word_w,
            content_right,
            is_justified,
            next_text=line_text,
        ):
            result = False
        elif prev_geom is None and (prev_text or item.text).rstrip().endswith((".", "!", "?")):
            first_raw = line_text.strip()
            if re.match(r"^\([a-z0-9]+\)", first_raw):
                result = False
            else:
                first_clean_char = next((c for c in first_raw if c.isalnum()), "")
                if not (first_clean_char and first_clean_char.islower()):
                    result = False
                else:
                    result = True
        else:
            result = True

        logger.debug(
            "CONT? line=%r x0=%.1f prev_end_early=%s justified=%s -> %s",
            line_text[:40],
            geom.x0,
            self._ended_early(prev_geom, geom.first_word_w, content_right) if prev_geom else None,
            is_justified,
            result,
        )
        return result


    @staticmethod
    def _adjust_item_word_positions(item_words, raw_text=None, cleaned_text=None):
        """
        Adjusts the character position indices of words within a list item
        by removing the offset caused by the list marker (bullet point, number etc).

        Args:
            item_words (list[WordInfo]): Words belonging to a single list item.
            raw_text (str): Item text including the list marker.
            cleaned_text (str): Item text with the list marker stripped.
        """

        marker_offset = None
        if raw_text and cleaned_text:
            word_position = raw_text.find(cleaned_text)
            if word_position >= 0:
                marker_offset = word_position
        if marker_offset is None:
            if len(item_words) <= 1:
                return
            marker_offset = item_words[1].start_char

        for word in item_words:
            word.start_char -= marker_offset
            word.end_char -= marker_offset

        for word in item_words:
            if word.start_char < 0:
                word.start_char = 0
            if word.end_char < 0:
                word.end_char = 0


    @staticmethod
    def is_header(words: list[WordInfo]) -> bool:
        """
        Determines if a given sequence of words constitutes a heading based on
        typographical features (bold, italic, or font size).

        Args:
            words (list[WordInfo]): A list of WordInfo objects to evaluate.

        Returns:
            bool: True if the words format matches a heading (fully bold/italic and short,
            or has an unusually large average size), False otherwise.
        """
        if not words:
            return False
        is_bold = all(w.bold for w in words)
        is_italic = all(w.italic for w in words)
        avg_size = sum(w.size for w in words) / len(words)
        return (
            (is_bold and len(words) < 15)
            or (is_italic and len(words) < 15)
            or avg_size > 12.5
        )

    @staticmethod
    def is_keywords(words: list[WordInfo]) -> bool:
        """
        Checks if a given sequence of words represents a 'keywords' or 'abbreviations' section
        by analyzing the beginning of the constructed string.

        Args:
            words (list[WordInfo]): A list of WordInfo objects to evaluate.

        Returns:
            bool: True if the text begins with recognized keyword/abbreviation identifiers
            (in Polish or English), False otherwise.
        """
        if not words:
            return False
        full_text = " ".join(w.text for w in words).strip()
        if full_text.lower().startswith(
            ("słowa kluczowe", "keywords", "key words", "keywords:", "skróty")
        ):
            return True
        return False

    @staticmethod
    def _is_formula_like_math_block(text: str, words: list[WordInfo]) -> bool:
        """Determines if an intercepted math block is a true formula (e.g. equation) rather than prose or bullets."""
        has_relation = bool(re.search(r"[=≈≠≤≥<>∈∉⊂⊆∪∩∫∬∭∮∑∏√±×÷→⇒⇔∀∃]", text))
        has_true_math_font = any(
            any(mf in (w.font or "").lower() for mf in ("math", "cmmi", "cmsy", "msbm"))
            for w in words
        )
        if not (has_relation or has_true_math_font):
            return False
        if re.search(
            r"\b(roku|r\.|lat|lata|zgonów|emisji|dystansu|odcinki|tys\.|proc\.|godz\.)\b",
            text,
            re.IGNORECASE,
        ):
            return False
        if re.search(r"^[–—\-−•·\s]*[a-ząćęłńóśźż]{3,}", text, re.IGNORECASE) and not has_relation:
            return False
        return True

    @staticmethod
    def is_math(words: list[WordInfo]) -> bool:
        """
        Evaluates a sequence of words to determine if it represents a mathematical expression.
        Analyzes factors such as the presence of leader dots, space density, and the use of specific math fonts.

        Args:
            words (list[WordInfo]): A list of WordInfo objects to evaluate.

        Returns:
            int: An integer code indicating the detection result (e.g., 0 for not math, 1 for high space density, 2 for dominant math fonts).
        """
        if not words:
            return 0

        full_text_with_spaces = " ".join(w.text for w in words)
        if re.search(r"(?:\.\s*){4,}", full_text_with_spaces):
            return 0
        if PDFMapper._is_citation_only(full_text_with_spaces):
            return 0


        math_font_names = ("math", "cmmi", "cmr", "cmsy", "cmex", "symbol", "msbm")
        max_size = max((w.size for w in words if getattr(w, "size", 0)), default=0.0)
        prose_words = [
            w for w in words
            if not any(mf in (w.font or "").lower() for mf in math_font_names)
            and sum(c.isalpha() for c in w.text) >= 3
            and not getattr(w, "is_index", False)
            and (max_size <= 0 or getattr(w, "size", max_size) >= max_size * 0.8)
        ]
        if len(prose_words) >= 3:
            return 0

        spaces_count = sum(w.text.count(" ") for w in words) + (len(words) - 1)

        total_chars_with_spaces = sum(len(w.text) for w in words) + (len(words) - 1)

        space_density = (
            spaces_count / total_chars_with_spaces if total_chars_with_spaces > 0 else 0.0
        )
        if space_density > 0.3:
            return 1

        # A line of running text whose only math-font words are plain numbers (e.g. "wynosić 6,00 mm," or
        # "0,40 mm do 0,48 mm.") is a continuation of a sentence, not a formula: it holds at least two ordinary
        # words (also short ones like units). Variables and symbols (v, ∈, =) keep the line a formula.
        math_words = [w for w in words if any(mf in (w.font or "").lower() for mf in math_font_names)]
        plain_words = [
            w for w in words
            if w not in math_words
            and sum(c.isalpha() for c in w.text) >= 2
            and all(c.isalpha() or c in ",.;:" for c in w.text)
        ]
        if len(plain_words) >= 2 and all(re.fullmatch(r"[\d.,]+", w.text) for w in math_words):
            return 0

        math_font_count = sum(
            1
            for w in words
            if any(
                mf in w.font.lower() for mf in ["math", "cmmi", "cmr", "cmsy", "symbol"]
            )
        )
        if len(words) > 0 and (math_font_count / len(words)) > 0.4:
            return 2

        full_text = "".join(w.text for w in words).replace(" ", "")
        if not full_text:
            return 0

        math_chars_pattern = (
            r"[0-9=\+\-\*/<>\∑\∫\∏\√\∞\≈\≠\≡\≤\≥\{\}\(\)\[\]\|\α-\ω\Α-\Ω]"
        )
        math_chars_count = len(re.findall(math_chars_pattern, full_text))

        single_letter_count = sum(
            1 for w in words if len(w.text) == 1 and w.text.isalpha()
        )

        ratio = (math_chars_count + single_letter_count) / len(full_text)

        if ratio > 0.35:
            return 3
        else:
            return 0

    def _finishes_sentence(self, words) -> bool:
        """True for the last line of an unfinished paragraph that is made mostly of numbers and brackets, e.g.
        "(81,25) i model-x-2.5B (79,10)." A formula is indented or centred, or holds operators."""
        if not self.paragraph_buffer or self.list_buffer or not words:
            return False
        previous = self.paragraph_buffer[-1]
        if not previous.get("words") or self._ends_sentence(previous["content"].rstrip()):
            return False
        text = " ".join(w.text for w in words)
        return (
            text.endswith(".")
            and not re.search(r"[=≈≠≤≥<>∈∑∫∏√±×÷→+*]", text)
            and bool(re.search(r"(?<![\w-])[^\W\d_]+(?![\w-])", text))      # an ordinary word, also "i"
            and words[0].bbox[0] <= min(w.bbox[0] for w in previous["words"]) + 5
        )

    @staticmethod
    def is_inside_table(block_bbox: list, table_bboxes: list) -> bool:
        """
        Determines whether a specific text block is located within the boundaries of any known tables.
        Calculates the intersection area between the block and the tables, allowing for a slight margin of error.

        Args:
            block_bbox (list): The bounding box of the text block [x0, y0, x1, y1].
            table_bboxes (list): A list of bounding boxes for all detected tables, where each is [x0, y0, x1, y1].

        Returns:
            bool: True if the block's area intersecting with a table exceeds the defined threshold, False otherwise.
        """
        bx0, by0, bx1, by1 = block_bbox
        block_area = (bx1 - bx0) * (by1 - by0)
        if block_area <= 0:
            return False

        for tx0, ty0, tx1, ty1 in table_bboxes:
            ix0 = max(bx0, tx0 - 5)
            iy0 = max(by0, ty0 - 5)
            ix1 = min(bx1, tx1 + 5)
            iy1 = min(by1, ty1 + 5)
            if ix0 < ix1 and iy0 < iy1:
                intersect_area = (ix1 - ix0) * (iy1 - iy0)
                if intersect_area / block_area > PDFMapper.TABLE_INTERSECT_THRESH:
                    return True
        return False

    # Zarządzanie buforami (Wymagają stanu)
    def _empty_paragraph_buffer(self, debug_why_empty=""):
        """
        Processes and clears the current paragraph buffer, converting accumulated lines
        into a single logical block (e.g., paragraph, heading, keywords, or acronyms).
        It handles text concatenation, hyphenation resolution, and evaluates typographical
        errors (widows, bastards, shoemakers) before appending the finalized block to
        the document's logical blocks.

        Args:
            debug_why_empty (str, optional): A debugging note explaining the reason
                for triggering the buffer flush. Defaults to "".
        """
        if not self.paragraph_buffer:
            return

        is_acronym_block = False
        total_lines = len(self.paragraph_buffer)
        is_widow = 0
        is_bekart = 0
        is_szewc = 0

        # Wykrywanie bloków z akronimami (przypadki, gdzie całość zlepiona w jedną linijkę)
        if total_lines == 1:
            content = self.paragraph_buffer[0]["content"].strip()
            starts_with_sep = bool(re.match(r"^\S{1,15}\s*[-–—−‐:=]\s+", content))
            starts_with_upper = bool(re.match(r"^[A-ZĄĆĘŁŃÓŚŹŻ0-9]{2,}\b\s+", content))
            sep_matches = re.findall(r"\s+\S{1,15}\s*[-–—−‐:=]\s+", " " + content)
            if (starts_with_sep or starts_with_upper) and len(sep_matches) >= 3:
                is_acronym_block = True

        # Wykrywanie bloków z akronimami (więcej niż trzy linijki)
        elif total_lines > 3:
            acronym_lines = 0
            for data in self.paragraph_buffer:
                text = data["content"].strip()
                if is_acronym(text) == 1:
                    acronym_lines += 1
            if (acronym_lines / total_lines) >= self.ACRONYM_THRESH:
                is_acronym_block = True

        combined_content = ""
        combined_words = []
        current_offset = 0

        # Pętla zapisująca zawartość bufora
        for i, data in enumerate(self.paragraph_buffer):
            content = data["content"]
            separator = ""
            removed_hyphen = False

            if is_acronym_block and i > 0:
                separator = "\n"
            elif i > 0:
                if combined_content.rstrip().endswith("-"):
                    separator = ""
                    if (
                        combined_words
                        and data["words"]
                        and self._is_cross_line_soft_hyphen(combined_words[-1], data["words"][0])
                    ):
                        removed_hyphen = True
                else:
                    separator = " "

            if removed_hyphen:
                combined_content = combined_content.rstrip()[:-1]
                current_offset = len(combined_content)
                if combined_words:
                    combined_words[-1].end_char = current_offset

            for k, word in enumerate(data["words"]):
                shift = current_offset + len(separator)
                if removed_hyphen and k == 0 and combined_words:
                    # "Ope-" + "nUSD": one word "OpenUSD" whose second part is drawn on the next line
                    first_part = combined_words[-1]
                    first_part.text = first_part.text[:-1] + word.text
                    first_part.end_char = word.end_char + shift
                    first_part.extra_boxes = list(first_part.extra_boxes) + [
                        (word.page_number, word.line, word.bbox)
                    ] + list(getattr(word, "extra_boxes", None) or [])
                    continue
                combined_words.append(
                    WordInfo(
                        word_index=len(combined_words),
                        text=word.text,
                        start_char=word.start_char + shift,
                        end_char=word.end_char + shift,
                        font=word.font,
                        size=word.size,
                        bold=word.bold,
                        italic=word.italic,
                        bbox=word.bbox,
                        page_number=word.page_number,
                        line=word.line,
                        is_index = getattr(word, "is_index", False),
                        glued_to_prev = getattr(word, "glued_to_prev", False),
                        extra_boxes = list(getattr(word, "extra_boxes", None) or []),
                    )
                )

            combined_content += separator + content
            if data.get("formula_period") and data["words"]:
                combined_content += "."
                combined_words[-1].text += "."
                combined_words[-1].end_char += 1
            current_offset = len(combined_content)

        block_type = "acronyms" if is_acronym_block else "paragraph"

        if block_type == "paragraph":
            if combined_words:
                avg_size = sum(w.size for w in combined_words) / len(combined_words)
                min_y0 = min(w.bbox[1] for w in combined_words)
                page_num = combined_words[0].page_number
                page_height = getattr(self, "page_heights", {}).get(page_num, 842.0)


            if block_type == "paragraph":
                if PDFMapper.is_header(combined_words):
                    block_type = "heading"
                elif PDFMapper.is_keywords(combined_words):
                    block_type = "keywords"
        # a caption of a figure or a table is not a paragraph of the text: its short last line is no widow and its
        # place at the top of a page is no bastard
        is_caption = bool(
            self.IMG_PATTERN.match(combined_content.strip())
            or self.TAB_PATTERN.match(combined_content.strip())
            or self._is_figure_caption_fragment(combined_words)
        )
        # a formula left in a paragraph has no widow, bastard or shoemaker; "cmr" is not listed, LaTeX sets text in it
        math_words = sum(
            any(name in (w.font or "").lower() for name in ("math", "cmmi", "cmsy", "cmex", "msbm"))
            for w in combined_words
        )
        is_formula = 2 * math_words > len(combined_words)
        # nor has a listing: its lines end where the code does
        is_code = bool(combined_words) and all(
            any(mono in (w.font or "").lower() for mono in (*self.MONOSPACE_FONTS, "lmmono", "lmtt"))
            for w in combined_words
        )
        if block_type == "paragraph" and not is_caption and not is_formula and not is_code:
            is_widow = (
                is_widow_func(combined_words)
                if is_widow_func(combined_words) != 0
                else 0
            )
            is_bekart = (
                is_bekart_func(combined_words)
                if is_bekart_func(combined_words) != 0
                else 0
            )
            is_szewc = (
                is_szewc_func(combined_words)
                if is_szewc_func(combined_words) != 0
                else 0
            )

        is_bib = getattr(self, "in_bibliography_section", False)

        if is_bib:
            if combined_words:
                bbox = [
                    min(w.bbox[0] for w in combined_words),
                    min(w.bbox[1] for w in combined_words),
                    max(w.bbox[2] for w in combined_words),
                    max(w.bbox[3] for w in combined_words),
                ]
            else:
                bbox = [0, 0, 0, 0]
            item = ListItem(
                item_id=self.paragraph_buffer[0]["block_id"],
                marker_type="none",
                text=combined_content,
                bbox=bbox,
                words=combined_words,
            )
            list_block = ListBlock(
                block_id=self.paragraph_buffer[0]["block_id"],
                content=combined_content,
                bbox=bbox,
                type="list",
                is_bibliography=True,
                items=[item],
                words=combined_words,
            )
            list_block._seq = self._block_seq
            self._block_seq += 1
            self.logical_blocks.append(list_block)
        else:
            p_block = ParagraphBlock(
                block_id=self.paragraph_buffer[0]["block_id"],
                content=combined_content,
                words=combined_words,
                type=block_type,
                is_widow=is_widow,
                is_bekart=is_bekart,
                is_szewc=is_szewc,
                debug_empty=debug_why_empty,
            )
            p_block._seq = self._block_seq
            self._block_seq += 1
            self.logical_blocks.append(p_block)
        self.paragraph_buffer.clear()


    def _item_to_paragraph(self, data) -> ParagraphBlock:
        """
        Converts a single list item into a paragraph block, leaving out marker offset for correct linguistic parsing,
        marker remains as item[0], for bibliography checks.
        """
        item = data["item"]
        words = item.words
        marker_word = None
        if len(words) > 1 and words[0].start_char == 0 and words[0].end_char == 0:
            if words[0].text == "-":
                marker_word = words[0]
            words = words[1:]
        return ParagraphBlock(
            block_id=data["block_id"],
            content=item.text,
            words=words,
            marker_word=marker_word,
        )

    def _empty_list_buffer(self, reason: str = ""):
        """
        Processes and clears the current list buffer, aggregating accumulated list items
        into a finalized ListBlock. It combines text, words, and bounding boxes across
        all items, determines the specific list type (e.g., standard list, code snippet),
        and appends the resulting block to the document's logical blocks.
        """
        if not self.list_buffer:
            return

        if getattr(self, "in_bibliography_section", False):
            logger.debug(
                "EMPTY_LIST_BUFFER in bib: reason=%r, count=%d, first_item=%r",
                reason,
                len(self.list_buffer),
                self.list_buffer[0]["item"].text[:60] if self.list_buffer else "",
            )

        items = [data["item"] for data in self.list_buffer]
        all_words = []
        for item in items:
            all_words.extend(item.words)

        combined_content = "\n".join(item.text for item in items)

        is_sublist = self.USE_NESTED_LISTS and (bool(self.list_stack) or reason == "koniec podlisty")
        if len(items) > 1 or is_sublist:
            first_item_data = self.list_buffer[0]

            is_bibiography = (
                True if getattr(self, "in_bibliography_section", False) else False
            )
            
            if is_bibiography:
                valid_markers = [item.marker_type for item in items if getattr(item, "marker_type", "none") != "none"]
                dominant_marker = max(set(valid_markers), key=valid_markers.count) if valid_markers else "none"
                for item in items:
                    item.marker_type = dominant_marker

            if not is_bibiography and any(getattr(item, "marker_type", "") == "number_in_brackets" for item in items):
                for data in self.list_buffer:
                    p_block = self._item_to_paragraph(data)
                    p_block._seq = data.get("_seq", self._block_seq)
                    self._block_seq += 1
                    self.logical_blocks.append(p_block)
                self.list_buffer.clear()
                return

            data = self.list_buffer[0]
            item = data["item"]

            is_code = item.marker_type == "listing"
            if self.USE_GEOMETRY_HEURISTICS and not is_code and len(items) > 1:
                is_monospace = any(
                    any(mono in (getattr(w, "font", "") or "").lower() for mono in self.MONOSPACE_FONTS)
                    for w in all_words
                )
                x0_values = [it.bbox[0] for it in items]
                constant_x0 = (max(x0_values) - min(x0_values)) <= 5.0
                if is_monospace and constant_x0:
                    is_code = True

            if is_code:
                list_type = "code_snippet"
            else:
                list_type = "list"

            new_list_block = ListBlock(
                block_id=f"list_{first_item_data['block_id']}",
                content=combined_content,
                is_bibliography=is_bibiography,
                words=all_words,
                items=items,
                bbox=first_item_data["bbox"],
                type=list_type,
            )

            all_bboxes = [item.bbox for item in items]
            new_list_block.bbox = [
                min(b[0] for b in all_bboxes),
                min(b[1] for b in all_bboxes),
                max(b[2] for b in all_bboxes),
                max(b[3] for b in all_bboxes),
            ]
            new_list_block._seq = self.list_buffer[0].get("_seq", self._block_seq)
            self.logical_blocks.append(new_list_block)
        else:
            data = self.list_buffer[0]
            p_block = self._item_to_paragraph(data)
            p_block._seq = data.get("_seq", self._block_seq)
            self.logical_blocks.append(p_block)
        self.list_buffer.clear()

    def _flush_all_lists(self, reason: str = ""):
        """
        Flushes the current list buffer and unwinds any suspended lists from list_stack.
        """
        self._empty_list_buffer(reason)
        while self.list_stack:
            self.list_buffer = self.list_stack.pop()
            self._empty_list_buffer(reason)

    def _marker_x0(self):
        """
        Returns the x0 coordinate of the active list's most recent item.
        Prefers the first word's bounding box (the marker), falls back to bbox[0].
        """
        if not self.list_buffer:
            return None
        last_item = self.list_buffer[-1]
        if last_item.get("words"):
            return last_item["words"][0].bbox[0]
        return last_item.get("bbox", [0])[0]

    def _handle_marker_line(self, new_marker: str, new_x0: float | None):
        """
        Replaces _close_if_marker_changed: manages list nesting and resumption based on marker x0.
        - Deeper (x0 > cur_x0 + 12): suspends current list onto list_stack and starts sublist.
        - Shallower (x0 < cur_x0 - 12): flushes sublist and restores matching parent list.
        - Same level, different marker: flushes current list.
        """
        if not self.list_buffer:
            return

        cur_x0 = self._marker_x0()
        cur_marker = self.list_buffer[-1]["item"].marker_type

        NESTABLE_PARENTS = {"bullet", "dash", "number_with_dot",
                    "number_with_bracket", "letter_with_bracket"}
        NESTABLE_CHILDREN = {"bullet", "dash"}

        can_nest = (
            self.USE_NESTED_LISTS
            and cur_marker in NESTABLE_PARENTS
            and new_marker in NESTABLE_CHILDREN
)

        if (
            can_nest
            and new_x0 is not None
            and cur_x0 is not None
            and new_x0 > cur_x0 + 12
        ):
            self.list_stack.append(self.list_buffer)
            self.list_buffer = []
            return

        if self.USE_NESTED_LISTS and new_x0 is not None and cur_x0 is not None:
            while self.list_stack and new_x0 < cur_x0 - 12:
                self._empty_list_buffer("koniec podlisty")
                self.list_buffer = self.list_stack.pop()
                cur_x0 = self._marker_x0()
                if cur_x0 is None:
                    break
                cur_marker = self.list_buffer[-1]["item"].marker_type

        if cur_marker != new_marker:
            self._empty_list_buffer("zmiana typu markera")

    def _close_if_marker_changed(self, new_marker: str):
        """
        Backwards-compatible wrapper calling _handle_marker_line without geometry.
        """
        self._handle_marker_line(new_marker, None)

    # Logika podziału i (wielokrotnych) spacji
    # "... decyzji. [18]" / "... decyzji. [17, s. 73]": the sentence ended before the citation
    _SENTENCE_THEN_CITATION = re.compile(r"[.!?:;]\s*(?:\[[^\[\]\n]{1,40}\]\s*)+$")
    # a line made only of citations: "[18]", "[19], [20]", "[17, s. 73]"
    _CITATION_ONLY = re.compile(
        r"(?:\[\s*\d[\d\s,;\-\u2013]*(?:,?\s*(?:s|ss|str|p|pp)\.?\s*\d[\d\s\-\u2013]*)?\]\s*[,;.]?\s*)+",
        re.IGNORECASE,
    )

    @classmethod
    def _is_citation_only(cls, text):
        return bool(text) and bool(cls._CITATION_ONLY.fullmatch(text.strip()))

    @classmethod
    def _ends_sentence(cls, text):
        """True when `text` ends with sentence punctuation, also when only a bibliography citation follows it."""
        text = text.strip()
        return bool(text) and (
            text[-1] in {".", "!", "?", ":", ";"}
            or bool(cls._SENTENCE_THEN_CITATION.search(text))
            or cls._is_citation_only(text)
        )

    def _detect_paragraph_break(
        self,
        current_y0,
        current_y1,
        line_x0,
        x0_margin,
        full_text,
        is_valid_list_cont,
        geom: LineGeom | None = None,
        prev_geom: LineGeom | None = None,
        content_right: float | None = None,
        block_line_x0s: list[float] | None = None,
        next_text: str = "",
    ):
        """
        Determines whether the current text line indicates the start of a new paragraph
        based on spatial positioning (vertical gaps, horizontal indentation) and
        linguistic cues (ending punctuation).

        Args:
            current_y0 (float): The top Y-coordinate of the current line.
            current_y1 (float): The bottom Y-coordinate of the current line.
            line_x0 (float): The starting X-coordinate of the current line.
            x0_margin (float): The standard left margin X-coordinate of the page.
            full_text (str): The text accumulated in the current line so far.
            is_valid_list_cont (bool): Indicates if the line has been identified as a
                valid continuation of an ongoing list.
            geom (LineGeom, optional): Geometry details of current line.
            prev_geom (LineGeom, optional): Geometry details of previous line.
            content_right (float, optional): Estimated right boundary of content on page.
            block_line_x0s (list[float], optional): List of x0 positions of lines in current block.

        Returns:
            tuple[bool, str]: A tuple containing a boolean indicating if a paragraph
            break was detected, and a string with the debugging reason for the break.
        """
        is_new_paragraph = False
        debug_reason = ""


        if prev_geom and abs(current_y0 - prev_geom.y0) < 3.0:
            return False, ""
        
        finished = True
        if full_text.strip():
            stripped = full_text.strip()
            finished = (
                self._ends_sentence(stripped)
                or bool(self.IMG_PATTERN.match(stripped))
                or bool(self.TAB_PATTERN.match(stripped))
            ) and not self._ends_with_line_hyphen(stripped)
        elif self.paragraph_buffer:
            p_content = self.paragraph_buffer[-1]["content"].strip()
            finished = (
                self._ends_sentence(p_content)
                or bool(self.IMG_PATTERN.match(p_content))
                or bool(self.TAB_PATTERN.match(p_content))
            ) and not self._ends_with_line_hyphen(p_content)
        elif self.list_buffer:
            item_text = self.list_buffer[-1]["item"].text.strip()
            finished = bool(item_text and self._ends_sentence(item_text))

        # Wertykalna przerwa
        if self.last_y1 is not None:
            if current_y0 < self.last_y1 - 10:
                self.last_y1 = None
            else:
                vertical_gap = current_y0 - self.last_y1
                line_height = current_y1 - current_y0
                if vertical_gap > line_height * 1.5:
                    if not finished:
                        is_new_paragraph = False
                    else:
                        is_new_paragraph = True
                        debug_reason = "zbyt duża wertykalna przerwa"

        self.last_y1 = current_y1

        # Wcięcie akapitowe
        if not is_new_paragraph:
            if not full_text.strip() and (
                line_x0 > x0_margin + self.MARGIN_INDENT_THRESH
            ):
                if not finished:
                    is_new_paragraph = False 
                else:
                    is_new_paragraph = True
                    debug_reason = "wcięcie na początku bloku/strony"
            elif full_text.strip() and getattr(self, "in_bibliography_section", False):
                if finished and line_x0 <= x0_margin + self.MARGIN_INDENT_THRESH:
                    is_new_paragraph = True
                    debug_reason = "nowy wpis bibliografii (brak wcięcia)"
            elif full_text.strip():
                prev_type, _ = self._classify_block_content(full_text)
                if prev_type == "list" and finished and line_x0 <= x0_margin + self.MARGIN_INDENT_THRESH:
                    is_new_paragraph = True
                    debug_reason = "koniec elementu listy i nowa linia od marginesu"

        if not is_new_paragraph and self._short_line_ends_paragraph(full_text, next_text, geom, prev_geom, content_right):
            is_new_paragraph = True
            debug_reason = "koniec zdania w krótszym wierszu"

        if (
            self._use_geom()
            and not is_new_paragraph
            and geom is not None
            and prev_geom is not None
            and content_right is not None
            and block_line_x0s
        ):
            if (
                self._indent_vs_block(geom.x0, block_line_x0s)
                and self._ended_early(prev_geom, geom.first_word_w, content_right)
                and finished
                # the next line of a centred caption is indented and follows a short line as well
                and not (
                    (self.IMG_PATTERN.match(full_text.strip()) or self.TAB_PATTERN.match(full_text.strip()))
                    and not self._ends_sentence(full_text.strip())
                    and abs((geom.x0 + geom.x1) - (prev_geom.x0 + prev_geom.x1)) <= 8
                )
            ):
                is_new_paragraph = True
                debug_reason = "wcięcie względem bloku oraz przedwczesny koniec linii"
            #TU DODAC SPRAWDZENIE CZY JEST NA TEJ SAMEJ LINII
        if is_valid_list_cont:
            is_new_paragraph = False

        return is_new_paragraph, debug_reason

    @staticmethod
    def _glue_combining(full_text, word, mark, span):
        """Appends a combining mark to an already extracted word, keeping full_text and the word offsets in sync."""
        merged = unicodedata.normalize("NFC", word.text + mark)
        word.text = merged
        word.end_char = word.start_char + len(merged)
        if full_text.endswith(" "):
            full_text = full_text[:-1]
        full_text = full_text[: word.start_char] + merged + full_text[word.start_char + len(merged) :]
        word.bbox[2] = max(word.bbox[2], span.bbox[2])
        word.bbox[3] = max(word.bbox[3], span.bbox[3])
        return full_text

    @staticmethod
    def _strip_trailing_mark(full_text, word, mark):
        """Removes a combining mark from the end of an already extracted word."""
        stripped = unicodedata.normalize("NFC", unicodedata.normalize("NFD", word.text)[: -len(mark)])
        full_text = full_text[: word.start_char] + stripped + full_text[word.end_char :]
        word.text = stripped
        word.end_char = word.start_char + len(stripped)
        return full_text

    def _extract_words_with_spacing(
        self, line, full_text, words_info, page_num, word_counter, line_x1
    ):
        """
        Extracts individual words from a text line, estimates their precise bounding boxes,
        and reconstructs the text with appropriate spacing. It dynamically calculates
        horizontal gaps between spans to intelligently insert missing spaces, particularly
        handling punctuation and hyphenated line breaks.

        Args:
            line: The line object from the PDF extractor containing text spans.
            full_text (str): The accumulated string of text for the current block.
            words_info (list[WordInfo]): The list accumulating WordInfo objects.
            page_num (int): The current page number.
            word_counter (int): The current global index/counter for extracted words.
            line_x1 (float): The ending X-coordinate of the current line.

        Returns:
            tuple[str, list[WordInfo], int]: A tuple containing the updated full_text string,
            the appended words_info list, and the incremented word_counter.
        """
        line_gaps = []
        for i in range(len(line.spans) - 1):
            g = line.spans[i + 1].bbox[0] - line.spans[i].bbox[2]
            if g > 0:
                line_gaps.append(g)

        m_gap = statistics.median(line_gaps) if line_gaps else 3.0
        prev_span_x1 = None
        prev_span_text = ""
        pending_mark = ""  # combining mark waiting for the next word (see the is_combining branch)

        span_sizes = [s.size for s in line.spans if s.text.strip()]
        line_base_size = statistics.mode(span_sizes) if span_sizes else getattr(self, "main_font_size", 12.0)

        for span in line.spans:
            word_text = span.text.replace("\u200b", "").strip()
            if not word_text:
                continue

            is_span_index = is_index(span, line_base_size)


            is_combining = all(
                unicodedata.category(ch).startswith("M") for ch in word_text
            )
            if is_combining and words_info:
                last_word = words_info[-1]
                already_glued = unicodedata.normalize("NFD", last_word.text).endswith(word_text)
                # In a math font the accent is drawn before the symbol it decorates, and the symbols around it are in
                # the same font, so "same font as the word before" says nothing there: "𝜖) ̂𝐴" is an accent of 𝐴.
                # Only a mark the word before already carries stays with it.
                belongs_to_previous = last_word.font == span.font and (already_glued or "math" not in (span.font or "").lower())
                if belongs_to_previous:
                    # accent typeset in the same font as the letter before it (e.g. LaTeX ogonek)
                    if not already_glued:
                        full_text = self._glue_combining(full_text, last_word, word_text, span)
                else:
                    if already_glued:  # the word text from PyMuPDF already carries it on the previous char
                        full_text = self._strip_trailing_mark(full_text, last_word, word_text)
                    pending_mark += word_text
                prev_span_x1 = span.bbox[2]
                continue

            glued_to_prev = False
            if prev_span_x1 is not None:
                current_gap = span.bbox[0] - prev_span_x1
                # "[17]" printed right against the word before it (the space is only added by the code below)
                glued_to_prev = bool(
                    re.match(r"^\[\s*\d", word_text)
                    and prev_span_text[-1:].isalpha()
                    and current_gap < 0.12 * max(getattr(span, "size", 0) or 0, 1.0)
                )

                glued_hyphen_suffix = bool(
                    len(word_text) > 1
                    and word_text[0] == "-"
                    and word_text[1].isalnum()
                    and prev_span_text
                    and prev_span_text[-1].isalnum()
                    and current_gap < 0.12 * max(getattr(span, "size", 0) or 0, 1.0)
                )

                if not (
                    (re.search(r"\S-$", full_text.rstrip()) and abs(line_x1 - span.bbox[2]) < 50)
                    or glued_hyphen_suffix
                ):
                    full_text += " "

                after_punct = full_text.strip().endswith((".", "!", "?", ":", ";"))

                if current_gap > 1.2 * m_gap and not after_punct:
                    full_text += " "
                if current_gap > 1.5 * m_gap and after_punct:
                    full_text += " "

            sub_words = word_text.split()
            span_x0, span_y0, span_x1, span_y1 = span.bbox
            span_width = span_x1 - span_x0
            total_chars = len(word_text)
            current_sub_x0 = span_x0

            for i, sub_w in enumerate(sub_words):
                if i > 0:
                    full_text += " "
                if pending_mark and i == 0:
                    sub_w = sub_w[:1] + pending_mark + sub_w[1:]
                    pending_mark = ""
                sub_w = unicodedata.normalize("NFC", sub_w)
                start_char = len(full_text)
                sub_w_width = (
                    (len(sub_w) / total_chars) * span_width if total_chars > 0 else 0
                )
                sub_x1 = current_sub_x0 + sub_w_width
                approx_bbox = [current_sub_x0, span_y0, sub_x1, span_y1]

                words_info.append(
                    WordInfo(
                        word_index=word_counter,
                        text=sub_w,
                        start_char=start_char,
                        end_char=start_char + len(sub_w),
                        font=span.font,
                        size=span.size,
                        bold=span.bold,
                        italic=span.italic,
                        bbox=approx_bbox,
                        page_number=page_num,
                        line=self.curr_line,
                        is_index = is_span_index,
                        glued_to_prev = glued_to_prev and i == 0,
                    )
                )

                full_text += sub_w
                word_counter += 1

                space_width = (1 / total_chars) * span_width if total_chars > 0 else 0
                current_sub_x0 = sub_x1 + space_width

            prev_span_x1 = span.bbox[2]
            prev_span_text = word_text

        if pending_mark and words_info:  # no word followed the mark in this line
            full_text = self._glue_combining(full_text, words_info[-1], pending_mark, line.spans[-1])

        line_y0 = line.spans[0].bbox[1] if line.spans else line.bbox[1]
        if getattr(self, "_last_extracted_y0", None) is not None:
            if abs(line_y0 - self._last_extracted_y0) > 3.0:
                self.curr_line += 1
        self._last_extracted_y0 = line_y0
        if not full_text.endswith(" ") and not full_text.rstrip().endswith("-"):
            full_text += " "

        return full_text, words_info, word_counter

    def _is_float_text(self, text):
        """True for a caption of a figure or a table and for its source line."""
        text = text.strip()
        return any(p.match(text) for p in (self.IMG_PATTERN, self.TAB_PATTERN, self.SOURCE_PATTERN))

    def _find_broken_paragraph(self, end):
        """
        Looks back from logical_blocks[end - 1], over captions and source lines only, for a paragraph that stops in
        the middle of a word. Returns its index or None.
        """
        for i in range(end - 1, -1, -1):
            block = self.logical_blocks[i]
            words = getattr(block, "words", [])
            is_caption_fragment = (
                bool(words)
                and hasattr(words[0], "page_number")
                and self._is_figure_caption_fragment(words)
            )
            if (
                block.type in ("image_description", "table_description")
                or self._is_float_text(block.content)
                or is_caption_fragment
            ):
                continue
            if block.type == "paragraph" and self._ends_with_line_hyphen(block.content.rstrip()):
                return i
            return None
        return None

    def _continues_body_text(self, paragraph, size, x0, x0_margin):
        """
        Whether a line of this font size starting at x0 can be the rest of a word broken at the end of `paragraph`.
        True: set like the body text and at its left edge (such a line is never indented). False: clearly not, smaller
        than the body text or far from the edge, like a further line of a source. None: in between.
        """
        if paragraph.words[-1].size - size > 0.5:
            return False
        distance = min(abs(x0 - min(word.bbox[0] for word in paragraph.words)), abs(x0 - x0_margin))
        if distance > self.MAX_MARGIN_SHIFT:
            return False
        return True if distance <= self.BODY_EDGE_TOLERANCE and abs(size - paragraph.words[-1].size) <= 0.5 else None

    def _source_line_break(self, full_text, next_line, size, x0, x0_margin):
        """
        For a source line standing between the two parts of a broken word: True when next_line is the second part and
        must not be glued to the source, False when next_line is a further line of the source after an abbreviation,
        None in every other case and in doubt (the ordinary paragraph detection decides).
        """
        collected = [data["content"] for data in self.paragraph_buffer] + [full_text]
        text = " ".join(part.strip() for part in collected if part.strip())
        if not (self.SOURCE_PATTERN.match(text) and next_line[:1].islower()):
            return None
        start = self._find_broken_paragraph(len(self.logical_blocks))
        if start is None or not self.logical_blocks[start].words or size is None:
            return None
        body_line = self._continues_body_text(self.logical_blocks[start], size, x0, x0_margin)
        # "... Smith et al." / "and others": the dot of an abbreviation does not end a source of several lines
        if self.ENDING_ABBREVIATION.search(text):
            return False if body_line is False else None
        return True if body_line and self._ends_sentence(text) else None

    def _join_paragraphs_split_by_floats(self):
        """
        Joins a paragraph broken in a word with its rest standing after a figure or a table ("in-" / figure, caption,
        source / "strumentu ..."): one paragraph, one word highlighted in both places.
        """
        i = 0
        while i < len(self.logical_blocks):
            rest = self.logical_blocks[i]
            start = None
            if rest.type == "paragraph" and rest.words and not self._is_float_text(rest.content):
                start = self._find_broken_paragraph(i)
            # Adjacent blocks on one page aren't separated by a float; a page boundary can split a paragraph.
            if start is None or not self.logical_blocks[start].words:
                i += 1
                continue

            head_block = self.logical_blocks[start]
            head, tail = head_block.words[-1], rest.words[0]
            if start == i - 1 and head.page_number == tail.page_number:
                i += 1
                continue
            # a further line of a source split off as a block of its own is smaller than the body text or indented
            # (the margins of facing pages differ, hence the wide limit)
            indent = tail.bbox[0] - min(word.bbox[0] for word in head_block.words)
            if not (0 <= tail.page_number - head.page_number <= 2 and abs(tail.size - head.size) <= 0.5
                    and indent <= self.MAX_MARGIN_SHIFT and self._is_cross_line_soft_hyphen(head, tail)):
                i += 1
                continue

            floats = self.logical_blocks[start + 1:i]
            floats_on_first_page = all(w.page_number == head.page_number for b in floats for w in b.words)
            base = head_block.content.rstrip()[:-1]
            offset = len(base)
            head_block.content = base + rest.content
            head.text = head.text[:-1] + tail.text
            head.end_char = offset + tail.end_char
            head.extra_boxes = list(head.extra_boxes) + [(tail.page_number, tail.line, tail.bbox)] \
                + list(tail.extra_boxes)
            for word in rest.words[1:]:
                word.start_char += offset
                word.end_char += offset
                head_block.words.append(word)
            for index, word in enumerate(head_block.words):
                word.word_index = index

            head_block.is_widow = is_widow_func(head_block.words)
            head_block.is_szewc = is_szewc_func(head_block.words)
            # text under a figure on the new page is not at the top of that page, so it is no bastard
            head_block.is_bekart = is_bekart_func(head_block.words) if floats_on_first_page else 0
            del self.logical_blocks[i]

    # Główna metoda mapowania
    def map_to_schema(self, old_doc: DocumentData) -> FinalDocument:
        """
        The main mapping method that transforms raw extracted PDF data into a highly
        structured FinalDocument schema. It reinitializes the mapper's state, processes
        the document page by page, flushes remaining buffers, and runs a comprehensive
        suite of post-processing routines (e.g., merging headings, tagging captions,
        extracting acronyms, and verifying bibliography references).

        Args:
            old_doc (DocumentData): The raw, parsed data extracted directly from the PDF.

        Returns:
            FinalDocument: The fully structured document containing categorized logical blocks,
            floating visual elements, and reference sections ready for NLP analysis.
        """
        self.__init__()

        self.main_font_size = old_doc.get_most_common_font_size()
        self.page_heights = {page.number: page.height for page in old_doc.pages}
        self.page_image_bboxes = {page.number: [image.bbox for image in page.images] for page in old_doc.pages}

        self.avg_line_spacing = old_doc.metadata.get("avarge_line_spacing", 18.0)

        new_doc = FinalDocument(
            metadata=old_doc.metadata,
            floating_elements=FloatingElements(),
            reference_sections=ReferenceSections(),
        )
        self.logical_blocks = new_doc.logical_blocks


        for page in old_doc.pages:
            self._process_page(page, new_doc)

        self._flush_all_lists("koniec dokumentu")
        self._empty_paragraph_buffer("finalne opróżnienie")

        self.logical_blocks.sort(key=lambda b: getattr(b, "_seq", 0))

        self._merge_adjacent_headings()
        self._extract_acronyms_to_schema(new_doc)
        self._tag_formula_legends()
        self._tag_special_lists(old_doc)
        self._tag_visual_descriptions(new_doc)
        self._pair_descriptions_with_visuals(new_doc)
        self._join_paragraphs_split_by_floats()
        self._fix_offsets()
        self._verify_bibliography_references()
        self._flag_bibliography_widows()
        self._flag_lonely_citations()
        self._verify_caption_sources(new_doc)
        self._assign_unique_ids()

        new_doc.metadata["main_font"] = old_doc.get_most_common_font()

        return new_doc

    def _process_page(self, page, new_doc):
        """
        Processes a single page of the document to classify and extract its text blocks,
        lines, and visual elements. It evaluates spatial positioning to detect paragraph
        breaks, list continuations, page transitions, and floating artifacts (such as
        page numbers or standalone mathematical expressions). It also populates the
        document's visual elements list with images and tables found on the page.

        Args:
            page: The raw page object containing text blocks, tables, and images.
            new_doc (FinalDocument): The structured document instance currently being populated.
        """
        self.last_y1 = None
        bottom_thresh = page.height - self.BOTTOM_MARGIN_OFFSET
        table_bboxes = [t.bbox for t in page.tables]

        def inside_figure(bbox):
            return any(
                bbox[0] >= image.bbox[0] - 0.5 and bbox[1] >= image.bbox[1] - 0.5
                and bbox[2] <= image.bbox[2] + 0.5 and bbox[3] <= image.bbox[3] + 0.5
                for image in page.images
            )

        img_pattern = self.IMG_PATTERN
        tab_pattern = self.TAB_PATTERN

        geometry_classifier = GeometryClassifier()
        margins = geometry_classifier.calculate_margins(
            [{"bbox": b.bbox} for b in page.text_blocks], page.width, page.height
        )
        x0_margin = margins["left"]

        if self.USE_GEOMETRY_HEURISTICS:
            xs = sorted(
                l.bbox[2]
                for b in page.text_blocks
                for l in b.lines
                if getattr(l, "alignement", "") == "justified"
            )
            content_right = (
                xs[int(len(xs) * 0.9)]
                if xs
                else (
                    sorted(l.bbox[2] for b in page.text_blocks for l in b.lines)[
                        int(len([l.bbox[2] for b in page.text_blocks for l in b.lines]) * 0.9)
                    ]
                    if [l.bbox[2] for b in page.text_blocks for l in b.lines]
                    else page.width - margins.get("right", 50)
                )
            )
        else:
            content_right = None

        self.current_page = page.number
        self.content_rights[page.number] = content_right
        self.line_pitches = self._usual_line_pitches(page)

        prev_geom: LineGeom | None = None
        prev_line_text: str = ""
        prev_line_justified: bool = False
        ref_pitch: float | None = None
        formula_regions = (
            self._formula_regions(page, content_right) if self._use_geom() else []
        )

        for block in self._merge_subcaption_blocks(page):
            if inside_figure(block.bbox):
                self._empty_paragraph_buffer("figure text")
                prev_geom = None
                ref_pitch = None
                continue
            if getattr(block, "block_type", "") == "footnote":
                new_doc.floating_elements.page_artifacts.append(
                    PageArtifact(
                        artifact_id=f"fn_{block.block_id}",
                        type="footnote",
                        page_number=page.number,
                        text=self._block_text(block),
                        bbox=list(block.bbox),
                    )
                )
                continue
            block_line_x0s = [
                (
                    next((s.bbox[0] for s in l.spans if s.text.strip()), l.spans[0].bbox[0])
                    if l.spans
                    else l.bbox[0]
                )
                for l in block.lines
            ]
            current_marker = (
                self.list_buffer[-1]["item"].marker_type if self.list_buffer else None
            )
            full_text = ""
            words_info = []
            word_counter = 0

            temp_text = (
                "".join(span.text for line in block.lines for span in line.spans)
                .strip()
                .lower()
            )
            x0, y0, x1, y1 = block.bbox

            raw_block_text_for_check = "".join(
                span.text for line in block.lines for span in line.spans
            ).strip()
            sub_caption_pattern = re.compile(r"^\([a-z0-9]+\)\s+", re.IGNORECASE)
            is_visual_caption = bool(
                img_pattern.match(raw_block_text_for_check)
                or tab_pattern.match(raw_block_text_for_check)
                or (sub_caption_pattern.match(raw_block_text_for_check) and bool(page.images or page.tables))
            )
            if is_visual_caption:
                self._caption_continues = False
                if self.paragraph_buffer:
                    self._empty_paragraph_buffer("odcięcie - wykryto blok podpisu")
                if self.list_buffer:
                    self._flush_all_lists("odcięcie - wykryto blok podpisu")

            is_valid_list_cont = False
            fl_pitch = None
            if raw_block_text_for_check.isdigit():
                logger.debug(
                    "DIGIT BLOCK %r y0=%.1f y1=%.1f bottom_thresh=%.1f page_h=%.1f",
                    raw_block_text_for_check,
                    y0,
                    y1,
                    bottom_thresh,
                    page.height,
                )

            if self.list_buffer and not is_visual_caption and not raw_block_text_for_check.isdigit():
                last_item = self.list_buffer[-1]
                item = last_item["item"]
                last_item_page = item.words[-1].page_number if item.words else page.number
                is_page_transition = (last_item_page != page.number) or (self.last_y1 is None) or (y0 < self.last_y1 - 10)

                if is_page_transition and page.images and any(img.bbox[3] <= y0 + 10 for img in page.images):
                    self._flush_all_lists("obraz nad tekstem na nowej stronie")

                if self.list_buffer and self._use_geom() and block.lines:
                    first_line = block.lines[0]
                    self._line_is_monospace = self._is_spans_monospace(first_line.spans)
                    first_v_span = next((s for s in first_line.spans if s.text.strip()), first_line.spans[0] if first_line.spans else None)
                    fl_x0 = first_v_span.bbox[0] if first_v_span else x0
                    fl_x1 = first_line.spans[-1].bbox[2] if first_line.spans else x1
                    fl_y0 = first_line.spans[0].bbox[1] if first_line.spans else y0
                    fl_y1 = first_line.spans[-1].bbox[3] if first_line.spans else y1
                    fl_word_w = (first_v_span.bbox[2] - first_v_span.bbox[0]) if first_v_span else 10.0
                    fl_pitch = (fl_y1 - prev_geom.y1) if (prev_geom and prev_geom.y1 is not None and fl_y1 >= prev_geom.y1) else None
                    fl_font_size = first_v_span.size if first_v_span else None
                    fl_geom = LineGeom(
                        x0=fl_x0,
                        x1=fl_x1,
                        y0=fl_y0,
                        y1=fl_y1,
                        first_word_w=fl_word_w,
                        pitch=fl_pitch,
                        ends_hyphen=bool(raw_block_text_for_check.endswith("-") or raw_block_text_for_check.endswith("–")),
                        font_size=fl_font_size,
                    )
                    is_valid_list_cont = self._is_item_continuation(
                        geom=fl_geom,
                        prev_geom=prev_geom,
                        item=item,
                        ref_pitch=ref_pitch,
                        content_right=content_right,
                        line_text=raw_block_text_for_check,
                        prev_text=prev_line_text,
                        is_justified=prev_line_justified,
                    )
                elif self.list_buffer:
                    last_x0 = last_item["bbox"][0]

                    x_tolerance = 30 if is_page_transition else 20

                    if abs(last_x0 - x0) < x_tolerance or x0 > last_x0:
                        is_valid_list_cont = True

                        if not is_page_transition and self.last_y1 is not None:
                            if (y0 - self.last_y1) > self.MIN_VERTICAL_GAP_LIST:
                                is_valid_list_cont = False

                        strict_x_offset = 20 if is_page_transition else 5
                        if x0 < last_x0 - strict_x_offset:
                            is_valid_list_cont = False

                    if is_valid_list_cont:
                        text_x0 = item.words[1].bbox[0] if len(item.words) > 1 else last_x0
                        ends_sentence = bool(
                            re.search(r'[.!?…]["”»)\]]*$', item.text.rstrip())
                        )
                        if ends_sentence:
                            is_indented = x0 > x0_margin + self.MARGIN_INDENT_THRESH
                            if is_indented and (x0 < text_x0 - 3 or x0 > text_x0 + 5):
                                is_valid_list_cont = False
                            elif not is_indented and x0 <= last_x0 + 5:
                                is_valid_list_cont = False

                    if getattr(self, "in_bibliography_section", False):
                        logger.debug(
                            "BIB CONT (legacy): line=%r x0=%.1f last_x0=%.1f -> %s",
                            raw_block_text_for_check[:40],
                            x0,
                            last_x0,
                            is_valid_list_cont,
                        )

            if (
                y1 < self.TOP_MARGIN_THRESH
                or y0 > bottom_thresh
                or (y0 > page.height * 0.88 and re.fullmatch(r"\d{1,4}", raw_block_text_for_check))
            ):
                new_artifact = PageArtifact(
                    artifact_id=block.block_id,
                    type="nr strony (tymczasowo uproszczone)",
                    page_number=page.number,
                    text=temp_text,
                    bbox=list(block.bbox),
                )
                new_doc.floating_elements.page_artifacts.append(new_artifact)
                continue

            if self._use_geom() and any(
                y0r <= (y0 + y1) / 2 <= y1r for y0r, y1r in formula_regions
            ):
                if self.list_buffer:
                    logger.debug(
                        "INTERRUPT formula inside list %r: block_id=%s, text=%r",
                        self.list_buffer[0]["item"].text[:30],
                        block.block_id,
                        temp_text[:40],
                    )
                    if (
                        not self.paragraph_buffer
                        and block.bbox[1] >= self.list_buffer[-1]["item"].bbox[1] - 5
                    ):
                        self.list_buffer[-1]["item"].ends_with_formula = True
                new_doc.floating_elements.page_artifacts.append(
                    PageArtifact(
                        artifact_id=f"eq_{block.block_id}",
                        type="math_formula",
                        page_number=page.number,
                        text=temp_text,
                        bbox=list(block.bbox),
                    )
                )
                prev_geom = None
                ref_pitch = None
                continue

            for line_idx, line in enumerate(block.lines):
                line_bbox = (
                    [
                        line.spans[0].bbox[0],
                        line.bbox[1],
                        line.spans[-1].bbox[2],
                        line.bbox[3],
                    ]
                    if line.spans
                    else line.bbox
                )
                if inside_figure(line_bbox):
                    self._empty_paragraph_buffer("figure line")
                    prev_geom = None
                    ref_pitch = None
                    continue
                if self.is_inside_table(line_bbox, table_bboxes):
                    continue

                line_y0 = line.spans[0].bbox[1] if line.spans else line.bbox[1]
                line_y1 = line.spans[-1].bbox[3] if line.spans else line.bbox[3]
                tmp_line_text = "".join(s.text for s in line.spans).strip()

                if (
                    line_y1 < self.TOP_MARGIN_THRESH
                    or line_y0 > bottom_thresh
                    or (line_y0 > page.height * 0.88 and re.fullmatch(r"\d{1,4}", tmp_line_text))
                ):
                    new_doc.floating_elements.page_artifacts.append(
                        PageArtifact(
                            artifact_id=f"{block.block_id}_l{line_idx}",
                            type="nr strony (linia)",
                            page_number=page.number,
                            text=tmp_line_text.lower(),
                            bbox=list(line.bbox),
                        )
                    )
                    continue

                if not tmp_line_text:
                    continue
                if line_idx == 0 and len(block.lines) > 1 and self._is_formula_remnant(line, block.lines[1], x0_margin):
                    new_doc.floating_elements.page_artifacts.append(
                        PageArtifact(
                            artifact_id=f"math_{block.block_id}_l{line_idx}",
                            type="math_1",
                            page_number=page.number,
                            text=tmp_line_text,
                            bbox=list(line.bbox),
                        )
                    )
                    continue
                tmp_line_text_sp = " ".join(
                    s.text.strip() for s in line.spans if s.text.strip()
                )
                self._line_is_monospace = self._is_spans_monospace(line.spans)
                if line_idx == 0 and self._is_bib_heading_line(tmp_line_text_sp):
                    self._empty_paragraph_buffer("wykryto nagłówek bibliografii")
                    self._flush_all_lists("wykryto nagłówek bibliografii")
                    self.in_bibliography_section = True
                    current_marker = None
                    is_valid_list_cont = False
                    hd_text, hd_words, _ = self._extract_words_with_spacing(
                        line, "", [], page.number, 0, line.spans[-1].bbox[2]
                    )
                    hd_block = ParagraphBlock(
                        block_id=block.block_id,
                        content=hd_text.strip(),
                        words=hd_words,
                        type="heading",
                        debug_empty="nagłówek bibliografii (linia)",
                    )
                    hd_block._seq = self._block_seq
                    self._block_seq += 1
                    self.logical_blocks.append(hd_block)
                    self.last_y1 = line.spans[-1].bbox[3]
                    continue

                if line_idx == 0 and getattr(self, "in_bibliography_section", False) and self._is_after_bib_heading_line(tmp_line_text_sp):
                    self._empty_paragraph_buffer("wykryto koniec bibliografii")
                    self._flush_all_lists("wykryto koniec bibliografii")
                    self.in_bibliography_section = False
                    current_marker = None
                    is_valid_list_cont = False
                    hd_text, hd_words, _ = self._extract_words_with_spacing(
                        line, "", [], page.number, 0, line.spans[-1].bbox[2]
                    )
                    hd_block = ParagraphBlock(
                        block_id=block.block_id,
                        content=hd_text.strip(),
                        words=hd_words,
                        type="heading",
                        debug_empty="koniec bibliografii (linia)",
                    )
                    hd_block._seq = self._block_seq
                    self._block_seq += 1
                    self.logical_blocks.append(hd_block)
                    self.last_y1 = line.spans[-1].bbox[3]
                    continue

                line_type, _ = self._classify_block_content(tmp_line_text_sp, current_marker)
                # "... w rozdziale / 3. Omówiono ...": the full line above breaks off in mid sentence and goes on
                # here at the same margin, so the number belongs to the sentence and starts no list
                if (line_type == "list" and not self.list_buffer and prev_geom is not None and line.spans
                        and re.match(r"\d+[.)]\s", tmp_line_text_sp)
                        and full_text.strip() and not full_text.strip().endswith((".", "!", "?", ":", ";", ","))
                        and line.spans[0].bbox[0] <= prev_geom.x0 + 3
                        and not self._ended_early(prev_geom, prev_geom.first_word_w, content_right)):
                    line_type = "paragraph"

                if (line_type == "list" and full_text.strip()
                        and not self._is_repeated_hyphen(full_text, tmp_line_text_sp)):
                    prev_type, prev_marker = self._classify_block_content(
                        full_text, current_marker
                    )

                    if prev_type == "paragraph":
                        if is_valid_list_cont and self.list_buffer:
                            last_item_data = self.list_buffer[-1]
                            connector = (
                                ""
                                if last_item_data["item"].text.rstrip().endswith("-")
                                else " "
                            )
                            cont_base = len(last_item_data["item"].text) + len(
                                connector
                            )

                            for word in words_info:
                                word.start_char += cont_base
                                word.end_char += cont_base

                            last_item_data["item"].text += connector + full_text.strip()
                            last_item_data["original_text"] += connector + full_text.strip()
                            last_item_data["item"].words.extend(words_info)
                            last_item_data["item"].ends_with_formula = False

                            b = list(block.bbox)
                            last_item_data["item"].bbox = [
                                min(last_item_data["item"].bbox[0], b[0]),
                                min(last_item_data["item"].bbox[1], b[1]),
                                max(last_item_data["item"].bbox[2], b[2]),
                                max(last_item_data["item"].bbox[3], b[3]),
                            ]
                            last_item_data["bbox"] = last_item_data["item"].bbox
                        else:
                            self.paragraph_buffer.append(
                                {
                                    "content": full_text.strip(),
                                    "words": words_info.copy(),
                                    "block_id": block.block_id,
                                }
                            )
                            self._empty_paragraph_buffer("odcięcie wstępu od listy")

                        full_text, words_info = "", []
                        is_valid_list_cont = False

                    elif prev_type == "list":
                        item_x0 = words_info[0].bbox[0] if words_info else block.bbox[0]
                        self._handle_marker_line(prev_marker, item_x0)
                        ref_pitch = None
                        cleaned_text = strip_list_marker(full_text, prev_marker)
                        if not self.list_buffer:
                            item_seq = self._block_seq
                            self._block_seq += 1
                        else:
                            item_seq = self.list_buffer[0].get("_seq", self._block_seq)
                        self.list_buffer.append(
                            {
                                "item": ListItem(
                                    item_id=block.block_id,
                                    marker_type=prev_marker,
                                    text=cleaned_text,
                                    bbox=list(block.bbox),
                                    words=words_info.copy(),
                                ),
                                "words": words_info.copy(),
                                "block_id": block.block_id,
                                "bbox": list(block.bbox),
                                "original_text": full_text,
                                "_seq": item_seq,
                            }
                        )
                        self._adjust_item_word_positions(
                            self.list_buffer[-1]["item"].words,
                            full_text,
                            cleaned_text,
                        )
                        full_text, words_info = "", []
                        ref_pitch = None

                line_x0 = block.bbox[0]
                if line.spans:
                    first_valid_span = next(
                        (s for s in line.spans if s.text.strip()), None
                    )
                    line_x0 = (
                        first_valid_span.bbox[0]
                        if first_valid_span
                        else line.spans[0].bbox[0]
                    )

                line_x1 = line.spans[-1].bbox[2] if line.spans else block.bbox[2]
                current_y0 = line.spans[0].bbox[1] if line.spans else line.bbox[1]
                current_y1 = line.spans[-1].bbox[3] if line.spans else line.bbox[3]

                first_word_w = (first_valid_span.bbox[2] - first_valid_span.bbox[0]) if first_valid_span else 10.0
                pitch = (current_y1 - prev_geom.y1) if (prev_geom and prev_geom.y1 is not None and current_y1 >= prev_geom.y1) else None
                geom = LineGeom(
                    x0=line_x0,
                    x1=line_x1,
                    y0=current_y0,
                    y1=current_y1,
                    first_word_w=first_word_w,
                    pitch=pitch,
                    ends_hyphen=bool(tmp_line_text.endswith("-") or tmp_line_text.endswith("–")),
                    font_size=first_valid_span.size if first_valid_span else None,
                    style=self._line_style(line.spans),
                )

                # Detekcja nowego akapitu
                is_new_paragraph, debug_reason = self._detect_paragraph_break(
                    current_y0,
                    current_y1,
                    line_x0,
                    x0_margin,
                    full_text,
                    is_valid_list_cont,
                    geom=geom,
                    prev_geom=prev_geom,
                    content_right=content_right,
                    block_line_x0s=block_line_x0s,
                    next_text=tmp_line_text_sp,
                )
                source_break = self._source_line_break(
                    full_text, tmp_line_text, geom.font_size, line_x0, x0_margin)
                if source_break is True and not is_new_paragraph:
                    is_new_paragraph = True
                    debug_reason = "koniec linii źródła przed dalszą częścią przerwanego wyrazu"
                elif source_break is False:
                    is_new_paragraph, debug_reason = False, ""

                if is_new_paragraph and full_text.strip():
                    curr_type, _ = self._classify_block_content(full_text, current_marker)
                    next_line_type, _ = self._classify_block_content(
                        tmp_line_text_sp, current_marker
                    )

                    if curr_type == "list" and next_line_type != "list":
                        item_text_x0 = (
                            words_info[1].bbox[0]
                            if len(words_info) > 1
                            else None
                        )
                        aligned_to_text = (
                            item_text_x0 is not None and abs(geom.x0 - item_text_x0) <= 8
                        )
                        if aligned_to_text or not self._use_geom():
                            is_new_paragraph = False

                if is_new_paragraph:
                    if full_text.strip():
                        is_math_type = self.is_math(words_info)
                        if (
                            not getattr(self, "in_bibliography_section", False)
                            and is_math_type > 0
                        ):
                            math_bbox = [
                                min(w.bbox[0] for w in words_info),
                                min(w.bbox[1] for w in words_info),
                                max(w.bbox[2] for w in words_info),
                                max(w.bbox[3] for w in words_info),
                            ]
                            new_doc.floating_elements.page_artifacts.append(
                                PageArtifact(
                                    artifact_id=f"math_{block.block_id}_{self.curr_line}",
                                    type=f"math_{is_math_type}",
                                    page_number=page.number,
                                    text=full_text,
                                    bbox=math_bbox,
                                )
                            )
                            self._carry_formula_period(full_text)
                            if (
                                self.list_buffer
                                and not self.paragraph_buffer
                                and self._is_formula_like_math_block(full_text, words_info)
                            ):
                                self.list_buffer[-1]["item"].ends_with_formula = True
                        else:
                            prev_type, prev_marker = self._classify_block_content(
                                full_text, current_marker
                            )

                            if prev_type == "list":
                                item_x0 = words_info[0].bbox[0] if words_info else block.bbox[0]
                                self._handle_marker_line(prev_marker, item_x0)
                                ref_pitch = None
                                cleaned_text = strip_list_marker(full_text, prev_marker)
                                if not self.list_buffer:
                                    item_seq = self._block_seq
                                    self._block_seq += 1
                                else:
                                    item_seq = self.list_buffer[0].get("_seq", self._block_seq)
                                self.list_buffer.append(
                                    {
                                        "item": ListItem(
                                            item_id=block.block_id,
                                            marker_type=prev_marker,
                                            text=cleaned_text,
                                            bbox=list(block.bbox),
                                            words=words_info.copy(),
                                        ),
                                        "words": words_info.copy(),
                                        "block_id": block.block_id,
                                        "bbox": list(block.bbox),
                                        "original_text": full_text,
                                        "_seq": item_seq,
                                    }
                                )
                                self._adjust_item_word_positions(
                                    self.list_buffer[-1]["item"].words,
                                    full_text,
                                    cleaned_text,
                                )
                            else:
                                if self.list_buffer and not is_visual_caption:
                                    self._flush_all_lists("nowy akapit wewnątrz bloku")
                                self.paragraph_buffer.append(
                                    {
                                        "content": full_text.strip(),
                                        "words": words_info.copy(),
                                        "block_id": block.block_id,
                                    }
                                )

                    full_text, words_info = "", []

                    if self.paragraph_buffer:
                        self._empty_paragraph_buffer(debug_reason)

                # Ekstrakcja słów do linijki
                full_text, words_info, word_counter = self._extract_words_with_spacing(
                    line, full_text, words_info, page.number, word_counter, line_x1
                )

                prev_geom = geom
                prev_line_text = tmp_line_text
                prev_line_justified = (getattr(line, "alignement", "") == "justified")

            full_text = full_text.strip()
            if not full_text or len(full_text) < 2:
                continue

            is_math_type = self.is_math(words_info)
            # a short line with a symbol that finishes a broken word ("trans-" / "akcji β,") is text, not a formula:
            # in a paragraph or in a list item
            if self.paragraph_buffer:
                after_broken_word = self.paragraph_buffer[-1]["content"].rstrip().endswith("-")
            else:
                after_broken_word = bool(
                    is_valid_list_cont
                    and self.list_buffer
                    and self._ends_with_line_hyphen(self.list_buffer[-1]["item"].text.rstrip())
                )
            if (
                is_math_type > 0
                and after_broken_word
                and words_info
                and words_info[0].text[:1].islower()
                and not any(mf in (words_info[0].font or "").lower() for mf in ("math", "cmmi", "cmr", "cmsy", "cmex", "symbol", "msbm"))
            ):
                is_math_type = 0
            if is_math_type == 3 and self._finishes_sentence(words_info):
                is_math_type = 0
            if not getattr(self, "in_bibliography_section", False) and is_math_type > 0:
                math_bbox = [
                    min(w.bbox[0] for w in words_info),
                    min(w.bbox[1] for w in words_info),
                    max(w.bbox[2] for w in words_info),
                    max(w.bbox[3] for w in words_info),
                ]
                new_doc.floating_elements.page_artifacts.append(
                    PageArtifact(
                        artifact_id=f"math_{block.block_id}",
                        type=f"math_{is_math_type}",
                        page_number=page.number,
                        text=full_text,
                        bbox=math_bbox,
                    )
                )
                self._carry_formula_period(full_text)
                if (
                    self.list_buffer
                    and not self.paragraph_buffer
                    and self._is_formula_like_math_block(full_text, words_info)
                ):
                    self.list_buffer[-1]["item"].ends_with_formula = True
                continue

            is_caption_fragment = self._is_figure_caption_fragment(words_info)
            is_hdr = self.is_header(words_info) and not is_caption_fragment
            in_bib = getattr(self, "in_bibliography_section", False)
            if is_hdr and in_bib:
                is_bold = all(w.bold for w in words_info)
                avg_size = sum(w.size for w in words_info) / len(words_info) if words_info else 0
                if not (is_bold or avg_size > 12.5):
                    is_hdr = False

            heading_key = self._strip_heading_number(full_text)
            if re.match(r"^\s*\d+\.\d+", full_text):
                heading_key = full_text.strip().upper()
            is_short = len(full_text) < 80 and len(words_info) <= 8
            if is_short and (
                heading_key in self.BIB_HEADINGS
                or (in_bib and self.AFTER_BIB_HEADING_RE.match(heading_key))
            ):
                is_hdr = True

            if is_hdr:
                self._empty_paragraph_buffer("wykryto nagłówek")
                self._flush_all_lists("wykryto nagłówek")

                if heading_key.rstrip(":. ").startswith(self.BIB_HEADINGS):
                    self.in_bibliography_section = True
                elif in_bib and not (
                    self.AFTER_BIB_HEADING_RE.match(heading_key)
                    or self.HEADING_NUM_RE.match(full_text)
                ):

                    self.in_bibliography_section = True
                else:
                    self.in_bibliography_section = False

                hd_block = ParagraphBlock(
                    block_id=block.block_id,
                    content=full_text,
                    words=words_info,
                    type="heading",
                    debug_empty="wykryto nagłówek",
                )
                hd_block._seq = self._block_seq
                self._block_seq += 1
                self.logical_blocks.append(hd_block)
                continue

            self._line_is_monospace = self._is_spans_monospace(
                [s for l in block.lines for s in l.spans]
            )
            block_type, marker_type = self._classify_block_content(full_text, current_marker)
            # in some PDFs every line is a block of its own, so the line before is in one of the buffers
            previous_text = (
                self.paragraph_buffer[-1]["content"] if self.paragraph_buffer
                else self.list_buffer[-1]["item"].text if is_valid_list_cont and self.list_buffer
                else ""
            )
            if block_type == "list" and self._is_repeated_hyphen(previous_text, full_text):
                block_type, marker_type = "paragraph", None

            if block_type == "list":
                self._empty_paragraph_buffer("wykryto listę")
                item_x0 = words_info[0].bbox[0] if words_info else block.bbox[0]
                self._handle_marker_line(marker_type, item_x0)
                ref_pitch = None
                cleaned_text = strip_list_marker(full_text, marker_type)
                if not self.list_buffer:
                    item_seq = self._block_seq
                    self._block_seq += 1
                else:
                    item_seq = self.list_buffer[0].get("_seq", self._block_seq)
                self.list_buffer.append(
                    {
                        "item": ListItem(
                            item_id=block.block_id,
                            marker_type=marker_type,
                            text=cleaned_text,
                            bbox=list(block.bbox),
                            words=words_info,
                        ),
                        "words": words_info,
                        "block_id": block.block_id,
                        "bbox": list(block.bbox),
                        "original_text": full_text,
                        "_seq": item_seq,
                    }
                )
                self._adjust_item_word_positions(self.list_buffer[-1]["item"].words, full_text, cleaned_text)
                ref_pitch = None
            elif is_valid_list_cont:
                last_item_data = self.list_buffer[-1]
                connector = (
                    "" if last_item_data["item"].text.rstrip().endswith("-") else " "
                )
                cont_base = len(last_item_data["item"].text) + len(connector)
                for word in words_info:
                    word.start_char += cont_base
                    word.end_char += cont_base
                last_item_data["item"].text += connector + full_text
                last_item_data["original_text"] += connector + full_text.strip()
                last_item_data["item"].words.extend(words_info)
                last_item_data["item"].ends_with_formula = False
                b = list(block.bbox)
                last_item_data["item"].bbox = [
                    min(last_item_data["item"].bbox[0], b[0]),
                    min(last_item_data["item"].bbox[1], b[1]),
                    max(last_item_data["item"].bbox[2], b[2]),
                    max(last_item_data["item"].bbox[3], b[3]),
                ]
                last_item_data["bbox"] = last_item_data["item"].bbox
                if fl_pitch and fl_pitch > 5.0:
                    ref_pitch = fl_pitch
            else:
                self._flush_all_lists("brak kontynuacji listy")
                ref_pitch = None
                self.paragraph_buffer.append(
                    {
                        "content": full_text,
                        "words": words_info,
                        "block_id": block.block_id,
                    }
                )

                if is_visual_caption or getattr(self, "_caption_continues", False):
                    if self._ends_with_line_hyphen(full_text.strip()):
                        # a centred caption broken in a word: its next line is a block of its own ("Tabela 9.1. ...
                        # środo-" / "wiskach, ..."), it is joined to the caption before the caption is closed
                        self._caption_continues = True
                    else:
                        self._caption_continues = False
                        self._empty_paragraph_buffer("odcięcie - koniec bloku podpisu")
                elif is_caption_fragment:
                    self._empty_paragraph_buffer("odcięcie - fragment podpisu")

        for table in page.tables:
            ve = VisualElement(
                element_id=id(table),
                type="table",
                page_number=page.number,
                bbox=list(table.bbox),
                caption={"text": table.description} if getattr(table, "description", "") else {},
                table_data=table.data,
                format={"num_rows": table.row_count, "num_columns": table.col_count},
            )
            new_doc.floating_elements.visual_elements.append(ve)

        for img in page.images:
            ve = VisualElement(
                element_id=id(img),
                type="image",
                page_number=page.number,
                bbox=list(img.bbox),
                caption={"text": img.description} if getattr(img, "description", "") else {},
            )
            new_doc.floating_elements.visual_elements.append(ve)



    def _merge_adjacent_headings(self):
        """
        Iterates through the logical blocks and merges consecutive heading blocks
        into a single heading if they share matching typographical features
        (such as font, size, and horizontal alignment).
        """
        i = 0
        while i < len(self.logical_blocks) - 1:
            curr = self.logical_blocks[i]
            nxt = self.logical_blocks[i + 1]

            if (
                getattr(curr, "type", None) == "heading"
                and getattr(nxt, "type", None) == "heading"
            ):
                if not getattr(curr, "words", []) or not getattr(nxt, "words", []):
                    i += 1
                    continue

                curr_font = curr.words[0].font
                nxt_font = nxt.words[0].font
                curr_size = curr.words[0].size
                nxt_size = nxt.words[0].size

                font_matches = (curr_font == nxt_font) and (
                    abs(curr_size - nxt_size) < 1.0
                )

                if font_matches:
                    separator = " "
                    old_len = len(curr.content) + len(separator)
                    curr.content += separator + nxt.content

                    for word in nxt.words:
                        word.start_char += old_len
                        word.end_char += old_len
                        word.word_index += len(curr.words)
                        curr.words.append(word)

                    self.logical_blocks.pop(i + 1)
                    continue
            i += 1

    def _tag_formula_legends(self):
        """
        Lists that follow 'gdzie:' / 'where:' are symbol legends under a formula, not regular lists.
        The symbol column can be extracted as separate short blocks between 'gdzie:' and the list,
        so a few previous blocks are checked and the short ones in between are retagged too.
        """
        blocks = self.logical_blocks
        for i, block in enumerate(blocks):
            if getattr(block, "type", None) != "list" or getattr(block, "is_bibliography", False):
                continue
            stubs = []
            for j in range(i - 1, max(i - 1 - self.LEGEND_LOOKBACK, -1), -1):
                prev = blocks[j]
                text = (getattr(prev, "content", "") or "").strip()
                if getattr(prev, "type", None) == "list":
                    break
                if self.LEGEND_INTRO_RE.search(text):
                    block.type = "acronyms"
                    for stub in stubs:
                        stub.type = "acronyms"
                    break
                if len(text) > self.LEGEND_STUB_MAX_CHARS:
                    break
                stubs.append(prev)

    def _tag_special_lists(self, old_doc: DocumentData):
        """
        Post-processing routine that identifies and retags text blocks as 'toc' (Table of Contents),
        'tot' (Table of Tables), or 'tof' (Table of Figures) if their bounding boxes intersect
        with the predefined special list coordinates from the raw document extraction.

        Args:
            old_doc (DocumentData): The raw document data containing the original TOC/TOT/TOF entries.
        """
        special_bboxes = {}

        def add_entries(entries, tag):
            if not entries:
                return
            for entry in entries:
                if entry.src_page == -1:
                    continue
                if entry.src_page not in special_bboxes:
                    special_bboxes[entry.src_page] = {"toc": [], "tot": [], "tof": []}
                special_bboxes[entry.src_page][tag].append(entry.bbox)

        add_entries(old_doc.toc.entries if old_doc.toc else [], "toc")
        add_entries(old_doc.tot.entries if old_doc.tot else [], "tot")
        add_entries(old_doc.tof.entries if old_doc.tof else [], "tof")

        if not special_bboxes:
            return

        for block in self.logical_blocks:
            words = getattr(block, "words", [])
            if not words:
                continue

            page_num = words[0].page_number
            if page_num not in special_bboxes:
                continue

            bx0 = min(w.bbox[0] for w in words)
            by0 = min(w.bbox[1] for w in words)
            bx1 = max(w.bbox[2] for w in words)
            by1 = max(w.bbox[3] for w in words)

            matched_tag = None
            for tag in ["toc", "tot", "tof"]:
                for t_bbox in special_bboxes[page_num][tag]:
                    ix0 = max(bx0, t_bbox[0] - 5)
                    iy0 = max(by0, t_bbox[1] - 5)
                    ix1 = min(bx1, t_bbox[2] + 5)
                    iy1 = min(by1, t_bbox[3] + 5)

                    if ix0 < ix1 and iy0 < iy1:  #
                        matched_tag = tag
                        break
                if matched_tag:
                    break

            if matched_tag:
                block.type = matched_tag

    def _tag_visual_descriptions(self, new_doc):
        """
        Change block types to image_description and table_description. 
        Protect from connecting description to lists below.
        """
        known_captions = set()
        for v in new_doc.floating_elements.visual_elements:
            caption_dict = getattr(v, "caption", {})
            if caption_dict and isinstance(caption_dict, dict):
                text = " ".join(caption_dict.get("text", "").split())
                if text:
                    known_captions.add(text)

        if not known_captions:
            return

        list_marker_pattern = re.compile(
            r"^(?:[-–—•●○■]|\d{1,3}[\.)]|[a-z]\))\s*", re.IGNORECASE
        )

        for block in self.logical_blocks:
            if getattr(block, "type", None) in ["paragraph", "heading"]:
                content = " ".join(getattr(block, "content", "").split())
                if not content:
                    continue

                first_few_words = " ".join(w.text for w in getattr(block, "words", [])[:3]).strip()
                if (
                    list_marker_pattern.match(content)
                    or list_marker_pattern.match(first_few_words)
                    or self._classify_block_content(first_few_words)[0] == "list"
                    or self._classify_block_content(content)[0] == "list"
                ):
                    continue

                if content in known_captions:
                    if content.lower().startswith(("tabela", "tab.", "table", "tablica", "tab")):
                        block.type = "table_description"
                    else:
                        block.type = "image_description"

    def _pair_descriptions_with_visuals(self, new_doc):
        """
        Post-processing routine that pairs identified caption blocks ('table_description' or
        'image_description') with their corresponding visual elements (tables or images)
        on the same page by calculating and minimizing the vertical distance between them.

        Args:
            new_doc (FinalDocument): The structured document containing the floating visual elements to be updated.
        """
        visuals = new_doc.floating_elements.visual_elements

        for block in self.logical_blocks:
            if getattr(block, "type", None) not in [
                "table_description",
                "image_description",
            ]:
                continue

            words = getattr(block, "words", [])
            if not words:
                continue

            page_num = words[0].page_number

            desc_y0 = min(w.bbox[1] for w in words)
            desc_y1 = max(w.bbox[3] for w in words)

            target_type = "table" if block.type == "table_description" else "image"

            candidates = [
                v
                for v in visuals
                if v.type == target_type and v.page_number == page_num
            ]

            if not candidates:
                continue

            closest_visual = None
            min_distance = float("inf")

            for candidate in candidates:
                v_y0, v_y1 = candidate.bbox[1], candidate.bbox[3]

                if desc_y1 <= v_y0:
                    dist = v_y0 - desc_y1
                elif desc_y0 >= v_y1:
                    dist = desc_y0 - v_y1
                else:
                    dist = 0

                if dist < min_distance:
                    min_distance = dist
                    closest_visual = candidate

            if closest_visual:
                closest_visual.caption = {"text": block.content.strip()}

    def _verify_bibliography_references(self):
        """
        Post-processing routine that collects valid index numbers from the bibliography
        section by inspecting the first word (marker) of each bibliography item. It then
        scans the entire document to validate in-text citations against this collected set.
        Invalid or missing references are flagged by setting 'incorrect_bibliography = 1'
        on the respective WordInfo objects.
        """
        valid_bib_numbers = set()

        for block in self.logical_blocks:
            if getattr(block, "is_bibliography", False) and hasattr(block, "items"):
                for item in block.items:
                    # Wpisy bez markera (marker_type="none") nie mają numeru - pierwszym słowem jest autor
                    if getattr(item, "marker_type", None) == "none":
                        continue
                    if item.words:
                        marker_text = item.words[0].text

                        match = re.search(r"\d+", marker_text)
                        if match:
                            valid_bib_numbers.add(match.group())

        # Bibliografia nienumerowana (np. APA) - brak numerów do weryfikacji cytowań [n]
        if not valid_bib_numbers:
            return

        page_part = r"\d+\s*,\s*(?:s|ss|str|p|pp)\.?\s*\d+(?:\s*[-\u2013]\s*\d+)?"
        citation_pattern = re.compile(r"((?:\[(?:[\d\s,\-]+|\s*" + page_part + r"\s*)\])+)", re.IGNORECASE)

        math_interval_context = re.compile(
            r"\b(przedział\w*|przedziale\w*|zakres\w*|zakresie\w*|zbior\w*|zbiorze\w*|dziedzin\w*|wartość\w*|wartości\w*|interval|range)\s*$",
            re.IGNORECASE)

        def extract_numbers_from_citation(cit_str):
            """
            Parses a citation string and extracts individual reference numbers,
            handling comma-separated values, hyphenated ranges..
            """
            nums = set()
            brackets = re.findall(r"\[([^\[\]]+)\]", cit_str)
            for raw_content in brackets:
                with_page = re.match(r"^\s*(\d+)\s*,\s*(?:s|ss|str|p|pp)\.?\s*\d", raw_content, re.IGNORECASE)
                if with_page:                                   # "[17, s. 73]": reference 17, page 73
                    nums.add(with_page.group(1))
                    continue
                for part in raw_content.split(","):
                    part = part.strip()
                    if "-" in part:
                        try:
                            start_s, end_s = part.split("-")
                            for i in range(int(start_s), int(end_s) + 1):
                                nums.add(str(i))
                        except ValueError:
                            pass
                    else:
                        num_match = re.search(r"\d+", part)
                        if num_match:
                            nums.add(num_match.group())
            return nums

        for block in self.logical_blocks:
            if (
                getattr(block, "is_bibliography", False)
                or getattr(block, "type", None) == "heading"
                or getattr(block, "type", False) == "code_snippet"
            ):
                continue

            search_targets = []
            block_words = getattr(block, "words", [])
            if hasattr(block, "items"):
                block_words = [w for item in block.items for w in item.words or []]
                for item in block.items:
                    search_targets.append((item.text, item.words))
            else:
                search_targets.append(
                    (getattr(block, "content", ""), getattr(block, "words", []))
                )

            for text, words in search_targets:
                if not text or not words:
                    continue

                for match in citation_pattern.finditer(text):
                    cit_str = match.group(1)
                    preceding = text[max(0, match.start() - 40):match.start()]
                    if math_interval_context.search(preceding):
                        continue
                    if re.search(r"(?<!\d)0(?!\d)", cit_str):
                        continue
                    nums = extract_numbers_from_citation(cit_str)
                    if nums and not nums.issubset(valid_bib_numbers):
                        start_pos, end_pos = match.span()
                        for word in words:
                            if word.start_char < end_pos and word.end_char > start_pos:
                                word.incorrect_bibliography = 1
                    elif nums:
                        self._flag_missing_space_before_citation(text, words, match.start(), match.end(), block_words)

    def _flag_missing_space_before_citation(self, text, words, start_pos, end_pos, block_words):
        """
        Marks a correct citation "[n]" that is written without a space after the word before it ("tekst[17]").
        It is recognised either from the text (the word and the citation are one string) or from the geometry
        (two spans without any gap, see _extract_words_from_line: WordInfo.glued_to_prev).
        """
        cited = [w for w in words if w.start_char < end_pos and w.end_char > start_pos]
        if not cited:
            return
        if any(mono in (getattr(w, "font", "") or "").lower() for w in cited for mono in self.MONOSPACE_FONTS):
            return                                                      # program code, not a citation
        styles = Counter()
        for word in block_words:
            styles[(word.font, word.italic)] += len(word.text)
        if styles and (cited[0].font, cited[0].italic) != styles.most_common(1)[0][0]:
            return                              # another font than the text around it (code, italic): an index
        before = text[max(0, start_pos - 30):start_pos]
        if before.endswith(" "):
            if not cited[0].glued_to_prev:
                return                                                  # a real space
            before = before.rstrip()
        with_page = re.search(r",\s*(?:s|ss|str|p|pp)\.?\s*\d", text[start_pos:end_pos], re.IGNORECASE)
        letters = r"[^\W\d_]{1,}$" if with_page else r"[^\W\d_]{2,}$"
        if re.search(letters, before):
            cited[0].missing_bib_space = 1

    def _flag_bibliography_widows(self):
        """
        Bibliography entries are lists, so they never got the paragraph checks. A widow (a last line of 1-2 words)
        is looked for in every entry, except a last line taken by a URL or DOI; the result is stored on the entry
        (ListItem.is_widow).
        """
        for block in self.logical_blocks:
            if getattr(block, "is_bibliography", False) and hasattr(block, "items"):
                for item in block.items:
                    widow = is_widow_func(item.words) if item.words else 0
                    item.is_widow = 0 if widow and ends_with_link(item.words) else widow

    def _flag_lonely_citations(self):
        """
        A citation left alone on its own line ("... decyzji." / "[18]") is a widow, also when the PDF puts it in a
        separate block (then it is a one-line "paragraph" and the usual last-line check never sees it).
        - a paragraph made only of citations, right after a paragraph or a list -> widow on the citation words,
        - a (non-bibliography) list item whose last line is only a citation -> ListItem.is_widow.
        """
        blocks = self.logical_blocks
        for idx, block in enumerate(blocks):
            if getattr(block, "is_bibliography", False):
                continue
            if getattr(block, "type", "") == "paragraph":
                words = getattr(block, "words", None) or []
                if not words or len(words) > 4 or not self._is_citation_only(block.content):
                    continue
                prev = blocks[idx - 1] if idx > 0 else None
                if prev is None or getattr(prev, "type", "") not in ("paragraph", "list"):
                    continue
                if getattr(prev, "is_bibliography", False):
                    continue
                block.is_widow = len(words)
            elif getattr(block, "type", "") == "list":
                for item in getattr(block, "items", []) or []:
                    words = item.words or []
                    if len(words) < 2:
                        continue
                    last = (words[-1].page_number, words[-1].line)
                    tail = [w for w in words if (w.page_number, w.line) == last]
                    if len(tail) < len(words) and self._is_citation_only(" ".join(w.text for w in tail)):
                        item.is_widow = len(tail)

    def _extract_acronyms_to_schema(self, new_doc):
        """
        Post-processing routine that identifies the acronyms, abbreviations, or symbols
        section within the document. It reconstructs fragmented lines and uses complex
        regular expressions to parse and extract the terms along with their corresponding
        definitions, appending them as structured AcronymItem objects to the document's
        reference schema.

        Args:
            new_doc (FinalDocument): The structured document where extracted acronyms will be saved.
        """

        # BAZA AKRONIMU
        acr_dash_pattern = (
            r"^(?![a-ząćęłńóśźż]{3,})(?!\d+\s+[-–—−‐:=])(.{1,40}?)\s+[-–—−‐:=]\s+"
        )
        acr_space_pattern = r"^(?=[A-Za-zĄĆĘŁŃÓŚŹŻ0-9\-/\u0370-\u03FF]*[A-Za-zĄĆĘŁŃÓŚŹŻ\u0370-\u03FF])(?:[A-ZĄĆĘŁŃÓŚŹŻ0-9\u0370-\u03FF]|[a-ząćęłńóśźż][A-ZĄĆĘŁŃÓŚŹŻ\u0370-\u03FF])[A-Za-zĄĆĘŁŃÓŚŹŻ0-9\-/\u0370-\u03FF]{0,20}"
        mc = r"\u0370-\u03FF\u2100-\u214F\u2200-\u22FF\U0001D400-\U0001D7FF"

        # BAZA SYMBOLI
        math_symbol_pattern = (
            r"^([A-Za-zĄĆĘŁŃÓŚŹŻ0-9\-/\^\|_=<>\.,\(\)\*\s"
            + mc
            + r"]{1,30})\s+[-–—−‐:=]?\s*(?=[a-ząćęłńóśźżA-ZĄĆĘŁŃÓŚŹŻ])"
        )

        in_acronym_section = False
        acronym_words = []
        fallback_blocks = []
        has_words_data = False

        for block in self.logical_blocks:
            header_text = (
                getattr(block, "content", "").strip().upper()
                if not isinstance(block, dict)
                else block.get("content", "").strip().upper()
            )
            block_type = (
                getattr(block, "type", None)
                if not isinstance(block, dict)
                else block.get("type", None)
            )

            pattern_target = r"\b(ACRONYM|ACRONYMS|SKRÓT|SKRÓTY|SKRÓTÓW|ABBREVIATION|ABBREVIATIONS|OZNACZEŃ|OZNACZENIA|SYMBOL|SYMBOLI|SYMBOLE)\b"

            # sprawdzanie czy blok jest spisem akronimów
            is_header = False
            if block_type == "heading":
                is_header = True
            elif len(header_text) < 80 and re.search(pattern_target, header_text):
                is_header = True

            if is_header:
                is_target = (
                    re.search(pattern_target, header_text)
                    and "SKRÓT DYPLOMU" not in header_text
                    and "SKRÓT PRACY" not in header_text
                )

                if is_target:
                    in_acronym_section = True
                    continue
                elif in_acronym_section:
                    if re.match(r"^\d+\.", header_text) or any(
                        kw in header_text
                        for kw in [
                            "WSTĘP",
                            "SPIS",
                            "BIBLIOGRAFIA",
                            "ROZDZIAŁ",
                            "STRESZCZENIE",
                            "ABSTRACT",
                            "SUMMARY",
                            "PODSUMOWANIE",
                            "WPROWADZENIE",
                        ]
                    ):
                        in_acronym_section = False
                        continue

            if in_acronym_section:
                fallback_blocks.append(block)

                # Nadpisywanie typu bloków na "acronyms"
                if block_type != "heading":
                    if isinstance(block, dict):
                        block["type"] = "acronyms"
                    else:
                        try:
                            block.type = "acronyms"
                        except Exception:
                            pass

                def fetch_words(obj):
                    """
                    Recursively traverses a structured object or dictionary to locate
                    and extract all nested word elements.

                    Args:
                        obj (Union[dict, object]): The data structure (block, item, or line) to search.

                    Returns:
                        list: A flattened list of word objects or dictionaries found within the structure.
                    """
                    w = []
                    try:
                        if isinstance(obj, dict):
                            if obj.get("words"):
                                w.extend(obj["words"])
                            if obj.get("items"):
                                for item in obj["items"]:
                                    w.extend(fetch_words(item))
                            if obj.get("lines"):
                                for line in obj["lines"]:
                                    if isinstance(line, dict) and line.get("spans"):
                                        w.extend(line["spans"])
                        else:
                            if getattr(obj, "words", None):
                                w.extend(obj.words)
                            if getattr(obj, "items", None):
                                for item in obj.items:
                                    w.extend(fetch_words(item))
                            if getattr(obj, "lines", None):
                                for line in obj.lines:
                                    if hasattr(line, "spans"):
                                        w.extend(line.spans)
                                    elif isinstance(line, dict) and line.get("spans"):
                                        w.extend(line["spans"])
                    except Exception:
                        pass
                    return w

                words = fetch_words(block)

                if words:
                    has_words_data = True
                    acronym_words.extend(words)

        reconstructed_lines = []

        if has_words_data and acronym_words:

            def get_y0(w):
                """
                Safely retrieves the starting Y-coordinate (y0) from a word object's bounding box.

                Args:
                    w (Union[dict, object]): The word object or dictionary containing bounding box data.

                Returns:
                    float: The starting Y-coordinate, or 0.0 if the extraction fails.
                """
                try:
                    bbox = (
                        w.get("bbox")
                        if isinstance(w, dict)
                        else getattr(w, "bbox", None)
                    )
                    if bbox and len(bbox) >= 4:
                        return (float(bbox[1]) + float(bbox[3])) / 2.0
                    elif bbox and len(bbox) >= 2:
                        return float(bbox[1])
                    return 0.0
                except Exception:
                    return 0.0

            def get_x0(w):
                """
                Safely retrieves the starting X-coordinate (x0) from a word object's bounding box.

                Args:
                    w (Union[dict, object]): The word object or dictionary containing bounding box data.

                Returns:
                    float: The starting X-coordinate, or 0.0 if the extraction fails.
                """
                try:
                    bbox = (
                        w.get("bbox")
                        if isinstance(w, dict)
                        else getattr(w, "bbox", None)
                    )
                    return float(bbox[0]) if bbox and len(bbox) >= 1 else 0.0
                except Exception:
                    return 0.0

            def get_page(w):
                """
                Safely retrieves the page number associated with a word object.

                Args:
                    w (Union[dict, object]): The word object or dictionary containing page data.

                Returns:
                    int: The page number, or 0 if the extraction fails.
                """
                try:
                    p = (
                        w.get("page_number")
                        if isinstance(w, dict)
                        else getattr(w, "page_number", None)
                    )
                    return int(p) if p is not None else 0
                except Exception:
                    return 0

            def get_text(w):
                """
                Safely retrieves the string text content from a word object.

                Args:
                    w (Union[dict, object]): The word object or dictionary containing text data.

                Returns:
                    str: The extracted text string, or an empty string if the extraction fails.
                """
                try:
                    if isinstance(w, dict):
                        return str(w.get("text", ""))
                    return str(getattr(w, "text", ""))
                except Exception:
                    return ""

            unique_words = []
            seen_coords = set()
            for w in acronym_words:
                txt = get_text(w)
                if not txt or not txt.strip():
                    continue
                coord_key = (txt, round(get_x0(w), 1), round(get_y0(w), 1), get_page(w))
                if coord_key not in seen_coords:
                    seen_coords.add(coord_key)
                    unique_words.append(w)

            acronym_words = unique_words
            acronym_words.sort(key=lambda w: (get_page(w), get_y0(w)))

            current_line_words = []
            current_y = None
            current_page = None
            tolerance = 8.0

            for word in acronym_words:
                y0 = get_y0(word)
                page = get_page(word)

                if current_y is None:
                    current_y = y0
                    current_page = page
                    current_line_words.append(word)
                elif current_page == page and abs(y0 - current_y) <= tolerance:
                    current_line_words.append(word)
                else:
                    current_line_words.sort(key=get_x0)
                    line_str = " ".join([get_text(w) for w in current_line_words])
                    # Zapisywanie tekstu razem z zapamiętaną stroną
                    reconstructed_lines.append((line_str, current_page))

                    current_line_words = [word]
                    current_y = y0
                    current_page = page

            if current_line_words:
                current_line_words.sort(key=get_x0)
                line_str = " ".join([get_text(w) for w in current_line_words])
                reconstructed_lines.append((line_str, current_page))

        else:
            for block in fallback_blocks:
                b_type = (
                    getattr(block, "type", None)
                    if not isinstance(block, dict)
                    else block.get("type", getattr(block, "block_type", None))
                )

                # Wyciągnięcie numeru strony z bloku, jeśli jest dostępny
                try:
                    b_page = (
                        block.get("page_number")
                        if isinstance(block, dict)
                        else getattr(block, "page_number", 0)
                    )
                    b_page = int(b_page) if b_page is not None else 0
                except Exception:
                    b_page = 0

                if b_type in [
                    "acronyms",
                    "paragraph",
                    "math",
                    "list",
                    "text",
                    "table",
                    "heading",
                ]:
                    content = getattr(block, "content", "")
                    if not content:
                        continue
                    for raw_line in content.split("\n"):
                        if "|" in raw_line:
                            raw_line = re.sub(r"^\|\s*", "", raw_line)
                            raw_line = re.sub(r"\s*\|$", "", raw_line)
                            raw_line = re.sub(r"\s*\|\s*[-–—−‐:=]?\s*", " - ", raw_line)
                            if set(raw_line.strip()).issubset({"-", "|", " "}):
                                continue
                        raw_line = raw_line.replace("$", "")
                        reconstructed_lines.append((raw_line, b_page))

        final_lines = []

        # Sprawdzamy myślniki pobierając tylko tekst
        uses_dashes = any(
            re.search(acr_dash_pattern, line[0].strip()) for line in reconstructed_lines
        )

        for raw_line, line_page in reconstructed_lines:
            raw_line = raw_line.strip()
            if not raw_line:
                continue

            if re.search(r"(\.\s*){3,}", raw_line):
                continue

            parts = [raw_line]
            if uses_dashes:
                parts = re.split(
                    r"\s+(?=[A-Za-zĄĆĘŁŃÓŚŹŻ0-9\-]{2,15}\s+[-–—−‐:=]\s+)", raw_line
                )

            for part in parts:
                part = part.strip()
                if not part:
                    continue

                is_new = False
                if uses_dashes:
                    if re.match(acr_dash_pattern, part):
                        is_new = True
                    else:
                        m = re.match(math_symbol_pattern, part)
                        if m and re.search(r"[" + mc + r"]", m.group(1)):
                            is_new = True
                else:
                    if re.match(acr_space_pattern + r"\s+[A-ZĄĆĘŁŃÓŚŹŻ]", part):
                        is_new = True
                    else:
                        m = re.match(math_symbol_pattern, part)
                        if m and re.search(r"[" + mc + r"]", m.group(1)):
                            is_new = True

                if is_new or not final_lines:
                    final_lines.append([part, line_page])
                else:
                    final_lines[-1][0] += " " + part

        for line_data in final_lines:
            line = line_data[0]
            line_page = line_data[1]  # Wyciągamy przechwyconą stronę do zapisu!

            match = None
            if uses_dashes:
                match = re.match(acr_dash_pattern + r"(.*)$", line)
                if not match:
                    m = re.match(
                        r"^([A-Za-zĄĆĘŁŃÓŚŹŻ0-9\-/\^\|_=<>\.,\(\)\*\s"
                        + mc
                        + r"]{1,30})\s+[-–—−‐:=]?\s*(.*)$",
                        line,
                    )
                    if m and re.search(r"[" + mc + r"]", m.group(1)):
                        match = m

            if not match:
                match = re.match(r"^(" + acr_space_pattern + r")\s+(.*)$", line)

            if not match:
                m = re.match(
                    r"^([A-Za-zĄĆĘŁŃÓŚŹŻ0-9\-/\^\|_=<>\.,\(\)\*\s"
                    + mc
                    + r"]{1,30})\s+(.*)$",
                    line,
                )
                if m and re.search(r"[" + mc + r"]", m.group(1)):
                    match = m

            if match:
                acronym = match.group(1).strip()
                raw_definition = match.group(2).strip()

                raw_definition = re.sub(r"\)\s*\)$", ")", raw_definition)

                def_match = re.match(
                    r"^(.*?)(?:\.\s*([\d,\-\s\u2013\u2014]+))?$", raw_definition
                )

                if def_match:
                    definition = def_match.group(1).strip()
                    pages = def_match.group(2).strip() if def_match.group(2) else ""
                else:
                    definition = raw_definition
                    pages = ""

                definition = re.sub(r"^[-–—−‐:=]\s*", "", definition)

                if len(definition) < 2 or len(definition) > 350:
                    continue

                new_item = AcronymItem(
                    acronym=acronym,
                    definition=definition,
                    pages=pages,
                    bbox=[],
                    words=[],
                    src_page=line_page,
                )
                new_doc.reference_sections.acronyms.append(new_item)

    def _verify_caption_sources(self, new_doc):
        """
        Post-processing routine that verifies whether image (figure) captions contain
        proper source attributions. Table captions are intentionally NOT checked - a table
        does not have to cite a source, so its 'incorrect_caption' is always 0. It checks for the presence of bibliography citations
        (e.g., '[1]') or specific source-indicating keywords (e.g., 'source', 'own elaboration').
        If neither is found, it flags the caption block or visual element by setting
        'incorrect_caption = 1'.

        Args:
            new_doc (FinalDocument): The structured document containing the visual elements to be verified.
        """
        citation_pattern = re.compile(r"\[\s*\d+[\d\s,\-]*(\s*,\s*(?:s\.?|p\.?|pp\.?)\s*\d+(?:-\d+)?)*\s*\]", re.IGNORECASE)

        source_pattern = re.compile(
            r"\b(źródło|zródło|zrodlo|source|opracowanie własne|na podstawie|prawa autorskie|copyright|©)\b",
            re.IGNORECASE,
        )

        for block in self.logical_blocks:
            if getattr(block, "type", None) in ["image_description"]:
                content = getattr(block, "content", "")
                if not content:
                    continue

                has_citation = bool(citation_pattern.search(content))
                has_keyword = bool(source_pattern.search(content))

                if not (has_citation or has_keyword):
                    block.incorrect_caption = 1
                else:
                    block.incorrect_caption = 0

        for visual in new_doc.floating_elements.visual_elements:
            if getattr(visual, "type", None) == "table":
                visual.incorrect_caption = 0
                continue
            caption_dict = getattr(visual, "caption", {})
            if caption_dict and isinstance(caption_dict, dict):
                content = caption_dict.get("text", "")
                if content:
                    has_citation = bool(citation_pattern.search(content))
                    has_keyword = bool(source_pattern.search(content))

                    if not (has_citation or has_keyword):
                        visual.incorrect_caption = 1
                    else:
                        visual.incorrect_caption = 0

    @classmethod
    def _is_word_monospace(cls, word) -> bool:
        font = (getattr(word, "font", "") or "").lower()
        return any(mono in font for mono in cls.MONOSPACE_FONTS)

    @classmethod
    def _is_same_line_url_split(cls, target, word) -> bool:
        if abs(target.bbox[1] - word.bbox[1]) > 3.0 or word.bbox[0] < target.bbox[0] - 1.0:
            return False
        gap = word.bbox[0] - target.bbox[2]
        max_size = max(getattr(target, "size", 0) or 0, getattr(word, "size", 0) or 0, 1.0)
        if gap >= 0.45 * max_size:
            return False
        if cls._is_word_monospace(target) and cls._is_word_monospace(word):
            url_punct = ":/.-_,%?=&#~"
            if target.text[-1:] in url_punct or word.text[:1] in url_punct:
                return True
        t_low = target.text.lower()
        if t_low.endswith(("http", "https", "ftp")) and word.text.startswith(":"):
            return True
        if t_low.endswith(("http:", "https:", "ftp:")) and word.text.startswith("//"):
            return True
        return False

    @classmethod
    def _is_cross_line_url_continuation(cls, w1, w2, in_url: bool = False) -> bool:
        t1, t2 = w1.text, w2.text
        if not t1 or not t2:
            return False
        t1_low = t1.lower()
        if t1_low in ("doi:", "doı:"):
            return False
        both_mono = cls._is_word_monospace(w1) and cls._is_word_monospace(w2)
        is_url_start = in_url or bool(_LINK.search(t1)) or t1_low in ("http:", "https:", "ftp:")
        is_mono_url_part = both_mono and any(ch in t1 or ch in t2 for ch in ("/", "_", "%"))
        if not (is_url_start or is_mono_url_part):
            return False
        if t1.endswith(("/", ":", "_", "%", "-", "=", "&", "?", "#", "~")):
            return True
        if t2.startswith(("//", "/", "_", "%", "?", "=", "&", "#")):
            return True
        if t1.endswith(".") and (both_mono or is_url_start):
            if "/" in t2 or "_" in t2 or re.search(r"\.(?:pdf|html?|jpg|jpeg|png|svg|xml|zip)\.?", t2, re.I):
                return True
        return False

    @staticmethod
    def _ends_with_line_hyphen(text):
        """True when the text ends in the middle of a word broken at the line end ("... na 32 środo-"). Such a line
        never ends a paragraph, also not a caption: "Tabela 9.1. ... środo-" / "wiskach, z krokiem ..." is one text."""
        return bool(re.search(r"[A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż]{2,}-$", text))

    @staticmethod
    def _is_repeated_hyphen(first, second):
        """True when a compound broken at its hyphen has the hyphen written again on the next line ("bge-" /
        "-reranker"), as Polish typesetting does. That hyphen is not a list marker: a list item has a space after it."""
        return bool(re.search(r"\w-$", first.rstrip()) and re.match(r"-(?=\w)", second.lstrip()))

    @classmethod
    def _is_cross_line_soft_hyphen(cls, w1, w2, in_url: bool = False) -> bool:
        if in_url or cls._is_word_monospace(w1) or cls._is_word_monospace(w2):
            return False
        t1, t2 = w1.text, w2.text
        if not t1 or not t2 or _LINK.search(t1) or _LINK.search(t2):
            return False
        if not re.match(r"^[(\[{„\"'«]*[A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż]+-$", t1):
            return False
        if not re.match(r"^[a-ząćęłńóśźż]", t2):
            return False
        return True

    @staticmethod
    def _bare_word(text):
        return text.strip("()[]{}<>.,;:!?\"'„”“«»").lower()

    def _is_hyphenated_compound(self, w1, w2):
        """True when a compound which already has a hyphen is hyphenated once more at a line end ("bge-re-" /
        "ranker"). The last hyphen may belong to the word ("state-of-the-" / "art"), so it is taken for a line-end
        hyphen only when the word without it is written elsewhere in the document ("bge-reranker")."""
        first, second = self._bare_word(w1.text), self._bare_word(w2.text)
        if not re.search(r"\w-\w+-$", first) or not re.match(r"[a-ząćęłńóśźż]", w2.text):
            return False
        return first[:-1] + second in getattr(self, "_document_words", ())

    def _fix_offsets(self):
        """
        Post-processing for wrongly seperated words. Function takes full blocks content, searches for 
        issues in parsing, fixes them and writes arrys in place (so that references in both list and paragraph blocks stay the same).
        """
        # every word as written, to tell how a compound broken at a line end is spelled elsewhere
        self._document_words = {self._bare_word(word.text)
                                for block in self.logical_blocks for word in getattr(block, "words", [])}
        for block in self.logical_blocks:
            original_words = list(getattr(block, "words", []))
            removed = []
            text_changed = False

            if isinstance(block, ListBlock):
                for item in block.items:
                    new_text, item_removed = self._merge_split_words(item.text, item.words)
                    if new_text != item.text:
                        text_changed = True
                    item.text = new_text
                    removed.extend(item_removed)
                if text_changed or removed:
                    block.content = "\n".join(item.text for item in block.items)
            elif isinstance(block, ParagraphBlock):
                block.content, removed = self._merge_split_words(block.content, block.words)

            if not removed:
                continue

            removed_ids = {id(w) for w in removed}
            if isinstance(block, ListBlock):
                for item in block.items:
                    item.words[:] = [w for w in item.words if id(w) not in removed_ids]
            block.words[:] = [w for w in block.words if id(w) not in removed_ids]
            self._shift_word_indices(original_words, removed_ids)


    def _merge_split_words(self, text, words):
        """
        Glues words split on the same line (Polish ą/ę or same-line URL tokens) and
        removes line-break spaces in multi-line URLs and soft line-break hyphens in text.
        """
        if not text or len(words) < 2:
            return text, []

        split_spaces = {m.start() for m in self.SPLIT_POLISH_SIGNS_RE.finditer(text)}

        removed = []
        deleted_spaces = []
        target = None
        for word in words:
            if word.start_char == 0 and word.end_char == 0:
                continue
            space = word.start_char - 1
            can_merge = False
            if (
                target is not None
                and 0 <= space < len(text)
                and text[space] == " "
                and target.end_char == space
                and text[word.start_char:word.start_char + 1] == word.text[:1]
                and target.page_number == word.page_number
            ):
                if space in split_spaces and target.line == word.line:
                    can_merge = True
                elif self._is_same_line_url_split(target, word):
                    can_merge = True

            if can_merge:
                target.text += word.text
                target.end_char = word.end_char
                target.bbox = [
                    min(target.bbox[0], word.bbox[0]),
                    min(target.bbox[1], word.bbox[1]),
                    max(target.bbox[2], word.bbox[2]),
                    max(target.bbox[3], word.bbox[3]),
                ]
                target.incorrect_bibliography = max(
                    target.incorrect_bibliography, word.incorrect_bibliography
                )
                target.missing_bib_space = max(target.missing_bib_space, word.missing_bib_space)
                deleted_spaces.append(space)
                removed.append(word)
            else:
                target = word

        removed_ids = {id(w) for w in removed}
        if deleted_spaces:
            for word in words:
                if id(word) in removed_ids or (word.start_char == 0 and word.end_char == 0):
                    continue
                word.start_char -= sum(space_place < word.start_char for space_place in deleted_spaces)
                word.end_char -= sum(space_place < word.end_char for space_place in deleted_spaces)

            deleted = set(deleted_spaces)
            text = "".join(char for i, char in enumerate(text) if i not in deleted)

        active_words = [
            w for w in words
            if id(w) not in removed_ids and not (w.start_char == 0 and w.end_char == 0)
        ]
        cross_line_deleted = []
        hyphen_joins = []           # (first part, rest): "Ope-" + "nUSD" -> one word "OpenUSD"
        joined_into = {}
        in_url = False
        for w1, w2 in zip(active_words, active_words[1:]):
            is_line_break = (
                w1.page_number != w2.page_number
                or abs(w1.bbox[1] - w2.bbox[1]) > 3.0
                or w2.bbox[0] < w1.bbox[0] - 5.0
            )
            if not is_line_break:
                in_url = bool(_LINK.search(w2.text))
                continue

            if (
                w2.start_char == w1.end_char + 1
                and 0 <= w1.end_char < len(text)
                and text[w1.end_char] == " "
                and self._is_cross_line_url_continuation(w1, w2, in_url=in_url)
            ):
                cross_line_deleted.append(w1.end_char)
                in_url = True
            elif (
                w2.start_char == w1.end_char
                and (in_url or bool(_LINK.search(w1.text)) or (self._is_word_monospace(w1) and self._is_word_monospace(w2)))
            ):
                in_url = True
            elif (
                w1.end_char > w1.start_char
                and w1.end_char <= len(text)
                and text[w1.end_char - 1] == "-"
                and w2.start_char in (w1.end_char, w1.end_char + 1)
                and (self._is_cross_line_soft_hyphen(w1, w2, in_url=in_url)
                     or self._is_repeated_hyphen(w1.text, w2.text)
                     or self._is_hyphenated_compound(w1, w2))
            ):
                # of a repeated hyphen one stays: the joined word drops the first and keeps the second
                cross_line_deleted.append(w1.end_char - 1)
                if w2.start_char == w1.end_char + 1 and w1.end_char < len(text) and text[w1.end_char] == " ":
                    cross_line_deleted.append(w1.end_char)
                target = joined_into.get(id(w1), w1)
                hyphen_joins.append((target, w2))
                joined_into[id(w2)] = target
                in_url = False
            else:
                in_url = False

        if cross_line_deleted:
            for word in active_words:
                word.start_char -= sum(pos < word.start_char for pos in cross_line_deleted)
                word.end_char -= sum(pos < word.end_char for pos in cross_line_deleted)
            deleted = set(cross_line_deleted)
            text = "".join(char for i, char in enumerate(text) if i not in deleted)

        for target, rest in hyphen_joins:
            # one word, drawn in two places: its first part keeps bbox/line, the rest goes to extra_boxes
            if target.text.endswith("-"):
                target.text = target.text[:-1]
            target.text += rest.text
            target.end_char = rest.end_char
            target.extra_boxes = list(target.extra_boxes) + [(rest.page_number, rest.line, rest.bbox)] \
                + list(rest.extra_boxes)
            target.incorrect_bibliography = max(target.incorrect_bibliography, rest.incorrect_bibliography)
            target.missing_bib_space = max(target.missing_bib_space, rest.missing_bib_space)
            removed.append(rest)

        return text, removed


    def _shift_word_indices(self, words, removed_ids):
        """
        Decrements word_index of the words following removed ones. In lists the
        numbering restarts with every raw text block, so the shift is reset when the index stops growing.
        """
        shift = 0
        prev_index = None
        for word in words:
            if prev_index is not None and word.word_index <= prev_index:
                shift = 0
            prev_index = word.word_index
            if id(word) in removed_ids:
                shift += 1
            else:
                word.word_index -= shift

    def _assign_unique_ids(self):
        """
        Renumbers block_id (unique in the document), item_id (unique in the list) and word_index (unique in the block).
        """
        for block_no, block in enumerate(self.logical_blocks):
            block.block_id = f"list_{block_no}" if isinstance(block, ListBlock) else block_no
            for word_no, word in enumerate(block.words):
                word.word_index = word_no
            for item_no, item in enumerate(getattr(block, "items", [])):
                item.item_id = item_no


# Funkcje zewnętrzne

MULTISPACE_RE = re.compile(r"\s+")


def clean_ws(text: str) -> str:
    """
    Cleans up whitespace and hidden characters in a given text string.
    It removes soft hyphens, replaces non-breaking spaces with standard spaces,
    and collapses multiple consecutive spaces into a single space.

    Args:
        text (str): The raw text string to be cleaned.

    Returns:
        str: The cleaned, single-spaced, and stripped text string.
    """
    text = text.replace("\u00ad", "")
    text = text.replace("\xa0", " ")
    return MULTISPACE_RE.sub(" ", text).strip()


def get_plain_text(pdf_path):
    """
    Extracts and compiles a clean, continuous plain text representation of a PDF document,
    filtering out non-narrative elements like lists, captions, and mathematical formulas.

    Args:
        pdf_path (Union[str, Path]): The file path to the target PDF document.

    Returns:
        str: A single string containing the cleaned narrative text of the document.
    """
    raw_doc = extractPDF(str(pdf_path))

    mapper = PDFMapper()
    mapped_doc = mapper.map_to_schema(raw_doc)

    parts = []
    for block in mapped_doc.logical_blocks:
        block_type = getattr(block, "type", None)
        text = clean_ws(getattr(block, "content", "") or "")

        if not text:
            continue

        if block_type in {"list", "table_description", "image_description", "math"}:
            continue

        parts.append(text)

    return clean_ws(" ".join(parts))


def get_acronyms_lut(doc) -> dict:
    """
    Generates a Look-Up Table (LUT) mapping acronyms to their definitions based on
    the parsed reference sections of the document.

    Args:
        doc (FinalDocument): The fully structured document schema containing acronym data.

    Returns:
        dict: A dictionary where keys are acronyms (str) and values are their definitions (str).
    """
    return {item.acronym: item.definition for item in doc.reference_sections.acronyms}


def get_acronym_pages(doc) -> list[int]:
    """
    Retrieves a unique, sorted list of page numbers where acronym or abbreviation
    sections were detected in the document.

    Args:
        doc (FinalDocument): The fully structured document schema containing acronym data.

    Returns:
        list[int]: A sorted list of valid, positive page numbers.
    """
    pages = [item.src_page for item in doc.reference_sections.acronyms]
    valid_pages = sorted(list(set(p for p in pages if p > 0)))
    return valid_pages