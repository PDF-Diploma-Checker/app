"""The verification panel on the right of the reader, in the same look as the detailed PDF report (ui/report_pdf.py):
sections with a blue accent bar, cards with coloured progress bars, notices and chips. Only the essentials are shown;
the rest is in the detailed report.

    widget, download_button = build_report_panel(report_data, on_download)

`report_data` is the AI result stored for the document. The texts come from the app language (t()).
"""

import re
from collections import Counter

from analysis.modules.linguistics.abstract_word_count import RECOMMENDED_MIN_WORDS, found_abstracts
from common.figure_findings import figure_details
from common.findings import (
    assign_finding_ids, finding_category_key, finding_kind, finding_label, finding_text,
    group_findings_by_category, margin_summary, page_ranges,
)

from PySide6.QtCore import QMargins, QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLayout, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QToolButton,
    QVBoxLayout, QWidget,
)

from . import icons, styles
from .i18n import t

TRACK = "#E5E7EB"
INDIGO = "#6366F1"
TRANSPARENT = "background: transparent; border: none;"


# Global findings keep the comment in the thesis language; the panel shows them in the UI language.
# Each pattern matches the Polish and the English comment of redaction_validator.py.
_GLOBAL_TEXTS = [(key, re.compile(pattern, re.DOTALL)) for key, pattern in (
    ("main.global_font", r"(?:Używana czcionka|The font used) \((?P<font>.*)\) (?:jest niezgodna|does not match)"),
    ("main.global_font_size",
     r"(?:Używany rozmiar czcionki|The font size used) \((?P<size>[^)]*)\).*\((?P<required>[^)]*)\)\.?$"),
    ("main.global_pages_min", r"(?:Dokument ma|The document has) (?P<count>\d+) \w+, (?:mniej|less).*?(?P<limit>\d+)\.?$"),
    ("main.global_pages_max", r"(?:Dokument ma|The document has) (?P<count>\d+) \w+, (?:więcej|more).*?(?P<limit>\d+)\.?$"),
    ("main.global_numbering_before_chapter",
     r"(?:Wykryto numerację na stronie|Numbering detected on page) ?(?P<page>\d+),.*?(?P<first>\d+)\)\.?$"),
    ("main.global_no_numbering", r"(?:Wykryto brak numeracji na stronie|Missing page numbering detected on page) (?P<page>\d+)"),
    ("main.global_wrong_number",
     r"(?:Błędny numer strony\. Wykryto|Invalid page number\. Detected): (?P<found>.*?), (?:oczekiwano|expected): "
     r"(?P<expected>[^.\s]+)\.(?:.*: (?P<pages>[^:]*?)\.)?$"),
    ("main.global_numbering_start",
     r"(?:Numeracja stron zaczyna się|The page numbering starts).*?: (?P<found>.*?), (?:oczekiwano|expected): (?P<expected>.*?)\.?$"),
    ("main.global_numbering_invalid", r"(?:Z racji niepoprawnej numeracji|Due to incorrect page numbering)"),
)]


def _global_text(item):
    """The text of a global finding in the UI language; an unknown comment is shown as it was saved."""
    comment = str(item.get("comment", item.get("komentarz", "")) or "").strip()
    for key, pattern in _GLOBAL_TEXTS:
        match = pattern.match(comment)
        if match:
            values = match.groupdict()
            text = t(key, **{name: value for name, value in values.items() if value is not None})
            if values.get("pages"):
                text += " " + t("main.global_wrong_number_more", pages=values["pages"])
            return text
    return finding_text(item)


# ----------------------------------------------------------------------------- helpers
def _number(value, default=0.0):
    try:
        return float(str(value).replace("%", "").replace(",", ".").strip())
    except (TypeError, ValueError):
        return default


def _fmt(value):
    value = _number(value)
    return str(int(value)) if value == int(value) else f"{value:.1f}".rstrip("0").rstrip(".")


def _ratio_colors(ratio):
    """(text colour, background, bar colour) for a 0..1 score: green, amber or red."""
    if ratio >= 0.7:
        return styles.SUCCESS, styles.SUCCESS_BG, styles.SUCCESS_DOT
    if ratio >= 0.4:
        return styles.WARNING, styles.WARNING_BG, styles.WARNING_DOT
    return styles.DANGER, styles.DANGER_BG, styles.DANGER_DOT


class _FlowLayout(QLayout):
    """Lays small widgets out left to right and wraps them onto new lines (for the figure chips)."""

    def __init__(self, parent=None, spacing=6):
        super().__init__(parent)
        self._items = []
        self._spacing = spacing
        self.setContentsMargins(QMargins(0, 0, 0, 0))

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _arrange(self, rect, apply):
        x, y, row_h = rect.x(), rect.y(), 0
        for item in self._items:
            hint = item.sizeHint()
            if x + hint.width() > rect.right() + 1 and row_h > 0:
                x, y, row_h = rect.x(), y + row_h + self._spacing, 0
            if apply:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._spacing
            row_h = max(row_h, hint.height())
        return y + row_h - rect.y()


def _label(text, style, wrap=True):
    lbl = QLabel(text)
    lbl.setTextFormat(Qt.PlainText)
    lbl.setWordWrap(wrap)
    lbl.setStyleSheet(style)
    return lbl


def _section(title):
    """Section title with the blue accent bar of the PDF report."""
    box = QWidget()
    box.setStyleSheet("background: transparent;")
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 2, 0, 0)
    row.setSpacing(8)
    bar = QFrame()
    bar.setFixedSize(4, 17)
    bar.setStyleSheet(f"background-color: {styles.PRIMARY}; border: none; border-radius: 2px;")
    row.addWidget(bar)
    row.addWidget(_label(title, f"font-size: 15px; font-weight: 700; color: {styles.TEXT}; {TRANSPARENT}"), 1)
    return box


def _card():
    card = QFrame()
    card.setObjectName("Card")
    card.setStyleSheet(styles.CARD_STYLE)
    lay = QVBoxLayout(card)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(10)
    return card, lay


def _bar(label, value_text, ratio, color=None, description=None):
    """Label and value on one line, a coloured bar below, an optional grey description."""
    ratio = max(0.0, min(1.0, ratio))
    text_c, _bg, bar_c = _ratio_colors(ratio)
    text_c, bar_c = color or text_c, color or bar_c
    box = QWidget()
    box.setStyleSheet("background: transparent;")
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(5)
    head = QHBoxLayout()
    head.addWidget(_label(label, f"font-size: 14px; font-weight: 600; color: {styles.TEXT}; {TRANSPARENT}"), 1)
    head.addWidget(_label(value_text, f"font-size: 14px; font-weight: 700; color: {text_c}; {TRANSPARENT}", wrap=False))
    lay.addLayout(head)
    bar = QProgressBar()
    bar.setRange(0, 1000)
    bar.setValue(int(ratio * 1000))
    bar.setTextVisible(False)
    bar.setFixedHeight(8)
    bar.setStyleSheet(
        f"QProgressBar {{ border: none; border-radius: 4px; background-color: {TRACK}; }}"
        f"QProgressBar::chunk {{ border-radius: 4px; background-color: {bar_c}; }}"
    )
    lay.addWidget(bar)
    if description:
        lay.addWidget(_label(description, f"font-size: 12px; color: {styles.TEXT_2}; {TRANSPARENT}"))
    return box


def _note(text, kind):
    """A coloured notice: 'ok' (green), 'warn' (amber), 'bad' (red) or 'off' (grey)."""
    fg, bg, dot = {
        "ok": (styles.SUCCESS, styles.SUCCESS_BG, styles.SUCCESS_DOT),
        "warn": (styles.WARNING, styles.WARNING_BG, styles.WARNING_DOT),
        "bad": (styles.DANGER, styles.DANGER_BG, styles.DANGER_DOT),
        "off": (styles.TEXT_2, styles.NEUTRAL_BG, styles.TEXT_2),
    }[kind]
    frame = QFrame()
    frame.setStyleSheet(f"QFrame {{ background-color: {bg}; border: none; border-radius: 8px; }}")
    lay = QHBoxLayout(frame)
    lay.setContentsMargins(12, 9, 12, 9)
    lay.setSpacing(9)
    mark = QFrame()
    mark.setFixedSize(8, 8)
    mark.setStyleSheet(f"background-color: {dot}; border: none; border-radius: 4px;")
    lay.addWidget(mark, alignment=Qt.AlignVCenter)
    lay.addWidget(_label(text, f"font-size: 13px; font-weight: 500; color: {fg}; {TRANSPARENT}"), 1)
    return frame


def _bullets(items, color):
    lines = "".join(
        f"<tr><td style='color:{color}; padding-right:6px;' valign='top'>&#9679;</td>"
        f"<td style='color:{styles.TEXT};'>{_escape(item)}</td></tr>"
        for item in items
    )
    lbl = QLabel(f"<table cellspacing='3'>{lines}</table>")
    lbl.setWordWrap(True)
    lbl.setTextFormat(Qt.RichText)
    lbl.setStyleSheet(f"font-size: 13px; {TRANSPARENT}")
    return lbl


def _figure_problems(items):
    """Which figures a check found problems in: 'Rysunek 4.9: ...' for each item of a report list."""
    lines = []
    for item in items:
        if not isinstance(item, dict):
            lines.append(str(item))
            continue
        reasons = item.get("powody_odrzucenia") or [item.get("blad", "")]
        lines.append(f"{item.get('rysunek', '?')}: {' '.join(str(reason) for reason in reasons)}".rstrip(": "))
    return lines


def _escape(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ----------------------------------------------------------------------------- the panel
def _page_buttons(pages, on_page):
    """One button per page with findings: {page index: count}. A click shows the page."""
    box = QWidget()
    box.setStyleSheet("background: transparent;")
    flow = _FlowLayout(box, spacing=6)
    for page, count in sorted(pages.items()):
        button = QPushButton(t("main.findings_page", page=page + 1, count=count))
        button.setCursor(Qt.PointingHandCursor)
        button.setStyleSheet(
            f"QPushButton {{ background-color: {styles.PRIMARY_50}; color: {styles.PRIMARY_PRESSED}; "
            "border: none; border-radius: 10px; padding: 3px 10px; font-size: 12px; font-weight: 700; }"
        )
        button.clicked.connect(lambda _checked=False, target=page: on_page(target))
        flow.addWidget(button)
    box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    return box


LIST_MAX_HEIGHT = 300


def _finding_buttons(errors, on_page):
    """One button per finding with its number and page ('#3  p. 5'), in the order of the numbers. A click shows the
    page; the tooltip has the note. The numbers are the ones on the markers. The list is as tall as its buttons: the
    panel scrolls, a second scroll bar inside it would only get in the way (a flow layout also cannot size itself in a
    scroll area, it has no width to wrap at)."""
    box = QWidget()
    box.setStyleSheet("background: transparent;")
    flow = _FlowLayout(box, spacing=6)
    page_errors = sorted((error for error in errors if isinstance(error, dict) and finding_kind(error) == "page"),
                         key=lambda error: error.get("finding_id") or 0)
    for error in page_errors:
        page = int(error.get("page", 0))
        button = QPushButton(f"{finding_label(error)}  {t('main.findings_page_short', page=page + 1)}")
        button.setCursor(Qt.PointingHandCursor)
        button.setToolTip(finding_text(error))
        button.setStyleSheet(
            f"QPushButton {{ background-color: {styles.PRIMARY_50}; color: {styles.PRIMARY_PRESSED}; "
            "border: none; border-radius: 10px; padding: 3px 10px; font-size: 12px; font-weight: 700; }"
        )
        button.clicked.connect(lambda _checked=False, target=page: on_page(target))
        flow.addWidget(button)
    box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    return box


def _toggle(text, details, colour=None, background=None):
    """A collapsed list: the button shows and hides `details`."""
    toggle = QToolButton()
    toggle.setText(text)
    toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
    toggle.setCheckable(True)
    toggle.setArrowType(Qt.RightArrow)
    toggle.setCursor(Qt.PointingHandCursor)
    if colour:
        toggle.setStyleSheet(f"color: {colour}; background: {background}; padding: 8px; border-radius: 6px;")
    details.hide()
    toggle.toggled.connect(details.setVisible)
    toggle.toggled.connect(lambda expanded: toggle.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow))
    return toggle


def _figure_list(name, title, items, on_page):
    """A collapsed list of figure notes, one line per figure with its page: what the note says is the same for each,
    so it is written once above the list. A long list scrolls on its own."""
    rows = QWidget()
    rows.setStyleSheet("background: transparent;")
    rows_lay = QVBoxLayout(rows)
    rows_lay.setContentsMargins(0, 0, 0, 0)
    rows_lay.setSpacing(4)
    for item in sorted(items, key=lambda error: int(error.get("page", 0))):
        row = QHBoxLayout()
        row.setSpacing(8)
        page = _page_buttons({int(item.get("page", 0)): 1}, on_page)
        page.setFixedWidth(84)
        row.addWidget(page, 0)
        text = " ".join(str(item.get("found_text", item.get("znaleziony_tekst", "")) or "").split())
        caption = _label(text if text and text != "None" else "—", f"font-size: 12px; color: {styles.TEXT}; {TRANSPARENT}")
        caption.setWordWrap(False)
        caption.setToolTip(text)
        caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        row.addWidget(caption, 1)
        rows_lay.addLayout(row)
    scroll = QScrollArea()
    scroll.setWidget(rows)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
    scroll.setFixedHeight(min(rows.sizeHint().height() + 4, LIST_MAX_HEIGHT))

    details = QWidget()
    details.setObjectName(name + "Details")
    details.setStyleSheet("background: transparent;")
    details_lay = QVBoxLayout(details)
    details_lay.setContentsMargins(4, 0, 0, 0)
    details_lay.setSpacing(6)
    comment = str(items[0].get("comment", items[0].get("komentarz", "")) or "")
    if comment:
        details_lay.addWidget(_label(comment, f"font-size: 12px; color: {styles.TEXT_2}; {TRANSPARENT}"))
    details_lay.addWidget(scroll)
    toggle = _toggle(title, details)
    toggle.setObjectName(name + "Toggle")
    return toggle, details


def _range_buttons(ranges, on_page):
    """One button per run of pages ('p. 2-10', 'p. 14'): a click shows its first page. Pages are counted from 0 in the
    findings, from 1 on the buttons."""
    box = QWidget()
    box.setStyleSheet("background: transparent;")
    flow = _FlowLayout(box, spacing=6)
    for start, end in ranges:
        text = t("main.margins_range", start=start + 1, end=end + 1) if end > start else t("main.margins_page", page=start + 1)
        button = QPushButton(text)
        button.setCursor(Qt.PointingHandCursor)
        button.setStyleSheet(
            f"QPushButton {{ background-color: {styles.WARNING_BG}; color: {styles.WARNING}; "
            "border: none; border-radius: 10px; padding: 3px 10px; font-size: 12px; font-weight: 700; }"
        )
        button.clicked.connect(lambda _checked=False, target=start: on_page(target))
        flow.addWidget(button)
    box.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    return box


def _margins_section(root, errors, on_page):
    """Inconsistent margins: either the whole thesis is marked (most of the measured pages are wrong) or the pages, as
    ranges. Not a marker on every page."""
    summary = margin_summary(errors)
    if summary is None:
        return
    root.addWidget(_section(t("main.margins_header")))
    card, lay = _card()
    pages, total = summary["pages"], summary["evaluated"]
    if summary["whole"]:
        percent = round(100 * len(pages) / total)
        lay.addWidget(_note(t("main.margins_whole", percent=percent, bad=len(pages), total=total), "bad"))
    else:
        key = "main.margins_pages_of" if total else "main.margins_pages"
        lay.addWidget(_note(t(key, bad=len(pages), total=total or 0), "warn"))
        lay.addWidget(_label(t("main.margins_hint"), f"font-size: 12px; color: {styles.TEXT_3}; {TRANSPARENT}"))
        lay.addWidget(_range_buttons(page_ranges(pages), on_page))
    root.addWidget(card)


def _category_title(category_key, raw_category):
    """Human-readable label for a finding category in the UI language."""
    if not category_key:
        return t("finding_categories.other")
    key = f"finding_categories.{category_key}"
    translated = t(key)
    if translated != key:
        return translated
    return raw_category or t("finding_categories.other")


def _finding_category_block(category_key, raw_category, items, on_page):
    """One category subsection inside the findings card: heading with count and its finding buttons."""
    block = QWidget()
    block.setObjectName("FindingCategoryGroup")
    block.setProperty("findingCategory", category_key or "other")
    block.setStyleSheet("background: transparent;")
    lay = QVBoxLayout(block)
    lay.setContentsMargins(0, 2, 0, 0)
    lay.setSpacing(6)
    title = _category_title(category_key, raw_category)
    header = _label(f"{title} ({len(items)})", f"font-size: 13px; font-weight: 700; color: {styles.TEXT}; {TRANSPARENT}")
    header.setObjectName("FindingCategoryHeader")
    lay.addWidget(header)
    lay.addWidget(_finding_buttons(items, on_page))
    return block


def _findings_section(root, errors, on_page):
    """How many findings the text has and where, grouped into subsections by category."""
    root.addWidget(_section(t("main.findings_header")))
    card, lay = _card()
    groups = group_findings_by_category(errors)
    page_errors = [error for _key, _raw, items in groups for error in items]
    pages = Counter(int(error.get("page", 0)) for error in page_errors)
    if pages:
        lay.addWidget(_note(t("main.findings_count", count=len(page_errors), pages=len(pages)), "bad"))
        lay.addWidget(_label(t("main.findings_hint"), f"font-size: 12px; color: {styles.TEXT_3}; {TRANSPARENT}"))
        for index, (category_key, raw_category, items) in enumerate(groups):
            if index > 0:
                divider = QFrame()
                divider.setFixedHeight(1)
                divider.setStyleSheet(f"background-color: {styles.BORDER}; border: none;")
                lay.addWidget(divider)
            lay.addWidget(_finding_category_block(category_key, raw_category, items, on_page))
        if any(finding_category_key(error) == "typos" for error in page_errors):
            lay.addWidget(_note(t("main.word_proposal_hint"), "off"))
    else:
        lay.addWidget(_note(t("main.findings_none"), "ok"))
    root.addWidget(card)


def build_report_panel(report_data, on_download, errors=None, on_page=lambda index: None):
    """Returns (scrollable content widget, the "download report" button). `errors`: the findings in the text of the
    thesis, None when the document was not analysed; on_page(index) shows a page."""
    data = report_data or {}
    errors = assign_finding_ids(errors) if errors is not None else None
    content = QWidget()
    content.setStyleSheet("background: transparent; border: none;")
    root = QVBoxLayout(content)
    root.setContentsMargins(0, 4, 10, 20)
    root.setSpacing(12)
    root.setAlignment(Qt.AlignTop)

    grade_info = data.get("content_grade")
    img = data.get("image_analysis")
    img = img if isinstance(img, dict) else {}
    problems, unchecked = figure_details(img)
    total_figs = int(_number(img.get("total", 0)))
    stats = data.get("statystyki_zdan")

    grade, max_g, off_topic, p_off, headings = 0.0, 100.0, 0, 0, []
    if grade_info is not None:
        if isinstance(grade_info, dict):
            grade = _number(grade_info.get("grade", 0))
            max_g = _number(grade_info.get("max_grade", 100), 100.0) or 100.0
            off_topic = int(_number(grade_info.get("off_topic_sections", 0)))
            p_off = grade_info.get("p_off", 0)
            headings = grade_info.get("off_topic_headings", []) or []
        else:
            grade = _number(grade_info)


    failure = data.get("analysis_error")
    if isinstance(failure, dict):
        text = t("main.ai_failed", stage=failure.get("stage", "?"), error=failure.get("error", "?"))
        if failure.get("hint"):
            text += "\n" + str(failure["hint"])
        text += "\n" + t("main.ai_failed_logs")
        root.addWidget(_note(text, "bad"))
    elif data.get("gpu_layers_fallback") is not None:
        root.addWidget(_note(t("main.ai_gpu_fallback", layers=data["gpu_layers_fallback"]), "warn"))
    if errors is not None and (report_data is not None or errors):
        _findings_section(root, errors, on_page)
        _margins_section(root, errors, on_page)

    # ---- content grade
    root.addWidget(_section(t("main.overall_grade")))
    card, lay = _card()
    if data.get("analysis_error"):
        lay.addWidget(_note(t("main.content_analysis_failed"), "bad"))
    elif grade_info is None:
        lay.addWidget(_note(t("main.detailed_only"), "off"))
    if grade_info is not None:
        lay.addWidget(_bar(t("main.score_label"), f"{_fmt(grade)} / {_fmt(max_g)} {t('main.points')}", grade / max_g))
        lay.addWidget(_label(t("main.off_topic", count=off_topic, percent=p_off),
                             f"font-size: 13px; color: {styles.TEXT_3}; {TRANSPARENT}"))
        if off_topic > 0 and headings:
            lay.addWidget(_label(t("main.off_topic_list"), f"font-size: 13px; font-weight: 700; color: {styles.DANGER}; {TRANSPARENT}"))
            lay.addWidget(_bullets(headings, styles.DANGER_DOT))
        reason = grade_info.get("purpose_reason") if isinstance(grade_info, dict) else None
        if reason:
            score = grade_info.get("purpose_score")
            lay.addWidget(_label(t("main.purpose_realization") + (f": {_fmt(score)}%" if score is not None else ""),
                                 f"font-size: 13px; font-weight: 700; color: {styles.TEXT}; {TRANSPARENT}"))
            lay.addWidget(_label(reason, f"font-size: 13px; color: {styles.TEXT_2}; {TRANSPARENT}"))
        elif isinstance(grade_info, dict) and grade_info.get("model_profile") == "light":
            lay.addWidget(_note(t("main.goal_not_rated"), "off"))
    root.addWidget(card)

    # ---- figures
    root.addWidget(_section(t("main.graphics_header")))
    card, lay = _card()
    if img.get("analysis_failed"):
        lay.addWidget(_note(t("main.figures_analysis_failed"), "warn"))
    if total_figs > 0:
        bad_figs = int(_number(img.get("bad_count", 0)))
        lay.addWidget(_note(t("main.figures_consistency", total=total_figs, good=int(_number(img.get("good_count", 0))),
                              bad=bad_figs, nodata=int(_number(img.get("nodata_count", 0)))), "bad" if bad_figs else "ok"))
        if problems:
            lay.addWidget(_label(t("main.figures_problems"), f"font-size: 13px; font-weight: 700; color: {styles.DANGER}; {TRANSPARENT}"))
            lay.addWidget(_bullets(problems, styles.DANGER_DOT))
        quality, fonts = data.get("jakosc_obrazkow") or [], data.get("czcionki_obrazkow") or []
        lay.addWidget(_note(t("main.image_quality_errors", count=len(quality)) if quality else t("main.image_quality_ok"),
                            "bad" if quality else "ok"))
        if quality:
            lay.addWidget(_bullets(_figure_problems(quality), styles.DANGER_DOT))
        lay.addWidget(_note(t("main.font_consistency_errors", count=len(fonts)) if fonts else t("main.font_consistency_ok"),
                            "bad" if fonts else "ok"))
        if fonts:
            lay.addWidget(_bullets(_figure_problems(fonts), styles.DANGER_DOT))
    elif not img.get("analysis_failed"):
        lay.addWidget(_note(t("main.no_figures_checked") if grade_info is not None else t("main.detailed_only"), "off"))
    if unchecked:
        details = _bullets(unchecked, styles.WARNING_DOT)
        details.setObjectName("UncheckedFiguresDetails")
        toggle = _toggle(t("main.figures_unchecked", count=len({str(line).partition(":")[0] for line in unchecked})),
                         details, styles.WARNING, styles.WARNING_BG)
        toggle.setObjectName("UncheckedFiguresToggle")
        lay.addWidget(toggle)
        lay.addWidget(details)
    for kind, name, title in (("raster", "RasterFigures", "main.raster_findings"),
                              ("caption_source", "CaptionSource", "main.caption_source_findings")):
        items = [error for error in (errors or []) if isinstance(error, dict) and finding_kind(error) == kind]
        if items:
            for widget in _figure_list(name, t(title, count=len(items)), items, on_page):
                lay.addWidget(widget)
    raster = img.get("image_raster", []) or []
    if raster:
        lay.addWidget(_label(t("main.raster_short", count=len(raster), names=", ".join(str(n).split()[-1] for n in raster)),
                             f"font-size: 12px; color: {styles.TEXT_3}; {TRANSPARENT}"))
    root.addWidget(card)

    # ---- sentence statistics
    if stats:
        root.addWidget(_section(t("main.stats_header")))
        card, lay = _card()
        lay.setSpacing(12)
        for key, name, colour in (("active_ratio", "main.stats_active", styles.PRIMARY),
                                  ("passive_ratio", "main.stats_passive", INDIGO),
                                  ("verbless_ratio", "main.stats_verbless", styles.TEXT_2)):
            value = _number(stats.get(key, 0))
            lay.addWidget(_bar(t(name).rstrip(":"), f"{_fmt(value)}%", value / 100, color=colour))
        root.addWidget(card)

    # ---- abstract word count: the sum of the abstracts found; a notice when the count ran and found none
    abstract_words = data.get("abstract_word_count")
    found = found_abstracts(abstract_words)
    if isinstance(abstract_words, dict) and not found:
        root.addWidget(_section(t("main.abstract_words_header")))
        card, lay = _card()
        lay.addWidget(_note(t("main.abstract_not_found"), "warn"))
        lay.addWidget(_label(t("main.abstract_not_found_hint"), f"font-size: 12px; color: {styles.TEXT_2}; {TRANSPARENT}"))
        root.addWidget(card)
    if found:
        root.addWidget(_section(t("main.abstract_words_header")))
        card, lay = _card()
        lay.setSpacing(12)
        total = sum(count for _lang, count, _first, _last in found)
        label = "main.abstract_words_total" if len(found) == 2 else "main.abstract_words_only_" + found[0][0]
        spans = [t("main.abstract_words_range", name=t("main.abstract_words_" + lang), first=first, last=last)
                 for lang, _count, first, last in found if first and last]
        lay.addWidget(_bar(t(label), t("main.abstract_words_value", count=total), total / RECOMMENDED_MIN_WORDS,
                           color=styles.SUCCESS if total >= RECOMMENDED_MIN_WORDS else styles.WARNING,
                           description="\n".join(spans) or None))
        lay.addWidget(_label(t("main.abstract_words_recommended", min=RECOMMENDED_MIN_WORDS),
                             f"font-size: 12px; color: {styles.TEXT_2}; {TRANSPARENT}"))
        root.addWidget(card)

    if errors is not None:
        for kind, key in (("global", "global_findings"), ("bibliography", "bibliography_summary")):
            items = [error for error in errors if isinstance(error, dict) and finding_kind(error) == kind]
            if not items:
                continue
            root.addWidget(_section(t("main." + key)))
            card, lay = _card()
            if kind == "bibliography":
                # the whole list in its own scrolling box: a label as tall as a long bibliography was cut off
                details = QPlainTextEdit("\n\n".join(finding_text(item) for item in items))
                details.setObjectName("BibliographyDetails")
                details.setReadOnly(True)
                details.setFixedHeight(LIST_MAX_HEIGHT)
                details.setStyleSheet(f"QPlainTextEdit {{ font-size: 13px; color: {styles.TEXT}; background: transparent; "
                                      f"border: 1px solid {styles.BORDER}; border-radius: 6px; padding: 4px; }}")
                lay.addWidget(_toggle(t("main.bibliography_details"), details))
                lay.addWidget(details)
            else:
                for item in items:
                    lay.addWidget(_note(_global_text(item), "warn"))
            root.addWidget(card)

    # a quiet line next to the results instead of an amber box above them (the full sentence stays in the PDF report)
    root.addWidget(_label(t("main.disclaimer_short"), f"font-size: 12px; color: {styles.TEXT_2}; {TRANSPARENT}"))
    button = QPushButton(t("main.download_report"))
    button.setCursor(Qt.PointingHandCursor)
    button.setStyleSheet(styles.RAPORT_BTN_STYLE)
    button.clicked.connect(on_download)
    root.addWidget(button)
    # spare height (the scroll area makes the content at least as tall as the view, and wrapped labels can ask for
    # more than they use) goes below the button, not into the cards, where it opened gaps around the lists
    root.addStretch(1)
    return content, button
