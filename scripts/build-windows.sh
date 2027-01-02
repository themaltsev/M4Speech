#!/usr/bin/env bash
set -euo pipefail
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
repo="$(git -C "$script_dir/.." rev-parse --show-toplevel)"
dry_run=false
force=false
requested_version="${M4SPEECH_VERSION:-}"
while (($#)); do
  case "$1" in
    --dry-run) dry_run=true ;;
    --force) force=true ;;
    --v)
      (($# >= 2)) || { echo "--v requires X.Y.Z" >&2; exit 2; }
      requested_version="$2"; shift ;;
    --v=*) requested_version="${1#--v=}" ;;
    -h|--help)
      echo "Usage: bash scripts/build-windows.sh [--dry-run] [--force] [--v X.Y.Z]"
      echo "Actual Windows EXE/Setup builds run natively on windows-latest; Linux/Wine builds are disabled."
      exit 0 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
if [[ -z "$requested_version" ]]; then
  requested_version="$(python3 - "$repo/updates.py" <<'PY'
import ast, sys
from pathlib import Path
path = Path(sys.argv[1])
tree = ast.parse(path.read_text(encoding='utf-8'))
values = [node.value.value for node in tree.body
          if isinstance(node, ast.Assign)
          and any(isinstance(target, ast.Name) and target.id == 'CURRENT_VERSION' for target in node.targets)
          and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)]
if len(values) != 1: raise SystemExit('CURRENT_VERSION assignment is missing or ambiguous')
print(values[0])
PY
)"
fi
[[ "$requested_version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || {
  echo "Version must use X.Y.Z: $requested_version" >&2; exit 2;
}
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) ;;
  *)
    if [[ "$dry_run" == true ]]; then
      echo "Windows preflight: native Windows GitHub runner will build EXE/Setup; no Wine invocation or local files changed."
      exit 0
    fi
    echo "Windows EXE/Setup builds are native-only. From Ubuntu use: bash scripts/build.sh --no-publish --v $requested_version" >&2
    exit 2
    ;;
esac
if command -v pwsh >/dev/null 2>&1; then powershell_bin="$(command -v pwsh)"
elif command -v powershell.exe >/dev/null 2>&1; then powershell_bin="$(command -v powershell.exe)"
else echo "PowerShell 7 or Windows PowerShell is required" >&2; exit 1
fi
ps1="$script_dir/build-windows.ps1"
if command -v cygpath >/dev/null 2>&1; then ps1="$(cygpath -aw "$ps1")"; fi
args=(-NoLogo -NoProfile -File "$ps1" -Version "$requested_version")
[[ "$force" != true ]] || args+=(-Force)
[[ "$dry_run" != true ]] || args+=(-DryRun)
exec "$powershell_bin" "${args[@]}"
