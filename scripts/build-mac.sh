#!/usr/bin/env bash
set -Eeuo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/build-common.sh"

dry_run=false
force=false
while (($#)); do
  case "$1" in
    --dry-run) dry_run=true ;;
    --force) force=true ;;
    -h|--help) echo "Usage: bash scripts/build-mac.sh [--dry-run] [--force]"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
if [[ "$(uname -s)" == Darwin ]]; then
  for command in hdiutil sips iconutil; do need "$command"; done
else
  for command in mkfs.hfsplus hfsplus dmg python3; do need "$command"; done
  python3 -c 'from PIL import Image; import icnsutil' || {
    echo "Linux DMG fallback requires Pillow and icnsutil in the active Python" >&2
    exit 1
  }
fi
artifact="$OUT/M4Speech-${VERSION}-macOS.dmg"
if [[ "$dry_run" == true ]]; then
  echo "macOS preflight OK: $(uname -s), package=$artifact"
  exit 0
fi
if [[ -e "$artifact" && "$force" != true ]]; then
  echo "Artifact already exists: $artifact (use --force to replace this exact file)" >&2
  exit 1
fi
if [[ -e "$artifact" && ( ! -f "$artifact" || -L "$artifact" ) ]]; then
  echo "Refusing to replace non-regular artifact path: $artifact" >&2
  exit 1
fi
stage="$(mktemp -d "${TMPDIR:-/tmp}/m4speech-macos.XXXXXX")"
trap 'rm -rf "$stage"' EXIT
bash "$ROOT/packaging/macos/build-dmg.sh" "$VERSION" "$stage"
source_artifact="$stage/M4Speech-${VERSION}-macOS.dmg"
[[ -s "$source_artifact" ]] || { echo "DMG builder did not create $source_artifact" >&2; exit 1; }
python3 - "$source_artifact" <<'PY'
from pathlib import Path
import sys
path = Path(sys.argv[1])
with path.open('rb') as image:
    image.seek(-512, 2)
    footer = image.read(512)
if len(footer) != 512 or b'koly' not in footer:
    raise SystemExit(f'not a genuine Apple UDIF/DMG image: {path}')
print(f'Genuine Apple UDIF/DMG verified: {path.stat().st_size} bytes')
PY
if [[ "$(uname -s)" == Darwin ]]; then hdiutil verify "$source_artifact"; fi
mkdir -p "$OUT"
install -m 0644 "$source_artifact" "$artifact"
echo "macOS DMG built and verified: $artifact"
