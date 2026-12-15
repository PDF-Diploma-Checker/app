#!/usr/bin/env bash
# Runs inside the image of docker/linux-build.Dockerfile with the repository mounted at /src.
# Usage: build_in_container.sh base|cpu|gpu [release-tag]      -> release files in /src/release_files
#        build_in_container.sh cli|cli-cpu|cli-gpu             -> the terminal version, /src/DiplomaChecker-linux-<variant>.tar.gz
set -euo pipefail
VARIANT="${1:?usage: build_in_container.sh base|cpu|gpu|cli|cli-cpu|cli-gpu [release-tag]}"
TAG="${2:-}"
cd /src
# the terminal version builds in the environment of base, cpu or gpu (see build_linux.sh)
ENV_VARIANT="$VARIANT" APP="DiplomaChecker"
case "$VARIANT" in
  cli) ENV_VARIANT="base" APP="DiplomaChecker-cli" ;;
  cli-*) ENV_VARIANT="${VARIANT#cli-}" APP="DiplomaChecker-cli" ;;
esac

SCRIPT=./build_linux.sh
if [ "$ENV_VARIANT" = "gpu" ]; then
  # build_linux.sh refuses a gpu build whose llama.cpp "cannot offload to a GPU", but a build machine has no GPU and
  # the answer is then always "no". Use a copy that skips that one check when there is no nvidia-smi; the check of
  # the CUDA architectures below (and the smoke test) still fail a build without working CUDA code.
  SCRIPT=./.build_linux_ci.sh
  python3 - <<'PY'
from pathlib import Path
src = Path("build_linux.sh").read_text(encoding="utf-8")
old = "sys.exit(0 if llama_cpp.llama_supports_gpu_offload() else 1)"
new = "import shutil; sys.exit(0 if (llama_cpp.llama_supports_gpu_offload() or not shutil.which('nvidia-smi')) else 1)"
assert old in src, "build_linux.sh changed: update docker/build_in_container.sh"
Path(".build_linux_ci.sh").write_text(src.replace(old, new), encoding="utf-8")
PY
  chmod +x "$SCRIPT"
  trap 'rm -f .build_linux_ci.sh' EXIT
  export LD_LIBRARY_PATH="/usr/local/cuda/lib64/stubs${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"   # see the Dockerfile
  export REQUIRE_VULKAN=1     # the release gpu build must work on AMD and Intel cards too
fi

"$SCRIPT" "$VARIANT"

PY=".venv-build-$ENV_VARIANT/bin/python"
if [ "$ENV_VARIANT" = "gpu" ]; then
  LIB="$("$PY" -c 'import llama_cpp, os; print(os.path.join(os.path.dirname(llama_cpp.__file__), "lib"))')"
  "$PY" tools/check_cuda_archs.py "$LIB/libggml-cuda.so"
  # the Vulkan copy for AMD, Intel and other cards (build_linux.sh adds it before PyInstaller)
  find "dist/$VARIANT" -path '*llama_cpp/lib_vulkan/libggml-vulkan.so' | grep -q . \
    || { echo "The gpu build has no Vulkan copy of llama.cpp (llama_cpp/lib_vulkan)."; exit 1; }
fi
if find "dist/$VARIANT" -name 'libvulkan.so*' | grep -q .; then
  echo "The build contains libvulkan.so (the SDK's loader): the loader of the user's graphics driver must be used."; exit 1
fi

if find "dist/$VARIANT" -name 'libcuda.so*' | grep -q .; then
  echo "The build contains libcuda.so (the stub): it would hide the driver on the user's computer."; exit 1
fi

if [ "$APP" = "DiplomaChecker-cli" ]; then
  # the terminal version is not part of the releases yet: its archive from build_linux.sh is the result
  echo "Built: DiplomaChecker-linux-$VARIANT.tar.gz"
  exit 0
fi

rm -f "DiplomaChecker-linux-$VARIANT.tar.gz"      # prepare_release_assets packs the build itself
rm -rf release_files
TAG_ARGS=()
[ -n "$TAG" ] && TAG_ARGS=(--tag "$TAG")
"$PY" tools/prepare_release_assets.py "dist/$VARIANT/DiplomaChecker" --platform linux --variant "$VARIANT" \
  --out release_files ${TAG_ARGS[@]+"${TAG_ARGS[@]}"}
# which modules the build holds: the next release is planned from it (patch or full build)
"$PY" tools/list_bundled_modules.py "dist/$VARIANT/DiplomaChecker" --platform linux --variant "$VARIANT" --out release_files
