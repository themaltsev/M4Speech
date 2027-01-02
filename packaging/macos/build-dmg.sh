#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
version="${1:?Usage: build-dmg.sh VERSION [OUTPUT_DIR]}"
output_dir="${2:-$repo_dir/dist}"
work_dir="$(mktemp -d)"
trap 'rm -rf "$work_dir"' EXIT
stage_dir="$work_dir/stage"
app="$stage_dir/M4Speech Installer.app"
contents="$app/Contents"
source="$contents/Resources/source"

mkdir -p "$contents/MacOS" "$contents/Resources" "$source" "$output_dir"
cp "$repo_dir/install-mac.sh" "$repo_dir/requirements-piper.txt" "$repo_dir/requirements-edge.txt" \
  "$repo_dir/settings_gui.py" "$repo_dir/updates.py" "$repo_dir/config.env" "$source/"
# Set only the copy embedded in the DMG; the project checkout is untouched.
python3 "$repo_dir/scripts/set_version.py" "$source/updates.py" "$version"
mkdir -p "$source/macos" "$source/resources/sounds" "$source/scripts"
cp "$repo_dir/macos/speech.py" "$source/macos/"
cp "$repo_dir/resources/m4-speech.png" "$repo_dir/resources/m4-speech-template.png" "$source/resources/"
cp "$repo_dir/resources/sounds/speech-cancel.wav" "$source/resources/sounds/"
cp "$repo_dir/scripts/download_voice.py" "$source/scripts/"

resize_icon() {
 if [[ "$(uname -s)" == Darwin ]]; then
  sips -s format png -z "$1" "$1" "$repo_dir/resources/m4-speech.png" --out "$2" >/dev/null
 else
  python3 - "$repo_dir/resources/m4-speech.png" "$1" "$2" <<'PY'
from PIL import Image
import sys
with Image.open(sys.argv[1]) as im:
 im.convert("RGBA").resize((int(sys.argv[2]),int(sys.argv[2])),Image.Resampling.LANCZOS).save(sys.argv[3])
PY
 fi
}
iconset="$work_dir/M4Speech.iconset"
mkdir -p "$iconset"
for size in 16 32 128 256 512; do
  resize_icon "$size" "$iconset/icon_${size}x${size}.png"
done
cp "$iconset/icon_32x32.png" "$iconset/icon_16x16@2x.png"
resize_icon 64 "$iconset/icon_32x32@2x.png"
cp "$iconset/icon_256x256.png" "$iconset/icon_128x128@2x.png"
cp "$iconset/icon_512x512.png" "$iconset/icon_256x256@2x.png"
resize_icon 1024 "$iconset/icon_512x512@2x.png"
if [[ "$(uname -s)" == Darwin ]]; then
 iconutil -c icns "$iconset" -o "$contents/Resources/M4Speech.icns"
else
 python3 - "$iconset" "$contents/Resources/M4Speech.icns" <<'PY'
import icnsutil,sys
icon=icnsutil.IcnsFile()
for size in (16,32,128,256,512):
 icon.add_media(file=f"{sys.argv[1]}/icon_{size}x{size}.png")
icon.write(sys.argv[2])
PY
fi

cat > "$contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleDevelopmentRegion</key><string>ru</string>
  <key>CFBundleDisplayName</key><string>M4Speech Installer</string>
  <key>CFBundleExecutable</key><string>M4Speech</string>
  <key>CFBundleIconFile</key><string>M4Speech</string>
  <key>CFBundleIdentifier</key><string>com.themaltsev.m4speech.installer</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleName</key><string>M4Speech Installer</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$version</string>
  <key>CFBundleVersion</key><string>$version</string>
  <key>LSUIElement</key><true/>
</dict></plist>
EOF
cat > "$contents/MacOS/M4Speech" <<'EOF'
#!/bin/bash
set -euo pipefail
contents_dir="$(cd -- "$(dirname -- "$0")/.." && pwd)"
installer="$contents_dir/Resources/source/install-mac.sh"
/usr/bin/osascript - "$installer" <<'APPLESCRIPT'
on run argv
    set scriptPath to item 1 of argv
    set scriptDir to do shell script "/usr/bin/dirname " & quoted form of scriptPath
    set shellCommand to "cd " & quoted form of scriptDir & " && /bin/bash ./install-mac.sh"
    tell application "Terminal"
        activate
        do script shellCommand
    end tell
end run
APPLESCRIPT
EOF
chmod 0755 "$contents/MacOS/M4Speech"
cat > "$stage_dir/README.txt" <<EOF
M4Speech $version for macOS

1. Перетащи M4Speech Installer.app в Applications.
2. Запусти его. Откроется Terminal и выполнит установку M4Speech.
3. Дождись сообщения об окончании. Значок появится в строке меню.
4. При необходимости разреши Accessibility и Input Monitoring для Python в настройках macOS.

Требуется Homebrew. DMG не подписан разработчиком и не нотарифицирован Apple.
При предупреждении Gatekeeper используй Finder → правый клик по приложению → Открыть.
EOF
ln -s /Applications "$stage_dir/Applications"

output="$output_dir/M4Speech-${version}-macOS.dmg"
if [[ "$(uname -s)" == Darwin ]]; then
 hdiutil create -quiet -volname "M4Speech $version" -srcfolder "$stage_dir" -ov -format UDZO "$output"
 hdiutil verify "$output"
 plutil -lint "$contents/Info.plist"
else
 bash "$repo_dir/scripts/package-macos-linux-dmg.sh" "$app" "$stage_dir/README.txt" "$output"
 python3 - "$contents/Info.plist" <<'PY'
import plistlib,sys
with open(sys.argv[1],"rb") as f: plistlib.load(f)
PY
fi
echo "Created $output"
