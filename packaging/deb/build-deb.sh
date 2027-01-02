#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
version="${1:?Usage: build-deb.sh VERSION [OUTPUT_DIR]}"
output_dir="${2:-$repo_dir/dist}"
work_dir="$(mktemp -d)"
trap 'rm -rf "$work_dir"' EXIT
package_root="$work_dir/package"
install_root="$package_root/usr/lib/m4speech"

mkdir -p "$install_root/source" "$package_root/DEBIAN" "$package_root/usr/bin" \
  "$package_root/usr/share/applications" \
  "$package_root/usr/share/icons/hicolor/scalable/apps"
# Package committed source only; never leak local config, Wine/build output, or
# an untracked developer file into a public Debian package.
git -C "$repo_dir" archive --format=tar HEAD | tar -xf - -C "$install_root/source"
# Keep the embedded updater version aligned with this package without changing
# the developer checkout (the helper edits only this staged copy).
python3 "$repo_dir/scripts/set_version.py" "$install_root/source/updates.py" "$version"
printf '%s\n' "$version" > "$install_root/VERSION"
install -m 0755 "$repo_dir/packaging/deb/launch.sh" "$install_root/launch"
install -m 0755 "$repo_dir/packaging/deb/open-setup.sh" "$install_root/open-setup"
install -m 0755 "$repo_dir/packaging/deb/setup-user.sh" "$install_root/setup-user"
install -m 0644 "$repo_dir/resources/m4-speech.svg" \
  "$package_root/usr/share/icons/hicolor/scalable/apps/m4speech.svg"
ln -s ../lib/m4speech/open-setup "$package_root/usr/bin/m4speech-open-setup"
cat > "$package_root/usr/share/applications/selected-text-speech.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=M4Speech
Comment=Установить и запустить M4Speech
Exec=m4speech-open-setup
Icon=/usr/share/icons/hicolor/scalable/apps/m4speech.svg
StartupWMClass=M4Speech
Terminal=false
Categories=Utility;Accessibility;
EOF
cat > "$package_root/DEBIAN/control" <<EOF
Package: m4speech
Version: $version
Section: sound
Priority: optional
Architecture: all
Maintainer: M4Speech <noreply@github.com>
Depends: bash, coreutils, curl, gir1.2-ayatanaappindicator3-0.1, gir1.2-gtk-3.0, gnome-session-canberra, libcanberra-gtk3-module, libnotify-bin, mpv, python3, python3-gi, python3-pil, pulseaudio-utils, python3-tk, python3-venv, python3-webview, sudo, util-linux, wl-clipboard, xclip, x-terminal-emulator, yaru-theme-sound
Description: Text-to-speech applet for Ubuntu GNOME
 M4Speech reads selected text using a global keyboard shortcut and provides
 a GNOME top-panel indicator. Launch M4Speech from the application menu after
 installing this package to configure the current desktop user.
EOF
cat > "$package_root/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
exit 0
EOF
chmod 0755 "$package_root/DEBIAN/postinst"
mkdir -p "$output_dir"
dpkg-deb --root-owner-group -Zxz --build "$package_root" "$output_dir/M4Speech_${version}_all.deb"
dpkg-deb --info "$output_dir/M4Speech_${version}_all.deb"
