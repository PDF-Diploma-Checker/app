import os
import sys
import json
import logging

from analysis.modules.llm.image_analysis.figures import collect_figures, figure_sort_key, image_text

logger = logging.getLogger(__name__)

try:
    from PIL import Image
except ImportError:
    logger.exception("Missing required dependency: Pillow")
    raise ImportError("Brak biblioteki Pillow. Uruchom: pip install Pillow")

try:
    import pymupdf as fitz
except ImportError:
    logger.exception("Missing required dependency: PyMuPDF")
    raise ImportError("Brak biblioteki PyMuPDF. Uruchom: pip install PyMuPDF")


def check_image_quality(doc_obj, pdf_path, dpi_threshold=75, language="pl"):
    low_quality_report = []
    
    figures = collect_figures(doc_obj)

    try:
        pdf_doc = fitz.open(str(pdf_path))
    except Exception as e:
        logger.exception("Failed to open PDF: %s", pdf_path)
        raise RuntimeError(f"Failed to open PDF: {pdf_path}") from e

    dpi_map = {}
    
    for page in pdf_doc:
        for img_info in page.get_image_info():
            bbox = img_info.get("bbox") 
            w_px = img_info.get("width", 0)
            h_px = img_info.get("height", 0)
            
            if bbox and w_px > 0 and h_px > 0:
                w_inches = (bbox[2] - bbox[0]) / 72.0 
                if w_inches > 0:
                    real_dpi = int(w_px / w_inches)
                    dpi_map[(w_px, h_px)] = real_dpi

    for figure in figures:
        img_id, img_path = figure["id"], figure["path"]
        extension = img_path.suffix.lower()
        
        if extension in ['.svg', '.eps', '.pdf']:
            continue 
            
        try:
            with Image.open(img_path) as image_file:
                w, h = image_file.size
                
                actual_dpi = dpi_map.get((w, h))
                
                if not actual_dpi:
                    file_dpi = image_file.info.get('dpi')
                    if file_dpi:
                        actual_dpi = int(file_dpi[0])
                        
                if not actual_dpi:
                    actual_dpi = int(w / 6.0)

                if actual_dpi < dpi_threshold:
                    low_quality_report.append({
                        "rysunek": img_id,
                        "format": extension.upper().replace(".", ""),
                        "rozdzielczosc_wewnetrzna": f"{w}x{h} px",
                        "zageszczenie_pikseli": f"~{actual_dpi} DPI",
                        "blad": image_text(language, "low_dpi"),
                        "wymaganie": image_text(language, "dpi_requirement", threshold=dpi_threshold)
                    })
        except Exception as e:
            logger.exception("Failed to read image quality data for %s", img_path)
            low_quality_report.append({
                "rysunek": img_id,
                "format": extension.upper().replace(".", ""),
                "rozdzielczosc_wewnetrzna": "Błąd odczytu",
                "blad": image_text(language, "unreadable_file", error=e),
                "wymaganie": image_text(language, "replace_image")
            })
            
    low_quality_report.sort(key=lambda x: figure_sort_key(x["rysunek"]))
    return low_quality_report


if __name__ == "__main__":
    current_dir = os.path.dirname(__file__)
    llm_dir = os.path.abspath(os.path.join(current_dir, ".."))
    if llm_dir not in sys.path:
        sys.path.insert(0, llm_dir)
    src_dir = os.path.abspath(os.path.join(llm_dir, "..", "..", ".."))
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
        
    from analysis.modules.llm.config import THESIS_PATH
    from analysis.extraction.main_extractor import extractPDF
    
    logger.info(f"Szukam pliku PDF pod ścieżką: {THESIS_PATH}")
    if not os.path.exists(str(THESIS_PATH)):
        logger.info(f"BŁĄD KRYTYCZNY: Plik PDF nie istnieje! Upewnij się, że w config.py masz poprawną ścieżkę absolutną.")
        sys.exit(1)
        
    logger.info("Rozpoczynam ekstrakcję PDF...")
    doc_obj = extractPDF(str(THESIS_PATH))
    
    if doc_obj is None:
        logger.info("BŁĄD KRYTYCZNY: Funkcja 'extractPDF' zwróciła 'None'.")
        sys.exit(1)
    
    logger.info("\nSprawdzanie zagęszczenia pikseli obrazów (Minimum 75 DPI)...")
    raport_jakosci = check_image_quality(doc_obj, str(THESIS_PATH), dpi_threshold=75)
    
    if not raport_jakosci:
        logger.info("Wszystkie obrazy w pracy są idealnie ostre (powyżej wymaganego DPI lub wektory)!")
    else:
        logger.info(f"Znaleziono {len(raport_jakosci)} obrazków o słabej ostrości:")
        logger.info(json.dumps(raport_jakosci, indent=4, ensure_ascii=False))