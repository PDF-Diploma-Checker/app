"""Compute similarity between thesis purpose and section summaries."""

import sys
import os
import logging
from pathlib import Path
from datetime import datetime

import numpy as np
from sentence_transformers import SentenceTransformer
from sklearn.metrics.pairwise import cosine_similarity
import torch

_src_dir = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
for _p in (os.path.dirname(_src_dir), _src_dir):
    if _p not in sys.path:
        sys.path.insert(0, _p)


from analysis.extraction.helper_llm.extraction_json_llm import extractPDF_llm
from analysis.extraction.helper_llm.converter_linguistics_llm import get_plain_text

from analysis.extraction.helper_llm.get_subtitles import extract_subtitles_from_pdf
from analysis.modules.llm.get_purpose import get_purpose
from analysis.modules.llm.get_summary import summarize_subtitles
from analysis.modules.llm.config import EMBEDDING_MODEL, THESIS_PATH, OUTPUT_DIR, LANGUAGE, N_GPU_LAYERS
from analysis.modules.llm.config import resolve_embedding_model

logger = logging.getLogger(__name__)

EMPTY_SUMMARY_MARK = "["     # "[BRAK TREŚCI W SEKCJI]", "[PUSTY FRAGMENT]"
MIN_SECTIONS_FOR_COHESION = 3
# A faithful summary is close to the text it was made from (0.47 to 0.98 on 105 sections of two theses), one the model made up is not
# (0.12 to 0.28). Below this the summary says nothing about the section.
MIN_FAITHFULNESS = 0.35
MAX_CONTENT_CHARS = 1600     # what the summary was made from


def normalize_text(text):
    """Normalize whitespace and non-breaking spaces in text."""

    if not text:
        return ""
    return " ".join(str(text).replace("\xa0", " ").split()).strip()


def get_purpose_text_for_embedding(text):
    """Format the purpose text as an embedding query."""

    text = normalize_text(text)
    return f"search_query: {text}"


def get_summary_text_for_embedding(text):
    """Format a summary text as an embedding document."""

    text = normalize_text(text)
    return f"search_document: {text}"


def summary_faithfulness(model, summary, content):
    """Cosine similarity of a summary and the text of its section: how much of the summary is about that text."""

    embeddings = model.encode(
        [normalize_text(summary), normalize_text(content)[:MAX_CONTENT_CHARS]],
        convert_to_numpy=True,
        normalize_embeddings=True,
    )
    return float(cosine_similarity(embeddings[:1], embeddings[1:]).flatten()[0])


def drop_unfaithful_summaries(model, items, valid_indices):
    """Indices of the summaries that match their section. A summary the model made up (a section about gestures
    summarised as social perception) is marked, logged and left out: it must not make the section look off topic."""

    kept = []
    for idx in valid_indices:
        item = items[idx]
        if not item.get("content"):
            kept.append(idx)
            continue
        item["summary_faithfulness"] = summary_faithfulness(model, item["summary"], item["content"])
        if item["summary_faithfulness"] >= MIN_FAITHFULNESS:
            kept.append(idx)
            continue
        item["has_content"] = False
        item["summary_unfaithful"] = True
        logger.warning("The summary of %r does not match the text of the section (similarity %.2f), the section is not "
                       "rated: %s", item.get("display"), item["summary_faithfulness"], item["summary"])
    return kept


def compute_similarity_for_summaries(purpose, summaries, embedding_model=EMBEDDING_MODEL):
    """Return cosine similarities between purpose and all summary items."""

    purpose = normalize_text(purpose)
    items = []

    for item in summaries or []:
        new_item = dict(item)
        new_item["summary"] = normalize_text(new_item.get("summary") or "")
        items.append(new_item)

    texts = []
    valid_indices = []

    for i, item in enumerate(items):
        summary = item["summary"]
        item["has_content"] = bool(summary) and not summary.startswith(EMPTY_SUMMARY_MARK)
        if item["has_content"]:
            valid_indices.append(i)
            texts.append(get_summary_text_for_embedding(summary))

    if not texts:
        for item in items:
            item["cosine_similarity"] = 0.0
        return {
            "purpose": purpose,
            "items": items,
            "average_similarity": 0.0,
        }

    use_cuda = (N_GPU_LAYERS != 0) and torch.cuda.is_available()
    device = "cuda" if use_cuda else "cpu"

    logger.info("Loading embedding model %s on device %s", embedding_model, device)

    try:
        model = SentenceTransformer(
            resolve_embedding_model(embedding_model),   # the folder we downloaded, no cache symlinks needed
            trust_remote_code=True,
            device=device,
        )

        valid_indices = drop_unfaithful_summaries(model, items, valid_indices)
        texts = [get_summary_text_for_embedding(items[idx]["summary"]) for idx in valid_indices]
        if not texts:
            for item in items:
                item["cosine_similarity"] = 0.0
            return {"purpose": purpose, "items": items, "average_similarity": 0.0}

        text_embeddings = model.encode(
            texts,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )
    except Exception as e:
        logger.exception("Embedding computation failed using model %s", embedding_model)
        raise RuntimeError(f"Embedding computation failed using model {embedding_model}") from e

    scores = np.zeros(len(texts))
    if purpose:
        purpose_embedding = model.encode(
            [get_purpose_text_for_embedding(purpose)],
            convert_to_numpy=True,
            normalize_embeddings=True,
        )
        scores = cosine_similarity(purpose_embedding, text_embeddings).flatten()

    for item in items:
        item["cosine_similarity"] = 0.0

    for idx, score in zip(valid_indices, scores):
        items[idx]["cosine_similarity"] = float(score)

    # how well a section fits the rest of the thesis: it does not depend on the purpose being found correctly
    if len(texts) >= MIN_SECTIONS_FOR_COHESION:
        for position, idx in enumerate(valid_indices):
            others = np.delete(text_embeddings, position, axis=0).mean(axis=0, keepdims=True)
            items[idx]["section_similarity"] = float(cosine_similarity(others, text_embeddings[[position]])[0][0])

    average_similarity = float(scores.mean()) if len(scores) > 0 else 0.0

    return {
        "purpose": purpose,
        "items": items,
        "average_similarity": average_similarity,
    }


def save_similarity_txt(pdf_path, result):
    """Write similarity results to a plain-text report file."""

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_path = OUTPUT_DIR / f"{Path(pdf_path).stem}_similarity.txt"

    lines = []
    lines.append(f"File: {Path(pdf_path).resolve()}")
    lines.append(f"Generated: {datetime.now().isoformat()}")
    lines.append("")
    lines.append("AVERAGE COSINE SIMILARITY")
    lines.append(f"{result.get('average_similarity', 0.0):.6f}")
    lines.append("")
    lines.append("THESIS PURPOSE")
    lines.append(result.get("purpose") or "None")
    lines.append("")
    lines.append("SIMILARITY FOR SUMMARIES")
    lines.append("")

    for item in result.get("items", []):
        lines.append(item.get("display") or "Section")
        lines.append("SUMMARY:")
        lines.append(item.get("summary") or "None")
        lines.append(f"COSINE_SIMILARITY: {item.get('cosine_similarity', 0.0):.6f}")
        lines.append("")
        lines.append("-" * 80)
        lines.append("")

    try:
        output_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    except OSError as e:
        logger.exception("Failed to write similarity report to %s", output_path)
        raise RuntimeError(f"Failed to write similarity report to {output_path}") from e

    logger.info("Similarity report written to %s", output_path)
    return output_path


def main():
    """Run subtitle summarization similarity analysis for a thesis PDF."""

    pdf_path = Path(sys.argv[1]) if len(sys.argv) > 1 else THESIS_PATH
    language = LANGUAGE

    if not pdf_path.exists():
        logger.error("PDF file does not exist: %s", pdf_path)
        logger.info(f"Error: file does not exist: {pdf_path}")
        return

    raw_doc = extractPDF_llm(str(pdf_path.resolve()))

    if raw_doc is None:
        logger.error("extractPDF_llm returned None for %s", pdf_path)
        logger.info("Error: extractPDF_llm returned None.")
        return

    plain_text = get_plain_text(pdf_path)

    subtitles = extract_subtitles_from_pdf(raw_doc)
    purpose = get_purpose(plain_text, LANGUAGE)
    summaries = summarize_subtitles(raw_doc, subtitles, LANGUAGE)

    result = compute_similarity_for_summaries(purpose, summaries)
    output_path = save_similarity_txt(pdf_path, result)

    logger.info(f"Result saved to: {output_path}")


if __name__ == "__main__":
    main()