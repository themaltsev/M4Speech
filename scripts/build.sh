#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
local_only=0; dry=0; force=0; requested_version=""
while (($#)); do
 case "$1" in
  --local|--no-publish) local_only=1;;
  --dry-run) dry=1;;
  --force) force=1;;
  --v)
   (($# >= 2)) || { echo "Ошибка: --v требует версию X.Y.Z" >&2; exit 2; }
   requested_version="$2"; shift;;
  --v=*) requested_version="${1#--v=}";;
  -h|--help)
   echo "Usage: bash scripts/build.sh [--local|--no-publish] [--dry-run] [--force] [--v X.Y.Z]"
   echo "Every real build increments PATCH unless --v specifies a version. Dry-run never changes version."
   exit 0;;
  *) echo "Ошибка: неизвестный аргумент: $1" >&2; exit 2;;
 esac
 shift
done
if [[ -n "$requested_version" && ! "$requested_version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; then
 echo "Ошибка: --v ожидает X.Y.Z (например 2.0.5)" >&2; exit 2
fi
if (( !local_only && !dry )); then
 command -v gh >/dev/null || { echo "Missing executable: gh" >&2; exit 1; }
 command -v git >/dev/null || { echo "Missing executable: git" >&2; exit 1; }
 gh auth status >/dev/null
 [[ -z "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ]] || {
  echo "Ошибка: перед публикацией закоммитьте tracked-изменения; для локальной сборки используйте --no-publish" >&2; exit 1;
 }
fi
# Keep the application's embedded version and every package version identical.
# Preflight never writes to the working tree.
if (( !dry )); then
 python3 - "$ROOT/updates.py" "$requested_version" <<'PY'
import ast
import pathlib
import re
import sys
path = pathlib.Path(sys.argv[1])
requested = sys.argv[2]
content = path.read_text(encoding="utf-8")
tree = ast.parse(content)
matches = [node for node in tree.body if isinstance(node, ast.Assign)
           and any(isinstance(t, ast.Name) and t.id == "CURRENT_VERSION" for t in node.targets)]
if len(matches) != 1:
    raise SystemExit("Ошибка: CURRENT_VERSION должен быть объявлен один раз")
node = matches[0]
current = ast.literal_eval(node.value)
if not isinstance(current, str) or not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", current):
    raise SystemExit("Ошибка: текущая версия должна иметь формат X.Y.Z")
new = requested or ".".join(map(str, [*map(int, current.split(".")[:2]), int(current.split(".")[2]) + 1]))
lines = content.splitlines(keepends=True)
line = lines[node.lineno - 1]
start, end = node.value.col_offset, node.value.end_col_offset
lines[node.lineno - 1] = line[:start] + repr(new) + line[end:]
path.write_text("".join(lines), encoding="utf-8")
print(f"Версия приложения: {current} -> {new}")
PY
fi
source "$ROOT/scripts/build-common.sh"
if (( !local_only && !dry )); then
 ! gh release view "v$VERSION" -R themaltsev/M4Speech >/dev/null 2>&1 || {
  echo "Ошибка: Release v$VERSION уже существует" >&2; exit 1;
 }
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
# Publish only after all artifacts have passed validation.
# Commit the version change and push it so the release points at reproducible source.
git -C "$ROOT" add -- updates.py
if ! git -C "$ROOT" diff --cached --quiet; then
 git -C "$ROOT" commit -m "chore: release v$VERSION"
fi
git -C "$ROOT" push origin HEAD
gh release create "v$VERSION" "${assets[@]}" SHA256SUMS -R themaltsev/M4Speech --target "$(git -C "$ROOT" rev-parse HEAD)" --title "M4Speech v$VERSION" --generate-notes
