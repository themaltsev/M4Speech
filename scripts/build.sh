#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
REPO="themaltsev/M4Speech"
WORKFLOW="windows-installer.yml"

publish=false
dry_run=false
force=false
requested_version=""
while (($#)); do
  case "$1" in
    --dry-run) dry_run=true ;;
    --no-publish) publish=false ;;
    --publish) publish=true ;;
    --force) force=true ;;
    --v)
      (($# >= 2)) || { echo "Ошибка: --v требует версию X.Y.Z" >&2; exit 2; }
      requested_version="$2"; shift ;;
    --v=*) requested_version="${1#--v=}" ;;
    -h|--help)
      cat <<'HELP'
Usage: bash scripts/build.sh [--dry-run] [--no-publish] [--publish] [--force] [--v X.Y.Z]

Builds Windows on windows-latest, Ubuntu DEB on ubuntu-24.04, and a real macOS
DMG on macos-latest. On Ubuntu it dispatches the manual GitHub Actions workflow,
waits for all build/checksum jobs, downloads and verifies the actual artifacts,
and installs only those named artifacts locally.

Publishing is OFF by default. --publish explicitly allows a GitHub Release;
--no-publish guarantees that this run does not publish one. --force only allows
replacement of the exact local output artifact names; it never overwrites a
published GitHub Release. --dry-run runs local checks and never dispatches.
The workflow builds the committed origin/main source with the requested version;
local uncommitted changes are not sent to GitHub and remain untouched.
HELP
      exit 0 ;;
    *) echo "Ошибка: неизвестный аргумент: $1" >&2; exit 2 ;;
  esac
  shift
done

if [[ -z "$requested_version" ]]; then
  requested_version="$(python3 - "$ROOT/updates.py" <<'PY'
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
)"
fi
[[ "$requested_version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || {
  echo "Ошибка: версия должна иметь формат X.Y.Z: $requested_version" >&2; exit 2;
}
VERSION="$requested_version"
tag="v$VERSION"
out="${M4SPEECH_BUILD_OUTPUT:-$ROOT/dist/release/$tag}"
[[ "$out" = /* ]] || out="$ROOT/$out"

fail() { echo "Ошибка: $*" >&2; exit 1; }
for command in python3 git bash; do command -v "$command" >/dev/null || fail "не найдена команда $command"; done
[[ "$(git -C "$ROOT" rev-parse --show-toplevel)" == "$ROOT" ]] || fail "не удалось определить корень Git"

# Read-only local preflight: no version rewrite, no artifact deletion, no workflow dispatch.
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" SDL_AUDIODRIVER=dummy PYTHONDONTWRITEBYTECODE=1
for test_file in \
  tests/check_edge_stream.py tests/check_activity_indicator.py tests/check_voice_labels.py \
  tests/check_settings_bridge.py tests/check_download_voice.py tests/check_linux_orb.py \
  tests/check_linux_updates.py tests/check_linux_extension_lifecycle.py tests/check_release_build_tools.py; do
  echo "Проверка: $test_file"
  python3 "$ROOT/$test_file" || fail "тест не прошёл: $test_file"
done
for syntax_file in "$ROOT"/scripts/*.sh "$ROOT"/packaging/deb/*.sh "$ROOT"/packaging/macos/*.sh "$ROOT"/install-linux.sh "$ROOT"/install-mac.sh; do
  [[ -f "$syntax_file" ]] || continue
  bash -n "$syntax_file" || fail "ошибка синтаксиса Bash: $syntax_file"
done
python3 - "$ROOT" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
for path in sorted((root / 'scripts/pyinstaller-hooks').glob('*.py')):
    compile(path.read_text(encoding='utf-8'), str(path), 'exec')
for path in (root / 'scripts/set_version.py', root / 'scripts/release_artifacts.py', root / 'scripts/verify_windows_bundle.py'):
    compile(path.read_text(encoding='utf-8'), str(path), 'exec')
try:
    import yaml
except ImportError:
    print('Python hooks/scripts compile; PyYAML is absent (GitHub validates workflow YAML on dispatch)')
else:
    for path in sorted((root / '.github/workflows').glob('*.yml')):
        yaml.load(path.read_text(encoding='utf-8'), Loader=yaml.BaseLoader)
    print('Python hooks/scripts compile; GitHub workflow YAML parses: OK')
PY
if command -v node >/dev/null 2>&1; then node --check "$ROOT/frontend/app.js"; fi

if [[ "$dry_run" == true ]]; then
  echo "Dry-run OK: version=$VERSION; workflow=$WORKFLOW; publish=$publish; no files changed and no workflow dispatched."
  exit 0
fi

for command in gh jq sha256sum find install mv rmdir; do command -v "$command" >/dev/null || fail "для сборки не найдена команда $command"; done
gh auth status >/dev/null 2>&1 || fail "GitHub CLI не авторизован"
gh workflow view "$WORKFLOW" --repo "$REPO" >/dev/null 2>&1 || fail "manual GitHub Actions workflow недоступен или выключен"
[[ "$(git -C "$ROOT" branch --show-current)" == main ]] || fail "сборка запускается из ветки main"
origin_url="$(git -C "$ROOT" remote get-url origin 2>/dev/null || true)"
case "$origin_url" in
  https://github.com/themaltsev/M4Speech|https://github.com/themaltsev/M4Speech.git|git@github.com:themaltsev/M4Speech.git|ssh://git@github.com/themaltsev/M4Speech.git) ;;
  *) fail "origin не указывает на themaltsev/M4Speech" ;;
esac
head_sha="$(git -C "$ROOT" rev-parse HEAD)"
remote_sha="$(git -C "$ROOT" ls-remote origin refs/heads/main | awk 'NR==1 {print $1}')" || fail "не удалось проверить origin/main"
[[ -n "$remote_sha" && "$remote_sha" == "$head_sha" ]] || fail "локальный HEAD не совпадает с origin/main; сначала отправьте проверенный commit"

expected=(M4SPEECH.exe M4SPEECH-Setup.exe "M4Speech_${VERSION}_all.deb" "M4Speech-${VERSION}-macOS.dmg" SHA256SUMS)
if [[ -e "$out" && ( ! -d "$out" || -L "$out" ) ]]; then fail "каталог вывода не является обычным каталогом: $out"; fi
for name in "${expected[@]}"; do
  target="$out/$name"
  if [[ -e "$target" || -L "$target" ]]; then
    [[ -f "$target" && ! -L "$target" ]] || fail "отказ перезаписывать не обычный файл: $target"
    [[ "$force" == true ]] || fail "артефакт уже существует: $target (укажите --force для замены только этого файла)"
  fi
done
if [[ -n "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ]]; then
  echo "Примечание: workflow соберёт только committed origin/main + версию $VERSION; локальные изменения сохраняются и не отправляются."
fi
if [[ "$publish" == true ]]; then
  echo "Публикация разрешена только этому запуску; workflow дополнительно откажется перезаписывать существующий тег/release $tag."
else
  echo "Публикация отключена: GitHub Release для $tag создаваться не будет."
fi

dispatch_id="$(python3 -c 'import uuid; print(uuid.uuid4().hex)')" || fail "не удалось создать идентификатор workflow"
before_runs="$(gh run list --repo "$REPO" --workflow "$WORKFLOW" --branch main --event workflow_dispatch --limit 100 --json databaseId)" || fail "не удалось сохранить список предыдущих workflow runs"
before_ids="$(printf '%s' "$before_runs" | jq -c '[.[].databaseId | tostring]')" || fail "не удалось разобрать список workflow runs"
run_title="M4Speech v$VERSION (publish=$publish) [dispatch=$dispatch_id]"
gh workflow run "$WORKFLOW" --repo "$REPO" --ref main \
  --field "version=$VERSION" --field "publish=$publish" --field "dispatch_id=$dispatch_id"

run_id=""
run_url=""
for _ in {1..30}; do
  runs="$(gh run list --repo "$REPO" --workflow "$WORKFLOW" --branch main --event workflow_dispatch --limit 100 --json databaseId,headSha,createdAt,displayTitle,url 2>/dev/null || true)"
  run_id="$(printf '%s' "$runs" | jq -r --arg sha "$head_sha" --arg title "$run_title" --argjson before "$before_ids" '[.[] | select(.headSha == $sha and .displayTitle == $title) | . as $run | select(($before | index(($run.databaseId|tostring))) == null) | $run] | sort_by(.createdAt) | last | .databaseId // empty' 2>/dev/null || true)"
  if [[ -n "$run_id" ]]; then
    run_url="$(printf '%s' "$runs" | jq -r --arg id "$run_id" '.[] | select((.databaseId|tostring) == $id) | .url' | head -1)"
    break
  fi
  sleep 2
done
[[ -n "$run_id" ]] || fail "workflow запущен, но его run ID не удалось однозначно определить; проверьте Actions вручную (повторно не запускаю)"
echo "Workflow: $run_url (run $run_id)"
gh run watch "$run_id" --repo "$REPO" --exit-status || fail "GitHub Actions run $run_id завершился ошибкой; локальные артефакты не установлены"

run_state="$(gh run view "$run_id" --repo "$REPO" --json status,conclusion --jq '[.status,.conclusion] | join(" ")')" || fail "не удалось проверить завершённое состояние workflow"
[[ "$run_state" == "completed success" ]] || fail "workflow не завершился успешно: $run_state"

stage="$(mktemp -d "${TMPDIR:-/tmp}/m4speech-release-$VERSION.XXXXXX")"
install_stage=""
cleanup() {
  rm -rf -- "$stage"
  [[ -z "$install_stage" ]] || rm -rf -- "$install_stage"
}
trap cleanup EXIT
gh run download "$run_id" --repo "$REPO" --name "M4Speech-release-v$VERSION-$run_id" --dir "$stage" || fail "не удалось скачать проверенный release artifact"
expected_download=(M4SPEECH.exe M4SPEECH-Setup.exe "M4Speech_${VERSION}_all.deb" "M4Speech-${VERSION}-macOS.dmg" SHA256SUMS)
mapfile -t actual_download < <(find "$stage" -maxdepth 1 -type f -printf '%f\n' | LC_ALL=C sort)
mapfile -t sorted_expected < <(printf '%s\n' "${expected_download[@]}" | LC_ALL=C sort)
[[ "${actual_download[*]}" == "${sorted_expected[*]}" ]] || fail "состав downloaded artifact неожиданен: ${actual_download[*]}"
(
  cd "$stage"
  sha256sum -c SHA256SUMS
)
python3 "$ROOT/scripts/release_artifacts.py" verify-final --root "$stage" --version "$VERSION" || fail "локальная проверка итоговых артефактов не прошла"

mkdir -p "$out"
install_stage="$(mktemp -d "$out/.m4speech-install.XXXXXX")"
for name in "${expected_download[@]}"; do install -m 0644 "$stage/$name" "$install_stage/$name"; done
(
  cd "$install_stage"
  sha256sum -c SHA256SUMS
)
for name in "${expected_download[@]}"; do mv -f -- "$install_stage/$name" "$out/$name"; done
rmdir "$install_stage"
install_stage=""
echo "Реальные артефакты собраны Actions, SHA256 проверены и сохранены в: $out"
printf '  %s\n' "${expected_download[@]}"
if [[ "$publish" == true ]]; then echo "GitHub Release: https://github.com/$REPO/releases/tag/$tag"; else echo "Release не публиковался (--no-publish/default)."; fi
