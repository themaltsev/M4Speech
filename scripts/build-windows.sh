#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/build-common.sh"
cd "$ROOT"
need wine
need xvfb-run
export WINEPREFIX="${WINEPREFIX:-$HOME/.wine-m4speech}" WINEDEBUG=-all
win(){ xvfb-run -a wine "$@"; }
win_python="${M4SPEECH_WIN_PYTHON:-C:\\Python312\\python.exe}"
inno="${M4SPEECH_ISCC:-C:\\Program Files (x86)\\Inno Setup 6\\ISCC.exe}"
win "$win_python" -c 'import sys; assert sys.platform=="win32"' >/dev/null
if [[ "${1:-}" == --dry-run ]]; then echo "Windows Python preflight OK; ISCC checked during build"; exit 0; fi
mkdir -p "$OUT"
python3 scripts/download_voice.py --windows "$ROOT/dist/models"
win "$win_python" -m pip install -r requirements-piper.txt -r requirements-edge.txt -r requirements-windows.txt pyinstaller
win "$win_python" -m PyInstaller --clean --noconfirm --onefile --windowed \
  --name M4Speech-Portable --icon resources/m4-speech.ico --paths . \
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
cp dist/M4Speech-Portable.exe "$OUT/M4SPEECH.exe"
win "$inno" "/DAppVersion=$VERSION" 'windows/installer.iss'
[[ -s dist/M4SPEECH-Setup.exe ]] || fail "Windows installer missing"
cp dist/M4SPEECH-Setup.exe "$OUT/"

[[ -s "$OUT/M4SPEECH.exe" && -s "$OUT/M4SPEECH-Setup.exe" ]]
