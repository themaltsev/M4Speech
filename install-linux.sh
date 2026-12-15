#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
model_dir="$repo_dir/models"
install_system_packages=1
if [[ "${1:-}" == "--skip-system-packages" ]]; then install_system_packages=0; fi

if [[ "$(id -u)" -eq 0 ]]; then
  echo "Запусти ./install-linux.sh от своего пользователя из графического сеанса, не через sudo." >&2
  exit 1
fi
if [[ ! -f /etc/os-release ]] || ! . /etc/os-release || [[ "${ID:-}" != ubuntu ]]; then
  echo "Этот установщик рассчитан на Ubuntu с GNOME." >&2
  exit 1
fi
if ! command -v gsettings >/dev/null || ! gsettings get org.gnome.settings-daemon.plugins.media-keys custom-keybindings >/dev/null 2>&1; then
  echo "Не вижу активный сеанс GNOME. Запусти ./install-linux.sh из Терминала на рабочем столе Ubuntu." >&2
  exit 1
fi
if ! command -v sudo >/dev/null; then
  echo "Нужен sudo для установки системных пакетов." >&2
  exit 1
fi

if (( install_system_packages )); then
  sudo apt-get update
  sudo apt-get install -y --no-remove --no-upgrade \
    gir1.2-ayatanaappindicator3-0.1 \
    gir1.2-gtk-3.0 \
    gnome-session-canberra \
    libnotify-bin \
    libcanberra-gtk3-module \
    mpv \
    curl \
    python3-venv \
    python3-gi \
    python3-pil \
    pulseaudio-utils \
    python3-tk \
    python3-webview \
    wl-clipboard \
    xclip \
    yaru-theme-sound
fi

# Keep Python dependencies, voice model, user config and runtime state in this checkout.
mkdir -p "$repo_dir/.runtime" "$model_dir"
chmod 0755 "$repo_dir/linux-gnome/bin/speak-tray"
if [[ ! -x "$repo_dir/.venv/bin/python" ]]; then
  python3 -m venv "$repo_dir/.venv"
fi
# GTK/WebKit bindings such as gi come from Ubuntu's system packages. Expose
# them to the app venv while keeping pip-installed app dependencies isolated.
sed -i 's/^include-system-site-packages = .*/include-system-site-packages = true/' "$repo_dir/.venv/pyvenv.cfg"
"$repo_dir/.venv/bin/python" -m pip install -r "$repo_dir/requirements-piper.txt" -r "$repo_dir/requirements-edge.txt"

"$repo_dir/.venv/bin/python" "$repo_dir/scripts/download_voice.py" --all "$model_dir"

# Reuse the current GNOME binding but make it launch source directly from this checkout.
custom_schema="org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
key_list="$(gsettings get org.gnome.settings-daemon.plugins.media-keys custom-keybindings)"
key_candidates="$(python3 - "$key_list" <<'PY'
import ast
import sys
raw = sys.argv[1]
if raw.startswith("@as"):
    raw = raw[3:].strip()
for path in ast.literal_eval(raw):
    print(path)
PY
)"
key_path=""
while IFS= read -r candidate; do
  [[ -n "$candidate" ]] || continue
  candidate_command="$(gsettings get "$custom_schema:$candidate" command 2>/dev/null | python3 -c 'import ast,sys; print(ast.literal_eval(sys.stdin.read()))' 2>/dev/null || true)"
  if [[ "$candidate_command" == *"speak-selection"* ]]; then
    key_path="$candidate"
    break
  fi
done <<< "$key_candidates"

new_binding=0
if [[ -z "$key_path" ]]; then
  new_binding=1
  key_path="/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/selected-text-speech/"
  new_key_list="$(python3 - "$key_list" "$key_path" <<'PY'
import ast
import sys
raw, new_path = sys.argv[1:]
if raw.startswith("@as"):
    raw = raw[3:].strip()
paths = ast.literal_eval(raw)
if new_path not in paths:
    paths.append(new_path)
print("[" + ", ".join(repr(path) for path in paths) + "]")
PY
)"
  gsettings set org.gnome.settings-daemon.plugins.media-keys custom-keybindings "$new_key_list"
fi

if [[ "$key_path" != /* ]]; then
  echo "Не удалось определить путь GNOME-сочетания клавиш." >&2
  exit 1
fi
key_schema="$custom_schema:$key_path"
gsettings set "$key_schema" name "'M4Speech'"
gsettings set "$key_schema" command "'$repo_dir/linux-gnome/bin/speak-selection'"
if (( new_binding )); then
  gsettings set "$key_schema" binding "'<Super>Escape'"
fi

indicator_extension="ubuntu-appindicators@ubuntu.com"
if [[ -d "/usr/share/gnome-shell/extensions/$indicator_extension" ]] && command -v gnome-extensions >/dev/null; then
  if ! gnome-extensions enable "$indicator_extension"; then
    echo "Предупреждение: не удалось включить AppIndicator extension; проверь GNOME Extensions." >&2
  fi
fi

# Native panel extension for GNOME Shell 45+. The ordinary AppIndicator stays
# installed and will be used until the native extension has drawn a frame.
extension_uuid="m4speech@themaltsev"
shell_major="$(gnome-shell --version 2>/dev/null | sed -n 's/^GNOME Shell \([0-9][0-9]*\).*/\1/p' || true)"
if [[ "$shell_major" =~ ^(45|46|47|48|49|50)$ ]] && command -v gnome-extensions >/dev/null; then
  extension_source="$repo_dir/linux-gnome/extension/$extension_uuid"
  extension_target="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/$extension_uuid"
  mkdir -p "$extension_target"
  for name in metadata.json extension.js orb.js stylesheet.css; do
    install -m 0644 "$extension_source/$name" "$extension_target/$name"
  done
  if ! gnome-extensions enable "$extension_uuid" 2>/dev/null; then
    # Newly installed extensions may not be discovered until the next login.
    # Preserve all unrelated extension IDs.
    python3 - "$extension_uuid" <<'PY' || echo "M4Speech: включи расширение вручную после повторного входа." >&2
import ast, subprocess, sys
schema = "org.gnome.shell"
raw = subprocess.check_output(["gsettings", "get", schema, "enabled-extensions"], text=True).strip()
if raw.startswith("@as"): raw = raw[3:].strip()
items = ast.literal_eval(raw)
if sys.argv[1] not in items:
    items.append(sys.argv[1])
    subprocess.run(["gsettings", "set", schema, "enabled-extensions", repr(items)], check=True)
PY
    echo "M4Speech: новое расширение GNOME будет доступно после повторного входа в сеанс."
  fi
fi

applications_dir="$HOME/.local/share/applications"
icons_dir="$HOME/.local/share/icons/hicolor/scalable/apps"
mkdir -p "$applications_dir"
mkdir -p "$icons_dir"
install -m 0644 "$repo_dir/resources/m4-speech.svg" "$icons_dir/m4speech.svg"
tray_command="${M4SPEECH_LAUNCH_COMMAND:-$repo_dir/linux-gnome/bin/speak-tray}"
cat > "$applications_dir/selected-text-speech.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=M4Speech
Comment=Озвучивание выделенного текста
Exec=$tray_command
Icon=$icons_dir/m4speech.svg
StartupWMClass=M4Speech
Terminal=false
Categories=Utility;Accessibility;
EOF
# Settings are opened from the tray menu; remove the separate launcher created
# by earlier installers so the app appears only once in the application grid.
rm -f -- "$applications_dir/selected-text-speech-settings.desktop"
if command -v gtk-update-icon-cache >/dev/null; then
  gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi

echo
echo "Установка завершена. Хоткей: Super (⌘ на клавиатуре Mac) + Escape."
echo "Автозапуск выключен; его можно переключить в Настройках приложения."
echo "Открой M4Speech через меню приложений, чтобы появился значок в верхней панели."
echo "Движок выбирается через TTS_ENGINE=piper или TTS_ENGINE=edge в config.local.env."
echo "Код, модели, настройки и журнал остаются внутри checkout."
