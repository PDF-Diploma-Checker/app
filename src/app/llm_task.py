import gc
import logging
import os
import traceback

from common import run_control
from common.cancellation import check_cancelled
from common.timing import StageTimer
from common.i18n import t

logger = logging.getLogger(__name__)

# progress bar values of the LLM stages; the status line is "progress.stage_<name>" in the UI language
STAGES = {
    "purpose": 55,
    "goal": 62,
    "summaries": 70,
    "sota": 80,
    "images": 90,
    "language_review": 95,
}


def _stage(language, name, cancel_token=None):
    """Stop here if the user cancelled, otherwise announce the next stage (in the UI language, not the thesis one)."""
    check_cancelled(cancel_token)
    run_control.notify(t(f"progress.stage_{name}"), STAGES[name])

def cleanup_text_llm_instances():
    """
    Release text LLM instances to reduce RAM/VRAM usage between LLM stages
    """
    try:
        from analysis.modules.llm import get_summary as _get_summary_mod
        from analysis.modules.llm import goal_realization as _goal_realization_mod
        from analysis.modules.llm import get_purpose as _get_purpose_mod

        llm_obj = getattr(_get_summary_mod, "_LLM", None)
        if llm_obj is not None:
            close_fn = getattr(llm_obj, "close", None)
            if callable(close_fn):
                close_fn()
            _get_summary_mod._LLM = None

        llm_obj = getattr(_goal_realization_mod, "_LLM", None)
        if llm_obj is not None:
            close_fn = getattr(llm_obj, "close", None)
            if callable(close_fn):
                close_fn()
            _goal_realization_mod._LLM = None

        from analysis.modules.llm import evaluate_sota as _evaluate_sota_mod

        llm_obj = getattr(_evaluate_sota_mod, "_llm_instance", None)
        if llm_obj is not None:
            close_fn = getattr(llm_obj, "close", None)
            if callable(close_fn):
                close_fn()
            _evaluate_sota_mod._llm_instance = None

        model_cache = getattr(_get_purpose_mod, "_LLAMA_MODELS", None)
        if isinstance(model_cache, dict):
            for model in list(model_cache.values()):
                close_fn = getattr(model, "close", None)
                if callable(close_fn):
                    close_fn()
            model_cache.clear()

    except Exception:
        pass

    gc.collect()

    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    except Exception:
        pass


def split_failed_checks(entries):
    """Separate thesis errors from figures the model could not check: returns (errors, whether any check failed)."""
    errors = [entry for entry in entries if not entry.get("analysis_failed")]
    return errors, len(errors) != len(entries)


def build_image_summary(raw_image_report, language="pl"):
    """
    Build image_analysis dictionary in the same format as the old pipeline task_llm.
    """
    if raw_image_report is None:
        raw_image_report = []

    from analysis.modules.llm.image_analysis.figures import image_text

    # The report has one entry per paragraph that mentions a figure; the totals count figures.
    worst_status = {}
    failed = False
    image_details_lines = []
    problem_lines = []

    for item in raw_image_report:
        img_id = item.get("obrazek", item.get("id", image_text(language, "unknown")))
        is_correct = item.get("poprawnosc_danych", "True")
        errors = item.get("bledy", "None")

        if isinstance(errors, list):
            errors = " ".join(errors)

        if is_correct == "Error":
            failed = True
            if worst_status.get(img_id) != "bad":
                worst_status[img_id] = "failed"
            status = "failed"
        elif is_correct == "Unreadable":
            if worst_status.get(img_id) != "bad":
                worst_status[img_id] = "failed"
            status = "failed"
        elif is_correct == "Partial":
            if worst_status.get(img_id) not in ("bad", "failed"):
                worst_status[img_id] = "partial"
            status = "partial"
        elif is_correct == "NoData":
            worst_status.setdefault(img_id, "nodata")
            status = "nodata"
        elif is_correct == "False" or is_correct is False:
            worst_status[img_id] = "bad"
            status = "bad"
        else:
            if worst_status.get(img_id) in (None, "nodata"):
                worst_status[img_id] = "good"
            status = "good"

        status_text = image_text(language, f"status_{status}")
        line = f"{img_id}: {status_text} - {image_text(language, 'details')}: {errors}"
        image_details_lines.append(line)
        if status not in ("good", "nodata"):
            problem_lines.append(line)

    statuses = list(worst_status.values())
    return {
        "total": len(statuses),
        "bad_count": statuses.count("bad"),
        "good_count": statuses.count("good"),
        "partial_count": statuses.count("partial"),
        "unchecked_count": statuses.count("failed"),
        "nodata_count": statuses.count("nodata"),
        "details": image_details_lines,
        "problem_details": problem_lines,
        "analysis_failed": failed,
    }


def run_language_review(matches, language="pl", cancel_token=None):
    """The findings of the language checks after the text model has read them. Without the model all of them stay."""
    from analysis.modules.llm import config

    if not config.language_review_enabled():
        logger.info("Review of the language findings: not done with the light model, all the findings stay")
        return matches
    _stage(language, "language_review", cancel_token)
    try:
        from analysis.modules.llm.linguistic_review import review_findings

        return review_findings(matches, language)
    except Exception:
        logger.exception("Review of the language findings failed, all of them stay in the report")
        return matches
    finally:
        cleanup_text_llm_instances()


def no_figure_checks(language="pl", failed=False):
    """The figure part of the result when the figures were not checked: switched off, or the checks failed."""
    summary = build_image_summary([], language)
    summary["analysis_failed"] = summary["analysis_failed"] or failed
    return {"image_analysis": summary, "jakosc_obrazkow": [], "czcionki_obrazkow": [], "osie_wykresow": []}


def run_figure_reading(doc_obj, mapped_doc, pdf_path, language="pl", cancel_token=None):
    """First half of the figure checks, the one that needs only the vision model: reading the figures, the quality of
    the images and the fonts in them. Returns a plain dict for run_figure_analysis (it may cross a process border)."""
    _stage(language, "images", cancel_token)
    analysis_failed = False
    reading = None

    try:
        from analysis.modules.llm.image_analysis.run_image import read_figures

        reading = read_figures(doc_obj, mapped_doc, language=language)
    except Exception:
        logger.exception("Image consistency analysis failed")
        analysis_failed = True

    check_cancelled(cancel_token)
    cleanup_text_llm_instances()

    try:
        from analysis.modules.llm.image_analysis.image_quality_checker import (
            get_full_image_quality_json,
        )

        quality_errors = get_full_image_quality_json(
            doc_obj,
            mapped_doc,
            pdf_path,
            verbose=False,
            language=language,
        )
        quality_errors, failed = split_failed_checks(quality_errors or [])
        analysis_failed = analysis_failed or failed
    except Exception:
        logger.exception("Image quality analysis failed")
        quality_errors = []
        analysis_failed = True

    cleanup_text_llm_instances()
    check_cancelled(cancel_token)

    try:
        from analysis.modules.llm.image_analysis.font_checker import (
            get_font_consistency_report,
        )

        font_errors = get_font_consistency_report(
            doc_obj,
            mapped_doc,
            verbose=False,
            language=language,
        )
        font_errors, failed = split_failed_checks(font_errors or [])
        analysis_failed = analysis_failed or failed
    except Exception:
        logger.exception("Image font analysis failed")
        font_errors = []
        analysis_failed = True

    cleanup_text_llm_instances()
    return {"reading": reading, "quality_errors": quality_errors, "font_errors": font_errors,
            "analysis_failed": analysis_failed}


def run_figure_analysis(doc_obj, mapped_doc, figures, language="pl", cancel_token=None):
    """Second half: what the text says about each figure against what was read from it (the text model needs the
    video memory the vision model had). `figures` is the result of run_figure_reading. Returns the figure part of
    the result."""
    from analysis.modules.llm.results_log import log_results

    _stage(language, "images", cancel_token)
    analysis_failed = bool(figures.get("analysis_failed"))
    reading = figures.get("reading")
    raw_image_report = []

    if reading is not None:
        try:
            from analysis.modules.llm.image_analysis.run_image import check_figures

            raw_image_report = check_figures(reading, doc_obj, mapped_doc, language=language)
        except Exception:
            logger.exception("Image consistency analysis failed")
            raw_image_report = []
            analysis_failed = True

    image_summary_data = build_image_summary(raw_image_report, language)
    check_cancelled(cancel_token)
    cleanup_text_llm_instances()

    image_summary_data["analysis_failed"] = image_summary_data["analysis_failed"] or analysis_failed
    quality_errors, font_errors = figures.get("quality_errors", []), figures.get("font_errors", [])

    log_results(
        "Figures",
        summary=image_summary_data,
        quality_errors=quality_errors,
        font_errors=font_errors,
    )
    return {"image_analysis": image_summary_data, "jakosc_obrazkow": quality_errors,
            "czcionki_obrazkow": font_errors, "osie_wykresow": []}


def run_figure_checks(doc_obj, mapped_doc, pdf_path, language="pl", cancel_token=None):
    """The figure part of the result: what the vision model found in the figures and charts."""
    figures = run_figure_reading(doc_obj, mapped_doc, pdf_path, language, cancel_token)
    return run_figure_analysis(doc_obj, mapped_doc, figures, language, cancel_token)


def run_figures(doc_obj, pdf_path, language="pl", cancel_token=None):
    """The figure checks alone, in their own AI process after the rest: when the vision model crashes there, the
    results of the text are already safe."""
    from analysis.extraction.linguistics_conversion.converter_linguistics_clean import PDFMapper

    timer = StageTimer(logger, "LLM")
    try:
        timer.next("figures")
        return run_figure_checks(doc_obj, PDFMapper().map_to_schema(doc_obj), pdf_path, language, cancel_token)
    finally:
        timer.finish()
        cleanup_text_llm_instances()


def run_figures_reading(doc_obj, pdf_path, language="pl", cancel_token=None):
    """run_figure_reading alone, in its own AI process: it can run while the text stages use the text model."""
    from analysis.extraction.linguistics_conversion.converter_linguistics_clean import PDFMapper

    timer = StageTimer(logger, "LLM")
    try:
        timer.next("reading the figures")
        return run_figure_reading(doc_obj, PDFMapper().map_to_schema(doc_obj), pdf_path, language, cancel_token)
    finally:
        timer.finish()
        cleanup_text_llm_instances()


def run_figures_analysis(doc_obj, pdf_path, figures, language="pl", cancel_token=None):
    """run_figure_analysis alone, in its own AI process, after the text stages."""
    from analysis.extraction.linguistics_conversion.converter_linguistics_clean import PDFMapper

    timer = StageTimer(logger, "LLM")
    try:
        timer.next("comparing the figures with the text")
        return run_figure_analysis(doc_obj, PDFMapper().map_to_schema(doc_obj), figures, language, cancel_token)
    finally:
        timer.finish()
        cleanup_text_llm_instances()


def run_task_llm(doc_obj, pdf_path, language="pl", use_llm=True, check_images=True, cancel_token=None):
    """
    Run the LLM part of the analysis pipeline.
    Return format is intentionally identical to the old nested task_llm():
        result, score, summary_text
    """
    if not use_llm:
        return None, None, "Tryb Szybki."

    from analysis.modules.llm import config

    timer = StageTimer(logger, "LLM")
    try:
        timer.next("preparing the text")
        from analysis.extraction.helper_llm.converter_linguistics_llm import get_plain_text
        from analysis.extraction.helper_llm.extraction_json_llm import extractPDF_llm
        from analysis.modules.llm.get_grade import get_overall_grade, get_content_grade
        from analysis.modules.llm.get_purpose import get_purpose
        from analysis.modules.llm.goal_realization import (
            check_goal_realization,
            get_score_from_goal_result,
        )
        from analysis.modules.llm.get_summary import get_summaries
        from analysis.extraction.helper_llm.get_subtitles import get_subtitles
        from analysis.modules.llm.results_log import log_results
        from analysis.modules.llm.run_sota import get_final_sota_report
        from analysis.extraction.linguistics_conversion.converter_linguistics_clean import PDFMapper

        mapper = PDFMapper()
        mapped_doc = mapper.map_to_schema(doc_obj)

        plain_txt_purpose = get_plain_text(pdf_path)
        txt_for_llm = extractPDF_llm(pdf_path)
        check_cancelled(cancel_token)

        if not plain_txt_purpose:
            raise ValueError("plain_txt_purpose is empty")

        if txt_for_llm is None:
            raise ValueError("extractPDF_llm returned None")

        timer.next("finding the purpose")
        _stage(language, "purpose", cancel_token)
        purpose = get_purpose(plain_txt_purpose, language)
        check_cancelled(cancel_token)

        cleanup_text_llm_instances()        # the purpose model must leave the video memory before the next model loads

        if config.goal_check_enabled():
            timer.next("checking the goal")
            _stage(language, "goal", cancel_token)
            goal_result = check_goal_realization(
                text=plain_txt_purpose,
                purpose=purpose,
                language=language,
            )

            purpose_score = get_score_from_goal_result(goal_result)
            check_cancelled(cancel_token)
            purpose_reason = str(goal_result.get("reason", "") or "")
        else:
            # the light model is not trusted with this judgement; the grade is made of the other parts
            logger.info("The realization of the purpose is not rated with the light model")
            purpose_score, purpose_reason = None, ""
        log_results("Thesis purpose and its realization", purpose=purpose, score=purpose_score, reason=purpose_reason)

        cleanup_text_llm_instances()

        timer.next("summaries")
        _stage(language, "summaries", cancel_token)
        subtitles = get_subtitles(txt_for_llm)
        summaries = get_summaries(subtitles, language)
        check_cancelled(cancel_token)

        timer.next("embeddings")
        cleanup_text_llm_instances()        # the review of doubtful sections loads the text model again
        content_res = get_content_grade(purpose, summaries, language)

        if isinstance(content_res, tuple) and len(content_res) == 2:
            content_grade_val, off_topic_headings = content_res
        else:
            content_grade_val = content_res if isinstance(content_res, (int, float)) else None
            off_topic_headings = []

        log_results("Content grade", embedding_grade=content_grade_val, off_topic_headings=off_topic_headings)

        cleanup_text_llm_instances()

        check_cancelled(cancel_token)
        timer.next("SOTA")
        _stage(language, "sota", cancel_token)
        res_id, res_title, res_score, res_method, res_cites, r1, r2, r3 = (
            get_final_sota_report(mapped_doc, language)
        )
        check_cancelled(cancel_token)

        log_results(
            "State of the art (SOTA)",
            chapter_id=res_id,
            title=res_title,
            score=res_score,
            basis=res_method,
            citations=res_cites,
            r1=r1,
            r2=r2,
            r3=r3,
        )

        if check_images:
            timer.next("figures")
            figures = run_figure_checks(doc_obj, mapped_doc, pdf_path, language, cancel_token)
        else:
            figures = no_figure_checks(language)

        score = get_overall_grade(
            purpose_score,
            content_grade_val,
            res_score,
        )

        total_sections = len(summaries) if summaries else 1
        bad_sections = len(off_topic_headings)
        p_off_val = (bad_sections / total_sections) * 100.0 if total_sections > 0 else 0.0

        content_grade_dict = {
            "grade": round(score, 2),
            "max_grade": 100.0,
            "off_topic_sections": bad_sections,
            "p_off": round(p_off_val, 2),
            "off_topic_headings": off_topic_headings,
            "purpose_score": purpose_score,
            "model_profile": config.MODEL_PROFILE,
            "purpose_reason": purpose_reason,
        }

        result = {
            "id": res_id,
            "tytul": res_title,
            "ocena": res_score,
            "podstawa": res_method,
            "cytowania": res_cites,
            "r1": r1,
            "r2": r2,
            "r3": r3,
            "content_grade": content_grade_dict,
            # for the thesis assistant: questions about the whole thesis are answered with these
            "section_summaries": [
                {"display": str(item.get("display") or ""), "summary": str(item.get("summary") or "")}
                for item in (summaries or [])
                if item.get("summary") and not str(item.get("summary")).startswith("[")
            ],
            **figures,
        }

        log_results("Final content grade", **content_grade_dict)

        return result, score, "Analiza LLM zakończona pomyślnie."

    except Exception as error:
        stage = timer.label or "?"
        logger.exception("LLM analysis failed at the stage %r of %s", stage, os.path.basename(str(pdf_path)))
        traceback.print_exc()
        # the user has to learn about it: without this the analysis just "finishes" with no content grade
        failure = {"stage": stage, "error": f"{type(error).__name__}: {error}"}
        return {"analysis_error": failure}, None, "Błąd analizy SOTA/LLM."
    finally:
        timer.finish()
        cleanup_text_llm_instances()        # free RAM/VRAM also after an error or a cancelled analysis