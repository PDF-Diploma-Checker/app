"""The one place that creates llama.cpp models.

make_llama() is a drop-in replacement for `Llama(...)` that adds two things the analysis needs:

* it can be cancelled: while the model generates, a cancellation request (common.run_control) makes it emit the
  end-of-text token, so a running generation stops within a token or two instead of after minutes;
* it tells the user and the log WHERE the model runs (GPU or CPU, how much video memory it took, or why it fell
  back to the processor).
"""

import logging
import os
import sys
import time

import numpy as np
from llama_cpp import Llama, LogitsProcessorList

from analysis.modules.llm import config
from common import eta, gpu_check, run_control
from common.i18n import t

logger = logging.getLogger(__name__)

_BIG_MODEL_BYTES = 1_000_000_000      # smaller files (projectors...) are not worth a status line
_VRAM_TAKEN_MB = 300                  # at least this much new video memory means the model really sits on the GPU


# llama_decode() return codes (llama.h) and what they mean for the user
_DECODE_CODES = {
    1: "brak miejsca w pamięci kontekstu modelu (KV cache) - tekst jest za długi dla ustawionego n_ctx",
    2: "generowanie przerwane",
    -1: "nieprawidłowe dane wejściowe dla modelu",
    -2: "błąd przydziału pamięci (VRAM/RAM)",
    -3: "błąd obliczeń na urządzeniu (GPU/CPU)",
}


class LlamaRunError(RuntimeError):
    """llama.cpp reported an error while generating (one that it did not turn into an abort)."""

    @classmethod
    def from_error(cls, error, llm):
        text = str(error)
        code = None
        if "llama_decode returned" in text:
            try:
                code = int(text.rsplit(" ", 1)[-1])
            except ValueError:
                pass
        meaning = _DECODE_CODES.get(code, "")
        layers = getattr(getattr(llm, "model_params", None), "n_gpu_layers", None)
        hint = ""
        if code in (-2, -3) and layers:
            hint = (f" Model ma {layers} warstw na karcie graficznej: zmniejsz ich liczbę w ustawieniach "
                    "(Sprawdź system i ustaw CPU/GPU) albo przełącz obliczenia na procesor.")
        logger.error("llama.cpp failed while generating: %s (%s), GPU layers: %s", text, meaning or "?", layers)
        message = f"llama.cpp: {text}" + (f" - {meaning}." if meaning else ".") + hint
        return cls(message)


class _CancellableLlama(Llama):
    """A Llama whose completions stop when the analysis is cancelled. Both ways of asking the model go through here:
    chat completions, and plain `llm(prompt)` calls such as the section summaries."""

    def create_chat_completion(self, *args, **kwargs):
        return self._cancellable(super().create_chat_completion, args, kwargs)

    def create_completion(self, *args, **kwargs):
        return self._cancellable(super().create_completion, args, kwargs)

    def _cancellable(self, generate, args, kwargs):
        run_control.check_cancelled()
        processors = kwargs.get("logits_processor")
        processors = LogitsProcessorList(list(processors) if processors else [])
        if self._cancel_processor not in processors:    # a chat completion ends up in create_completion too
            processors.append(self._cancel_processor)
        kwargs["logits_processor"] = processors
        try:
            result = generate(*args, **kwargs)
        except LlamaRunError:
            raise                           # already explained by the inner call (chat -> completion)
        except RuntimeError as error:
            raise LlamaRunError.from_error(error, self) from error
        run_control.check_cancelled()       # a cancelled generation returns a cut-off answer: do not use it
        return result

    def _cancel_processor(self, input_ids, scores):
        """Called for every generated token. Once cancelled, only the end-of-text token stays possible."""
        if run_control.is_cancelled():
            scores[:] = -np.inf
            scores[self.token_eos()] = 1.0e4
        return scores


def device_description(n_gpu_layers, vram_used_mb=None):
    """(on_gpu, text) for the status line, e.g. (True, 'GPU (NVIDIA GeForce RTX 3060), 25 layers, 4.8 GB VRAM')."""
    if not n_gpu_layers:
        return False, t("progress.device_cpu")
    if not gpu_check.llama_gpu_support():
        return False, t("progress.device_cpu_no_gpu_build")
    gpus = gpu_check.nvidia_gpus()
    name = gpus[0]["name"] if gpus else "GPU"
    layers = t("progress.layers_all") if n_gpu_layers < 0 else t("progress.layers_n", n=n_gpu_layers)
    if vram_used_mb is not None and vram_used_mb < _VRAM_TAKEN_MB:
        return False, t("progress.device_not_taken", name=name, mb=f"{vram_used_mb:.0f}")
    memory = f", {vram_used_mb / 1024:.1f} GB VRAM" if vram_used_mb else ""
    return True, t("progress.device_gpu", name=name, layers=layers, memory=memory)


def _purpose_name(purpose):
    """The model's purpose in the UI language: callers pass a key of "progress.model" ("summaries"...)."""
    key = f"progress.model.{purpose}"
    name = t(key)
    return purpose if name == key else name


def _free_gpu_memory():
    import gc

    gc.collect()
    torch = sys.modules.get("torch")
    try:
        if torch is not None and torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def _create_with_fallback(purpose, kwargs):
    """Create the model; when it does not fit into the video memory retry with fewer layers on the GPU.

    Returns (model, layers actually used). A card with little memory (4 GB) cannot hold the model plus its context:
    llama.cpp then fails with "Failed to load model" or "Failed to create llama_context". Better a slower analysis
    with some layers on the processor than no analysis at all.
    """
    layers = kwargs.get("n_gpu_layers", 0)
    while True:
        try:
            return _CancellableLlama(**dict(kwargs, n_gpu_layers=layers)), layers
        except (ValueError, RuntimeError, MemoryError) as error:
            if not layers:
                raise                                   # already on the processor: a real problem
            run_control.check_cancelled()
            lower = layers // 2 if layers > 1 else 0
            if layers < 0:
                lower = 24                              # "all layers" did not fit: start from a number
            logger.warning("%s: the model does not fit with n_gpu_layers=%s (%s); retrying with %s",
                           purpose, layers, error, lower)
            run_control.notify(t("progress.model_retry", purpose=_purpose_name(purpose), lower=lower))
            _free_gpu_memory()
            layers = lower


def make_llama(purpose="model", **kwargs):
    """Create a cancellable Llama and report on which device it runs. `purpose` is a key of "progress.model" (also used in the log)."""
    run_control.check_cancelled()
    if "n_gpu_layers" not in kwargs:
        kwargs["n_gpu_layers"] = config.N_GPU_LAYERS
    layers = kwargs["n_gpu_layers"]

    watch_memory = bool(layers)
    before = gpu_check.gpu_memory_used_mb() if watch_memory else None
    started = time.monotonic()

    llm, layers = _create_with_fallback(purpose, kwargs)
    kwargs["n_gpu_layers"] = layers

    seconds = time.monotonic() - started
    after = gpu_check.gpu_memory_used_mb() if watch_memory else None
    taken = (after - before) if (before is not None and after is not None) else None
    on_gpu, where = device_description(layers, taken)

    model = os.path.basename(str(kwargs.get("model_path", "")))
    logger.info("%s: model %s loaded in %.0f s, runs on: %s", purpose, model, seconds, where)
    try:
        size = os.path.getsize(str(kwargs.get("model_path")))
    except OSError:
        size = 0
    big = size >= _BIG_MODEL_BYTES
    if big:
        eta.record_model_load(size, seconds)       # real load speed of this computer, for the time estimate
        run_control.notify(t("progress.model_runs_on", purpose=_purpose_name(purpose), where=where))
    if layers and not on_gpu:
        logger.warning("%s: GPU was requested (n_gpu_layers=%s) but the model runs on the CPU", purpose, layers)
    run_control.check_cancelled()
    return llm