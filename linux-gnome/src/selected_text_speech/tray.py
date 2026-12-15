from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import tempfile
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("AyatanaAppIndicator3", "0.1")
from gi.repository import AyatanaAppIndicator3, Gdk, GLib, Gtk

from .config import Config
from .controller import stop_speech
from .orb import render_orb_svg
from .runtime import state_dir, worker_pid
from . import orb_bridge

ROOT = Path(__file__).resolve().parents[3]
IDLE_ICON = ROOT / "resources/m4-speech.svg"
icon_temp: tempfile.TemporaryDirectory[str] | None = None
icon_directory: Path | None = None
orb_icons: dict[str, tuple[Path, ...]] = {}
orb_icon_keys: dict[str, tuple[str, str, str, int, int | None]] = {}
orb_accent = "#25C98A"
orb_idle_color = "#32B8C7"
orb_timer_color = "#FFFFFF"
orb_timer_size = 14
active_mode = ""
active_frame = -1
icon_mode = ""
active_seconds = 0
restart_requested = False
native_ready = False
orb_config = {}
orb_pid = None
frozen_seconds = 0
last_config_at = 0.0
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
    env = os.environ.copy()
    try:
        timestamp = Gtk.get_current_event_time()
        env["M4SPEECH_ACTIVATION_TIME"] = str(timestamp)
        context = Gdk.Display.get_default().get_app_launch_context()
        if timestamp:
            context.set_timestamp(timestamp)
        startup_id = context.get_startup_notify_id(None, None) or ""
        if startup_id:
            env["M4SPEECH_ACTIVATION_ID"] = startup_id
            # GTK consumes the standard startup variable on first window map.
            for entry in context.get_environment() or ():
                key, separator, value = entry.partition("=")
                if separator and key in {"XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID"}:
                    env[key] = value
            if not any(key in env for key in ("XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID")):
                key = "XDG_ACTIVATION_TOKEN" if env.get("XDG_SESSION_TYPE") == "wayland" else "DESKTOP_STARTUP_ID"
                env[key] = startup_id
    except Exception:
        env["M4SPEECH_ACTIVATION_TIME"] = "0"
        env.pop("M4SPEECH_ACTIVATION_ID", None)
    subprocess.Popen([interpreter, str(ROOT / "settings_gui.py")], cwd=str(ROOT), env=env)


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


def _read_ui_colors() -> tuple[str, str, str, int]:
    global orb_config
    root = str(ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        from settings_gui import config_path, current_values
        values = current_values(config_path())
    except Exception:
        values = {}
    orb_config = values
    accent = values.get("UI_ORB_ACTIVE_COLOR") or values.get("UI_ACCENT", "#25C98A")
    idle = values.get("UI_IDLE_COLOR", "#32B8C7")
    timer = values.get("UI_ORB_TIMER_COLOR", "#FFFFFF")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", accent):
        accent = "#25C98A"
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", idle):
        idle = "#32B8C7"
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", timer):
        timer = "#FFFFFF"
    try:
        size = max(8, min(28, int(float(values.get("UI_ORB_TIMER_SIZE", "14")))))
    except (TypeError, ValueError, OverflowError):
        size = 14
    return accent.upper(), idle.upper(), timer.upper(), size


def _refresh_orb_icons(mode: str, seconds: int) -> bool:
    """Regenerate the current indicator frames when its color or timer changes."""
    global active_frame, icon_mode
    if icon_directory is None:
        return False
    timer = None if mode == "idle" else max(0, seconds)
    key = (orb_accent, orb_idle_color, orb_timer_color, orb_timer_size, timer)
    if orb_icon_keys.get(mode) == key:
        return False
    for old_path in orb_icons.get(mode, ()):
        old_path.unlink(missing_ok=True)
    frames = range(16) if mode == "playing" else range(1)
    # AppIndicator/GNOME may cache icons by path, so changed SVG contents need
    # a new path as well (especially for the non-animated idle icon).
    color_tag = f"{orb_accent[1:]}-{orb_idle_color[1:]}-{orb_timer_color[1:]}-{orb_timer_size}"
    paths = tuple(icon_directory / f"{mode}-{color_tag}-{timer if timer is not None else 'idle'}-{frame:02d}.svg"
                  for frame in frames)
    for frame, path in enumerate(paths):
        path.write_text(
            render_orb_svg(frame, mode != "idle", orb_accent, orb_idle_color, timer,
                           orb_timer_color, orb_timer_size),
            encoding="utf-8",
        )
    orb_icons[mode] = paths
    orb_icon_keys[mode] = key
    active_frame = -1
    icon_mode = ""
    return True


def update() -> bool:
    global active_mode, active_seconds, orb_accent, orb_idle_color, orb_timer_color, orb_timer_size
    global orb_pid, frozen_seconds, native_ready, last_config_at
    pid = worker_pid()
    if pid != orb_pid:
        frozen_seconds = 0
    orb_pid = pid
    stop_item.set_sensitive(pid is not None)
    if time.monotonic() - last_config_at >= .5:
        last_config_at = time.monotonic()
        config = Config.load()
        orb_accent, orb_idle_color, orb_timer_color, orb_timer_size = _read_ui_colors()
        engine = config.engine
        engine_label = {"piper": "Piper · локально", "edge": "Edge TTS · облако"}.get(engine, engine)
        engine_item.set_label(f"Движок: {engine_label}")
        hotkey_item.set_label(f"Хоткей: {orb_config.get('HOTKEY', 'super+escape')}")
    if pid is None:
        mode = "idle"
        elapsed = 0
        active_seconds = 0
        description = "Готово"
    else:
        started = state_dir() / "worker.pid"
        try:
            elapsed = max(0, int(time.time() - started.stat().st_mtime))
        except OSError:
            elapsed = 0
        mode = "playing" if (state_dir() / "first-audio.marker").exists() else "preparing"
        if mode == "preparing" or active_mode != "playing":
            frozen_seconds = elapsed
        active_seconds = frozen_seconds if mode == "playing" else elapsed
        description = (f"Идёт озвучивание — {elapsed} с" if mode == "playing"
                       else f"Подготовка озвучивания — {elapsed} с")
    if native_ready:
        active_mode = mode
    elif mode != active_mode:
        active_mode = mode
        _refresh_orb_icons(mode, elapsed)
        _set_orb(mode, 0, f"M4Speech — {description.lower()}")
    elif _refresh_orb_icons(mode, elapsed):
        _set_orb(mode, 0, f"M4Speech — {description.lower()}")
    status.set_label(description)
    indicator.set_title(description)
    return GLib.SOURCE_CONTINUE


def animate() -> bool:
    if not native_ready and active_mode == "playing":
        frame = int(time.monotonic() * 8) % 16
        _set_orb("playing", frame, f"M4Speech — идёт озвучивание, {active_seconds} с")
    return GLib.SOURCE_CONTINUE


def native_tick() -> bool:
    global native_ready
    orb_bridge.publish(orb_bridge.snapshot(orb_config, active_mode, active_seconds, orb_pid))
    ready = orb_bridge.extension_ready()
    if ready != native_ready:
        native_ready = ready
        indicator.set_status(AyatanaAppIndicator3.IndicatorStatus.PASSIVE if ready else AyatanaAppIndicator3.IndicatorStatus.ACTIVE)
        if not ready:
            _refresh_orb_icons(active_mode, active_seconds)
            _set_orb(active_mode, 0, "M4Speech")
    action = orb_bridge.command()
    if action == "settings": open_gui()
    elif action == "stop": stop_speech()
    elif action == "quit": quit_tray()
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
    global icon_temp, icon_directory, orb_icons, restart_requested
    signal.signal(signal.SIGTERM, lambda *_: Gtk.main_quit())
    signal.signal(signal.SIGINT, lambda *_: Gtk.main_quit())

    def request_restart(*_args: object) -> None:
        global restart_requested
        if restart_requested:
            return
        restart_requested = True
        GLib.idle_add(Gtk.main_quit)

    signal.signal(signal.SIGUSR1, request_restart)
    pid_path = state_dir() / "tray.pid"
    orb_bridge.atomic(pid_path, str(os.getpid()))
    icon_temp = tempfile.TemporaryDirectory(prefix="m4speech-orb-", dir=state_dir())
    icon_directory = Path(icon_temp.name)
    Config.load()
    update()
    check_startup_updates()
    GLib.timeout_add(100, update)
    GLib.timeout_add(40, native_tick)
    GLib.timeout_add(125, animate)
    from linux_update_restart import consume_reopen
    def reopen_settings():
        if consume_reopen(ROOT):
            open_gui()
            return GLib.SOURCE_REMOVE
        if not (state_dir() / "reopen-after-update.json").exists():
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE
    GLib.timeout_add(250, reopen_settings)
    Gtk.main()
    orb_bridge.cleanup()
    if icon_temp is not None:
        icon_temp.cleanup()
    pid_path.unlink(missing_ok=True)
    if restart_requested:
        from .controller import _stop_locked
        from .runtime import launch_lock
        with launch_lock():
            _stop_locked()
        os.execv(sys.executable, [sys.executable, "-m", "selected_text_speech.tray", *sys.argv[1:]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
