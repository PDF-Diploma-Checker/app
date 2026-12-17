"""Assess whether a thesis purpose is realized using the thesis ending fragment."""

import sys
import os
import json
import re
import time
import gc
import logging

from llama_cpp import Llama


_src_dir = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
for _p in (os.path.dirname(_src_dir), _src_dir):
    if _p not in sys.path:
        sys.path.insert(0, _p)


from analysis.modules.llm.config import THESIS_PATH, LANGUAGE, MODEL_PATH, N_GPU_LAYERS
from analysis.extraction.helper_llm.extraction_json_llm import extractPDF_llm
from analysis.extraction.helper_llm.converter_linguistics_llm import get_plain_text
from analysis.extraction.helper_llm.ending_fragment import extract_ending_fragment
from analysis.modules.llm.get_purpose import get_purpose
from analysis.modules.llm.llama_factory import make_llama

logger = logging.getLogger(__name__)


N_CTX = 4096
N_THREADS = None
MAX_NEW_TOKENS = 350

SUPPORTED_LANGUAGES = {"pl", "en"}

_LLM = None


MESSAGES = {
    "pl": {
        "unsupported_language": "Nieobsługiwany język: {language}",
        "invalid_json": "Model nie zwrócił poprawnego JSON-a.",
        "missing_text_label": "brak tekstu",
        "missing_text_reason": "Nie przekazano tekstu pracy.",
        "missing_purpose_label": "brak celu",
        "missing_purpose_reason": "Nie przekazano celu pracy.",
        "missing_ending_label": "brak zakończenia",
        "missing_ending_reason": "Nie udało się wyodrębnić końcowego fragmentu pracy.",
        "error_label": "błąd",
        "file_not_exists": "Błąd: plik nie istnieje: {path}",
        "model_not_exists": "Błąd: model nie istnieje: {path}",
        "pdf_extraction_none": "Błąd: ekstrakcja PDF zwróciła None.",
        "purpose_header": "CEL PRACY:",
        "goal_realization_header": "OCENA REALIZACJI CELU:",
        "execution_time": "Czas działania programu: {seconds:.2f} s",
        "realized": "zrealizowany",
        "partially_realized": "częściowo zrealizowany",
        "not_realized": "niezrealizowany",
    },
    "en": {
        "unsupported_language": "Unsupported language: {language}",
        "invalid_json": "The model did not return valid JSON.",
        "missing_text_label": "missing text",
        "missing_text_reason": "No thesis text was provided.",
        "missing_purpose_label": "missing purpose",
        "missing_purpose_reason": "No thesis purpose was provided.",
        "missing_ending_label": "missing ending",
        "missing_ending_reason": "Could not extract the ending fragment of the thesis.",
        "error_label": "error",
        "file_not_exists": "Error: file does not exist: {path}",
        "model_not_exists": "Error: model does not exist: {path}",
        "pdf_extraction_none": "Error: PDF extraction returned None.",
        "purpose_header": "THESIS PURPOSE:",
        "goal_realization_header": "GOAL REALIZATION ASSESSMENT:",
        "execution_time": "Program execution time: {seconds:.2f} s",
        "realized": "realized",
        "partially_realized": "partially realized",
        "not_realized": "not realized",
    },
}


SYSTEM_PROMPTS = {
    "pl": (
        "Jesteś precyzyjnym ekspertem oceniającym realizację celu pracy dyplomowej. "
        "Najpierw sprawdzasz, czy końcowy fragment dotyczy tego samego tematu co cel; dopiero wtedy oceniasz realizację. "
        "Zwracasz wyłącznie poprawny JSON."
    ),
    "en": (
        "You are a precise expert assessing whether a thesis purpose has been realized. "
        "First check that the final fragment is about the same subject as the purpose; only then assess realization. "
        "Return only valid JSON."
    ),
}


def normalize_language(language):
    """Validate and normalize language code to one of supported values."""

    language = str(language or "").lower().strip()

    if language in SUPPORTED_LANGUAGES:
        return language

    message = MESSAGES["pl"]["unsupported_language"].format(language=language)
    raise ValueError(message)


def get_message(key, language, **kwargs):
    """Return localized message text, optionally formatted with kwargs."""

    language = normalize_language(language)
    message = MESSAGES[language][key]

    if kwargs:
        return message.format(**kwargs)

    return message


def normalize_text(text):
    """Normalize whitespace and non-breaking spaces in free-form text."""

    if not text:
        return ""

    return " ".join(str(text).replace("\xa0", " ").split()).strip()


def get_llm():
    """Return a lazily initialized singleton Llama instance."""

    global _LLM

    if _LLM is None:
        logger.info("Loading goal-realization LLM from %s", MODEL_PATH)
        try:
            _LLM = make_llama(
                purpose="goal",
                model_path=str(MODEL_PATH),
                n_ctx=N_CTX,
                n_threads=N_THREADS,
                n_gpu_layers=N_GPU_LAYERS,
                chat_format="gemma",
                verbose=False,
            )
        except Exception as e:
            logger.exception("Failed to load goal-realization LLM from %s", MODEL_PATH)
            raise RuntimeError(f"Failed to load goal-realization LLM from {MODEL_PATH}") from e

    return _LLM


def cleanup_goal_realization_llm():
    """Release goal realization LLM instance to free RAM/VRAM."""

    global _LLM

    llm = _LLM
    _LLM = None

    if llm is not None:
        try:
            close_fn = getattr(llm, "close", None)
            if callable(close_fn):
                close_fn()
        except Exception:
            logger.exception("Failed to close goal-realization LLM instance")

        try:
            del llm
        except Exception:
            logger.exception("Failed to delete goal-realization LLM instance")

    gc.collect()


def build_goal_realization_prompt(text, purpose, language):
    """Build language-specific prompt for goal realization evaluation."""

    language = normalize_language(language)
    purpose = normalize_text(purpose)
    ending_fragment = extract_ending_fragment(text)

    if language == "en":
        return f"""
Assess whether the thesis purpose was realized based on the final part of the thesis.

Step 1. Same subject. Name the system, object or problem the purpose is about, then the one the final fragment
is about. They are the same subject only if the final fragment reports work on what the purpose names. A
fragment about a different system, object or problem, even one that reports a finished goal of its own, is not
evidence: set "same_subject" to false and the score to 0.

Step 2. Realization, only when the subject is the same:
- Use only the provided thesis purpose and final fragment.
- Do not require the exact phrase "the purpose was achieved"; results that show the planned work was done count.
- Give 100 if the final fragment shows that the main actions named in the purpose were completed.
- Give 50 if only part of the main actions named in the purpose were completed.
- Give 0 if the final fragment gives no evidence that the purpose was completed.
- A sentence such as "the goal was achieved" is not enough on its own: it must refer to this purpose.
- Return only valid JSON, with values written in English.

JSON format:
{{
  "purpose_subject": "what the purpose is about, a few words",
  "fragment_subject": "what the final fragment is about, a few words",
  "same_subject": true,
  "score": 100,
  "label": "realized",
  "reason": "short explanation",
  "evidence": "short fragment or paraphrase from the final part"
}}

THESIS PURPOSE:
{purpose}

FINAL FRAGMENT:
{ending_fragment}
""".strip()

    return f"""
Oceń, czy cel pracy został zrealizowany na podstawie końcowej części pracy.

Krok 1. Ten sam temat. Nazwij system, obiekt albo problem, którego dotyczy cel, a potem ten, którego dotyczy
końcowy fragment. To ten sam temat tylko wtedy, gdy końcowy fragment opisuje pracę nad tym, co nazywa cel.
Fragment o innym systemie, obiekcie albo problemie nie jest dowodem, nawet jeśli opisuje zrealizowany własny cel:
ustaw "same_subject" na false, a ocenę na 0.

Krok 2. Realizacja, tylko gdy temat jest ten sam:
- korzystaj wyłącznie z podanego celu pracy i końcowego fragmentu pracy
- nie wymagaj dosłownego zdania typu „cel pracy został zrealizowany”; wystarczą wyniki pokazujące, że wykonano zaplanowaną pracę
- daj 100, jeśli z końcowego fragmentu wynika, że wykonano główne działania wymienione w celu
- daj 50, jeśli wykonano tylko część głównych działań wymienionych w celu
- daj 0, jeśli końcowy fragment nie daje dowodu realizacji celu
- samo zdanie „cel został osiągnięty” nie wystarcza: musi dotyczyć tego celu
- zwróć wyłącznie poprawny JSON, z wartościami zapisanymi po polsku

Format JSON:
{{
  "purpose_subject": "czego dotyczy cel, kilka słów",
  "fragment_subject": "czego dotyczy końcowy fragment, kilka słów",
  "same_subject": true,
  "score": 100,
  "label": "zrealizowany",
  "reason": "krótkie uzasadnienie",
  "evidence": "krótki fragment albo parafraza z końcowej części pracy"
}}

CEL PRACY:
{purpose}

KOŃCOWY FRAGMENT PRACY:
{ending_fragment}
""".strip()


def extract_json_from_response(response_text, language="pl"):
    """Parse JSON from model response, including wrapped JSON snippets."""

    language = normalize_language(language)
    response_text = response_text.strip()

    try:
        return json.loads(response_text)
    except json.JSONDecodeError:
        pass

    start = response_text.find("{")
    end = response_text.rfind("}")

    if start == -1 or end == -1 or end <= start:
        fields = _read_fields(response_text)       # e.g. an answer cut off before its closing brace
        if "score" in fields:
            logger.warning("Model response had no complete JSON object, read its fields one by one: %r", response_text)
            return fields
        logger.error("Model response contained no JSON object: %r", response_text)
        raise ValueError(get_message("invalid_json", language))

    try:
        return json.loads(response_text[start:end + 1])
    except json.JSONDecodeError as e:
        # A quotation in "evidence" often closes with a plain " ( „Virtual Safety Car" ) and breaks the JSON. Only the
        # score and the subject check decide the result, so they are read on their own.
        fields = _read_fields(response_text)
        if "score" in fields:
            logger.warning("Model response was malformed JSON, read its fields one by one: %r", response_text)
            return fields
        logger.exception("Model response contained malformed JSON: %r", response_text)
        raise ValueError(get_message("invalid_json", language)) from e


def _read_fields(response_text):
    """The fields of a broken JSON answer that can still be read: score, same_subject, label and reason."""

    fields = {}
    score = re.search(r'"score"\s*:\s*"?(\d+)', response_text)
    if score:
        fields["score"] = int(score.group(1))
    same = re.search(r'"same_subject"\s*:\s*"?(true|false)', response_text, re.IGNORECASE)
    if same:
        fields["same_subject"] = same.group(1).lower() == "true"
    for key in ("label", "reason"):
        value = re.search(r'"%s"\s*:\s*"([^"]*)"' % key, response_text)
        if value:
            fields[key] = value.group(1)
    return fields


def normalize_goal_result(data, language):
    """Normalize model output to expected score/label/reason/evidence schema."""

    language = normalize_language(language)

    score = data.get("score", 0)

    try:
        score = int(score)
    except Exception:
        score = 0

    # the model sometimes answers 75 or 25 ("partially realized"): take the nearest allowed score below it
    score = 100 if score >= 100 else 50 if score >= 50 else 0

    # the ending of a work about something else proves nothing about this purpose, whatever score the model gave
    if data.get("same_subject") is False or str(data.get("same_subject")).strip().lower() == "false":
        score = 0
        data = dict(data, label="")

    label = normalize_text(data.get("label") or "")
    reason = normalize_text(data.get("reason") or "")
    evidence = normalize_text(data.get("evidence") or "")

    if not label:
        if score == 100:
            label = get_message("realized", language)
        elif score == 50:
            label = get_message("partially_realized", language)
        else:
            label = get_message("not_realized", language)

    return {
        "score": score,
        "label": label,
        "reason": reason,
        "evidence": evidence,
    }


def check_goal_realization(text, purpose, language):
    """Evaluate thesis purpose realization and return normalized structured result."""

    try:
        language = normalize_language(language)
    except Exception as e:
        logger.exception("Unsupported language passed to check_goal_realization")
        return {
            "score": 0,
            "label": MESSAGES["pl"]["error_label"],
            "reason": str(e),
            "evidence": "",
        }

    text = normalize_text(text)
    purpose = normalize_text(purpose)

    if not text:
        return {
            "score": 0,
            "label": get_message("missing_text_label", language),
            "reason": get_message("missing_text_reason", language),
            "evidence": "",
        }

    if not purpose:
        return {
            "score": 0,
            "label": get_message("missing_purpose_label", language),
            "reason": get_message("missing_purpose_reason", language),
            "evidence": "",
        }

    ending_fragment = extract_ending_fragment(text)

    if not ending_fragment:
        return {
            "score": 0,
            "label": get_message("missing_ending_label", language),
            "reason": get_message("missing_ending_reason", language),
            "evidence": "",
        }

    prompt = build_goal_realization_prompt(
        text=text,
        purpose=purpose,
        language=language,
    )

    try:
        llm = get_llm()

        response = llm.create_chat_completion(
            messages=[
                {
                    "role": "system",
                    "content": SYSTEM_PROMPTS[language],
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            max_tokens=MAX_NEW_TOKENS,
            temperature=0.0,
            top_p=0.2,
            repeat_penalty=1.05,
        )

        response_text = response["choices"][0]["message"]["content"].strip()
        data = extract_json_from_response(response_text, language)

        return normalize_goal_result(data, language)

    except Exception as e:
        logger.exception("Goal realization evaluation failed")
        return {
            "score": 0,
            "label": get_message("error_label", language),
            "reason": str(e),
            "evidence": "",
        }

    finally:
        cleanup_goal_realization_llm()


def get_score_from_goal_result(goal_result):
    """Extract integer score from a goal realization result dictionary."""

    try:
        return int(goal_result.get("score", 0))
    except (TypeError, ValueError):
        return 0


def get_score_from_goal_result(goal_result):
    try:
        return int(goal_result.get("score", 0))
    except (TypeError, ValueError):
        return 0


def main():
    """Run workflow for purpose realization assessment."""

    pdf_path = THESIS_PATH

    try:
        language = normalize_language(LANGUAGE)
    except Exception as e:
        logger.exception("Unsupported configured language")
        logger.info(e)
        return

    if not pdf_path.exists():
        logger.error("PDF file does not exist: %s", pdf_path)
        logger.info(get_message("file_not_exists", language, path=pdf_path))
        return

    if not MODEL_PATH.exists():
        logger.error("Model file does not exist: %s", MODEL_PATH)
        logger.info(get_message("model_not_exists", language, path=MODEL_PATH))
        return

    raw_doc = extractPDF_llm(str(pdf_path.resolve()))

    if raw_doc is None:
        logger.error("extractPDF_llm returned None for %s", pdf_path)
        logger.info(get_message("pdf_extraction_none", language))
        return

    text = get_plain_text(pdf_path)
    purpose = get_purpose(text, language)

    result = check_goal_realization(
        text=text,
        purpose=purpose,
        language=language,
    )

    logger.info(get_message("purpose_header", language))
    logger.info(purpose)
    logger.info("")
    logger.info(get_message("goal_realization_header", language))
    logger.info(json.dumps(result, ensure_ascii=False, indent=2))


def get_purpose_grade(text, purpose, language):
    """Return only numeric purpose-realization grade for pipeline usage."""

    try:
        language = normalize_language(language)
    except Exception:
        return 0

    if not MODEL_PATH.exists():
        return (0, "cel niezrealizowany")

    if text is None:
        if not THESIS_PATH.exists():
            return (0, "cel niezrealizowany")
        text = get_plain_text(THESIS_PATH)

    if purpose is None:
        purpose = get_purpose(text, language)

    result = check_goal_realization(
        text=text,
        purpose=purpose,
        language=language,
    )

    score = result.get("score", 0)

    try:
        score = int(score)
    except (ValueError, TypeError):
        return (0, "cel niezrealizowany")

    if score not in {0, 50, 100}:
        return (0, "cel niezrealizowany")

    # Map score to Polish reason status
    if score == 100:
        reason_status = "cel calkowicie zrealizowany"
    elif score == 50:
        reason_status = "cel czesciowo zrealizowany"
    else:
        reason_status = "cel niezrealizowany"

    return (score, reason_status)


if __name__ == "__main__":
    start = time.perf_counter()
    main()
    end = time.perf_counter()

    try:
        language = normalize_language(LANGUAGE)
    except Exception:
        language = "pl"

    logger.info(get_message("execution_time", language, seconds=end - start))