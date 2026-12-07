from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import tempfile
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("AyatanaAppIndicator3", "0.1")
from gi.repository import AyatanaAppIndicator3, GLib, Gtk

from .config import Config
from .controller import stop_speech
from .orb import render_orb_svg
from .runtime import state_dir, worker_pid

ROOT = Path(__file__).resolve().parents[3]
IDLE_ICON = ROOT / "resources/m4-speech.svg"
icon_temp: tempfile.TemporaryDirectory[str] | None = None
orb_icons: dict[str, tuple[Path, ...]] = {}
active_mode = ""
active_frame = -1
icon_mode = ""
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
    venv_python = ROOT / ".venv" / "bin" / "python"
    interpreter = str(venv_python) if venv_python.is_file() else sys.executable
    subprocess.Popen([interpreter, str(ROOT / "settings_gui.py")], cwd=str(ROOT))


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


def _set_orb(mode: str, frame: int, description: str) -> None:
    global active_frame, icon_mode
    frames = orb_icons.get(mode) or orb_icons.get("idle", ())
    if not frames:
        return
    frame %= len(frames)
    if mode == icon_mode and frame == active_frame:
        return
    indicator.set_icon_full(str(frames[frame]), description)
    icon_mode = mode
    active_frame = frame


def update() -> bool:
    global active_mode
    pid = worker_pid()
    stop_item.set_sensitive(pid is not None)
    config = Config.load()
    engine = config.engine
    engine_label = {"piper": "Piper · локально", "edge": "Edge TTS · облако"}.get(engine, engine)
    engine_item.set_label(f"Движок: {engine_label}")
    hotkey_item.set_label(f"Хоткей: {os.environ.get('HOTKEY', 'super+escape')}")
    if pid is None:
        mode = "idle"
        description = "Готово"
    else:
        started = state_dir() / "worker.pid"
        try:
            elapsed = max(0, int(time.time() - started.stat().st_mtime))
        except OSError:
            elapsed = 0
        mode = "playing" if (state_dir() / "first-audio.marker").exists() else "preparing"
        description = (f"Идёт озвучивание — {elapsed} с" if mode == "playing"
                       else f"Подготовка озвучивания — {elapsed} с")
    if mode != active_mode:
        active_mode = mode
        _set_orb(mode, 0, f"M4Speech — {description.lower()}")
    status.set_label(description)
    indicator.set_title(description)
    return GLib.SOURCE_CONTINUE


def animate() -> bool:
    if active_mode == "playing":
        frame = int(time.monotonic() * 8) % 16
        _set_orb("playing", frame, "M4Speech — озвучивание")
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
    global icon_temp, orb_icons
    signal.signal(signal.SIGTERM, lambda *_: Gtk.main_quit())
    signal.signal(signal.SIGINT, lambda *_: Gtk.main_quit())
    icon_temp = tempfile.TemporaryDirectory(prefix="m4speech-orb-", dir=state_dir())
    icons = Path(icon_temp.name)
    config = Config.load()
    accent = os.environ.get("UI_ACCENT", "#25C98A")
    idle_color = os.environ.get("UI_IDLE_COLOR", "#32B8C7")
    orb_icons = {
        "idle": (icons / "idle.svg",),
        "preparing": (icons / "preparing.svg",),
        "playing": tuple(icons / f"playing-{frame:02d}.svg" for frame in range(16)),
    }
    for mode, frames in orb_icons.items():
        for frame, path in enumerate(frames):
            path.write_text(
                render_orb_svg(frame, mode == "playing", accent, idle_color), encoding="utf-8"
            )
    update()
    check_startup_updates()
    GLib.timeout_add_seconds(1, update)
    GLib.timeout_add(125, animate)
    Gtk.main()
    if icon_temp is not None:
        icon_temp.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
