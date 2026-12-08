#!/usr/bin/env bash
# Adds the files of one variant of the terminal version to a release in the download repository, published or draft:
# unlike the files of the window version, they take no part in the updates. Older files of the same variant are
# replaced (also leftovers such as a .003 part of an earlier, bigger build).
# Usage: tools/upload_cli_files.sh <tag> <linux|windows> <cli|cli-cpu|cli-gpu> [folder-with-the-files]
# Needs the GitHub CLI with a token that can write to the download repository (GH_TOKEN).
set -euo pipefail
TAG="${1:?tag}"; PLATFORM="${2:?platform}"; VARIANT="${3:?variant}"; DIR="${4:-.}"
REPO="${DOWNLOAD_REPO:-PDF-Diploma-Checker/diploma-checker-download}"
PREFIX="DiplomaChecker-$PLATFORM-$VARIANT."          # the dot keeps "cli" apart from "cli-cpu" and "cli-gpu"

shopt -s nullglob
files=("$DIR/$PREFIX"*)
[ ${#files[@]} -gt 0 ] || { echo "No $PREFIX* files in $DIR"; exit 1; }
gh release view "$TAG" -R "$REPO" >/dev/null        # the release must exist: this never creates one

gh release view "$TAG" -R "$REPO" --json assets --jq '.assets[].name' | tr -d '\r' | while read -r name; do
  case "$name" in "$PREFIX"*) gh release delete-asset "$TAG" "$name" -R "$REPO" --yes ;; esac
done

for f in "${files[@]}"; do
  echo "uploading $(basename "$f")"
  for attempt in 1 2 3 4; do
    gh release upload "$TAG" "$f" -R "$REPO" --clobber && break
    [ "$attempt" = 4 ] && exit 1
    sleep $((attempt * 20))
  done
done
echo "Uploaded $PLATFORM-$VARIANT to $TAG"
