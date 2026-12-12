"""A copy of the thesis with the findings of the analysis and the user's comments written into it as PDF annotations.
Used by the window version (export) and the terminal version."""

import logging

import pymupdf as fitz

from common.findings import finding_kind, page_index
from common.i18n import t

logger = logging.getLogger(__name__)

FINDING_COLOR = (0.95, 0.35, 0.35)


def _rect(coords):
    x = float(coords.get("x", 0))
    y = float(coords.get("y", 0))
    return x, y, float(coords.get("w", 0)), float(coords.get("h", 0))


def _add_finding(doc, err):
    page_num = int(err.get("page", err.get("strona", 1)))
    if not 0 <= page_num < len(doc):
        return
    page = doc[page_num]
    x, y, w, h = _rect(err.get("coords", err.get("wspolrzedne", {})))

    kat = str(err.get("category", err.get("kategoria", t("main.annot_default_category"))))
    msg = str(err.get("comment", err.get("komentarz", "")))
    txt = str(err.get("found_text", err.get("znaleziony_tekst", "")))
    opis = f"[{kat}]\n{msg}\n\n{t('main.annot_text', text=txt)}"

    if w > 0 and h > 0:
        hl = page.add_highlight_annot(fitz.Rect(x, y, x + w, y + h))
        hl.set_colors(stroke=FINDING_COLOR)
        hl.set_opacity(0.55)
        hl.set_info({"title": t("main.annot_verification"), "content": opis})
        hl.update()
    else:
        annot = page.add_text_annot(fitz.Point(x, y - 15), opis, icon="Comment")
        annot.set_colors(stroke=(0.85, 0.15, 0.15))
        annot.set_info({"title": t("main.annot_verification")})
        annot.update()

    for extra in err.get("extra_rects", []):
        ep = int(extra.get("page", page_num))
        c = extra.get("coords", {})
        if 0 <= ep < len(doc) and c.get("w", 0) > 0:
            r = fitz.Rect(c["x"], c["y"], c["x"] + c["w"], c["y"] + c["h"])
            extra_page = doc[ep]    # an annotation only weakly references its page
            h2 = extra_page.add_highlight_annot(r)
            h2.set_colors(stroke=FINDING_COLOR)
            h2.set_opacity(0.55)
            h2.update()


def _add_comment(doc, notatka):
    page_idx = page_index(notatka)
    if not 0 <= page_idx < len(doc):
        return
    page = doc[page_idx]
    x, y, w, h = _rect(notatka.get("wspolrzedne", {}))
    tresc_komentarza = notatka.get("tekst_komentarza", "")

    if w > 0 and h > 0:
        hl = page.add_highlight_annot(fitz.Rect(x, y, x + w, y + h))
        hl.set_colors(stroke=(0.85, 0.92, 1.0))
        hl.set_opacity(0.5)
        hl.set_info({"title": t("main.annot_my_comment"), "content": tresc_komentarza})
        hl.update()
    else:
        annot = page.add_text_annot(fitz.Point(x, y - 15), tresc_komentarza, icon="Note")
        annot.set_colors(stroke=(0.2, 0.6, 1.0))
        annot.set_info({"title": t("main.annot_my_comment")})
        annot.update()


def write_annotated_pdf(source_path, findings, save_path, comments=()):
    """Write `source_path` with `findings` (page findings only: the rest belongs to the whole thesis and has no place
    on a page) and the user's `comments` to `save_path`. A single annotation that fails is logged and skipped."""
    doc = fitz.open(source_path)
    try:
        for err in findings:
            if finding_kind(err) != "page":
                continue
            try:
                _add_finding(doc, err)
            except Exception:
                logger.exception("Error exporting an automatic error annotation")
        for notatka in comments:
            try:
                _add_comment(doc, notatka)
            except Exception:
                logger.exception("Error exporting a user comment annotation")
        doc.save(save_path)
    finally:
        doc.close()
