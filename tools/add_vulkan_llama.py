"""Add the Vulkan copy of llama.cpp's libraries to the llama_cpp package of a gpu build environment.

The gpu variant has llama-cpp-python built with CUDA (llama_cpp/lib). This builds the same version of llama-cpp-python
once more with Vulkan, for AMD, Intel and other cards, and puts its libraries next to the CUDA ones, into
llama_cpp/lib_vulkan. The app picks one of the two when it starts (src/common/gpu_backend.py).

Needs the Vulkan SDK: glslc on PATH (or VULKAN_SDK set) and the Vulkan headers and loader.

Usage: <python of the build environment> tools/add_vulkan_llama.py ["extra CMake arguments"]
"""

import os
import shutil
import subprocess
import sys
import tempfile
from importlib import metadata
from pathlib import Path

VULKAN_DIR = "lib_vulkan"


def package_dir():
    import importlib.util
    spec = importlib.util.find_spec("llama_cpp")
    if spec is None or not spec.submodule_search_locations:
        sys.exit("llama_cpp is not installed in this environment")
    return Path(list(spec.submodule_search_locations)[0])


def vulkan_library(folder):
    names = ("ggml-vulkan.dll",) if sys.platform == "win32" else ("libggml-vulkan.so",)
    return next((folder / name for name in names if (folder / name).is_file()), None)


def main(argv):
    extra = argv[1] if len(argv) > 1 else ""
    version = metadata.version("llama-cpp-python")
    target = package_dir() / VULKAN_DIR
    uv = shutil.which("uv")
    with tempfile.TemporaryDirectory(prefix="llama-vulkan-") as tmp:
        env = dict(os.environ, CMAKE_ARGS=f"-DGGML_VULKAN=on {extra}".strip(), FORCE_CMAKE="1")
        spec = f"llama-cpp-python=={version}"
        if uv:
            cmd = [uv, "pip", "install", "--python", sys.executable, "--target", tmp, "--no-deps", "--no-cache",
                   "--no-binary", "llama-cpp-python", spec]
        else:
            cmd = [sys.executable, "-m", "pip", "install", "--target", tmp, "--no-deps", "--no-cache-dir",
                   "--no-binary", "llama-cpp-python", spec]
        print("Building", spec, "with", env["CMAKE_ARGS"], flush=True)
        subprocess.run(cmd, env=env, check=True)
        built = Path(tmp) / "llama_cpp" / "lib"
        if not vulkan_library(built):
            sys.exit(f"The Vulkan build of llama.cpp has no ggml-vulkan library in {built}")
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(built, target)
    print(f"Vulkan libraries of llama.cpp {version}: {target} ({', '.join(sorted(p.name for p in target.iterdir()))})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
