#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/build-common.sh"
if [[ "$(uname -s)" == Linux ]]; then
 for cmd in mkfs.hfsplus hfsplus dmg python3; do need "$cmd"; done
 python3 -c 'from PIL import Image' || { echo "Install python3-pil" >&2; exit 1; }
 python3 -c 'import icnsutil' || { echo "Install icnsutil into system Python" >&2; exit 1; }
else
 for cmd in hdiutil sips iconutil; do need "$cmd"; done
fi
if [[ "${1:-}" == --dry-run ]]; then echo "macOS preflight OK"; exit 0; fi
mkdir -p "$OUT"
bash "$ROOT/packaging/macos/build-dmg.sh" "$VERSION" "$OUT"
[[ -s "$OUT/M4Speech-${VERSION}-macOS.dmg" ]]
