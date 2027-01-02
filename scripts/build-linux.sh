#!/usr/bin/env bash
set -Eeuo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/build-common.sh"

dry_run=false
force=false
while (($#)); do
  case "$1" in
    --dry-run) dry_run=true ;;
    --force) force=true ;;
    -h|--help) echo "Usage: bash scripts/build-linux.sh [--dry-run] [--force]"; exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

need dpkg-deb
need python3
[[ "$(uname -s)" == Linux ]] || { echo "Linux package builder requires Linux" >&2; exit 1; }
[[ "$(dpkg --print-architecture)" == amd64 ]] || { echo "Linux DEB builder requires amd64" >&2; exit 1; }
artifact="$OUT/M4Speech_${VERSION}_all.deb"
if [[ "$dry_run" == true ]]; then
  echo "Linux preflight OK: Python $(python3 --version 2>&1), dpkg-deb $(dpkg-deb --version | head -1), package=$artifact"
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
stage="$(mktemp -d "${TMPDIR:-/tmp}/m4speech-linux.XXXXXX")"
trap 'rm -rf "$stage"' EXIT
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" SDL_AUDIODRIVER=dummy
export PYTHONDONTWRITEBYTECODE=1
for test_file in tests/check_linux_updates.py tests/check_linux_orb.py tests/check_linux_extension_lifecycle.py tests/check_release_build_tools.py; do
  python3 "$ROOT/$test_file"
done
bash -n "$ROOT/install-linux.sh" "$ROOT"/packaging/deb/*.sh
bash "$ROOT/packaging/deb/build-deb.sh" "$VERSION" "$stage"
source_artifact="$stage/M4Speech_${VERSION}_all.deb"
[[ -s "$source_artifact" ]] || { echo "DEB build did not create $source_artifact" >&2; exit 1; }
[[ "$(dpkg-deb -f "$source_artifact" Package)" == m4speech ]]
[[ "$(dpkg-deb -f "$source_artifact" Version)" == "$VERSION" ]]
[[ "$(dpkg-deb -f "$source_artifact" Architecture)" == all ]]
contents="$stage/deb-contents.txt"
dpkg-deb --contents "$source_artifact" > "$contents"
for required in "/usr/lib/m4speech/VERSION" "/usr/lib/m4speech/source/updates.py" "/usr/lib/m4speech/launch" "/usr/share/applications/selected-text-speech.desktop"; do
  grep -Fq "$required" "$contents" || { echo "DEB missing required payload: $required" >&2; exit 1; }
done
dpkg-deb --extract "$source_artifact" "$stage/extracted"
[[ "$(cat "$stage/extracted/usr/lib/m4speech/VERSION")" == "$VERSION" ]]
python3 "$ROOT/scripts/set_version.py" --check "$stage/extracted/usr/lib/m4speech/source/updates.py" "$VERSION"
dpkg-deb --fsys-tarfile "$source_artifact" | tar -tf - >/dev/null
mkdir -p "$OUT"
install -m 0644 "$source_artifact" "$artifact"
echo "Linux DEB built and verified: $artifact"
