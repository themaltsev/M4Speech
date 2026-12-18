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
from .runtime import state_dir, worker_pid
from . import orb_bridge
from updates import CURRENT_VERSION

ROOT = Path(__file__).resolve().parents[3]
IDLE_ICON = ROOT / "resources/m4-speech.svg"
icon_temp: tempfile.TemporaryDirectory[str] | None = None
icon_directory: Path | None = None
fallback_renderer = None
fallback_motion = None
fallback_paths = []
fallback_serial = 0
fallback_error = False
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
tray_backend = "appindicator-glass"
fallback_fps = 0.0
fallback_frames = 0
fallback_fps_at = time.monotonic()
orb_config = {}
orb_pid = None
system_audio_stop = threading.Event()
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
    active_mode = mode
    status.set_label(description)
    indicator.set_title(description)
    return GLib.SOURCE_CONTINUE


def animate() -> bool:
    global fallback_serial, fallback_error, fallback_frames, fallback_fps, fallback_fps_at
    if native_ready or fallback_renderer is None or icon_directory is None:
        return GLib.SOURCE_CONTINUE
    tag = (active_mode, active_seconds, tuple(sorted(orb_config.items())))
    frame = fallback_renderer.take()
    if frame and frame[0] == tag:
        fallback_serial += 1
        path = icon_directory / f"glass-{fallback_serial:08d}.png"
        try:
            frame[1].save(path, format="PNG")
            indicator.set_icon_full(str(path), "M4Speech")
            fallback_paths.append(path)
            fallback_frames += 1
            measured_at = time.monotonic()
            elapsed = measured_at - fallback_fps_at
            if elapsed >= 1:
                fallback_fps = fallback_frames / elapsed
                fallback_frames = 0
                fallback_fps_at = measured_at
                _write_tray_health()
            # Unique paths defeat icon caches; retain recent files for
            # asynchronous shell loading, with a fixed storage bound.
            if len(fallback_paths) > 24:
                fallback_paths.pop(0).unlink(missing_ok=True)
        except OSError as error:
            if not fallback_error:
                print(f"M4Speech fallback frame: {error}", file=sys.stderr, flush=True)
                fallback_error = True
    fallback_renderer.submit(tag, (fallback_motion, dict(orb_config), active_mode,
                                    active_seconds, orb_bridge.orb_level(orb_config, orb_pid), time.monotonic()), {})
    return GLib.SOURCE_CONTINUE


def native_tick() -> bool:
    global native_ready, tray_backend
    orb_bridge.publish(orb_bridge.snapshot(orb_config, active_mode, active_seconds, orb_pid))
    ready = orb_bridge.extension_ready()
    if ready != native_ready:
        native_ready = ready
        tray_backend = "gnome-native" if ready else "appindicator-glass"
        indicator.set_status(AyatanaAppIndicator3.IndicatorStatus.PASSIVE if ready else AyatanaAppIndicator3.IndicatorStatus.ACTIVE)
        print("M4Speech orb backend: " + ("GNOME native" if ready else "shared glass AppIndicator"), flush=True)
        _write_tray_health()
        if not ready:
            animate()
    action = orb_bridge.command()
    if action == "settings": open_gui()
    elif action == "stop": stop_speech()
    elif action == "quit": quit_tray()
    return GLib.SOURCE_CONTINUE


def _write_tray_health() -> None:
    try:
        orb_bridge.atomic(state_dir() / "tray-health.json", json.dumps({
            "pid": os.getpid(), "version": CURRENT_VERSION, "renderer": tray_backend,
            "fps": (orb_bridge.extension_status() or {}).get("fps") if tray_backend == "gnome-native" else fallback_fps,
            "refresh_hz": (orb_bridge.extension_status() or {}).get("refresh_hz") if tray_backend == "gnome-native" else None,
            "at": time.monotonic(),
        }, separators=(",", ":")))
    except OSError:
        pass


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
    global icon_temp, icon_directory, restart_requested, fallback_renderer, fallback_motion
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
    from windows.orb_frames import LatestFrameRenderer
    from .orb_fallback import FallbackMotion, render_frame
    fallback_motion = FallbackMotion()
    fallback_renderer = LatestFrameRenderer(render_frame)
    print('M4Speech orb backend: shared glass AppIndicator (waiting for GNOME native)', flush=True)
    _write_tray_health()
    Config.load()
    update()
    from .system_audio_meter import start_system_audio_meter
    from windows.orb_settings import system_audio_enabled
    system_meter_thread = start_system_audio_meter(lambda: system_audio_enabled(orb_config), system_audio_stop)
    check_startup_updates()
    GLib.timeout_add(100, update)
    GLib.timeout_add(40, native_tick)
    animate()
    GLib.timeout_add(100, animate)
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
    system_audio_stop.set()
    system_meter_thread.join(timeout=1.0)
    orb_bridge.cleanup()
    if fallback_renderer is not None:
        fallback_renderer.close()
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
