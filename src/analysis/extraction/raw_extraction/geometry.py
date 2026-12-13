import logging
import statistics
from typing import Dict
import re
import pymupdf as fitz

from analysis.extraction.raw_extraction.bare_struct import (
    TextLine,
)

_CAPTION_BELOW = re.compile(r"(?i)(rys\.|rysunek|tab\.|tabela|fig\.|figure|table|źródło:|source:)")


class GeometryClassifier:
    """Class responsible for geometry analysis. Includes: Page geometry, margins, justification, headers and footers."""
    def calculate_margins(self, blocks, width, height) -> Dict[str, float]:
        """
        Calculates the page margins based on the bounding boxes of the provided text blocks
        relative to the total page dimensions.

        Args:
            blocks (list): A list of text blocks, each containing bounding box coordinates.
            width (float): The total width of the page.
            height (float): The total height of the page.

        Returns:
            Dict[str, float]: A dictionary containing the calculated 'top', 'bottom',
            'left', and 'right' margins. Returns 0.0 for all if no blocks are provided.
        """
        try:
            if not blocks:
                return {"top": 0.0, "bottom": 0.0, "left": 0.0, "right": 0.0}

            # inicjalizacja marginesów do optymalizacji (początkowo lewy maksymalnie po prawej, dolny maksymalnie na górze itd)
            margin_top_buf = height  # odczytane koordynaty są od góry do dołu (góra to y=0, dół to y=wysokość_dokumentu)
            margin_bottom_buf = 0
            margin_left_buf = width
            margin_right_buf = 0

            for b in (
                blocks
            ):  # iterowanie po rozmiarach każdego z bloczków, szukanie min/max wartości
                x0, y0, x1, y1 = b["bbox"]
                if x0 < margin_left_buf:
                    margin_left_buf = x0
                if y0 < margin_top_buf:
                    margin_top_buf = y0
                if x1 > margin_right_buf:
                    margin_right_buf = x1
                if y1 > margin_bottom_buf:
                    margin_bottom_buf = y1

            # wyznaczenie faltycznych wielkości marginesów
            margin_top = margin_top_buf
            margin_bottom = height - margin_bottom_buf
            margin_left = margin_left_buf
            margin_right = width - margin_right_buf

            return {
                "top": margin_top,
                "bottom": margin_bottom,
                "left": margin_left,
                "right": margin_right,
            }
        except Exception as e:
            logging.error(f"Error calculating margins: {e}")
            return {"top": 0.0, "bottom": 0.0, "left": 0.0, "right": 0.0}

    def analyze_line_alignment(
        self, line: TextLine, page_width: float, margins: Dict[str, float], tolerance: float = 5.0
    ) -> tuple:
        try:
            l_x0, _, l_x1, _ = line.bbox

            content_start = margins["left"]
            content_end = page_width - margins["right"]

            dist_left = abs(l_x0 - content_start)
            dist_right = abs(l_x1 - content_end)

            # Sprawdzenie czy dotyka obu marginesów
            is_at_left = dist_left <= tolerance
            is_at_right = dist_right <= tolerance

            # Obliczanie odstępów między spanami
            gaps = []
            if len(line.spans) > 1:
                for i in range(len(line.spans) - 1):
                    gap = line.spans[i + 1].bbox[0] - line.spans[i].bbox[2]
                    if gap > 0:
                        gaps.append(gap)

            is_consistent = True
            if len(gaps) > 1:
                # Sprawdzemie justowania poprzez odchylenie standardowe
                std_dev = statistics.stdev(gaps)
                if std_dev > 1.0:  # próg czułości
                    is_consistent = False

            # Logika rozpoznawania stylu
            if is_at_left and is_at_right and not is_consistent:
                return (
                    "justified",
                    False,
                    dist_right,
                )  # justowanie niepełne (błędne bo nierówne odstępy)
            elif is_at_left and is_at_right:
                return "justified", True, dist_right  # justowanie pełne
            elif abs(dist_left - dist_right) <= tolerance:
                return "center", True, dist_right  # tekst wyśrodkowany
            elif is_at_right:
                return "right", True, dist_right  # tekst wyrównany do prawej
            else:
                return "left", True, dist_right  # tekst wyrównany do lewej
        except Exception as e:
            logging.error(f"Error analyzing line alignment: {e}")
            return "left", True, 0.0

    def check_page_format(self, width, height, tolerance: float = 10) -> str:
        try:
            if width is None or height is None:
                return "incorrect", "pionowa"

            try:
                width = float(width)
                height = float(height)
            except (ValueError, TypeError):
                return "incorrect", "pionowa"

            if height < width:
                orientation = "pozioma"
            else:
                orientation = "pionowa"

            formats = {"A5": (420, 595), "A4": (595, 842), "A3": (842, 1191)}

            for name, (w, h) in formats.items():
                for name, (w, h) in formats.items():
                    if (abs(width - w) <= tolerance and abs(height - h) <= tolerance) or (
                        abs(width - h) <= tolerance and abs(height - w) <= tolerance
                    ):
                        return name, orientation

            return "incorrect", orientation
        except Exception as e:
            logging.error(f"Error checking page format: {e}")
            return "incorrect", "pionowa"

    def line_spacing(self, curr_line: float, prev_line: float, font_size: float) -> float | None:
        try:
            if prev_line is not None:
                return round(
                    (curr_line - prev_line) / font_size / 1.2, 2
                )  # Z jakiegoś powodu trzeba przeskalować do 1.2 ??
            else:
                return None
        except Exception as e:
            logging.error(f"Error calculating line spacing: {e}")
            return None

    def is_footer(self, raw_block: dict, page_height: float, page_num: int) -> bool:
        try:
            bbox = raw_block["bbox"]

            if bbox[1] < (page_height) * 0.88:
                return False

            text_content = ""
            for line in raw_block.get("lines", []):
                for span in line.get("spans", []):
                    text_content += span.get("text", "")

            clean_text = text_content.lower().strip()
            patterns = [
                r"^\d+$",
                r"strona\s+\d+",  # strona x
                r"str\.\s*\d+",  # str. x
                r"^\d+\s*/\s*\d+$",  # "X / y
                r"^\d+\s+z\s+\d+$",  # x z y
                r"page\s+\d+",  # page x
                rf".*?\b{page_num}\b.*?",
            ]

            for p in patterns:
                if re.search(p, clean_text):
                    return True

            return False
        except Exception as e:
            logging.error(f"Error checking if block is footer: {e}")
            return False
        
    def blocks_under_footnote_rule(self, raw_blocks: list, drawings: list, page_height: float) -> list:
        """Text blocks under the rule which separates footnotes from the text. It is taken for that rule only when it
        starts at the left margin, is much shorter than the text, touches no other drawing (a border of a table does),
        and the number right under it is raised and is also a raised number in the text above on the same page.
        This adds to is_footnote: a footnote of many lines may hold lines which look like ordinary text."""
        lines = [line for block in raw_blocks if block.get("type") == 0 for line in block.get("lines", [])]
        spans = [span for line in lines for span in line["spans"] if span["text"].strip()]
        if not spans:
            return []

        raised = []     # (number, span)
        for line in lines:
            main = max(line["spans"], key=lambda s: len(s["text"]))
            for span in line["spans"]:
                number = re.fullmatch(r"(\d{1,3})\)?", span["text"].strip())
                if number and (span["flags"] & 1
                               or (span is not main and span["origin"][1] < main["origin"][1] - 1.5)):
                    raised.append((number.group(1), span))

        left = min(span["bbox"][0] for span in spans)
        width = max(span["bbox"][2] for span in spans) - left
        rects = [fitz.Rect(drawing["rect"]) for drawing in drawings]

        def alone(rule):
            x0, y0, x1, y1 = rule.x0 - 3, rule.y0 - 3, rule.x1 + 3, rule.y1 + 3
            return sum(r.x0 <= x1 and r.x1 >= x0 and r.y0 <= y1 and r.y1 >= y0 for r in rects) == 1

        rules = [r for r in rects
                 if r.height < 1.6 and 0.25 * width <= r.width <= 0.5 * width
                 and abs(r.x0 - left) < 45 and r.y0 > page_height * 0.3]
        for rule in sorted(rules, key=lambda r: -r.y0):     # the lowest one first
            under = [s for s in spans if s["bbox"][1] >= rule.y0 - 2 and s["bbox"][0] < rule.x1]
            if not under or not alone(rule):
                continue
            first = min(under, key=lambda s: (round(s["bbox"][1] / 6), s["bbox"][0]))
            number = next((n for n, span in raised if span is first), None)
            if first["bbox"][1] - rule.y0 > 20 or number is None:
                continue
            if not any(n == number and span["bbox"][1] < rule.y0 for n, span in raised):
                continue

            first_line = next(line for line in lines if any(span is first for span in line["spans"]))
            size = max(first_line["spans"], key=lambda s: len(s["text"]))["size"]
            found, bottom = [], rule.y0
            below = [b for b in raw_blocks if b.get("type") == 0 and b["bbox"][1] >= rule.y0 - 2]
            for block in sorted(below, key=lambda b: b["bbox"][1]):
                # footnotes stand together: after a wider gap comes e.g. a table which LaTeX moved to the page bottom
                if block["bbox"][1] - bottom > 1.5 * size:
                    break
                text = "".join(s["text"] for line in block["lines"] for s in line["spans"]).strip()
                longest = max((s for line in block["lines"] for s in line["spans"]), key=lambda s: len(s["text"]))
                # larger text, a caption or a page number ends the footnotes
                if longest["size"] > size + 0.5 or text.isdigit() or _CAPTION_BELOW.match(text):
                    break
                found.append(block)
                bottom = max(bottom, block["bbox"][3])
            return found
        return []

    def is_footnote(self, raw_block: dict, page_height: float, dominant_font_size: float | None = None, prev_block_was_footnote: bool = False,) -> bool:
        """
        Check whether block is a footnote
        """
        try:
            bbox = raw_block["bbox"]

            if bbox[1] < page_height * 0.65:
                return False

            lines = raw_block.get("lines", [])
            if not lines or not lines[0].get("spans"):
                return False

            spans = lines[0]["spans"]
            full_first_line = " ".join(s.get("text", "") for s in spans).strip()
            if re.match(r"^\d+(\.\d+)+", full_first_line):
                return False

            first_span = spans[0]
            first_span_text = first_span.get("text", "").strip()
            first_span_font = first_span.get("font", "").lower()
            first_span_size = first_span.get("size", 0)
            flags = first_span.get("flags", 0)

            is_bold = bool(flags & 16) or "bold" in first_span_font
            if is_bold:
                return False

            if dominant_font_size and first_span_size >= (dominant_font_size - 0.2):
                return False

            is_smaller_font = False
            if dominant_font_size and first_span_size:
                is_smaller_font = first_span_size <= (dominant_font_size - 0.8)

            is_superscript_num = (
                first_span_text.isdigit() and len(first_span_text) <= 2
            ) and ("sup" in first_span_font or is_smaller_font)

            has_footnote_number = (
                bool(re.match(r"^(\d{1,2}(?!\.\d)|[\*\†\‡])[\.\)\s]", full_first_line))
                or is_superscript_num
            )

            if has_footnote_number and (is_smaller_font or bbox[1] >= page_height * 0.72):
                return True
            if prev_block_was_footnote and is_smaller_font:
                if full_first_line and (
                    full_first_line[0].islower() or not full_first_line[0].isalnum()
                ):
                    return True

            return False
        except Exception as e:
            logging.error(f"Error checking if block is footnote: {e}")
            return False