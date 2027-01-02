#!/usr/bin/env bash
set -Eeuo pipefail
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
repo="$(git -C "$script_dir/.." rev-parse --show-toplevel)"
cd "$repo"
version="${M4SPEECH_VERSION:-$(python3 - <<'PY'
import ast
from pathlib import Path
m = ast.parse(Path('updates.py').read_text(encoding='utf-8'))
for n in m.body:
    if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'CURRENT_VERSION' for t in n.targets):
        print(ast.literal_eval(n.value)); break
else: raise SystemExit('CURRENT_VERSION not found')
PY
)}"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Ошибка: некорректная версия $version" >&2; exit 1; }
out="${M4SPEECH_OUTPUT_DIR:-$repo/dist/release/v$version}"
dry_run=false
force=false
for arg in "$@"; do
  case "$arg" in
    --dry-run) dry_run=true ;;
    --force) force=true ;;
    -h|--help) echo "Использование: bash scripts/build-windows.sh [--dry-run] [--force]"; exit 0 ;;
    *) echo "Ошибка: неизвестный аргумент: $arg" >&2; exit 2 ;;
  esac
done
fail() { echo "Ошибка: $*" >&2; exit 1; }
for cmd in git python3 xvfb-run wine winepath sha256sum; do command -v "$cmd" >/dev/null || fail "не найдена команда $cmd"; done
[[ "$(uname -s)" == Linux ]] || fail "Windows cross-build рассчитан на Linux + Wine"
[[ "$(uname -m)" == x86_64 ]] || fail "Wine-сборка поддерживает только x86_64"
prefix="${WINEPREFIX:-$HOME/.wine-m4speech}"
[[ -d "$prefix" ]] || fail "не найден существующий Wine prefix: $prefix (новый prefix автоматически не создаётся)"
win_python="${M4SPEECH_WIN_PYTHON:-C:\\Python312\\python.exe}"
export WINEPREFIX="$prefix" WINEARCH=win64 WINEDEBUG=-all
wine_run() { xvfb-run -a env WINEPREFIX="$WINEPREFIX" WINEARCH="$WINEARCH" WINEDEBUG=-all wine "$@"; }
python_probe="import sys; assert sys.platform == 'win32'; assert sys.version_info[:2] == (3, 12); print(sys.version)"
win_python_unix="$(winepath -u "$win_python")"
win_python_dir="$(dirname "$win_python_unix")"
site_packages="$win_python_dir/Lib/site-packages"
[[ -d "$site_packages" ]] || fail "не найден Windows Python site-packages: $site_packages"
if [[ -f "$repo/scripts/wine-compat/sitecustomize.py" ]]; then
  cp "$repo/scripts/wine-compat/sitecustomize.py" "$site_packages/sitecustomize.py"
fi
python_version="$(wine_run "$win_python" -c "$python_probe" 2>&1)" || fail "Windows Python 3.12 недоступен через Wine: $python_version"
pyinstaller_version="$(wine_run "$win_python" -m PyInstaller --version 2>&1)" || fail "PyInstaller недоступен внутри Windows Python: $pyinstaller_version"
[[ -f windows/installer.iss ]] || fail "не найден windows/installer.iss"
for path in windows/speech.py resources/m4-speech.ico resources/m4-speech.png resources/m4-speech-playing.png frontend resources/speech-preparing.svg resources/speech-playing.svg resources/speech-cancelled.svg resources/sounds/speech-start.wav resources/sounds/speech-cancel.wav; do [[ -e "$path" ]] || fail "не найден ресурс сборки: $path"; done

find_iscc() {
  local candidate
  if [[ -n "${M4SPEECH_ISCC:-}" ]]; then printf '%s' "$M4SPEECH_ISCC"; return 0; fi
  for candidate in 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe' 'C:\Program Files\Inno Setup 6\ISCC.exe' 'C:\Program Files\Inno Setup 7\ISCC.exe' 'C:\Program Files (x86)\Inno Setup 7\ISCC.exe'; do
    if wine_run "$candidate" /? >/dev/null 2>&1; then printf '%s' "$candidate"; return 0; fi
  done
  return 1
}
iscc=""
inno_container=false
if iscc="$(find_iscc)"; then
  :
elif [[ -n "${M4SPEECH_ISCC:-}" ]]; then
  fail "ISCC.exe не запускается: $M4SPEECH_ISCC"
elif command -v docker >/dev/null && docker info --format '{{.ServerVersion}}' >/dev/null 2>&1; then
  inno_container=true
else
  fail "Inno Setup 6 требует 32-bit Wine; чтобы не менять системные Wine-библиотеки, нужен доступный Docker daemon или M4SPEECH_ISCC"
fi

if "$dry_run"; then
  if "$inno_container"; then echo "Windows preflight: Inno Setup 6.7.4 будет собран/запущен в изолированном Docker image с Wine32; Wine prefix Ubuntu не меняется."; fi
  echo "Windows preflight OK: Python $python_version; PyInstaller $pyinstaller_version; Wine $(wine --version); WINEPREFIX=$WINEPREFIX"
  exit 0
fi

artifacts=("$out/M4SPEECH.exe" "$out/M4SPEECH-Setup.exe")
for artifact in "${artifacts[@]}"; do
  if [[ -e "$artifact" && "$force" != true ]]; then fail "артефакт уже существует: $artifact (для пересборки используйте --force)"; fi
  if [[ -e "$artifact" && ! -f "$artifact" ]]; then fail "целевой путь не обычный файл: $artifact"; fi
done
mkdir -p "$out" "$repo/dist"
stage="$(mktemp -d "$repo/dist/.m4speech-windows.XXXXXX")"
container_context=""
cleanup_build() {
  rm -rf "$stage"
  [[ -z "$container_context" ]] || rm -rf "$container_context"
}
trap cleanup_build EXIT

# Install only missing Python wheels into the already configured Windows Python.
missing="$(wine_run "$win_python" -c "import importlib.util; modules=('edge_tts','piper','onnxruntime','webview','av','pygame','pystray','PIL','pywintypes','soundcard'); print(' '.join(m for m in modules if importlib.util.find_spec(m) is None))" 2>&1)" || fail "не удалось проверить Python-пакеты: $missing"
if [[ -n "$missing" ]]; then
  echo "Установка отсутствующих Windows Python-зависимостей: $missing"
  wine_run "$win_python" -m pip install --disable-pip-version-check -r requirements-piper.txt -r requirements-edge.txt -r requirements-windows.txt pyinstaller || fail "pip не смог установить Windows-зависимости"
fi

model_dir="$repo/dist/models"
mkdir -p "$model_dir"
python3 scripts/download_voice.py --windows "$model_dir"
for model in ru_RU-irina-medium.onnx ru_RU-irina-medium.onnx.json ru_RU-denis-medium.onnx ru_RU-denis-medium.onnx.json ru_RU-dmitri-medium.onnx ru_RU-dmitri-medium.onnx.json ru_RU-ruslan-medium.onnx ru_RU-ruslan-medium.onnx.json; do [[ -s "$model_dir/$model" ]] || fail "отсутствует Piper voice model $model"; done

win_stage="$(winepath -w "$stage")"
win_dist="$win_stage\\dist"
win_work="$win_stage\\work"
win_spec="$win_stage\\spec"
# All Windows processes run through xvfb-run and suppress noisy Wine diagnostics.
wine_run "$win_python" -m PyInstaller --clean --noconfirm --onefile --windowed \
  --name M4Speech-Portable --icon resources/m4-speech.ico --paths . \
  --distpath "$win_dist" --workpath "$win_work" --specpath "$win_spec" \
  --additional-hooks-dir scripts/pyinstaller-hooks \
  --collect-all edge_tts --collect-all onnxruntime \
  --collect-all webview --collect-all av --collect-all pygame \
  --collect-all pystray --collect-all PIL --collect-all pywinauto \
  --collect-all comtypes --collect-all soundcard \
  --add-data 'resources/m4-speech.png;resources' \
  --add-data 'resources/m4-speech-playing.png;resources' \
  --add-data 'frontend;frontend' \
  --add-data 'resources/speech-preparing.svg;resources' \
  --add-data 'resources/speech-playing.svg;resources' \
  --add-data 'resources/speech-cancelled.svg;resources' \
  --add-data 'resources/sounds/speech-start.wav;resources/sounds' \
  --add-data 'resources/sounds/speech-cancel.wav;resources/sounds' \
  --add-data 'dist/models/ru_RU-irina-medium.onnx;models' \
  --add-data 'dist/models/ru_RU-irina-medium.onnx.json;models' \
  --add-data 'dist/models/ru_RU-denis-medium.onnx;models' \
  --add-data 'dist/models/ru_RU-denis-medium.onnx.json;models' \
  --add-data 'dist/models/ru_RU-dmitri-medium.onnx;models' \
  --add-data 'dist/models/ru_RU-dmitri-medium.onnx.json;models' \
  --add-data 'dist/models/ru_RU-ruslan-medium.onnx;models' \
  --add-data 'dist/models/ru_RU-ruslan-medium.onnx.json;models' \
  --hidden-import keyboard --hidden-import tkinter --hidden-import tkinter.ttk \
  --hidden-import settings_webview --hidden-import windows.app --hidden-import windows.gui \
  --hidden-import windows.hotkeys --hidden-import windows.tray_overlay --hidden-import updates \
  --hidden-import windows.processes --hidden-import windows.clipboard --hidden-import windows.cues \
  --hidden-import win32com.client --hidden-import win32com.client.dynamic \
  --hidden-import pythoncom --hidden-import pywintypes --hidden-import win32api \
  --hidden-import win32con --hidden-import win32gui --hidden-import win32process \
  --hidden-import onnxruntime.capi.onnxruntime_pybind11_state windows/speech.py || fail "PyInstaller завершился ошибкой"
portable="$stage/dist/M4Speech-Portable.exe"
[[ -s "$portable" ]] || fail "PyInstaller не создал M4Speech-Portable.exe"

# Mirror only the paths consumed by installer.iss inside our owned temporary tree.
# This avoids overwriting any pre-existing files in the user's dist/ directory.
install_tree="$stage/installer-root"
mkdir -p "$install_tree/windows" "$install_tree/resources" "$install_tree/dist"
cp windows/installer.iss windows/uninstall-windows.cmd "$install_tree/windows/"
cp resources/m4-speech.ico "$install_tree/resources/"
cp "$portable" "$install_tree/dist/M4Speech-Portable.exe"
win_install_tree="$(winepath -w "$install_tree")"
if "$inno_container"; then
  image='m4speech-inno:6.7.4-wine32-r1'
  if ! docker image inspect "$image" >/dev/null 2>&1; then
    container_context="$(mktemp -d "${TMPDIR:-/tmp}/m4speech-inno-context.XXXXXX")"
    cp "$repo/scripts/windows-inno.Dockerfile" "$container_context/Dockerfile"
    docker build --tag "$image" "$container_context" || fail "isolated Inno Setup builder image build failed; host Wine/APT were not changed"
    rm -rf "$container_context"
    container_context=""
  fi
  docker run --rm --volume "$install_tree:/workspace" --workdir /workspace "$image" \
    "/DAppVersion=$version" 'Z:\workspace\windows\installer.iss' || fail "ISCC в изолированном Wine32 container не собрал установщик"
else
  wine_run "$iscc" "/DAppVersion=$version" "$win_install_tree\\windows\\installer.iss" || fail "ISCC не собрал установщик"
fi
setup="$install_tree/dist/M4SPEECH-Setup.exe"
[[ -s "$setup" ]] || fail "Inno Setup не создал M4SPEECH-Setup.exe"

verify_pe() {
  python3 - "$1" "${2:-windows-app}" <<'PY'
from pathlib import Path
import struct, sys
p = Path(sys.argv[1]); role = sys.argv[2]
with p.open('rb') as f:
    head = f.read(0x40)
    if len(head) < 0x40 or head[:2] != b'MZ': raise SystemExit(f'not a PE file: {p}')
    off = struct.unpack_from('<I', head, 0x3c)[0]
    f.seek(off)
    pe = f.read(6)
if pe[:4] != b'PE\0\0': raise SystemExit(f'bad PE header: {p}')
machine = struct.unpack_from('<H', pe, 4)[0]
allowed = {0x8664} if role == 'windows-app' else {0x14c, 0x8664}
if machine not in allowed: raise SystemExit(f'unsupported PE architecture 0x{machine:04x}: {p}')
name = {0x14c: 'x86 installer bootstrap', 0x8664: 'AMD64'}[machine]
print(f'PE architecture verified ({name}): {p} ({p.stat().st_size} bytes)')
PY
}
verify_pe "$portable" windows-app
verify_pe "$setup" installer
for mode in --verify-ui-runtime --verify-audio-backend --verify-local-piper --verify-piper-voices --verify-windows-voices --verify-tray-icon; do
  echo "Wine smoke test: $mode"
  wine_run "$win_stage\\dist\\M4Speech-Portable.exe" "$mode" || fail "Windows smoke test failed: $mode"
done
install_dir="$(winepath -w "$stage/install")"
if "$inno_container"; then
  echo "Windows installer smoke test: пропущен (Docker используется для компиляции; host Wine32 недоступен)."
else
  wine_run "$setup" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART "/DIR=$install_dir" || fail "тестовый запуск Windows installer завершился ошибкой"
fi

cp "$portable" "$out/M4SPEECH.exe"
cp "$setup" "$out/M4SPEECH-Setup.exe"
verify_pe "$out/M4SPEECH.exe" windows-app
verify_pe "$out/M4SPEECH-Setup.exe" installer
echo "Windows EXE и Inno Setup проверены: $out"
