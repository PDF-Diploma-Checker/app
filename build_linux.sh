#!/usr/bin/env bash
# Usage: ./build_linux.sh [base|cpu|gpu|cli|cli-cpu|cli-gpu|all]
#   base - no AI libraries (rule-based analysis only)
#   cli, cli-cpu, cli-gpu - the terminal version (DiplomaChecker-cli.spec, without Qt) with the libraries of
#          base, cpu or gpu; built in the same environment as that variant (cli-gpu needs nvcc too)
#   cpu  - base + torch (CPU wheels), llama-cpp-python, sentence-transformers
#   gpu  - same as cpu, but torch with CUDA and llama-cpp-python built with CUDA
#          (needs the CUDA Toolkit: `nvcc` must be on PATH; the archive is several GB)
#   all  - base, cpu and gpu, one after another
#
# Use a ready environment instead of building a new one (no uv sync, nothing is compiled):
#   PYTHON_BIN=/path/to/.venv/bin/python ./build_linux.sh gpu
# The environment must already match the variant (e.g. torch with CUDA and a CUDA build of
# llama-cpp-python for gpu). Works with a single variant only, not with "all".
#
# Every variant gets its own environment (.venv-build-<variant>) and its own output folder
# (dist/<variant>), so the variants never mix and your development .venv is left alone.
set -euo pipefail
cd "$(dirname "$0")"

VARIANT="${1:-base}"
case "$VARIANT" in
  base|cpu|gpu|cli|cli-cpu|cli-gpu|all) ;;
  *) echo "Usage: ./build_linux.sh [base|cpu|gpu|cli|cli-cpu|cli-gpu|all]"; exit 1 ;;
esac

HAVE_UV=0
if command -v uv >/dev/null 2>&1 && [ -f uv.lock ]; then
  HAVE_UV=1
fi
if [ "$VARIANT" = "all" ] && [ "$HAVE_UV" = "0" ]; then
  echo "'all' needs uv and uv.lock (one environment per variant). Build the variants separately instead."
  exit 1
fi
if [ -n "${PYTHON_BIN:-}" ]; then
  if [ "$VARIANT" = "all" ]; then
    echo "PYTHON_BIN dziala tylko z jednym wariantem (base, cpu, gpu, cli, cli-cpu albo cli-gpu), nie z 'all'."
    exit 1
  fi
  if [ ! -x "$PYTHON_BIN" ]; then
    echo "PYTHON_BIN nie wskazuje na wykonywalny plik: $PYTHON_BIN"
    exit 1
  fi
elif { [ "$VARIANT" = "gpu" ] || [ "$VARIANT" = "cli-gpu" ] || [ "$VARIANT" = "all" ]; } && ! command -v nvcc >/dev/null 2>&1; then
  echo "Wariant gpu wymaga CUDA Toolkit (brak 'nvcc' w PATH): llama-cpp-python jest kompilowany z CUDA."
  echo "Zainstaluj toolkit albo zbuduj tylko base/cpu."
  exit 1
fi

build_one() {
  local variant="$1"
  # the terminal version has the libraries of base, cpu or gpu (Qt is left out by its spec) and builds in the
  # environment of that variant: below, "$env_variant" decides the libraries, "$variant" only the names of the results
  local env_variant="$variant" spec="DiplomaChecker.spec" app="DiplomaChecker"
  case "$variant" in
    cli) env_variant="base" ;;
    cli-*) env_variant="${variant#cli-}" ;;
  esac
  case "$variant" in
    cli*) spec="DiplomaChecker-cli.spec" app="DiplomaChecker-cli" ;;
  esac
  local extra=()
  local build_env=()
  # GGML_NATIVE=OFF + a fixed instruction set: by default llama.cpp is compiled for the CPU of the build machine
  # (AVX-512 on many of them), and loading a model then dies on a user's CPU without it (illegal instruction).
  local cpu_flags="-DGGML_NATIVE=OFF -DGGML_AVX=ON -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON"
  case "$env_variant" in
    cpu) extra=(--extra cpu); build_env=(CMAKE_ARGS="$cpu_flags") ;;
    gpu) extra=(--extra gpu); build_env=(CMAKE_ARGS="-DGGML_CUDA=on $cpu_flags") ;;
  esac

  echo
  echo "=== Wariant: $variant ==="

  local py
  if [ -n "${PYTHON_BIN:-}" ]; then
    py="$PYTHON_BIN"
    echo "Uzywam gotowego srodowiska: $py (bez uv sync, nic nie jest kompilowane)"
    echo "Musi odpowiadac wariantowi '$env_variant'; sprawdzenie dla gpu ponizej."
    if command -v uv >/dev/null 2>&1; then
      uv pip install --python "$py" pyinstaller
    else
      "$py" -m pip install pyinstaller
    fi
  elif [ "$HAVE_UV" = "1" ]; then
    local venv=".venv-build-$env_variant"
    unset VIRTUAL_ENV            # an activated dev venv must not leak into the build
    export UV_PROJECT_ENVIRONMENT="$venv"
    # llama-cpp-python is compiled from source and uv's wheel cache does not know about CMAKE_ARGS:
    # drop a cached build, otherwise a CUDA-less wheel could be reused for gpu (or the other way round).
    if [ ! -d "$venv" ] && { [ "$env_variant" = "cpu" ] || [ "$env_variant" = "gpu" ]; }; then
      uv cache clean llama-cpp-python || true
    fi
    # "uv sync" is exact: packages that are not part of this variant (e.g. CUDA torch) are removed.
    env ${build_env[@]+"${build_env[@]}"} uv sync --frozen --no-dev ${extra[@]+"${extra[@]}"}
    uv pip install --python "$venv/bin/python" pyinstaller
    py="$venv/bin/python"
  else
    # No uv: builds with whatever is installed in the current Python environment.
    python -m pip install pyinstaller
    py="python"
  fi

  if [ "$env_variant" = "gpu" ]; then
    "$py" -c "import sys, llama_cpp; sys.exit(0 if llama_cpp.llama_supports_gpu_offload() else 1)" || {
      echo "llama-cpp-python w tym srodowisku jest zbudowany BEZ CUDA."
      echo "Usun .venv-build-gpu, wykonaj 'uv cache clean llama-cpp-python' i uruchom ponownie."
      exit 1
    }
  fi

  if [ "$env_variant" = "gpu" ] && [ -n "${PYTHON_BIN:-}" ]; then
    "$py" -c "import sys, torch; sys.exit(0 if torch.version.cuda else 1)" || {
      echo "torch w tym srodowisku jest bez CUDA (wariant gpu wymaga wersji z CUDA)."
      exit 1
    }
  fi

  if [ "$env_variant" = "gpu" ]; then
    # the same llama.cpp once more with Vulkan, for AMD, Intel and other cards (needs the Vulkan SDK: glslc)
    if command -v glslc >/dev/null 2>&1; then
      "$py" tools/add_vulkan_llama.py "$cpu_flags"
    elif [ -n "${REQUIRE_VULKAN:-}" ]; then
      echo "Brak glslc (Vulkan SDK): wariant gpu nie bedzie dzialal na kartach AMD i Intel."; exit 1
    else
      echo "UWAGA: brak glslc (Vulkan SDK) - build bez obslugi kart AMD i Intel (tylko NVIDIA)."
    fi
  fi

  "$py" tools/check_imports.py
  "$py" -m PyInstaller --noconfirm --distpath "dist/$variant" --workpath "build/$variant" "$spec"

  rm -f smoke_test.log
  QT_QPA_PLATFORM=offscreen "./dist/$variant/$app/$app" --smoke-test || { cat smoke_test.log 2>/dev/null || true; exit 1; }
  cat smoke_test.log 2>/dev/null || true
  echo

  local archive="DiplomaChecker-linux-$variant.tar.gz"
  tar -czf "$archive" -C "dist/$variant" "$app"
  echo "Gotowe: $archive ($(du -h "$archive" | cut -f1), folder: $(du -sh "dist/$variant/$app" | cut -f1))"
}

if [ "$VARIANT" = "all" ]; then
  build_one base
  build_one cpu
  build_one gpu
else
  build_one "$VARIANT"
fi