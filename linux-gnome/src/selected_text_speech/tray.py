from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("AyatanaAppIndicator3", "0.1")
from gi.repository import AyatanaAppIndicator3, GLib, Gtk

from .config import Config
from .controller import stop_speech
from .runtime import worker_pid

ROOT = Path(__file__).resolve().parents[3]
IDLE_ICON = ROOT / "resources/m4-speech.svg"
PLAYING_ICON = ROOT / "resources/m4-speech-playing.svg"
indicator = AyatanaAppIndicator3.Indicator.new(
    "m4-speech", str(IDLE_ICON), AyatanaAppIndicator3.IndicatorCategory.APPLICATION_STATUS
)
indicator.set_status(AyatanaAppIndicator3.IndicatorStatus.ACTIVE)
menu = Gtk.Menu()
status = Gtk.MenuItem(label="Озвучивание: готово")
status.set_sensitive(False)
menu.append(status)
hotkey_item = Gtk.MenuItem(label="Хоткей: super+escape")
hotkey_item.set_sensitive(False)
menu.append(hotkey_item)
engine_item = Gtk.MenuItem(label="Движок: Piper · локально")
engine_item.set_sensitive(False)
menu.append(engine_item)


def open_gui(*_args: object) -> None:
    subprocess.Popen([sys.executable, str(ROOT / "settings_gui.py")])


open_item = Gtk.MenuItem(label="Открыть")
open_item.connect("activate", open_gui)
menu.append(open_item)
stop_item = Gtk.MenuItem(label="Остановить озвучивание")
stop_item.connect("activate", lambda *_: stop_speech())
menu.append(stop_item)
menu.append(Gtk.SeparatorMenuItem())
quit_item = Gtk.MenuItem(label="Выход")


def quit_tray(*_args: object) -> None:
    stop_speech()
    Gtk.main_quit()


quit_item.connect("activate", quit_tray)
menu.append(quit_item)
menu.show_all()
indicator.set_menu(menu)


def update() -> bool:
    pid = worker_pid()
    stop_item.set_sensitive(pid is not None)
    config = Config.load()
    engine = config.engine
    engine_label = {"piper": "Piper · локально", "edge": "Edge TTS · облако"}.get(engine, engine)
    engine_item.set_label(f"Движок: {engine_label}")
    hotkey_item.set_label(f"Хоткей: {os.environ.get('HOTKEY', 'super+escape')}")
    active_icon = PLAYING_ICON if pid is not None else IDLE_ICON
    indicator.set_icon_full(str(active_icon), "M4Speech — озвучивание" if pid is not None else "M4Speech — готово")
    if pid is None:
        description = "Готово"
    else:
        description = f"Озвучивание выполняется • PID {pid}"
    status.set_label(description)
    indicator.set_title(description)
    return GLib.SOURCE_CONTINUE


def check_startup_updates() -> None:
    if os.environ.get("CHECK_UPDATES_ON_STARTUP", "false").strip().lower() not in {"1", "true", "yes"}:
        return

    def check() -> None:
        try:
            sys.path.insert(0, str(ROOT))
            from updates import check_latest_release
            release = check_latest_release()
            if release.get("available"):
                subprocess.run(
                    ["notify-send", "M4Speech", f"Доступна версия {release.get('latest', '')}. Открой настройки для подробностей."],
                    check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
                )
        except Exception:
            pass

    threading.Thread(target=check, name="m4speech-update-check", daemon=True).start()


def main() -> int:
    signal.signal(signal.SIGTERM, lambda *_: Gtk.main_quit())
    signal.signal(signal.SIGINT, lambda *_: Gtk.main_quit())
    update()
    check_startup_updates()
    GLib.timeout_add_seconds(1, update)
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
