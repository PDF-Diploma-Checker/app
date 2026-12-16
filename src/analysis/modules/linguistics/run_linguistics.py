from analysis.modules.linguistics.language_error_extractor import *
from analysis.modules.linguistics.decimal_point_extractor import decimal_check, decimal_check_in_figures
from analysis.modules.linguistics.dash_check import dash_check, abbreviation_space_check
from analysis.modules.linguistics.exeptions_check import *
from analysis.modules.linguistics.list_check import check_coherence_in_list
from analysis.modules.linguistics.sentence_check import *
from analysis.modules.linguistics.proper_names import get_proper_names
from analysis.modules.linguistics.helpers import get_context, extract_chapter_numbers, extract_errors_to_json
from analysis.modules.linguistics.first_definition import check_first_definition
from analysis.modules.linguistics.check_acronym import check_if_was_defined
from analysis.modules.linguistics.decision_log import report_sources, dropped_match
from analysis.extraction.main_extractor import extractPDF
from analysis.modules.linguistics.bibliography_check import check_bibliography
from analysis.extraction.linguistics_conversion.converter_linguistics_clean import PDFMapper
from analysis.modules.redaction.redaction_validator import in_areas, keywords_areas
import json
from common.path import resource_path
from common.cancellation import check_cancelled
import os
from collections import Counter
import logging
from dataclasses import asdict

logger = logging.getLogger(__name__)

def remove_errors_inside_images(matches, raw_blocks):
    '''Excludes matches found on images bboxes.'''
    def is_inside(coord, image_bbox):
        return (
            coord[0] >= image_bbox[0] - 10 and
            coord[1] >= image_bbox[1] - 10 and
            coord[2] <= image_bbox[2] + 10 and
            coord[3] <= image_bbox[3] + 10
        )
    images = [ve for ve in raw_blocks.floating_elements.visual_elements if ve.type == "image"]
    if not images:
        return matches
    filtered = []
    for match in matches:
        inside = any(
            entry["coordinates"] != [0, 0, 0, 0] and
            any(
                ve.page_number == entry["page"] and is_inside(entry["coordinates"], ve.bbox)
                for ve in images
            )
            for entry in match.error_coordinate
        )
        if not inside:
            filtered.append(match)
    return filtered

def keep_only_bibliography_check_in_bibliography(sources, blocks):
    '''In a bibliography block only the findings of bibliography_check are shown, all other findings are dropped.'''
    bibliography = {b.block.block_id: b for b in blocks if getattr(b.block, "is_bibliography", False)}
    filtered = []
    for source, source_matches in sources:
        if source != "bibliography_check":
            for match in source_matches:
                if match.block_id in bibliography:
                    dropped_match(f"in the bibliography (only bibliography_check is shown there, source={source})", match, bibliography[match.block_id])
            source_matches = [m for m in source_matches if m.block_id not in bibliography]
        filtered.append((source, source_matches))
    return filtered

def drop_findings_in_keywords(sources, blocks, areas):
    '''No findings in the keywords and OECD fields of an abstract, the areas are the same as in the redaction module.
    A finding that begins before them is kept.'''
    blocks_by_id = {b.block.block_id: b for b in blocks}
    filtered = []
    for source, source_matches in sources:
        kept = []
        for match in source_matches:
            first_page = [c for c in match.error_coordinate if c["page"] == match.error_coordinate[0]["page"]]
            if first_page and all(in_areas(c["page"], c["coordinates"], areas) for c in first_page):
                dropped_match(f"in the keywords or OECD fields of an abstract (source={source})", match, blocks_by_id.get(match.block_id))
            else:
                kept.append(match)
        filtered.append((source, kept))
    return filtered

def run_linguistics(raw_blocks, config_path=None, cancel_token=None):
    '''Starting point of linguistic analysis. This function runs all of the linguistics functions,
      returns matches list and senetence analysis statistics.'''
    
    from common import shared_dictionary
    shared_dictionary.sync()
    logger.info("Starting linguistic analysis")
    check_first_person = True
    check_bibtex = True
    if config_path:
        logger.info("Loading linguistics config from: %s", config_path)
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if data["sprawdzanie_formy_osobowej"].lower() not in ["tak", "nie"]:
                logger.warning("Invalid 'check_first_person' value, expected 'yes' or 'no'")
            else:
                check_first_person = data["sprawdzanie_formy_osobowej"].lower() == "tak"
        except KeyError:
            logger.warning("Missing field in linguistics config")
        except ValueError as e:
            logger.warning("Invalid data type in linguistics config: %s", e)
    logger.info("Config: check_first_person=%s, check_bibtex=%s", check_first_person, check_bibtex)

    from analysis.modules.linguistics.abstract_language import apply_abstract_languages
    apply_abstract_languages(raw_blocks)
    blocks = get_context(raw_blocks)
    # extract_errors_to_json(blocks, "document.json")
    # with open("document_before.json", "w", encoding="utf-8") as json_file:
    #     json.dump(asdict(raw_blocks), json_file,  ensure_ascii=False, indent=4)
    chapter_nums = extract_chapter_numbers(blocks, raw_blocks)
    logger.info("Extracted %d chapter numbers", len(chapter_nums))

    extracted_acronyms = raw_blocks.reference_sections.acronyms
    proper_names, bibliography_dict = get_proper_names(blocks)
    check_cancelled(cancel_token)
    bib_matches = check_bibliography(blocks, raw_blocks.metadata["producer"], bibliography_dict)
    acronyms_with_definitions, proper_names, italic_matches = check_first_definition(blocks, proper_names, extracted_acronyms)
    acronym_matches, proper_names = check_if_was_defined(blocks, acronyms_with_definitions, proper_names)
    check_cancelled(cancel_token)
    decimal_matches = decimal_check(blocks, chapter_nums)
    document_language = Counter(getattr(b.block, "language", None) or "pl" for b in blocks).most_common(1)[0][0] if blocks else "pl"
    figure_decimal_matches = decimal_check_in_figures(raw_blocks, document_language)
    main_font = raw_blocks.metadata.get("main_font")
    dash_matches = dash_check(blocks, main_font)
    abbreviation_matches = abbreviation_space_check(blocks, main_font=main_font)
    language_matches = language_tool_analisys(blocks)
    check_cancelled(cancel_token)
    list_matches = check_coherence_in_list(blocks, proper_names, acronyms_with_definitions)

    checked_exeptions = check_exeptions(language_matches, blocks, proper_names, main_font)
    language_style_matches, sentence_analisys = sentence_check(blocks, check_first_person=check_first_person, acronyms_with_definitions=acronyms_with_definitions, chapter_nums=chapter_nums)
    check_cancelled(cancel_token)

    sources = [("language_tool", checked_exeptions), ("decimal_check", decimal_matches), ("list_check", list_matches),
               ("acronym_check", acronym_matches), ("sentence_check", language_style_matches), ("dash_check", dash_matches),
               ("abbreviation_check", abbreviation_matches), ("bibliography_check", bib_matches),
               ("first_definition", italic_matches)]
    sources = keep_only_bibliography_check_in_bibliography(sources, blocks)
    sources = drop_findings_in_keywords(sources, blocks, keywords_areas(raw_blocks.logical_blocks))
    matches =[match for _, source_matches in sources for match in source_matches]
    before_image_filter = len(matches)
    matches = remove_errors_inside_images(matches, raw_blocks)
    logger.info("Image overlap filter removed %d matches", before_image_filter - len(matches))
    # Findings in the text of figures come after the image filter, which would remove all of them.
    matches += figure_decimal_matches
    sources.append(("decimal_figure_check", figure_decimal_matches))
    report_sources(sources, matches, blocks)

    category_counts = Counter(m.category for m in matches)
    logger.info("Linguistic analysis complete: %d total matches", len(matches))
    for cat, count in category_counts.most_common():
        logger.info("  Category '%s': %d", cat, count)

    # with open("errors.json", "w", encoding="utf-8") as errors_file:
    #     json.dump([asdict(m) for m in matches], errors_file,  ensure_ascii=False, indent=4)
    return matches, sentence_analisys

#plik pomocniczy do uruchamiania analizy bez GUI
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    pdf_file = resource_path(os.path.join("analysis", "modules", "linguistics", "jabi.pdf"))
    try:
        document = extractPDF(str(pdf_file))
        mapper = PDFMapper()
        raw_blocks = mapper.map_to_schema(document)
    except AttributeError:
        logger.exception("Extraction failed")
    else:
        matches = run_linguistics(raw_blocks)