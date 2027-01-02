#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
VERSION="${M4SPEECH_VERSION:-$(python3 - "$ROOT/updates.py" <<'PY'
import ast, sys
from pathlib import Path
path = Path(sys.argv[1])
tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
values = [node.value.value for node in tree.body
          if isinstance(node, ast.Assign)
          and any(isinstance(target, ast.Name) and target.id == 'CURRENT_VERSION' for target in node.targets)
          and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)]
if len(values) != 1:
    raise SystemExit('CURRENT_VERSION assignment is missing or ambiguous')
print(values[0])
PY
)}"
[[ "$VERSION" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || {
  echo "Ошибка: версия должна иметь формат X.Y.Z, получено: $VERSION" >&2
  exit 2
}
OUT="${M4SPEECH_OUTPUT_DIR:-${M4SPEECH_BUILD_OUTPUT:-$ROOT/dist/release/v$VERSION}}"
[[ "$OUT" = /* ]] || OUT="$ROOT/$OUT"
need() { command -v "$1" >/dev/null || { echo "Missing executable: $1" >&2; exit 1; }; }
