import concurrent.futures
import importlib
import logging
import os
import platform
import sys
import threading

from analysis.extraction.service import ExtractionService
from analysis.modules.llm.config import LanguageToolUnavailable, java_problem
from analysis.modules.linguistics.linguistics_service import LinguisticsService
from common.cancellation import check_cancelled
from common.models import FinalReport, ModuleResult
from common.timing import log_time
from common.version import APP_VERSION
from common.i18n import t

logger = logging.getLogger(__name__)


def kwargs_summary(kwargs):
    """The analysis options for the log, without callbacks."""
    return {key: value for key, value in kwargs.items() if isinstance(value, (bool, str, int, type(None)))}


class AnalysisPipeline:
    def __init__(self):
        self.extraction_service = ExtractionService()
        self.linguistics_service = LinguisticsService()
        self.llm_service = None

    def run(self, input_document, use_llm=True, **kwargs):
        mode = "detailed" if use_llm else "fast"
        name = os.path.basename(str(getattr(input_document, "pdf_path", "")))
        logger.info("Analysis of %s: app %s, Python %s, %s %s, %s mode, frozen=%s, options=%s", name, APP_VERSION,
                    platform.python_version(), platform.system(), platform.release(), mode,
                    getattr(sys, "frozen", False), kwargs_summary(kwargs))
        with log_time(logger, f"Whole analysis of {name} ({mode} mode)"):
            return self._run(input_document, use_llm=use_llm, **kwargs)

    def _run(self, input_document, progress_callback=None, use_llm=True, config_path=None, language="pl", check_images=True, cancel_token=None):
        def report_progress(value, text):
            check_cancelled(cancel_token)
            if progress_callback:
                progress_callback(value, text)

        if input_document is None:
            raise ValueError("Input document was not provided.")

        pdf_path = getattr(input_document, "pdf_path", None)

        if not pdf_path or not os.path.exists(pdf_path):
            raise FileNotFoundError(f"File not found: {pdf_path}")

        # before minutes of extraction and AI work: without a usable Java the language check cannot run at all
        java_error = java_problem()
        if java_error:
            logger.error("[PIPELINE] Analysis stopped: %s", java_error.replace("\n", " "))
            raise LanguageToolUnavailable(java_error)

        # Start LanguageTool now, not deep inside the language thread: a failure there could only reach the user
        # after the AI thread running next to it had finished, which takes minutes. Started once, it stays cached.
        report_progress(8, t("progress.language_tool"))
        from analysis.modules.linguistics.language_error_extractor import start_language_tools

        with log_time(logger, "LanguageTool start"):
            try:
                start_language_tools()
            except LanguageToolUnavailable as e:
                logger.error("[PIPELINE] Analysis stopped: %s", str(e).replace("\n", " "))
                raise

        report_progress(10, t("progress.extraction"))

        from analysis.extraction.main_extractor import extractPDF
        from analysis.extraction.raw_extraction.image_extractor import get_raster_figure_numbers

        with log_time(logger, "PDF extraction"):
            doc_obj = extractPDF(pdf_path)
        check_cancelled(cancel_token)
        doc_dict = doc_obj._to_dict()

        try:
            raster_figure_numbers = get_raster_figure_numbers(doc_obj)
        except Exception:
            raster_figure_numbers = []

        extraction_result = ModuleResult(
            module_name="extraction",
            status="done",
            comments=["Document extraction completed successfully."],
            details={"page_count": doc_obj.get_page_count()},
        )

        ling_ready_event = threading.Event()
        abstract_words = {}  # "result": the count; missing when it did not run

        def task_llm():
            ling_ready_event.wait()
            try:
                # in its own process: a crash of llama.cpp in native code must not take the app down with it
                from app.llm_process import run_task_llm_isolated as run_task_llm

                return run_task_llm(
                    doc_obj=doc_obj,
                    pdf_path=pdf_path,
                    language=language,
                    use_llm=use_llm,
                    check_images=check_images,
                    cancel_token=cancel_token,
                )

            except Exception as e:
                logger.error(f"[PIPELINE] LLM script execution error: {e}", exc_info=True)
                from common import run_control

                run_control.report_problem("AI", f"{type(e).__name__}: {e}")
                failure = {"stage": "?", "error": f"{type(e).__name__}: {e}", "hint": "", "crashed": False}
                return {"analysis_error": failure}, None, "LLM analysis error."

        def task_linguistics():
            try:
                import language_tool_python  # noqa: F401  (warm up before the LLM thread starts)
            except Exception as e:
                logger.warning(f"[PIPELINE] Warning during LanguageTool startup: {e}")
            finally:
                ling_ready_event.set()

            try:
                from analysis.extraction.linguistics_conversion.converter_linguistics_clean import PDFMapper

                mapper = PDFMapper()

                # Regular import so PyInstaller can see run_linguistics and everything it imports.
                ling_module = importlib.import_module("analysis.modules.linguistics.run_linguistics")

                raw_blocks = mapper.map_to_schema(doc_obj)

                try:
                    from analysis.modules.linguistics.abstract_word_count import count_abstract_words

                    abstract_words["result"] = count_abstract_words(raw_blocks)
                except Exception as e:
                    logger.warning(f"[PIPELINE] Abstract word count failed: {e}", exc_info=True)

                for block in raw_blocks.logical_blocks:
                    block.language = language

                ling_matches, sentence_analysis = ling_module.run_linguistics(
                    raw_blocks, cancel_token=cancel_token
                )

                logger.info(f"[PIPELINE] Found {len(ling_matches)} linguistic issues.")

                stats = {
                    "active_ratio": getattr(sentence_analysis, "active_ratio", "0%"),
                    "passive_ratio": getattr(sentence_analysis, "passive_ratio", "0%"),
                    "verbless_ratio": getattr(sentence_analysis, "verbless_ratio", "0%"),
                }

                return ling_matches, stats

            except LanguageToolUnavailable:
                raise                       # the whole analysis fails: a report without language findings misleads
            except Exception as e:
                logger.error(f"[PIPELINE] Linguistic analysis error: {e}", exc_info=True)

                return [], {
                    "active_ratio": "0%",
                    "passive_ratio": "0%",
                    "verbless_ratio": "0%",
                }

        def task_redaction():
            try:
                from analysis.modules.redaction.redaction_validator import RedactionValidator
                from analysis.extraction.linguistics_conversion.converter_linguistics_clean import PDFMapper

                mapper = PDFMapper()

                validator = RedactionValidator(
                    document_data=doc_obj,
                    document_data_linguistics=mapper.map_to_schema(doc_obj),
                    config_path=config_path,
                    language=language,
                )
                from app.llm_process import patch_most_common_font_size

                patch_most_common_font_size(doc_obj)

                redaction_errors = validator.validate()

                logger.info(f"[PIPELINE] Found {len(redaction_errors)} redaction errors.")

                return redaction_errors

            except Exception as e:
                logger.error(f"[PIPELINE] Redaction validation error: {e}", exc_info=True)
                return []

        report_progress(30, t("progress.starting"))

        with log_time(logger, "Redaction check"):
            redaction_errors = task_redaction()

        report_progress(50, t("progress.redaction_done"))

        workers_count = 2 if use_llm else 1

        def timed(label, task):
            with log_time(logger, label):
                return task()

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers_count) as executor:
            future_ling = executor.submit(timed, "Linguistic analysis", task_linguistics)

            if use_llm:
                future_llm = executor.submit(timed, "LLM analysis", task_llm)

            ling_matches, ling_stats = future_ling.result()

            if use_llm:
                llm_result, content_grade_result, llm_summary_text = future_llm.result()
            else:
                llm_result = None
                content_grade_result = None
                llm_summary_text = "LLM analysis was skipped."

        # after the other AI stages, which need the video memory; when they failed the model will not work here either
        if use_llm and not (llm_result or {}).get("analysis_error"):
            from app.llm_process import run_language_review_isolated

            with log_time(logger, "Review of the language findings"):
                ling_matches = run_language_review_isolated(ling_matches, language, cancel_token)

        report_progress(100, t("progress.report"))

        all_errors = ling_matches + redaction_errors

        final_report = FinalReport(
            document_name=os.path.basename(pdf_path),
            processed_document=doc_dict,
            extraction_result=extraction_result,
            llm_result=llm_result,
            summary=[
                "Extraction completed.",
                "Linguistic analysis completed.",
                "Redaction analysis completed.",
                llm_summary_text,
                f"Found {len(all_errors)} errors to display on screen.",
            ],
            recommendations=[],
        )

        if final_report.llm_result is None:
            final_report.llm_result = {}

        image_analysis = final_report.llm_result.get("image_analysis")
        if not isinstance(image_analysis, dict):
            image_analysis = {
                "total": 0,
                "bad_count": 0,
                "good_count": 0,
                "details": [],
            }

        image_analysis["image_raster"] = raster_figure_numbers
        final_report.llm_result["image_analysis"] = image_analysis
        final_report.llm_result["statystyki_zdan"] = ling_stats
        final_report.llm_result["abstract_word_count"] = abstract_words.get("result")

        final_report.llm_result["language"] = language

        final_report.linguistics_errors = all_errors

        return final_report