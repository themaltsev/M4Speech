#!/usr/bin/env bash
set -euo pipefail
repo="$(git -C "$(dirname -- "${BASH_SOURCE[0]}")/.." rev-parse --show-toplevel)"
args=()
for arg in "$@"; do
  case "$arg" in
    --yes)
      echo "--yes is obsolete: builds no longer create tags; use --publish only when a public Release is intended." >&2
      ;;
    *) args+=("$arg") ;;
  esac
done
cat <<'NOTICE'
release-from-ubuntu.sh is a compatibility wrapper around scripts/build.sh.
The workflow builds on native GitHub-hosted platform runners and waits for checks.
Publishing is disabled unless --publish is explicitly supplied.
NOTICE
exec bash "$repo/scripts/build.sh" "${args[@]}"
