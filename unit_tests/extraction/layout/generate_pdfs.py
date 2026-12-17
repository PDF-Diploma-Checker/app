'''
Generates the test PDFs of the layouts in layout_cases.py: layout_<compiler>.pdf next to this file, one per
compiler. Every case starts on a new page and has a bookmark with its name; the test cuts the cases apart again.
pdflatex and lualatex use Latin Modern; xelatex uses Calibri, to imitate a Word document (it is not made by Word).

Run from the repository root, after adding or changing a case:
    python unit_tests/extraction/layout/generate_pdfs.py
'''
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

import pymupdf  # noqa: E402

from unit_tests.extraction.layout.layout_cases import CASES  # noqa: E402
from unit_tests.utils_generate_pdfs import LATEX_COMPILERS, build_latex  # noqa: E402

OUTPUT_DIR = Path(__file__).resolve().parent

LATEX_TEMPLATE = r'''\documentclass[CLASS_OPTIONS]{article}
\usepackage{iftex}
\ifPDFTeX
  \usepackage[T1]{fontenc}
  \usepackage[utf8]{inputenc}
  \usepackage{lmodern}
\else
  \usepackage{fontspec}
  \ifXeTeX
    \setmainfont{Calibri}[Ligatures=TeX]
  \fi
\fi
\usepackage[a4paper,MARGINS]{geometry}
\usepackage{graphicx}
\begin{document}
{paragraphs}
\end{document}
'''


def draw_figure(path):
    """A picture with some content: a plain one is not taken for a figure."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 175), False)
    pix.set_rect(pix.irect, (255, 255, 255))
    for i in range(12):
        pix.set_rect(pymupdf.IRect(10 + i * 23, 160 - (i * 37) % 140, 28 + i * 23, 165), (30 + i * 18, 90, 200 - i * 12))
    pix.save(path)


def merge(folder, compiler):
    """One PDF with all cases built by the compiler, a bookmark where each of them starts."""
    merged = pymupdf.open()
    bookmarks = []
    for name in CASES:
        bookmarks.append([1, name, merged.page_count + 1])
        with pymupdf.open(folder / f"{name}_{compiler}.pdf") as part:
            merged.insert_pdf(part)
    merged.set_toc(bookmarks)
    merged.save(OUTPUT_DIR / f"layout_{compiler}.pdf", garbage=4, deflate=True)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        single = workdir / "single"
        single.mkdir()
        draw_figure(str(workdir / "fig.png"))

        def build(job):
            name, compiler = job
            body, _, options = CASES[name]
            twoside = options.get("twoside")
            template = (LATEX_TEMPLATE
                        .replace("CLASS_OPTIONS", "12pt,twoside" if twoside else "12pt")
                        .replace("MARGINS", "inner=3.5cm,outer=2.5cm" if twoside else "margin=2.5cm"))
            build_latex(name, [body], compiler, workdir, template, single)

        jobs = [(name, compiler) for name in CASES for compiler in LATEX_COMPILERS]
        # one document of each compiler first: a fresh TeX installation builds its font caches then
        for job in jobs[:len(LATEX_COMPILERS)]:
            build(job)
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(build, jobs[len(LATEX_COMPILERS):]))
        for compiler in LATEX_COMPILERS:
            merge(single, compiler)
    print(f"{len(jobs)} documents in {len(LATEX_COMPILERS)} PDFs in {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
