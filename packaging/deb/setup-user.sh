#!/usr/bin/env bash
set -euo pipefail

if [[ "$(id -u)" -eq 0 ]]; then
  echo "Не запускай M4Speech от root. Открой его из меню приложений обычного пользователя." >&2
  exit 1
fi
if ! command -v gsettings >/dev/null || ! gsettings get org.gnome.settings-daemon.plugins.media-keys custom-keybindings >/dev/null 2>&1; then
  echo "Не найден активный сеанс Ubuntu GNOME. Запусти M4Speech из меню рабочего стола." >&2
  exit 1
fi

package_root=/usr/lib/m4speech
user_root="${XDG_DATA_HOME:-$HOME/.local/share}/m4speech"
source_dir="$user_root/source"
mkdir -p "$source_dir"
tar --exclude=.git --exclude=.venv --exclude=.runtime --exclude=models \
  --exclude=config.local.env -cf - -C "$package_root/source" . | tar -xf - -C "$source_dir"

M4SPEECH_LAUNCH_COMMAND="$package_root/launch" \
  bash "$source_dir/install-linux.sh" --skip-system-packages
printf '%s\n' "$(cat "$package_root/VERSION")" > "$user_root/VERSION"
chmod 0600 "$user_root/VERSION"
mkdir -p "$source_dir/.runtime"
if [[ "${1:-}" != "--no-launch" ]]; then
  nohup "$package_root/launch" >> "$source_dir/.runtime/deb-launch.log" 2>&1 </dev/null &
fi
echo "M4Speech настроен. Значок запускается в верхней панели; терминал можно закрыть."
