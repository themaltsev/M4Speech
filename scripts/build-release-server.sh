#!/usr/bin/env bash
set -euo pipefail
repo="$(git -C "$(dirname -- "${BASH_SOURCE[0]}")/.." rev-parse --show-toplevel)"
cat <<'NOTICE'
build-release-server.sh is a compatibility wrapper. All platform build work now
runs in the manual GitHub Actions workflow on native Windows, Ubuntu, and macOS
runners; local Wine and direct-to-release uploads are no longer used.
NOTICE
exec bash "$repo/scripts/build.sh" "$@"
