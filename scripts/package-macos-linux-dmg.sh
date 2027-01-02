#!/usr/bin/env bash
# Local Linux HFS+ DMG packaging adapted from StationLab stable.
set -euo pipefail
app="${1:?APP required}"
readme="${2:?README required}"
output="${3:?OUTPUT required}"
for cmd in mkfs.hfsplus hfsplus dmg truncate du find cmp; do
 command -v "$cmd" >/dev/null || { echo "Missing: $cmd" >&2; exit 1; }
done
[[ -d "$app" && ! -L "$app" && -x "$app/Contents/MacOS/M4Speech" && -f "$readme" ]] || exit 1
if find "$app" -type l -print -quit | grep -q .; then echo "Unsupported symlink in app" >&2; exit 1; fi
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
bytes="$(du -sb "$app" | cut -f1)"
mib=$(( (bytes + 1048575) / 1048576 + 64 ))
((mib >= 128)) || mib=128
truncate -s "${mib}M" "$tmp/volume.hfs"
mkfs.hfsplus -v 'M4Speech' "$tmp/volume.hfs"
hfsplus "$tmp/volume.hfs" mkdir '/M4Speech Installer.app'
hfsplus "$tmp/volume.hfs" addall "$app" '/M4Speech Installer.app'
hfsplus "$tmp/volume.hfs" add "$readme" /README.txt
hfsplus "$tmp/volume.hfs" symlink /Applications /Applications
while IFS= read -r -d '' executable; do
 relative="${executable#"$app"/}"
 hfsplus "$tmp/volume.hfs" chmod 755 "/M4Speech Installer.app/$relative"
done < <(find "$app" -type f -perm /111 -print0)
hfsplus "$tmp/volume.hfs" ls '/M4Speech Installer.app/Contents/MacOS' | grep -Eq '^100755[[:space:]].*M4Speech$'
dmg build "$tmp/volume.hfs" "$tmp/volume.dmg" > "$tmp/build.log" 2>&1 || { cat "$tmp/build.log" >&2; exit 1; }
dmg extract "$tmp/volume.dmg" "$tmp/recovered.hfs" > "$tmp/extract.log" 2>&1 || { cat "$tmp/extract.log" >&2; exit 1; }
cmp "$tmp/volume.hfs" "$tmp/recovered.hfs"
python3 - "$tmp/volume.dmg" <<'PY'
import os,sys
with open(sys.argv[1],"rb") as f:
 f.seek(-512,os.SEEK_END)
 assert f.read(4)==b"koly", "Missing UDIF footer"
PY
mkdir -p "$(dirname "$output")"
cp "$tmp/volume.dmg" "$output"
