#!/usr/bin/env bash
# Builds a Linux release variant in Docker, the same way the "Build Linux release" workflow does.
# Usage: tools/docker_build_linux.sh base|cpu|gpu [release-tag]      -> release files in release_files/
#        tools/docker_build_linux.sh cli|cli-cpu|cli-gpu              -> the terminal version, DiplomaChecker-linux-<variant>.tar.gz
# The gpu variants compile llama.cpp with CUDA inside the image: no GPU and no CUDA toolkit are needed on this computer.
# Uses docker, or podman when there is no docker (DOCKER=... chooses).
set -euo pipefail
cd "$(dirname "$0")/.."
VARIANT="${1:?usage: tools/docker_build_linux.sh base|cpu|gpu|cli|cli-cpu|cli-gpu [release-tag]}"
TAG="${2:-}"
case "$VARIANT" in
  base|cpu|cli|cli-cpu) BASE_IMAGE=ubuntu:22.04 ;;
  gpu|cli-gpu) BASE_IMAGE=nvidia/cuda:12.8.1-devel-ubuntu22.04 ;;
  *) echo "variant must be base, cpu, gpu, cli, cli-cpu or cli-gpu"; exit 1 ;;
esac
DOCKER="${DOCKER:-$(command -v docker || command -v podman || echo docker)}"
USER_ARGS=(--user "$(id -u):$(id -g)")
# rootless podman: keep-id maps the user of this computer into the container, so the files it writes stay ours
[ "$(basename "$DOCKER")" = "podman" ] && USER_ARGS=(--userns=keep-id "${USER_ARGS[@]}")
IMAGE="diplomachecker-build-${VARIANT#cli-}"     # the terminal version builds in the image of its variant
[ "$VARIANT" = "cli" ] && IMAGE="diplomachecker-build-base"
"$DOCKER" build -f docker/linux-build.Dockerfile --build-arg "BASE_IMAGE=$BASE_IMAGE" -t "$IMAGE" docker
mkdir -p release_files .docker-home
"$DOCKER" run --rm "${USER_ARGS[@]}" -e HOME=/tmp/home \
  -v "$PWD":/src -v "$PWD/.docker-home":/tmp/home \
  "$IMAGE" "$VARIANT" $TAG
