#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
VERSION="$(python3 - "$ROOT/updates.py" <<'PY'
import ast,sys
tree=ast.parse(open(sys.argv[1],encoding='utf-8').read())
for n in tree.body:
 if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='CURRENT_VERSION' for t in n.targets):
  print(ast.literal_eval(n.value));break
else: raise SystemExit('CURRENT_VERSION not found')
PY
)"
OUT="${M4SPEECH_BUILD_OUTPUT:-$ROOT/dist/release/v$VERSION}"
need(){ command -v "$1" >/dev/null || { echo "Missing executable: $1" >&2; exit 1; }; }
