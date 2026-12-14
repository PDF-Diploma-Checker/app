from typing import Dict
import re
import logging

from analysis.extraction.raw_extraction.bare_struct import (
    TextBlock,
    TextLine,
    TextSpan,
)
from analysis.extraction.raw_extraction.geometry import GeometryClassifier

PUNCTUATION = (
    "(", ")", "[", "]", "{", "}", '"', "'", "”", "„",
    ".", ",", ":", ";", "?", "!", "-",
)
MATH_FONT_NAMES = ("math", "cmmi", "cmr", "cmsy", "cmex", "symbol", "msbm")
OPENING_PUNCTUATION = "([{„\"“'"
CLOSING_PUNCTUATION = ".,;:!?)]}”\""
COMBINING_MARKS = "".join(map(chr, range(0x0300, 0x0370)))


def fix_latex(text):
    try:
        replace = {  # Słownik znaków do podmiany.
            "´s": "ś",
            "´S": "Ś",
            "´c": "ć",
            "´C": "Ć",
            "´z": "ź",
            "´Z": "Ź",
            "˙z": "ż",
            "˙Z": "Ż",
            "´n": "ń",
            "´N": "Ń",
            "´o": "ó",
            "´O": "Ó",
            "˛a": "ą",
            "˛A": "Ą",
            "˛e": "ę",
            "˛E": "Ę",
            "ﬀ": "ff",
            "ﬁ": "fi",
            "ﬂ": "fl",
            "ﬃ": "ffi",
            "ﬄ": "ffl",
            "ﬅ": "ft",
            "ﬆ": "st",
            "ı": "i",
        }
        for wrong, right in replace.items():
            text = text.replace(wrong, right)
        return text
    except Exception as e:
        logging.error(f"Failed to fix latex characters: {e}")
        return text


WORD_MATCH_PUNCT = ('(', ')', '[', ']', '{', '}', '"', "'", '”', '„',
                    '.', ',', ':', ';', '?', '!', '-')


def check_if_span_taken(word, current_span, raw_line) -> bool:
    """
    Helper function that checks, if span is going to be taken in by other span, to avoid duplicating.
    """
    wt = word[4]
    m_left = 15.0 if wt and wt[0] in WORD_MATCH_PUNCT else 0.2
    m_right = 15.0 if wt and wt[-1] in WORD_MATCH_PUNCT else 0.2
    x_center = (word[0] + word[2]) / 2
    for span in raw_line["spans"]:
        if span is current_span or not span["text"].strip():
            continue
        span_bbox = span["bbox"]
        if not (span_bbox[0] - 1.0 <= x_center <= span_bbox[2] + 1.0):
            continue
        if (word[0] >= span_bbox[0] - m_left and word[1] >= span_bbox[1] - 1.0 and word[2] <= span_bbox[2] + m_right and word[3] <= span_bbox[3] + 1.0):
            return True
    return False

def split_straddling_words(block_words: list, raw_block: dict) -> list:
    """
    PyMuPDF's "words" mode splits on whitespace characters only. LaTeX (and Word equations)
    place inline math next to text using glue/kerning, NOT a space character, so the word
    list contains tokens glued across a font change, e.g. '𝐺 reprezentuje' (math span + Arial span)
    or '𝑉∗oznacza'. Such a token is not contained in any single span, so parse_text_block
    never assigns it to one and the text is silently lost.

    This function splits such tokens at span boundaries (only where the font/size changes), using
    the text of the raw spans to decide where the cut goes. Each piece gets a bbox taken from the
    span it belongs to. Tokens that cannot be split reliably are returned unchanged.
    """
    spans = []
    for raw_line in raw_block.get("lines", []):
        for sp in raw_line.get("spans", []):
            if sp["text"].strip():
                spans.append(sp)
    if len(spans) < 2:
        return block_words

    result = []
    for w in block_words:
        wx0, wy0, wx1, wy1, wtext = w[0], w[1], w[2], w[3], w[4]
        hit = []
        for sp in spans:
            sx0, sy0, sx1, sy1 = sp["bbox"]
            x_ov = min(wx1, sx1) - max(wx0, sx0)
            y_ov = min(wy1, sy1) - max(wy0, sy0)
            if x_ov > 0.5 and y_ov > 0.3 * min(wy1 - wy0, sy1 - sy0):
                hit.append(sp)
        if len(hit) < 2:
            result.append(w)
            continue

        hit.sort(key=lambda sp: sp["bbox"][0])
        if len({(sp["font"], round(sp["size"], 1)) for sp in hit}) < 2:
            result.append(w)
            continue

        pieces = []
        rem = wtext
        ok = True
        for i, sp in enumerate(hit):
            # a math accent is drawn as a zero-width span of its own, but the token holds it before the symbol: "\u0302x"
            marks = len(rem) - len(rem.lstrip(COMBINING_MARKS)) if not sp["text"].strip().startswith(rem[:1]) else 0
            if i == len(hit) - 1:
                piece = rem
            else:
                st = sp["text"].strip()
                piece = None
                for k in range(min(len(st), len(rem) - marks), 0, -1):
                    if rem[marks:].startswith(st[-k:]):
                        piece = rem[:marks + k]
                        break
                if piece is None:
                    ok = False
                    break
            if not piece[marks:]:
                ok = False
                break
            pieces.append((sp, piece[marks] + piece[:marks] + piece[marks + 1:]))
            rem = rem[len(piece):]
        if not ok or rem:
            result.append(w)
            continue

        touches_math = any(
            any(m in sp["font"].lower() for m in MATH_FONT_NAMES) for sp, _ in pieces
        )
        if not touches_math and any(
            all(ch in PUNCTUATION for ch in piece) for _, piece in pieces
        ):
            result.append(w)
            continue

        merged = []  # [span, tekst, x0, x1]
        carry = ""
        carry_x0 = None
        for i, (sp, piece) in enumerate(pieces):
            sbx0, _, sbx1, _ = sp["bbox"]
            nx0 = wx0 if i == 0 else sbx0
            nx1 = wx1 if i == len(pieces) - 1 else sbx1
            if merged and all(ch in CLOSING_PUNCTUATION for ch in piece):
                merged[-1][1] += piece
                merged[-1][3] = nx1
                continue
            if i < len(pieces) - 1 and all(ch in OPENING_PUNCTUATION for ch in piece):
                carry += piece
                carry_x0 = nx0 if carry_x0 is None else carry_x0
                continue
            if carry:
                piece = carry + piece
                nx0 = carry_x0
                carry, carry_x0 = "", None
            merged.append([sp, piece, nx0, nx1])
        if carry and merged:
            merged[-1][1] += carry
        for sp, piece, nx0, nx1 in merged:
            nw = list(w)
            nw[0], nw[1], nw[2], nw[3], nw[4] = nx0, sp["bbox"][1], nx1, sp["bbox"][3], piece
            result.append(tuple(nw))
    return result


def _is_math_font(font):
    return any(m in (font or "").lower() for m in MATH_FONT_NAMES)


def _is_single_visual_row(block: TextBlock) -> bool:
    """True when all spans of a text block belong to one horizontal text row (possibly with sub/superscripts)."""
    if block.block_type != "text" or not block.lines:
        return False
    spans = [s for line in block.lines for s in line.spans if s.text.strip()]
    if not spans:
        return False
    y0 = min(s.bbox[1] for s in spans)
    y1 = max(s.bbox[3] for s in spans)
    if (y1 - y0) > 24.0:
        return False
    # Two normal-sized spans stacked vertically mean a genuine multi-line block, not one row with indices.
    max_size = max(s.size for s in spans)
    main_spans = [s for s in spans if s.size >= max_size * 0.85]
    if len(main_spans) >= 2:
        main_y0s = [s.bbox[1] for s in main_spans]
        if max(main_y0s) - min(main_y0s) > max(6.0, max_size * 0.6):
            return False
    return True


def _has_math_or_script(left: TextBlock, right: TextBlock) -> bool:
    spans = [s for b in (left, right) for line in b.lines for s in line.spans if s.text.strip()]
    if not spans:
        return False
    if any(_is_math_font(s.font) for s in spans):
        return True
    max_size = max(s.size for s in spans)
    return any(s.size <= max_size * 0.8 for s in spans)


def merge_same_row_inline_math_blocks(text_blocks: list[TextBlock]) -> list[TextBlock]:
    """Merge single-row text blocks that PyMuPDF split at an inline math symbol with sub/superscripts.

    In LuaTeX/LaTeX, a symbol like `\\hat{A}_t^{\\text{GAE}(\\gamma,\\lambda)} defi-` draws the superscript
    and then moves the cursor back left for the subscript, causing PyMuPDF to start a second block for
    `t` and the rest of the line (`defi-`). That tail block can even sort before the main line and be
    discarded as math, leaving `niuje` orphaned on the next line.
    """
    result = list(text_blocks)
    changed = True
    while changed:
        changed = False
        i = 0
        while i < len(result):
            a = result[i]
            if not _is_single_visual_row(a):
                i += 1
                continue
            merged_j = None
            for j in range(i + 1, min(len(result), i + 6)):
                b = result[j]
                if not _is_single_visual_row(b):
                    continue
                y_overlap = min(a.bbox[3], b.bbox[3]) - max(a.bbox[1], b.bbox[1])
                min_h = min(a.bbox[3] - a.bbox[1], b.bbox[3] - b.bbox[1])
                if min_h <= 0 or y_overlap < 0.5 * min_h:
                    continue
                left, right = (a, b) if a.bbox[0] <= b.bbox[0] else (b, a)
                gap_x = right.bbox[0] - left.bbox[2]
                if gap_x <= 2.0 or (gap_x <= 8.0 and _has_math_or_script(left, right)):
                    merged_j = j
                    break
            if merged_j is None:
                i += 1
                continue
            b = result.pop(merged_j)
            left, right = (a, b) if a.bbox[0] <= b.bbox[0] else (b, a)
            all_spans = [
                s for blk in (left, right) for line in blk.lines for s in line.spans if s.text.strip()
            ]
            all_spans.sort(key=lambda s: (s.bbox[0], s.bbox[1]))
            union_bbox = (
                min(a.bbox[0], b.bbox[0]),
                min(a.bbox[1], b.bbox[1]),
                max(a.bbox[2], b.bbox[2]),
                max(a.bbox[3], b.bbox[3]),
            )
            primary_line = left.lines[0]
            align = (
                "justified"
                if any(l.alignement == "justified" for blk in (left, right) for l in blk.lines)
                else primary_line.alignement
            )
            merged_line = TextLine(
                spans=all_spans,
                bbox=union_bbox,
                baseline=primary_line.baseline,
                alignement=align,
                spacing_consistency=primary_line.spacing_consistency,
                line_spacing=primary_line.line_spacing,
            )
            result[i] = TextBlock(
                block_id=left.block_id,
                lines=[merged_line],
                bbox=union_bbox,
                block_type="text",
            )
            changed = True
    return result


def move_math_accents_to_symbols(block_words: list, raw_block: dict) -> list:
    """
    A math accent drawn right after a word of text ends up in that word: "gdzie \\hat{\\mathbb{E}}_t" gives the
    tokens "gdzie\u0302" (shown as "gdziê", a typo) and "𝔼". When the accent is the first character of a span in the
    math font that starts where the word ends, it is moved to the first word of that span: "gdzie" and "𝔼\u0302"
    (symbol first, as split_straddling_words writes it). The accent of a formula elsewhere (a display formula below)
    can land on a word as well ("wykładniczo:\u0302", "PPO\u0302"); with no symbol to move it to, it is dropped.

    Only a mark that is not in the text spans is touched: a word that has it in the text itself (a Polish letter, an
    accent typeset after its letter in the same font) stays as it is.
    """
    spans = [sp for raw_line in raw_block.get("lines", []) for sp in raw_line.get("spans", [])]
    text_spans = [sp["text"] for sp in spans if not _is_math_font(sp.get("font"))]
    math_spans = [sp for sp in spans
                  if _is_math_font(sp.get("font")) and sp["text"].lstrip()[:1] in COMBINING_MARKS and sp["text"].strip()]

    words = [list(w) for w in block_words]
    for i, w in enumerate(words):
        text = w[4]
        base = text.rstrip(COMBINING_MARKS)
        marks = text[len(base):]
        if not marks or not base:
            continue
        if any(text in t for t in text_spans) or not any(base in t for t in text_spans):
            continue                    # the mark is in the text itself, or the word is not text: leave it
        w[4] = base
        for sp in math_spans:
            sx0, sy0, sx1, sy1 = sp["bbox"]
            same_row = min(w[3], sy1) - max(w[1], sy0) > 0.3 * min(w[3] - w[1], sy1 - sy0)
            if not same_row or abs(sx0 - w[2]) > 2.0 or not sp["text"].lstrip().startswith(marks):
                continue
            # the symbol: the next word of the same line that starts inside this span
            target = next((j for j in range(i + 1, len(words))
                           if words[j][5:7] == w[5:7] and sx0 - 1.0 <= words[j][0] <= sx1 + 1.0
                           and words[j][4].strip(COMBINING_MARKS)), None)
            if target is not None:
                symbol = words[target][4]
                words[target][4] = symbol[0] + marks + symbol[1:]
            break
    return [tuple(w) for w in words]


def parse_text_block(
    raw_block: dict,
    word_list: list,
    page_width: float,
    margins: Dict[str, float],
    last_block_btmline: float,
    current_span_id: int,
    all_spacings: list,
    is_ftr: bool,
    is_fn: bool = False,
) -> tuple[TextBlock, float, int]:
    lines = []
    block_words = []
    prev_bottomline = last_block_btmline
    geometry_classifier = GeometryClassifier()

    try:
        for x in word_list:
            if x[5] == raw_block["number"]:
                block_words.append(x)
        block_words = split_straddling_words(block_words, raw_block)
        block_words = move_math_accents_to_symbols(block_words, raw_block)

        used_words = set()

        for raw_line in raw_block["lines"]:
            try:
                spans = []
                max_font_size = 0.0  

                for idx_raw, raw_span in enumerate(raw_line["spans"]):
                    if not raw_span["text"].strip():
                        continue

                    s_bbox = raw_span["bbox"]
                    span_words = []

                    if raw_span["size"] > max_font_size:
                        max_font_size = raw_span["size"]

                    for x in block_words:
                        if x in used_words:
                            continue

                        x_center = (x[0] + x[2]) / 2
                        if not (s_bbox[0] - 1.0 <= x_center <= s_bbox[2] + 1.0):
                            continue

                        # Zmienne przydatne do łatki na ucinanie słów przy nawiasach, cudzysłowach, itp.
                        word_text = x[4]
                        m_left = 0.2
                        m_right = 0.2

                        if word_text and word_text[0] in PUNCTUATION:
                            m_left = 15.0

                        if word_text and word_text[-1] in PUNCTUATION:
                            m_right = 15.0
                        # Sprawdzanie czy dane słowo należy do spanu z małym marginesem błędu (0.2), w razie
                        # problemów można zwiększyć
                        # Dodatkowo, jeśli słowo zaczyna się lub kończy interpunkcją, to zwiększamy margines, żeby zapobiec ucinaniu słów przy nawiasach, cudzysłowach, itp.
                        starts_inside = x[0] < s_bbox[2] - 0.5
                        ends_after_start = x[2] > s_bbox[0] + 0.5
                        if (
                            starts_inside
                            and ends_after_start
                            and x[0] >= s_bbox[0] - m_left
                            and x[1] >= s_bbox[1] - 1.0
                            and x[2] <= s_bbox[2] + m_right
                            and x[3] <= s_bbox[3] + 1.0
                        ):
                            span_words.append(x)
                            used_words.add(x)

                    # obsluga flag
                    flags = raw_span["flags"]

                    if span_words:
                        raw_text_stripped = raw_span["text"].strip()

                        first_word_text = span_words[0][4]
                        last_word_text = span_words[-1][4]

                        missing_start = ""
                        missing_end = ""

                        start_match = re.match(r'^([(),.;:!?\[\]\{\}"”„]+)', raw_text_stripped)
                        end_match = re.search(r'([(),.;:!?\[\]\{\}"”„]+)$', raw_text_stripped)

                        if start_match:
                            run = start_match.group(1)
                            common_chars = max(i for i in range(len(run) + 1)
                                          if first_word_text.startswith(run[:i]))
                            missing_start = run[common_chars:]
                        if end_match:
                            run = end_match.group(1)
                            common_chars = max(i for i in range(len(run) + 1)
                                          if last_word_text.endswith(run[len(run) - i:]))
                            missing_end = run[:len(run) - common_chars]

                        combined= " ".join(w[4] for w in span_words)
                        if raw_text_stripped and raw_text_stripped in combined:
                            missing_start = ""
                            missing_end = ""
                        if missing_end and all(ch in OPENING_PUNCTUATION for ch in missing_end):
                            # "Algorytm DAgger (" + italic "Dataset Aggregation": the bracket that opens the next
                            # span is already the start of its first word "(Dataset"; adding it here as well gave
                            # "DAgger( (Dataset" (and a false contents mismatch)
                            position = block_words.index(span_words[-1]) if span_words[-1] in block_words else -1
                            following = block_words[position + 1] if 0 <= position < len(block_words) - 1 else None
                            if following is not None and following[4].startswith(missing_end):
                                missing_end = ""

                        for idx, original_x in enumerate(span_words):
                            x = list(original_x)
                            if idx == 0 and missing_start:
                                is_closing_punct = all(char in CLOSING_PUNCTUATION for char in missing_start)
                                if is_closing_punct and len(spans) > 0:
                                    if not spans[-1].text.rstrip().endswith(missing_start):
                                        spans[-1].text += missing_start
                                        p_box = spans[-1].bbox
                                        spans[-1].bbox = (
                                            p_box[0],
                                            p_box[1],
                                            p_box[2] + 4.0,
                                            p_box[3],
                                        )
                                else:
                                    x[4] = missing_start + x[4]
                                    x[0] -= 4.0

                            if idx == len(span_words) - 1 and missing_end:
                                x[4] = x[4] + missing_end
                                x[2] += 4.0

                            current_span_id += 1
                            spans.append(
                                TextSpan(
                                    span_id=current_span_id,
                                    text=fix_latex(x[4]),
                                    font=raw_span["font"],
                                    size=round(raw_span["size"], 2),
                                    color=raw_span["color"],
                                    bold=bool(flags & 16),
                                    italic=bool(flags & 2),
                                    bbox=(x[0], x[1], x[2], x[3]),
                                )
                            )
                    else:
                        stripped_span = raw_span["text"].strip()
                        if (
                            spans
                            and stripped_span
                            and all(c in CLOSING_PUNCTUATION for c in stripped_span)
                            and spans[-1].text.endswith(stripped_span)
                        ):
                            continue

                        overlapping = [
                            x for x in block_words
                            if x[0] < s_bbox[2] and x[2] > s_bbox[0]
                            and x[1] < s_bbox[3] and x[3] > s_bbox[1]
                        ]
                        if overlapping and all(x in used_words for x in overlapping):
                            continue

                        following_span = next(
                            (s for s in raw_line["spans"][idx_raw + 1:] if s["text"].strip()),
                            None,
                        )
                        # a name set in a smaller size ("(" + 9.96 pt "multilingual-e5-large") is another span too
                        if following_span is not None and (
                                following_span["font"] != raw_span["font"]
                                or round(following_span["size"], 2) != round(raw_span["size"], 2)) and any(
                                check_if_span_taken(x, raw_span, raw_line) for x in overlapping):
                            continue
                        current_span_id += 1
                        spans.append(
                            TextSpan(
                                span_id=current_span_id,
                                text=fix_latex(raw_span["text"]),
                                font=raw_span["font"],
                                size=round(raw_span["size"], 2),
                                color=raw_span["color"],
                                bold=bool(flags & 16),
                                italic=bool(flags & 2),
                                bbox=raw_span["bbox"],
                            )
                        )

                if spans:
                    spacing = None
                    curr_bottomline = raw_line["bbox"][3]
                    if prev_bottomline is not None:
                        spacing = geometry_classifier.line_spacing(
                            curr_bottomline, prev_bottomline, max_font_size
                        )
                        if not is_ftr:
                            if spacing > 0.5 and spacing < 3.0:
                                all_spacings.append(spacing)
                            else:
                                spacing = None
                        else:
                            spacing = None

                    curr_line = TextLine(
                        spans=spans,
                        bbox=raw_line["bbox"],
                        baseline=raw_line["wmode"],
                        line_spacing=spacing,
                    )
                    prev_bottomline = curr_bottomline
                    # analiza justowania
                    alignment, consistent, gap_toright = geometry_classifier.analyze_line_alignment(
                        curr_line, page_width, margins
                    )
                    curr_line.alignement = alignment
                    curr_line.spacing_consistency = consistent
                    # curr_line.gap_to_r = gap_toright #debug
                    lines.append(curr_line)
            except Exception as e:
                logging.error(
                    f"Failed to process line in block {raw_block.get('number', 'unknown')}: {e}"
                )
        block_type = "text"
        if is_ftr:
            block_type = "footer"
        elif is_fn:
            block_type = "footnote"

        output_block = TextBlock(
            lines=lines,
            bbox=raw_block["bbox"],
            block_id=raw_block["number"],
            block_type=block_type,
        )
        clean_block = post_process_block(output_block)
        # clean_block = output_block
        return clean_block, prev_bottomline, current_span_id

    except Exception as e:
        logging.error(f"Error parsing text block {raw_block.get('number', 'unknown')}: {e}")
        fallback_block = TextBlock(
            lines=lines,
            bbox=raw_block.get("bbox", (0, 0, 0, 0)),
            block_id=raw_block.get("number", -1),
            block_type="footer" if is_ftr else "text",
        )
        return fallback_block, prev_bottomline, current_span_id


def post_process_block(block: TextBlock) -> TextBlock:
    try:
        # Bezpieczna mapa liczbowych kodów Unicode (ogonek, kropka, akcent ostry)
        MAPS = {
            0x02DB: {0x0061: 0x0105, 0x0041: 0x0104, 0x0065: 0x0119, 0x0045: 0x0118},  # ˛
            0x02D9: {0x007A: 0x017C, 0x005A: 0x017B},  # ˙
            0x00B4: {  # ´
                0x0073: 0x015B,
                0x0053: 0x015A,
                0x0063: 0x0107,
                0x0043: 0x0106,
                0x007A: 0x017A,
                0x005A: 0x0179,
                0x006E: 0x0144,
                0x004E: 0x0143,
                0x006F: 0x00F3,
                0x004F: 0x00D3,
            },
        }

        MERGE_TARGETS = {"ą", "Ą", "ę", "Ę"}

        for line in block.lines:
            if not line.spans:
                continue

            fixed_spans = []
            i = 0
            n = len(line.spans)

            while i < n:
                current_span = line.spans[i]
                text = current_span.text

                if not text:
                    fixed_spans.append(current_span)
                    i += 1
                    continue

                fixed_text_chars = []
                j = 0
                length = len(text)
                has_changes = False

                while j < length:
                    c_code = ord(text[j])
                    if c_code in MAPS and j + 1 < length:
                        next_c_code = ord(text[j + 1])
                        if next_c_code in MAPS[c_code]:
                            fixed_text_chars.append(chr(MAPS[c_code][next_c_code]))
                            j += 2
                            has_changes = True
                            continue
                    fixed_text_chars.append(text[j])
                    j += 1

                if has_changes:
                    text = "".join(fixed_text_chars)
                    current_span.text = text

                # LaTeX draws the accent of a capital letter as its own span above it: "˙" + "Zeby". The mark has
                # the font of the text before it, so only its position tells which letter it belongs to.
                k = len(fixed_spans) - 1
                while k >= 0 and not fixed_spans[k].text.strip():
                    k -= 1
                mark = fixed_spans[k] if k >= 0 else None
                accented = MAPS.get(ord(mark.text.strip()), {}) if mark and len(mark.text.strip()) == 1 else {}
                if ord(text[0]) in accented:
                    center = (mark.bbox[0] + mark.bbox[2]) / 2
                    x0 = current_span.bbox[0]
                    if x0 - 1.0 <= center <= x0 + 0.6 * current_span.size:
                        text = chr(accented[ord(text[0])]) + text[1:]
                        current_span.text = text
                        del fixed_spans[k]

                if text and text[0] in MERGE_TARGETS and fixed_spans:
                    prev_span = fixed_spans[-1]
                    prev_span.text = prev_span.text + text

                    p_box = prev_span.bbox
                    c_box = current_span.bbox
                    prev_span.bbox = (
                        p_box[0],
                        min(p_box[1], c_box[1]),
                        max(p_box[2], c_box[2]),
                        max(p_box[3], c_box[3]),
                    )
                else:
                    fixed_spans.append(current_span)

                i += 1

            line.spans = fixed_spans
    except Exception as e:
        logging.error(
            f"Error during post-processing of block {getattr(block, 'block_id', 'unknown')}: {e}"
        )

    return block