"""Run SOTA chapter extraction, scoring, and console reporting utilities."""

from dataclasses import dataclass
from .find_sota import SECTION_KEYWORDS, get_sota_chapter
from .evaluate_sota import analyze_sota_chapter, free_sota_memory
from .config import THESIS_PATH, LANGUAGE
import re
import logging

logger = logging.getLogger(__name__)

@dataclass
class ChapterBlock:
    """Container for a chapter identifier, title, and aggregated content."""
    id: int
    title: str
    content: str = ""

def is_toc_like(text):
    """Return True when text looks like a table-of-contents fragment."""
    toc_lines = len(re.findall(r"(?:\.{3,}|\.\s\.\s\.)[\s\.]*\d+", text))
    return toc_lines >= 2

def adapt_extraction_to_blocks(mapped_doc):
    """Convert mapped extraction output into chapter blocks for SOTA analysis."""
    blocks = []
    current_title = "Początek"
    current_content = []
    block_id = 1
    
    for block in mapped_doc.logical_blocks:
        is_header = getattr(block, "type", "") == "heading"
        text = getattr(block, "content", "").strip()
        
        if not text:
            continue

        if is_header:
            is_main_chapter = bool(re.match(r"^\d+\.?\s+[A-ZĄĆĘŁŃÓŚŹŻ]", text.upper())) or text.upper() in ["WSTĘP", "PODSUMOWANIE", "ZAKOŃCZENIE", "BIBLIOGRAFIA", "LITERATURA"]
            
            if is_main_chapter:
                if current_content:
                    content_str = "\n".join(current_content)
                    if not is_toc_like(content_str):
                        blocks.append(ChapterBlock(
                            id=block_id, 
                            title=current_title, 
                            content=content_str
                        ))
                        block_id += 1
                
                clean_title = re.sub(r"\s+\d+$", "", text)
                current_title = clean_title
                current_content = [clean_title]
            else:
                current_content.append(text)
        else:
            current_content.append(text)

    if current_content:
        content_str = "\n".join(current_content)
        if not is_toc_like(content_str):
            blocks.append(ChapterBlock(
                id=block_id, 
                title=current_title, 
                content=content_str
            ))
    
    return blocks


def literature_sections(mapped_doc, first_id):
    """Numbered sections whose own heading names the literature review ("1.1. Przegląd literatury"), each with its
    subsections. By chapters alone they are lost inside "1. Wstęp i cel pracy"."""
    sections, title, level, content = [], None, 0, []

    def close():
        if title and not is_toc_like("\n".join(content)):
            sections.append(ChapterBlock(id=first_id + len(sections), title=title, content="\n".join(content)))

    for block in mapped_doc.logical_blocks:
        text = getattr(block, "content", "").strip()
        if not text:
            continue
        number = re.match(r"(\d+(?:\.\d+)*)\.?\s", text) if getattr(block, "type", "") == "heading" else None
        if number:
            depth = number.group(1).count(".") + 1
            if title and depth <= level:
                close()
                title, content = None, []
            if not title and depth > 1 and any(word in text.lower() for word in SECTION_KEYWORDS):
                title, level = re.sub(r"\s+\d+$", "", text), depth
        if title:
            content.append(text)
    close()
    return sections


def get_final_sota_report(mapped_doc, language: str = LANGUAGE):
    """Run SOTA chapter selection and scoring, returning a compact summary tuple."""
    
    sota_blocks = adapt_extraction_to_blocks(mapped_doc)
    sota_blocks += literature_sections(mapped_doc, len(sota_blocks) + 1)

    s_id, s_title, s_method, s_citations, s_content = get_sota_chapter(sota_blocks, language)
    
    if s_id:
        logger.info("\n--- DEBUG SOTA (CO WIDZI MODEL?) ---")
        logger.info(f"Długość tekstu przekazanego do Gemmy: {len(s_content)} znaków")
        logger.info(f"Początek tekstu:\n{s_content[:300]}...")
        logger.info("------------------------------------\n")

    if not s_id:
        return None, None, 0, "Brak", 0, False, False, False

    try:
        ocena_data = analyze_sota_chapter(s_title, s_content)
        
        s_score = int(ocena_data["procent"])
        r1 = bool(ocena_data["r1"])
        r2 = bool(ocena_data["r2"])
        r3 = bool(ocena_data["r3"])
        
    except Exception as e:
        logger.exception("SOTA chapter analysis failed for chapter %r", s_title)
        logger.info(f"Błąd analizy SOTA: {e}")
        s_score = 0
        r1 = r2 = r3 = False
    finally:
        free_sota_memory()

    return s_id, s_title, s_score, s_method, s_citations, r1, r2, r3


def main():
    """Execute a standalone SOTA analysis run for the configured thesis file."""

    logger.info(f"Rozpoczynam testową analizę z konfiguracji: {THESIS_PATH}")
    
    import sys
    import os
    import time 
    BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    if BASE_DIR not in sys.path:
        sys.path.insert(0, BASE_DIR)
        
    from analysis.extraction.main_extractor import extractPDF
    from analysis.extraction.linguistics_conversion.converter_linguistics_clean import PDFMapper
    
    start_time = time.time()
    doc_data = extractPDF(str(THESIS_PATH))
    mapper = PDFMapper()
    mapped_data = mapper.map_to_schema(doc_data)

    res_id, res_title, res_score, res_method, res_cites, r1, r2, r3 = get_final_sota_report(mapped_data, LANGUAGE)
    end_time = time.time() 
    elapsed_time = int(end_time - start_time)

    logger.info("\n" + "="*50)
    logger.info(f"CZAS WYKONANIA: {elapsed_time // 60} min {elapsed_time % 60} sek.")
    logger.info("="*50)

    logger.info(f"\n--- WYNIKI ---")
    logger.info(f"ID: {res_id}")
    logger.info(f"Tytuł: {res_title}")
    logger.info(f"Wynik: {res_score}%")
    logger.info(f"Podstawa wyboru: {res_method}")
    logger.info(f"R1: {r1}, R2: {r2}, R3: {r3}")


if __name__ == "__main__":
    main()