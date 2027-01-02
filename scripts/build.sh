#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/build-common.sh"
local_only=0; dry=0
for arg in "$@"; do
 case "$arg" in
  --local|--no-publish) local_only=1;;
  --dry-run) dry=1;;
  --force) :;;
  -h|--help) echo "Usage: bash scripts/build.sh [--local|--no-publish] [--dry-run]"; exit 0;;
  *) echo "Ошибка: неизвестный аргумент: $arg" >&2; exit 2;;
 esac
done
if (( !local_only && !dry )); then
 need gh; need git
 gh auth status >/dev/null
 [[ -z "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ]] || { echo "Commit tracked changes before publishing" >&2; exit 1; }
 ! gh release view "v$VERSION" -R themaltsev/M4Speech >/dev/null 2>&1 || { echo "Release v$VERSION exists; refusing overwrite" >&2; exit 1; }
fi
for platform in windows linux mac; do
 echo "== Building $platform =="
 if ((dry)); then bash "$ROOT/scripts/build-$platform.sh" --dry-run
 else M4SPEECH_BUILD_OUTPUT="$OUT" bash "$ROOT/scripts/build-$platform.sh"; fi
done
if ((dry)); then echo "Preflight OK"; exit 0; fi
cd "$OUT"
assets=(M4SPEECH.exe M4SPEECH-Setup.exe "M4Speech_${VERSION}_all.deb" "M4Speech-${VERSION}-macOS.dmg")
for asset in "${assets[@]}"; do [[ -s "$asset" ]] || { echo "Missing asset: $asset" >&2; exit 1; }; done
sha256sum "${assets[@]}" > SHA256SUMS
sha256sum -c SHA256SUMS
if ((local_only)); then ls -lh "${assets[@]}" SHA256SUMS; echo "Local build: $OUT"; exit 0; fi
gh release create "v$VERSION" "${assets[@]}" SHA256SUMS -R themaltsev/M4Speech --target "$(git -C "$ROOT" rev-parse HEAD)" --title "M4Speech v$VERSION" --generate-notes
