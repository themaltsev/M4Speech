#!/usr/bin/env bash
set -euo pipefail

package_root=/usr/lib/m4speech
user_root="${XDG_DATA_HOME:-$HOME/.local/share}/m4speech"
package_version="$(cat "$package_root/VERSION")"
installed_version=""
if [[ -r "$user_root/VERSION" ]]; then
  installed_version="$(cat "$user_root/VERSION")"
fi

if [[ "$installed_version" != "$package_version" || ! -x "$user_root/source/linux-gnome/bin/speak-tray" ]]; then
  exec "$package_root/open-setup"
fi

exec flock -n "$user_root/tray.lock" "$user_root/source/linux-gnome/bin/speak-tray"
