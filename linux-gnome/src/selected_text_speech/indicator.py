from __future__ import annotations

import os
import signal
import time
from pathlib import Path
import subprocess
import sys
import tempfile

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("AyatanaAppIndicator3", "0.1")
from gi.repository import AyatanaAppIndicator3, GLib, Gtk

from .controller import stop_speech
from .runtime import state_dir


icons_dir = Path(__file__).resolve().parents[3] / "resources"
repo_dir = Path(__file__).resolve().parents[3]
started_at = float(os.environ.get("SELECTED_TEXT_STARTED_MONOTONIC", time.monotonic()))
indicator = AyatanaAppIndicator3.Indicator.new(
    "m4-speech-activity", str(icons_dir / "speech-preparing.svg"),
    AyatanaAppIndicator3.IndicatorCategory.APPLICATION_STATUS,
)
indicator.set_icon_full(str(icons_dir / "speech-preparing.svg"), "Подготовка озвучивания")
indicator.set_title("Подготовка озвучивания")
menu = Gtk.Menu()
status = Gtk.MenuItem(label="Подготовка озвучивания")
status.set_sensitive(False)
menu.append(status)


def open_gui(*_args: object) -> None:
    subprocess.Popen([sys.executable, str(repo_dir / "settings_gui.py")])


open_item = Gtk.MenuItem(label="Открыть")
open_item.connect("activate", open_gui)
menu.append(open_item)
stop_item = Gtk.MenuItem(label="Остановить озвучивание")
stop_item.connect("activate", lambda *_: stop_speech())
menu.append(stop_item)
menu.show_all()
indicator.set_menu(menu)
indicator.set_status(AyatanaAppIndicator3.IndicatorStatus.ACTIVE)

last_seconds = -1
playback_started = False
frozen_seconds = 0
icon_directory: Path | None = None


def _timer_icon(seconds: int, color: str) -> str:
    if icon_directory is None:
        return str(icons_dir / "speech-preparing.svg")
    label = str(max(0, seconds))
    size = 28 if len(label) <= 2 else 22 if len(label) == 3 else 16 if len(label) == 4 else 12
    color_name = "yellow" if color == "#ffd43b" else "green"
    path = icon_directory / f"{color_name}-{label}.svg"
    if not path.exists():
        path.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 48 48">'
            f'<circle cx="24" cy="24" r="23" fill="{color}"/>'
            '<text x="24" y="24" text-anchor="middle" dominant-baseline="central" '
            f'font-family="Arial,sans-serif" font-weight="bold" font-size="{size}" '
            f'fill="#ffffff">{label}</text></svg>',
            encoding="utf-8",
        )
    return str(path)


def update_elapsed() -> bool:
    global last_seconds
    if playback_started:
        return GLib.SOURCE_REMOVE
    seconds = max(0, int(time.monotonic() - started_at))
    if seconds == last_seconds:
        return GLib.SOURCE_CONTINUE
    last_seconds = seconds
    description = f"Подготовка озвучивания — {seconds} с"
    indicator.set_icon_full(_timer_icon(seconds, "#ffd43b"), description)
    indicator.set_title(description)
    status.set_label(description)
    return GLib.SOURCE_CONTINUE


def switch_to_playing() -> bool:
    global playback_started, frozen_seconds
    if playback_started:
        return GLib.SOURCE_REMOVE
    playback_started = True
    frozen_seconds = max(0, int(time.monotonic() - started_at))
    description = f"Идёт озвучивание — {frozen_seconds} с"
    indicator.set_icon_full(_timer_icon(frozen_seconds, "#26d979"), description)
    indicator.set_title(description)
    status.set_label(description)
    return GLib.SOURCE_REMOVE


def on_playback_started(*_args: object) -> None:
    GLib.idle_add(switch_to_playing)


def main() -> int:
    global icon_directory
    signal.signal(signal.SIGUSR1, on_playback_started)
    signal.signal(signal.SIGTERM, lambda *_: Gtk.main_quit())
    signal.signal(signal.SIGINT, lambda *_: Gtk.main_quit())
    with tempfile.TemporaryDirectory(prefix="speech-indicator-", dir=state_dir()) as temp_dir:
        icon_directory = Path(temp_dir)
        update_elapsed()
        GLib.timeout_add(250, update_elapsed)
        Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
