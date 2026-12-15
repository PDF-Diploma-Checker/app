"""Which llama.cpp library the GPU build uses: CUDA (NVIDIA) or Vulkan (AMD, Intel and other cards).

The GPU build carries two copies of llama.cpp's libraries: llama_cpp/lib, built with CUDA, and llama_cpp/lib_vulkan,
built with Vulkan (see tools/add_vulkan_llama.py). One process can load only one of them, and llama-cpp-python loads its
library when llama_cpp is first imported, from the folder in LLAMA_CPP_LIB_PATH when that is set. select() sets it
before that import: CUDA when the NVIDIA driver is installed, Vulkan otherwise. The variable is inherited by the AI
processes the app starts, so they load the same library.

devices() lists the cards the loaded library offloads to, with their memory, through ggml's device API: it works the
same for CUDA and Vulkan, where nvidia-smi only knows NVIDIA cards.
"""

import ctypes
import ctypes.util
import importlib.util
import logging
import os
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

ENV_LIB_PATH = "LLAMA_CPP_LIB_PATH"         # read by llama-cpp-python itself
ENV_CHOICE = "DIPLOMACHECKER_GPU_BACKEND"   # "cuda" or "vulkan": overrides the automatic choice (for testing)
VULKAN_DIR = "lib_vulkan"

_chosen = None


def _package_dir():
    """The folder of the llama_cpp package, found without importing it (importing loads the library)."""
    try:
        spec = importlib.util.find_spec("llama_cpp")
    except (ImportError, ValueError):
        return None
    if spec is None or not spec.submodule_search_locations:
        return None
    return Path(list(spec.submodule_search_locations)[0])


def vulkan_lib_dir():
    """llama_cpp/lib_vulkan when this build has it, else None."""
    package = _package_dir()
    folder = package / VULKAN_DIR if package else None
    return folder if folder and folder.is_dir() else None


def nvidia_driver_present():
    """True when the NVIDIA driver is installed: the library CUDA needs at run time can be found. Cheap, no nvidia-smi."""
    if sys.platform == "win32":
        system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        return (system / "nvcuda.dll").is_file()
    if sys.platform.startswith("linux"):
        if Path("/proc/driver/nvidia/version").is_file():
            return True
    return ctypes.util.find_library("cuda") is not None


def vulkan_loader_present():
    """True when the system has the Vulkan loader (it comes with the graphics driver)."""
    name = "vulkan-1" if sys.platform == "win32" else "libvulkan.so.1"
    try:
        ctypes.CDLL(name)
        return True
    except OSError:
        return ctypes.util.find_library("vulkan") is not None


def choose(has_vulkan_lib, nvidia, vulkan_loader, override=""):
    """'cuda' or 'vulkan' for these facts; a plain function so the rule is easy to test."""
    override = (override or "").strip().lower()
    if not has_vulkan_lib:
        return "cuda"                       # a build without the Vulkan copy (cpu, base, older gpu builds)
    if override in ("cuda", "vulkan"):
        return override
    if nvidia or not vulkan_loader:
        return "cuda"                       # CUDA is faster on NVIDIA; without a Vulkan loader Vulkan cannot work
    return "vulkan"


def select():
    """Point llama-cpp-python at the right library. Call before anything imports llama_cpp; safe to call again."""
    global _chosen
    if _chosen:
        return _chosen
    folder = vulkan_lib_dir()
    current = os.environ.get(ENV_LIB_PATH)
    if current:                             # set by the parent process (or by hand): keep it
        _chosen = "vulkan" if folder and Path(current) == folder else "cuda"
        return _chosen
    has_vulkan = folder is not None
    _chosen = choose(has_vulkan, has_vulkan and nvidia_driver_present(), has_vulkan and vulkan_loader_present(),
                     os.environ.get(ENV_CHOICE, ""))
    if _chosen == "vulkan":
        os.environ[ENV_LIB_PATH] = str(folder)
    if has_vulkan:
        logger.info("llama.cpp backend: %s", _chosen)
    return _chosen


def current():
    """'cuda' or 'vulkan': the library this process uses (or will use)."""
    return select()


# --------------------------------------------------------------------------- devices of the loaded library

def _ggml_libraries():
    """ggml's libraries as loaded by llama_cpp (importing it first). On Windows GetProcAddress does not look into the
    dependencies of llama.dll, so ggml.dll and ggml-base.dll are opened by name; they are the copies already loaded."""
    select()
    import llama_cpp.llama_cpp as bindings
    libs = [bindings._lib]
    folder = Path(getattr(bindings, "_base_path", "") or "")
    names = ("ggml.dll", "ggml-base.dll") if sys.platform == "win32" else ("libggml.so", "libggml-base.so")
    for name in names:
        try:
            libs.append(ctypes.CDLL(str(folder / name)))
        except OSError:
            pass
    return libs


def _function(libs, name, restype, argtypes):
    for lib in libs:
        try:
            fn = getattr(lib, name)
        except AttributeError:
            continue
        fn.restype, fn.argtypes = restype, argtypes
        return fn
    raise AttributeError(name)


def devices():
    """GPUs the loaded llama.cpp can use: [{'name', 'backend', 'vram_gb', 'used_mb'}], biggest first. [] when the
    library has no GPU backend, finds no card, or cannot be asked."""
    try:
        libs = _ggml_libraries()
        count = _function(libs, "ggml_backend_dev_count", ctypes.c_size_t, [])
        get = _function(libs, "ggml_backend_dev_get", ctypes.c_void_p, [ctypes.c_size_t])
        name = _function(libs, "ggml_backend_dev_name", ctypes.c_char_p, [ctypes.c_void_p])
        description = _function(libs, "ggml_backend_dev_description", ctypes.c_char_p, [ctypes.c_void_p])
        memory = _function(libs, "ggml_backend_dev_memory", None,
                           [ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t)])
        found = []
        for index in range(count()):
            dev = get(index)
            dev_name = (name(dev) or b"").decode("utf-8", "replace")
            backend = "vulkan" if dev_name.startswith("Vulkan") else "cuda" if dev_name.startswith("CUDA") else None
            if not backend:
                continue                    # the CPU and helper backends (BLAS...)
            text = (description(dev) or b"").decode("utf-8", "replace").strip()
            if "llvmpipe" in text.lower() or "lavapipe" in text.lower():
                continue                    # Mesa's software Vulkan runs on the processor: not a graphics card
            free, total = ctypes.c_size_t(0), ctypes.c_size_t(0)
            memory(dev, ctypes.byref(free), ctypes.byref(total))
            if not total.value:
                continue
            found.append({
                "name": text or dev_name, "backend": backend,
                "vram_gb": total.value / 1024 ** 3, "used_mb": (total.value - free.value) / 1024 ** 2,
            })
        return sorted(found, key=lambda g: g["vram_gb"], reverse=True)
    except Exception:
        logger.debug("Cannot list the devices of llama.cpp", exc_info=True)
        return []
