#!/usr/bin/env bash
# Build on this Ubuntu host and publish only verified assets to GitHub Releases.
# Requires a preconfigured Wine/Windows Python/Inno Setup toolchain and a
# macOS DMG builder supplied via M4SPEECH_DMG_BUILD_COMMAND.
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
repo="$(pwd)"
dry=false
publish=false
for arg in "$@"; do
  case "$arg" in
    --dry-run) dry=true ;;
    --publish) publish=true ;;
    -h|--help) echo "Usage: bash scripts/build-release-server.sh [--dry-run] [--publish]"; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done
fail() { echo "ERROR: $*" >&2; exit 1; }
need() { command -v "$1" >/dev/null || fail "Missing executable: $1"; }
for cmd in git python3 dpkg-deb bash wine; do need "$cmd"; done
if "$publish"; then need gh; gh auth status >/dev/null || fail "Run gh auth login"; fi
version="$(python3 - <<'PY'
import ast
from pathlib import Path
m = ast.parse(Path('updates.py').read_text())
print(next(ast.literal_eval(n.value) for n in m.body if isinstance(n, ast.Assign)
           and any(isinstance(t, ast.Name) and t.id == 'CURRENT_VERSION' for t in n.targets)))
PY
)"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "Invalid CURRENT_VERSION: $version"
tag="v$version"
[[ -z "$(git status --porcelain)" ]] || fail "Working tree must be clean"
[[ "$(git branch --show-current)" == main ]] || fail "Run on main"
if "$publish"; then
  git fetch origin main --tags
  [[ "$(git rev-parse HEAD)" == "$(git rev-parse origin/main)" ]] || fail "main differs from origin/main"
  ! gh release view "$tag" >/dev/null 2>&1 || fail "Release $tag already exists"
  ! git ls-remote --exit-code --tags origin "refs/tags/$tag" >/dev/null 2>&1 || fail "Tag $tag already exists"
fi

# Toolchain paths may be overridden for the server.
win_python="${M4SPEECH_WIN_PYTHON:-C:\\Python312\\python.exe}"
inno="${M4SPEECH_ISCC:-C:\\Program Files (x86)\\Inno Setup 6\\ISCC.exe}"
dmg_builder="${M4SPEECH_DMG_BUILD_COMMAND:-}"
[[ -n "$dmg_builder" ]] || fail "Set M4SPEECH_DMG_BUILD_COMMAND to an executable that builds the macOS DMG"
[[ -x "$dmg_builder" ]] || fail "macOS DMG builder is not executable: $dmg_builder"
# Check Wine Windows Python and Inno Setup BEFORE doing expensive builds.
wine "$win_python" -c "import sys; assert sys.platform == 'win32'" >/dev/null || fail "Wine Windows Python unavailable"
wine "$inno" '/?' >/dev/null 2>&1 || fail "Wine Inno Setup ISCC unavailable"
if "$dry"; then
  echo "Preflight OK: $tag (Wine Python, ISCC, DMG builder)"
  exit 0
fi

out="$repo/dist/server-release/$tag"
mkdir -p "$out"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
echo "Building $tag on $(hostname)"
bash packaging/deb/build-deb.sh "$version" "$out"
deb="$out/M4Speech_${version}_all.deb"
[[ -s "$deb" ]] || fail "DEB missing"

# Download and verify Piper voices once, then package Windows with Wine.
python3 scripts/download_voice.py --windows "$repo/dist/models"
wine "$win_python" -m pip install -r requirements-piper.txt -r requirements-edge.txt -r requirements-windows.txt pyinstaller
wine "$win_python" -m PyInstaller --clean --noconfirm --onefile --windowed \
  --name M4Speech-Portable --icon resources/m4-speech.ico --paths . \
  --collect-all edge_tts --collect-all piper --collect-all onnxruntime \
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
  --hidden-import settings_webview --hidden-import windows.app \
  --hidden-import windows.gui --hidden-import windows.hotkeys \
  --hidden-import windows.tray_overlay --hidden-import updates \
  --hidden-import windows.processes --hidden-import windows.clipboard \
  --hidden-import windows.cues --hidden-import win32com.client \
  --hidden-import win32com.client.dynamic --hidden-import pythoncom \
  --hidden-import pywintypes --hidden-import win32api --hidden-import win32con \
  --hidden-import win32gui --hidden-import win32process \
  --hidden-import onnxruntime.capi.onnxruntime_pybind11_state \
  windows/speech.py
[[ -s dist/M4Speech-Portable.exe ]] || fail "Windows EXE missing"
cp dist/M4Speech-Portable.exe "$out/M4SPEECH.exe"
wine "$inno" "/DAppVersion=$version" 'windows/installer.iss'
[[ -s dist/M4SPEECH-Setup.exe ]] || fail "Windows installer missing"
cp dist/M4SPEECH-Setup.exe "$out/"

# A genuine DMG must be built by a compatible macOS packaging toolchain.
# Never rename a ZIP or ISO to .dmg.
"$dmg_builder" "$version" "$out"
dmg="$out/M4Speech-${version}-macOS.dmg"
[[ -s "$dmg" ]] || fail "DMG builder did not produce $dmg"

(
  cd "$out"
  sha256sum M4SPEECH.exe M4SPEECH-Setup.exe "M4Speech_${version}_all.deb" "M4Speech-${version}-macOS.dmg" > SHA256SUMS
  sha256sum -c SHA256SUMS
)
if "$publish"; then
  # No release is created until every artifact has been built and hashed.
  gh release create "$tag" "$out/M4SPEECH.exe" "$out/M4SPEECH-Setup.exe" \
    "$deb" "$dmg" "$out/SHA256SUMS" --target "$(git rev-parse HEAD)" \
    --title "M4SPEECH $tag" --generate-notes
  echo "Published: https://github.com/themaltsev/M4Speech/releases/tag/$tag"
else
  echo "Built locally: $out"
  echo "Use --publish to create the GitHub Release after building."
fi
