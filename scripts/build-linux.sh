#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/build-common.sh"
need dpkg-deb
if [[ "${1:-}" == --dry-run ]]; then echo "Linux preflight OK"; exit 0; fi
mkdir -p "$OUT"
bash "$ROOT/packaging/deb/build-deb.sh" "$VERSION" "$OUT"
[[ -s "$OUT/M4Speech_${VERSION}_all.deb" ]]
[[ "$(dpkg-deb -f "$OUT/M4Speech_${VERSION}_all.deb" Version)" == "$VERSION" ]]
