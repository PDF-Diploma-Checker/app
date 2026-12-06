"""Presentation routing shared by the reader, panel and exports.

Categories also identify older saved findings, before explicit scope was stored.
"""
import json
import re

from common.i18n import t

MARGINS_WHOLE_SHARE = 0.7       # from this share of the measured pages the whole thesis is marked, not single pages

NUMBERING_CATEGORIES = {
    "Footer_on_forbidden_page", "No_footer", "Wrong_page_number",
    "Wrong_page_numbering_start", "numeration_invalid",
}

CATEGORY_ORDER = (
    # Language & spelling
    "typos",
    "spelling",
    "punctuation",
    "grammar",
    "syntax",
    "style",
    "typography",
    "casing",
    "compounding",
    "collocations",
    "confused_words",
    "proper_nouns",
    "redundancy",
    "semantics",
    "plain_english",
    "phonetics",
    "gender",
    "word_order",
    "numbers",
    "decimal",
    "acronym_undefined",
    "personal_form",
    "no_subject",
    "no_verb",
    # Lists
    "list_casing",
    "list_ending",
    "list_marker_style",
    "list_coherence",
    # Citations & bibliography
    "unresolved_reference",
    "unresolved_citation",
    "incorrect_bibliography_reference",
    "missing_space_before_citation",
    "missing_final_dot",
    "missing_date",
    "missing_access_date_or_doi",
    "author_format_coherence",
    "date_format_coherence",
    # Document lists (TOC / TOF / TOT)
    "lack_of_toc",
    "toc_mismatch",
    "toc_order_error",
    "lack_of_tof",
    "tof_mismatch",
    "tof_order_error",
    "lack_of_tot",
    "tot_mismatch",
    "tot_order_error",
    # Page typography & layout
    "widow",
    "orphan",
    "bastard",
    "shoemaker",
    "corridor",
    "justification",
    "blank_page",
    "config_file",
    "misc",
)

_CATEGORY_RANK = {name: index for index, name in enumerate(CATEGORY_ORDER)}
_CATEGORY_ALIASES = {
    "incorrect bibiography refference": "incorrect_bibliography_reference",
}


def finding_category_key(error):
    """Normalized category key for grouping/translating a finding, or '' when uncategorized."""
    if not isinstance(error, dict):
        return ""
    raw = str(error.get("category", error.get("kategoria", "")) or "").strip()
    if not raw:
        return ""
    normalized = raw.casefold()
    return _CATEGORY_ALIASES.get(normalized, normalized)


def group_findings_by_category(errors):
    """Page findings grouped by normalized category, ordered logically with reading-order findings in each group.

    Returns [(category_key, raw_category, [errors...])].
    """
    page_errors = sorted(
        (error for error in (errors or []) if isinstance(error, dict) and finding_kind(error) == "page"),
        key=lambda error: error.get("finding_id") or 0,
    )
    groups = {}
    raw_names = {}
    for error in page_errors:
        key = finding_category_key(error)
        if key not in groups:
            groups[key] = []
            raw_names[key] = str(error.get("category", error.get("kategoria", "")) or "").strip()
        groups[key].append(error)

    def sort_key(category_key):
        if not category_key:
            return (2, 0, "")
        rank = _CATEGORY_RANK.get(category_key)
        if rank is not None:
            return (0, rank, category_key)
        return (1, 0, category_key)

    return [(key, raw_names[key], groups[key]) for key in sorted(groups, key=sort_key)]


def _is_legacy_margin_finding(error, category):
    """Findings saved before the margins had their own category: one per page, with this comment."""
    comment = str(error.get("comment", error.get("komentarz", ""))).lower()
    return category == "config_file" and comment.startswith(("inconsistent mirror margins", "niespójne marginesy"))


def finding_kind(error):
    category = error.get("category", error.get("kategoria", ""))
    if category == "raster_image":
        return "raster"
    if category == "missing_caption_source":
        return "caption_source"
    if category == "bibliography_summary":
        return "bibliography"
    if category == "inconsistent_margins" or _is_legacy_margin_finding(error, category):
        return "margins"
    if error.get("scope") == "global" or category in NUMBERING_CATEGORIES:
        return "global"
    # Legacy font checks shared config_file with page-specific format checks.
    comment = str(error.get("comment", error.get("komentarz", ""))).lower()
    global_document_prefixes = (
        "the document has ", "dokument ma ",
        "the font used (", "the font size used (",
        "używana czcionka (", "używany rozmiar czcionki (",
    )
    if category == "config_file" and comment.startswith(global_document_prefixes):
        return "global"
    return "page"


def finding_text(error):
    comment = error.get("comment", error.get("komentarz", "")) or ""
    text = error.get("found_text", error.get("znaleziony_tekst", ""))
    return "\n".join(str(value) for value in (comment, text) if value and str(value) != "None")


def _position(error):
    coords = error.get("coords", error.get("wspolrzedne", {})) or {}
    try:
        return float(coords.get("y", 0) or 0), float(coords.get("x", 0) or 0)
    except (TypeError, ValueError, AttributeError):
        return 0.0, 0.0


def assign_finding_ids(errors):
    """Copies of the findings with a short number each (`finding_id`: 1, 2, 3...) to talk about them: the same on the
    marker, in the list of the panel and in the log. The saved findings are not changed. The order is the order of
    reading (page, then the place on the page, the findings that are not about a page last), so the numbers do not
    depend on the order of the stored list."""
    copies = [dict(error) if isinstance(error, dict) else error for error in errors or []]

    def key(pair):
        index, error = pair
        page = error.get("page", error.get("strona"))
        try:
            page = int(page)
        except (TypeError, ValueError):
            page = None
        on_page = finding_kind(error) == "page" and page is not None
        y, x = _position(error)
        return (0 if on_page else 1, page if on_page else 0, y, x,
                str(error.get("category", error.get("kategoria", ""))), str(error.get("comment", "")), index)

    numbered = sorted(((i, e) for i, e in enumerate(copies) if isinstance(e, dict)), key=key)
    for number, (_index, error) in enumerate(numbered, 1):
        error["finding_id"] = number
    return copies


def finding_label(error):
    """'#7' for a finding that has a number, else ''."""
    number = error.get("finding_id") if isinstance(error, dict) else None
    return f"#{number}" if number else ""


def margin_summary(errors):
    """What the margin findings say: {'pages': sorted page indexes (as in the findings), 'evaluated': how many pages
    could be measured or None (findings saved by an older version), 'whole': most of the thesis is wrong}. None when
    there are no margin findings."""
    pages, evaluated = set(), None
    for error in errors or []:
        if not isinstance(error, dict) or finding_kind(error) != "margins":
            continue
        try:
            data = json.loads(error.get("found_text", error.get("znaleziony_tekst", "")) or "")
        except (TypeError, ValueError):
            data = None
        if isinstance(data, dict) and isinstance(data.get("pages"), list):
            pages.update(int(page) for page in data["pages"])
            if isinstance(data.get("evaluated"), int) and data["evaluated"] > 0:
                evaluated = max(evaluated or 0, data["evaluated"])
        else:                                   # legacy: one finding per page
            try:
                pages.add(int(error.get("page", 0)))
            except (TypeError, ValueError):
                pass
    if not pages:
        return None
    whole = bool(evaluated) and len(pages) / evaluated >= MARGINS_WHOLE_SHARE
    return {"pages": sorted(pages), "evaluated": evaluated, "whole": whole}


def page_ranges(pages):
    """[2, 3, 4, 7, 9, 10] -> [(2, 4), (7, 7), (9, 10)]: runs of consecutive pages."""
    ranges = []
    for page in sorted(set(pages)):
        if ranges and page == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], page)
        else:
            ranges.append((page, page))
    return ranges


def page_index(data):
    """Page of a finding or a comment, counted from 0. Findings carry "page" (from 0). Comments carry "strona", the
    page number counted from 1 (newer ones also "page"); it used to be read as an index, so a comment was drawn
    and exported on the page after the one it was made on."""
    if "page" in data:
        return int(data["page"])
    strona = int(data.get("strona", 1))
    return strona - 1 if "tekst_komentarza" in data else strona


# Global findings keep the comment in the thesis language; the panel and the terminal version show them in the UI language.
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


def global_finding_text(item):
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
