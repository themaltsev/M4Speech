"""Single-instance Windows speech runtime with Tk tray and WebView settings."""
from __future__ import annotations

import asyncio
import faulthandler
import ctypes
import getpass
import hashlib
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from multiprocessing.connection import Client, Listener
from pathlib import Path

from settings_webview import WindowsSettingsController
from windows.hotkeys import HotkeyManager

ERROR_ALREADY_EXISTS = 183
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
kernel32.CreateMutexW.restype = ctypes.c_void_p
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.restype = ctypes.c_bool
kernel32.ProcessIdToSessionId.argtypes = [ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
kernel32.ProcessIdToSessionId.restype = ctypes.c_bool


def _profile_key() -> str:
    profile = os.environ.get("USERPROFILE", getpass.getuser()).casefold()
    return hashlib.sha256(profile.encode("utf-8")).hexdigest()[:16]


def _logger(speech) -> logging.Logger:
    log = logging.getLogger("m4speech")
    if log.handlers:
        return log
    log.setLevel(logging.DEBUG if os.environ.get("M4SPEECH_DEBUG") == "1" else logging.INFO)
    log_path = speech.ROOT / "logs" / "m4speech.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(log_path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s pid=%(process)d thread=%(threadName)s %(message)s"))
        log.addHandler(handler)
    except OSError:
        fallback = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "M4SPEECH" / "m4speech.log"
        fallback.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(fallback, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s pid=%(process)d thread=%(threadName)s %(message)s"))
        log.addHandler(handler)
    return log


def _show_error(log: logging.Logger, error: BaseException) -> None:
    log.error("Application startup failed", exc_info=(type(error), error, error.__traceback__))
    try:
        ctypes.windll.user32.MessageBoxW(
            None,
            "M4Speech не удалось запустить. Подробности записаны в журнал M4Speech.",
            "M4Speech",
            0x10,
        )
    except Exception:
        pass


def request_existing(command: str, pipe_name: str) -> bool:
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        try:
            with Client(pipe_name, family="AF_PIPE") as connection:
                connection.send(command)
                accepted = connection.recv() == "ok"
            if accepted and command == "settings":
                # This shortcut-launched process has foreground activation
                # rights; use them to focus the WebView, since the resident
                # tray process may not be allowed to steal focus itself.
                _activate_existing_settings_window()
            return accepted
        except (OSError, EOFError, TimeoutError):
            time.sleep(0.08)
    return False


def _activate_existing_settings_window() -> bool:
    if sys.platform != "win32":
        return False
    user32 = ctypes.windll.user32
    user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    user32.FindWindowW.restype = ctypes.c_void_p
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
    user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        hwnd = user32.FindWindowW(None, "M4Speech — Настройки")
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            return True
        time.sleep(0.05)
    return False


class Runtime:
    def __init__(self, speech, initially_hidden: bool, mutex_handle, pipe_name: str):
        self.speech = speech
        self.log = _logger(speech)
        self.hidden = initially_hidden
        self.closing = False
        self.mutex_handle = mutex_handle
        self.pipe_name = pipe_name
        self.commands: queue.Queue[tuple[str, object]] = queue.Queue()
        self.listener = Listener(pipe_name, family="AF_PIPE")
        self.stop_server = threading.Event()
        self.voice_test_status = {"running": False, "ok": False, "message": ""}
        self.diagnostic_stop = threading.Event()
        self.last_dispatch_at = time.monotonic()
        self.last_refresh_at = time.monotonic()
        self.root = None
        self.window = None
        self.icon = None
        self.activity_overlay = None
        self.output_monitor_stop = threading.Event()
        self.output_monitor_last_error = 0.0
        self.hotkey_pressed_at = 0.0
        self.activity_ready = threading.Event()
        self.activity_key = None
        self.orb_renderer = None
        self.orb_frame_tag = None
        self.orb_refresh_hz = 60
        self.orb_refresh_check = 0.0
        self.orb_frame_deadline = time.perf_counter()
        self.orb_presented = 0
        self.orb_actual_fps = 0.0
        self.orb_last_frame = None
        self.orb_demo_time = 0.0
        self.orb_demo_at = None
        self.orb_measure_at = time.monotonic()
        self.orb_timer_resolution = False
        self.orb_state_sample = None
        self.cancel_flash_until = 0.0
        self.frozen_elapsed = None
        self.activity_was_playing = False
        self.activity_finished_until = 0.0
        self.activity_finished_elapsed = 0
        self.activity_amplitude = 0.0
        self.activity_amplitude_at = time.monotonic()
        self.activity_filament_level = 0.0
        self.activity_scale_level = 0.0
        self.activity_animation_time = 0.0
        self.activity_surface_time = 0.0
        self.activity_ribbon_angles = [31.0, 123.0, 236.0, 308.0, 98.0]
        self.activity_ribbon_speed = 16.0
        self.last_activity_mode = None
        self.last_orb_meter_log_at = 0.0
        self.stop_lock = threading.Lock()
        self.current_selection_hash: str | None = None
        self.pending_hotkey_switch: dict[str, object] | None = None
        self.hotkey_queue_lock = threading.Lock()
        self.last_hotkey_queued_at = 0.0
        self.coalesced_hotkey_count = 0
        self.hotkey = HotkeyManager(
            self._enqueue_hotkey_toggle,
            press_callback=self._stop_on_hotkey_press,
            press_start_callback=self._on_hotkey_press,
        )
        self.worker_lock = threading.Lock()
        self.selection_pending = False
        self.selection_started_at = 0.0
        self.cancel_pending = False
        self.startup_warning = ""
        self.config = self.current_settings()
        self.saved = self._read_saved()
        # Older releases defaulted the idle orb to yellow. Migrate that
        # default once; a later explicit user selection remains untouched.
        if self.saved.get("UI_IDLE_COLOR", "").strip().casefold() == "#ffd43b":
            self.log.info("Migrating legacy yellow idle orb color to cyan")
            self._write_settings({"UI_IDLE_COLOR": "#32B8C7"})
        try:
            self.hotkey.apply(self.config.get("HOTKEY", "alt+esc"), self._suppression())
        except Exception as exc:
            self.log.exception("Initial hotkey registration failed (%s)", type(exc).__name__)
            self.startup_warning = "Не удалось включить хоткей. Проверь сочетание и журнал приложения."
        if self.config.get("CHECK_UPDATES_ON_STARTUP", "false").strip().lower() in {"1", "true", "yes"}:
            threading.Thread(target=self._check_startup_updates, name="m4speech-update-check", daemon=True).start()

    def _check_startup_updates(self) -> None:
        try:
            from updates import check_latest_release
            release = check_latest_release()
            if release.get("available"):
                self.commands.put(("startup_update_available", str(release.get("latest", ""))))
        except Exception as exc:
            self.log.info("Startup update check failed (%s)", type(exc).__name__)

    def _read_saved(self) -> dict[str, str]:
        saved: dict[str, str] = {}
        config_path = self.speech.CONFIG
        if self.speech.PORTABLE and not config_path.exists():
            legacy = Path(os.environ.get("APPDATA", Path.home())) / self.speech.APP / "config.env"
            if legacy.exists():
                config_path = legacy
        try:
            for line in self.speech.read_config_text(config_path).splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    saved[key.strip()] = value.strip().strip("\"'")
        except OSError:
            pass
        return saved

    def _suppression(self) -> bool:
        return self.config.get("HOTKEY_SUPPRESS", "true").strip().lower() not in {"0", "false", "no"}

    def current_settings(self) -> dict[str, str]:
        return self.speech.settings()

    def _enqueue_hotkey_toggle(self) -> None:
        """Coalesce callback bursts so one physical action cannot flood the UI queue."""
        now = time.monotonic()
        with self.hotkey_queue_lock:
            if now - self.last_hotkey_queued_at < 0.075:
                self.coalesced_hotkey_count += 1
                return
            coalesced = self.coalesced_hotkey_count
            self.coalesced_hotkey_count = 0
            self.last_hotkey_queued_at = now
        if coalesced:
            self.log.info("Coalesced repeated hotkey callbacks: %s", coalesced)
        self.commands.put(("toggle_speech", None))

    def _serve_ipc(self) -> None:
        self.log.info("IPC server loop starting")
        accept_failures = 0
        while not self.stop_server.is_set():
            try:
                conn = self.listener.accept()
            except (OSError, EOFError):
                if self.stop_server.is_set():
                    return
                # Windows named pipes can briefly reject a new client while
                # Listener recreates its single server instance. Keep the
                # resident IPC loop alive instead of permanently losing saves,
                # diagnostics, and tray activation after one transient error.
                accept_failures += 1
                if accept_failures == 1 or accept_failures % 50 == 0:
                    self.log.warning("IPC accept failed (%s); retrying", accept_failures, exc_info=True)
                time.sleep(0.08)
                continue
            accept_failures = 0
            self.log.debug("IPC client connected")
            try:
                try:
                    command = conn.recv()
                    action = command.get("m4speech_webview") if isinstance(command, dict) else None
                    (self.log.debug if isinstance(action, dict) and action.get("action") in {"get_orb_preview", "get_logs", "get_voice_test_status"} else self.log.info)("IPC request received action=%s", str(action.get("action", "unknown"))[:64] if isinstance(action, dict) else command if isinstance(command, str) and command in {"settings", "background", "quit"} else "unknown")
                except (OSError, EOFError):
                    # A client may disappear between connect/send/recv. This
                    # is per-connection failure, not a reason to stop listening.
                    if not self.stop_server.is_set():
                        self.log.debug("IPC client disconnected before response", exc_info=True)
                    continue
                try:
                    if isinstance(command, dict) and isinstance(command.get("m4speech_webview"), dict):
                        response = self._handle_webview_request(command["m4speech_webview"])
                    elif isinstance(command, str) and command in {"settings", "background", "quit"}:
                        self.commands.put((command, None))
                        response = "ok"
                    else:
                        response = "ignored"
                except Exception as exc:
                    self.log.exception("IPC request failed")
                    response = {"error": f"{type(exc).__name__}: {exc}"}
                try:
                    conn.send(response)
                    self.log.debug("IPC response sent")
                except (OSError, EOFError):
                    if not self.stop_server.is_set():
                        self.log.debug("IPC client disconnected before response", exc_info=True)
            finally:
                try:
                    conn.close()
                except OSError:
                    pass
                self.log.debug("IPC client closed")

    def _handle_webview_request(self, request: dict[str, object]) -> dict[str, object]:
        action = str(request.get("action", ""))
        if action == "get_logs":
            return {"available": True, "lines": self._recent_logs()}
        if action == "clear_logs":
            return self._clear_logs()
        if action == "runtime_status":
            return {"closing": self.closing}
        if action in {"settings_window_event", "settings_window_hidden"}:
            event = str(request.get("event", request.get("reason", "unknown")))[:32]
            self.log.info("Settings WebView event=%s; resident runtime active=%s",
                          event, not self.closing)
            if os.environ.get("M4SPEECH_DEBUG") == "1" and self.activity_overlay is not None:
                # The request is handled on the IPC worker thread. Route all
                # overlay diagnostics through Tk's main-thread dispatcher.
                self.commands.put(("overlay_debug_snapshot", f"settings-{event}"))
            return {"ok": True}
        if action == "get_state":
            from windows.orb_settings import ORB_DEFAULTS
            allowed = {*ORB_DEFAULTS, "APP_THEME", "UI_ACCENT", "UI_IDLE_COLOR", "UI_SOUNDS", "UI_SOUND_VOLUME", "PLAYBACK_CUE_VOLUME", "TTS_ENGINE", "PIPER_MODEL", "EDGE_TTS_VOICE", "WINDOWS_TTS_VOICE",
                       "MPV_PLAYBACK_SPEED", "MPV_PLAYBACK_VOLUME", "PIPER_VOLUME", "HOTKEY", "HOTKEY_SUPPRESS",
                       "CHECK_UPDATES_ON_STARTUP"}
            from updates import CURRENT_VERSION
            from settings_gui import enabled_at_startup
            settings = {key: value for key, value in self.current_settings().items() if key in allowed}
            return {"platform": "Windows", "version": CURRENT_VERSION, "settings": settings,
                    "engine_options": ["piper", "edge", "windows"], "autostart": enabled_at_startup(),
                    "status": self.status_text(), "startup_warning": self.startup_warning,
                    "capabilities": {"self_update": bool(self.speech.PORTABLE), "test_voice": True}}
        if action == "get_orb_preview":
            import base64
            import io
            from windows.tray import indicator_icon
            from windows.orb_settings import OrbSettings, active_color
            settings = self.current_settings()
            orb_settings = OrbSettings.from_config(settings)
            playing = bool(self.speech.active_pid() and self.speech.PLAYING.exists())
            finishing = not playing and time.monotonic() < self.activity_finished_until
            from windows.orb_transition import Transition
            from windows.orb_preview_timer import preview_tick
            import math
            motion_active = playing or finishing
            live_mix = getattr(self, "orb_visual_mix", float(playing))
            level = self.activity_filament_level * live_mix
            scale_level = self.activity_scale_level
            active_mix = live_mix
            timer_opacity = getattr(self, "orb_visual_timer", 0.0)
            timer_label = getattr(self, "orb_timer_label", 0)
            timer_previous = getattr(self, "orb_timer_previous", None)
            timer_tick_progress = getattr(self, "orb_timer_tick_progress", 1.0)
            animation_time, surface_time = self.activity_animation_time, self.activity_surface_time
            angles = tuple(self.activity_ribbon_angles)
            demo_now = time.monotonic()
            if not hasattr(self, "orb_preview_transition"):
                self.orb_preview_transition = Transition()
                self.orb_preview_timer_transition = Transition()
            demo_mix = self.orb_preview_transition.update(
                float(request.get("demo") is True and not playing), demo_now, orb_settings.transition_ms)
            demo_timer = self.orb_preview_timer_transition.update(
                float(request.get("demo") == "timer"), demo_now, orb_settings.timer_transition_ms)
            if demo_mix > 0 or request.get("demo") is True:
                if self.orb_demo_at is not None:
                    self.orb_demo_time += min(.25, max(0, demo_now - self.orb_demo_at)) * orb_settings.speech_speed / 100
                self.orb_demo_at = demo_now
                pulse = .1 + .9 * (.5 + .5 * math.sin(demo_now * 3.2)) ** 2
                level += (pulse - level) * demo_mix
                scale_level += (pulse - scale_level) * demo_mix
                active_mix += (1 - active_mix) * demo_mix
                # Fade the additional demo motion into and out of the live phase.
                extra = math.sin(self.orb_demo_time * 2) * demo_mix
                animation_time += extra
                surface_time += extra
                angles = tuple(a + extra * 32 for a in angles)
            else:
                self.orb_demo_at = None
                self.orb_demo_time = 0.0
            timer_opacity = max(timer_opacity, demo_timer) * (1 - demo_mix)
            if request.get("demo") == "timer":
                # Always render the actual elapsed seconds and the selected
                # per-tick animation, including while the timer fades in.
                elapsed_ms = request.get("timer_elapsed_ms")
                if elapsed_ms is None:
                    if not hasattr(self, "orb_preview_tick_started"):
                        self.orb_preview_tick_started = demo_now
                    elapsed_ms = (demo_now - self.orb_preview_tick_started) * 1000
                tick = preview_tick(elapsed_ms, orb_settings.timer_tick_ms)
                self.orb_preview_last_tick = tick
            else:
                self.orb_preview_tick_started = demo_now
                tick = getattr(self, "orb_preview_last_tick", None) if demo_timer > 0 else None
                if demo_timer <= 0:
                    self.orb_preview_last_tick = None
            if tick is not None and demo_timer > 0:
                timer_label, timer_previous, timer_tick_progress = (
                    tick.seconds, tick.previous, tick.progress)
            accent = str(request.get("accent") or active_color(settings))
            idle_color = str(request.get("idle_color") or settings.get("UI_IDLE_COLOR", "#32B8C7"))
            palette_mode = str(request.get("demo") or "")
            if palette_mode.startswith("palette-"):
                # Fixed representative states, rendered by the actual tray orb
                # rasterizer; never mutate the live orb's transition state.
                palette_active = palette_mode == "palette-active"
                palette_timer = palette_mode == "palette-timer"
                image = indicator_icon(
                    playing=palette_active, amplitude=.65 if palette_active else 0.,
                    scale_level=.65 if palette_active else 0.,
                    animation_time=1.0, surface_time=1.0,
                    orb_settings=orb_settings, accent=accent, idle_color=idle_color,
                    show_timer=palette_timer, active_mix=float(palette_active),
                    timer_opacity=float(palette_timer), elapsed_seconds=12,
                    timer_tick_progress=1.0,
                )
                buffer = io.BytesIO()
                image.save(buffer, format="PNG", optimize=False)
                return {"data_url": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii"),
                        "size": orb_settings.window_size}
            cached = self.orb_last_frame
            # Reuse the presented CPU frame instead of rendering a duplicate
            # whenever the normal preview is in the same visual state.
            if (not request.get("demo") and demo_mix == 0 and demo_timer == 0 and cached and cached[0][0] == ("playing" if playing else "idle")
                    and not finishing and cached[0][1:4] == (orb_settings, accent, idle_color)):
                image = cached[1]
            else:
                image = indicator_icon(
                    playing=motion_active, amplitude=level,
                    scale_level=scale_level, animation_time=animation_time,
                    surface_time=surface_time, orb_settings=orb_settings,
                    accent=accent, idle_color=idle_color,
                    show_timer=timer_opacity > 0, active_mix=active_mix, timer_opacity=timer_opacity,
                    ribbon_angles=angles, elapsed_seconds=timer_label,
                    timer_previous=timer_previous, timer_tick_progress=timer_tick_progress,
                )
            buffer = io.BytesIO()
            image.save(buffer, format="PNG", optimize=False)
            encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
            return {"data_url": f"data:image/png;base64,{encoded}",
                    "size": orb_settings.window_size, "offset": orb_settings.offset,
                    "demo_seconds": tick.seconds if request.get("demo") == "timer" and tick else None,
                    "fps": round(self.orb_actual_fps, 1), "target_hz": self.orb_refresh_hz}
        if action == "apply_settings":
            values = request.get("values")
            if not isinstance(values, dict):
                return {"error": "Некорректные данные настроек."}
            error = self.apply_settings({str(key): str(value) for key, value in values.items()})
            if error:
                return {"error": error}
            from windows.orb_settings import ORB_DEFAULTS
            allowed = {*ORB_DEFAULTS, "APP_THEME", "UI_ACCENT", "UI_IDLE_COLOR", "UI_SOUNDS", "UI_SOUND_VOLUME", "PLAYBACK_CUE_VOLUME", "TTS_ENGINE", "PIPER_MODEL", "EDGE_TTS_VOICE", "WINDOWS_TTS_VOICE",
                       "MPV_PLAYBACK_SPEED", "MPV_PLAYBACK_VOLUME", "PIPER_VOLUME", "HOTKEY", "HOTKEY_SUPPRESS",
                       "CHECK_UPDATES_ON_STARTUP"}
            return {"settings": {key: value for key, value in self.current_settings().items() if key in allowed}}
        if action == "test_voice":
            if self.voice_test_status["running"]:
                return {"running": True}
            if self.speech.active_pid():
                return {"error": "Сначала останови текущую озвучку."}
            self.voice_test_status = {"running": True, "ok": False, "message": ""}
            def complete(ok: bool, message: str) -> None:
                self.voice_test_status = {"running": False, "ok": ok, "message": message}
            try:
                self.test_voice(complete)
            except Exception:
                self.voice_test_status = {"running": False, "ok": False, "message": "Не удалось запустить тест голоса."}
                raise
            return {"running": True}
        if action == "get_voice_test_status":
            return dict(self.voice_test_status)
        if action == "set_hotkey_capture":
            if bool(request.get("enabled")):
                self.hotkey.begin_capture()
            else:
                self.hotkey.end_capture()
            return {"ok": True}
        if action == "get_hotkey_capture":
            return {"hotkey": self.hotkey.captured_spec()}
        if action == "set_native_theme":
            from settings_webview import SettingsApi
            return {"ok": SettingsApi().set_native_theme(str(request.get("theme", "dark")), str(request.get("accent", "#25C98A")))}
        if action == "begin_update":
            if not self.speech.PORTABLE:
                return {"error": "Эта сборка не поддерживает автоматическую установку обновлений."}
            child_pid = int(request.get("child_pid", 0) or 0)
            if not self.window or not self.window.process or child_pid != self.window.process.pid:
                return {"error": "Окно настроек обновилось или было закрыто. Повтори попытку."}
            try:
                from windows.self_update import launch_replacement
                self.window.updating = True
                launch_replacement(Path(str(request.get("download", ""))), Path(sys.executable),
                                   str(request.get("sha256", "")), wait_pids=[child_pid])
            except Exception as exc:
                self.window.updating = False
                return {"error": str(exc)}
            self.commands.put(("quit_after_update", None))
            return {"ok": True}
        return {"error": "Неизвестный запрос интерфейса."}

    def _recent_logs(self, limit: int = 400) -> list[str]:
        """Return a bounded, timestamp-ordered view of the app and speech logs."""
        app_logs = (self.speech.ROOT / "logs" / "m4speech.log",
                    Path(os.environ.get("LOCALAPPDATA", Path.home())) / "M4SPEECH" / "m4speech.log")
        sources = [("APP", path) for path in dict.fromkeys(app_logs)]
        sources.append(("TTS", self.speech.LOG))
        entries: list[tuple[str, str]] = []
        for label, path in sources:
            try:
                with path.open("rb") as stream:
                    stream.seek(0, os.SEEK_END)
                    size = stream.tell()
                    stream.seek(max(0, size - 256 * 1024))
                    chunk = stream.read().decode("utf-8", errors="replace")
                lines = chunk.splitlines()
                if size > 256 * 1024 and lines:
                    lines = lines[1:]
                entries.extend((line[:19].replace("T", " "), f"[{label}] {line}")
                               for line in lines[-limit:] if line.strip())
            except OSError:
                continue
        entries.sort(key=lambda item: item[0])
        return [line for _, line in entries[-limit:]]

    def _clear_logs(self) -> dict[str, object]:
        """Truncate runtime and speech logs without closing active speech workers."""
        app_logs = (self.speech.ROOT / "logs" / "m4speech.log",
                    Path(os.environ.get("LOCALAPPDATA", Path.home())) / "M4SPEECH" / "m4speech.log")
        paths = list(dict.fromkeys((*app_logs, self.speech.LOG)))
        if not paths:
            return {"ok": True, "cleared": 0, "warning": ""}
        logger = logging.getLogger("m4speech")
        cleared = 0
        errors: list[str] = []
        for path in paths:
            handled = False
            for handler in logger.handlers:
                if not isinstance(handler, logging.FileHandler):
                    continue
                try:
                    if Path(handler.baseFilename).resolve() != path.resolve():
                        continue
                except OSError:
                    continue
                handler.acquire()
                try:
                    handler.flush()
                    if handler.stream is None:
                        continue
                    handler.stream.seek(0)
                    handler.stream.truncate(0)
                    handled = True
                except OSError as exc:
                    errors.append(f"{path.name}: {type(exc).__name__}")
                finally:
                    handler.release()
                if handled:
                    break
            if handled:
                cleared += 1
                continue
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("", encoding="utf-8")
                cleared += 1
            except FileNotFoundError:
                # Another process may have rotated/removed a log after the
                # initial listing. Recreate an empty file for the next run.
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("", encoding="utf-8")
                    cleared += 1
                except OSError as exc:
                    errors.append(f"{path.name}: {type(exc).__name__}")
            except OSError as exc:
                errors.append(f"{path.name}: {type(exc).__name__}")
        if cleared == 0:
            return {"error": "Не удалось очистить журналы."}
        return {"ok": True, "cleared": cleared,
                "warning": "; ".join(errors) if errors else ""}

    def _dismiss_orb_context_menu(self) -> None:
        """Dismiss the popup and release its local grab, if any."""
        import tkinter as tk
        menu = getattr(self, "_orb_context_popup", None)
        self._orb_context_popup = None
        if menu is None:
            return
        try:
            if menu.grab_current() == menu:
                menu.grab_release()
            menu.destroy()
        except tk.TclError:
            pass

    def _show_orb_context_menu(self, x: int, y: int) -> None:
        """Show a topmost, dismissible menu without a system-wide mouse hook."""
        import tkinter as tk

        self._dismiss_orb_context_menu()
        popup = tk.Toplevel(self.root)
        self._orb_context_popup = popup
        popup.withdraw()
        popup.overrideredirect(True)
        popup.attributes("-topmost", True)
        popup.configure(bg="#d4d4d4")
        frame = tk.Frame(popup, bg="#f6f6f6", bd=1, relief="solid")
        frame.pack(fill="both", expand=True)

        def action(command, payload=None):
            self._dismiss_orb_context_menu()
            self.commands.put((command, payload))

        for label, command, payload in (
            ("Настройки", "settings", None),
            ("Закрыть", "quit", "orb-menu"),
        ):
            button = tk.Label(frame, text=label, anchor="w", padx=18, pady=6,
                              bg="#f6f6f6", fg="#161616", cursor="hand2")
            button.pack(fill="x", expand=True)
            button.bind("<Enter>", lambda e: e.widget.configure(bg="#e4e4e4"))
            button.bind("<Leave>", lambda e: e.widget.configure(bg="#f6f6f6"))
            button.bind("<ButtonRelease-1>", lambda e, c=command, p=payload: action(c, p))

        popup.update_idletasks()
        width, height = popup.winfo_reqwidth(), popup.winfo_reqheight()
        screen_w, screen_h = popup.winfo_screenwidth(), popup.winfo_screenheight()
        popup.geometry(f"+{max(0, min(int(x), screen_w - width))}+{max(0, min(int(y), screen_h - height))}")
        popup.deiconify()
        popup.lift()
        popup.focus_force()

        # A local Tk grab makes clicks outside the popup dismiss it. It does
        # not hook, block, or inspect the global Windows mouse event stream.
        def dismiss_if_outside(event):
            if not (popup.winfo_rootx() <= event.x_root < popup.winfo_rootx() + popup.winfo_width()
                    and popup.winfo_rooty() <= event.y_root < popup.winfo_rooty() + popup.winfo_height()):
                self._dismiss_orb_context_menu()

        popup.bind("<ButtonPress>", dismiss_if_outside, add=True)
        popup.bind("<Escape>", lambda _event: self._dismiss_orb_context_menu())
        popup.bind("<FocusOut>", lambda _event: popup.after_idle(
            lambda: self._dismiss_orb_context_menu()
            if self._orb_context_popup is popup and popup.focus_get() is None else None))
        popup.grab_set()
        self.log.info("Activity orb topmost context menu opened")

    def _notify(self, message, title="M4Speech"):
        from windows.notifications import notify
        logo = Path(getattr(sys, "_MEIPASS", self.speech.APP_DIR)) / "resources/m4-speech.png"
        notify(title, message, logo, self.log, self.icon.notify)

    def _make_tray(self) -> None:
        import pystray
        from PIL import Image

        assets = Path(getattr(sys, "_MEIPASS", self.speech.APP_DIR)) / "resources"
        icon_file = assets / "m4-speech.png"
        playing_file = assets / "m4-speech-playing.png"
        with Image.open(icon_file) as source:
            image = source.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
        with Image.open(playing_file) as source:
            playing_image = source.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)

        def command(name):
            return lambda _icon, _item: self.commands.put((name, f"system-tray:{name}"))

        self.tray_status = "Готово"
        menu = pystray.Menu(
            pystray.MenuItem("Настройки", command("settings"), default=True),
            pystray.MenuItem(lambda _item: self.tray_status, None, enabled=False),
            pystray.MenuItem(lambda _item: f"Хоткей: {self.hotkey.spec or 'не активен'}", None, enabled=False),
            pystray.MenuItem(lambda _item: f"Движок: {self.config.get('TTS_ENGINE', 'piper')}", None, enabled=False),
            pystray.MenuItem("Остановить озвучивание", command("stop_speech")),
            pystray.MenuItem("Выход", command("quit")),
        )
        self.icon = pystray.Icon("m4-speech", image, "M4Speech", menu)
        from windows.tray_overlay import TrayActivityOverlay
        self.activity_overlay = TrayActivityOverlay(self.root, self._show_orb_context_menu)
        from windows.orb_frames import LatestFrameRenderer
        from windows.tray import indicator_icon
        self.orb_renderer = LatestFrameRenderer(indicator_icon)
        self.activity_ready.set()
        self.log.info("Activity orb runtime initialized; tray icon object created")
        self.icon_waiting = image
        self.icon_playing = playing_image
        threading.Thread(target=self._tray_loop, name="m4speech-tray", daemon=True).start()

    def _tray_loop(self) -> None:
        self.log.info("System tray loop starting")
        try:
            def ready(icon):
                icon.visible = True
                self.log.info("System tray ready visible=%s", icon.visible)
            self.icon.run(setup=ready)
            self.log.info("System tray loop exited normally")
        except Exception:
            self.log.exception("System tray failed")
            self.commands.put(("tray_error", None))

    def show(self) -> None:
        self.log.info("Settings show requested source=tray-or-ipc")
        self.window.show()
        self.hidden = False

    def hide(self) -> None:
        self.log.info("Settings hide requested source=runtime")
        self.window.hide()
        self.hidden = True

    def status_text(self) -> str:
        pid = self.speech.active_pid()
        if pid:
            return "Идёт озвучивание" if self.speech.PLAYING.exists() else "Подготовка озвучивания"
        return "Приложение работает в системном трее"

    def autostart_enabled(self) -> bool:
        from settings_gui import enabled_at_startup
        return enabled_at_startup()

    def _write_settings(self, values: dict[str, str], replace: bool = False) -> None:
        ordered = {} if replace else dict(self.saved)
        ordered.update(values)
        text = "# Настройки M4Speech\n" + "".join(f"{key}={value}\n" for key, value in ordered.items())
        self.speech.CONFIG.parent.mkdir(parents=True, exist_ok=True)
        temp = self.speech.CONFIG.with_suffix(".tmp")
        temp.write_text(text, encoding="utf-8")
        temp.replace(self.speech.CONFIG)
        self.saved = ordered
        self.config = self.current_settings()

    def apply_settings(self, values: dict[str, str]) -> str | None:
        old_spec, old_suppress = self.hotkey.spec, self.hotkey.suppress
        old_saved = dict(self.saved)
        old_autostart = self.autostart_enabled()
        new_spec = values.get("HOTKEY", old_spec or "alt+esc")
        new_suppress = values.get("HOTKEY_SUPPRESS", "true").lower() not in {"0", "false", "no"}
        try:
            if (new_spec, new_suppress) != (old_spec, old_suppress):
                self.hotkey.apply(new_spec, new_suppress)
            from settings_gui import set_autostart
            new_autostart = values.get("AUTOSTART", str(old_autostart)).lower() == "true"
            if new_autostart != old_autostart:
                set_autostart(new_autostart)
            self._write_settings({key: value for key, value in values.items() if key != "AUTOSTART"})
            if self.icon:
                self.icon.update_menu()
            return None
        except Exception as exc:
            self.log.exception("Settings apply failed (%s)", type(exc).__name__)
            try:
                if old_spec:
                    self.hotkey.apply(old_spec, old_suppress)
                self._write_settings(old_saved, replace=True)
                from settings_gui import set_autostart
                set_autostart(old_autostart)
            except Exception:
                self.log.exception("Could not roll back settings")
            return f"Не удалось применить настройки: {exc}"

    def test_voice(self, callback) -> None:
        def run():
            try:
                # Test through the same isolated worker as normal hotkey speech.
                # Do not initialize pygame/COM or share playback markers in the UI process.
                proc = self.speech.start("Проверка голоса M4Speech", play_start=False, return_process=True)
                try:
                    result = proc.wait(timeout=80)
                except subprocess.TimeoutExpired:
                    self.speech.stop_speech(play_cancel=False)
                    raise RuntimeError("Тест голоса превысил время ожидания")
                message = "Тестовая фраза воспроизведена." if result == 0 else "Не получилось синтезировать тестовую фразу. Проверь журнал."
                self.commands.put(("voice_result", (callback, result == 0, message)))
            except Exception as exc:
                self.log.exception("Voice test failed (%s)", type(exc).__name__)
                self.commands.put(("voice_result", (callback, False, "Ошибка теста голоса. Подробности в журнале.")))
        threading.Thread(target=run, name="m4speech-voice-test", daemon=True).start()

    def fetch_voices(self, engine: str, callback) -> None:
        def run():
            try:
                if engine == "edge":
                    import edge_tts
                    voices = asyncio.run(edge_tts.list_voices())
                    result = {item["ShortName"]: item["ShortName"] for item in voices
                              if item.get("Locale", "").lower().startswith("ru-")}
                elif engine == "windows":
                    result = self.speech.windows_voices()
                elif engine == "piper":
                    result = self.speech.piper_models()
                else:
                    result = {}
                self.commands.put(("voices_result", (callback, result)))
            except Exception as exc:
                self.log.info("Could not refresh %s voice list (%s)", engine, type(exc).__name__)
                self.commands.put(("voices_result", (callback, {})))
        threading.Thread(target=run, name="m4speech-edge-voices", daemon=True).start()

    def pause_hotkey(self) -> None:
        self.hotkey.suspend(True)

    def resume_hotkey(self) -> None:
        try:
            self.hotkey.suspend(False)
        except Exception:
            self.log.exception("Could not resume hotkey")

    def _stop_on_hotkey_press(self) -> bool:
        """Stop at key-down, then compare the selection after the hotkey is released."""
        active_pid = self.speech.active_pid()
        if not active_pid:
            return False
        if not self.stop_lock.acquire(blocking=False):
            self.log.info("Hotkey stop ignored: another stop is already in progress pid=%s", active_pid)
            return True
        self.log.info("Hotkey stop requested pid=%s", active_pid)
        pending: dict[str, object] = {
            "selection_hash": self.current_selection_hash,
            "event": threading.Event(),
            "stopped": False,
        }
        self.pending_hotkey_switch = pending

        def stop_worker():
            stop_started = time.monotonic()
            try:
                stopped = self.speech.stop_speech(play_cancel=False)
                pending["stopped"] = stopped
                self.log.info("Hotkey stop operation completed; pid=%s stopped=%s", active_pid, stopped)
                if stopped:
                    self.current_selection_hash = None
                self.log.info("Hotkey stop finished pid=%s stopped=%s elapsed_ms=%.0f",
                              active_pid, stopped, (time.monotonic() - stop_started) * 1000)
            except Exception:
                self.log.exception("Immediate speech stop failed")
            finally:
                pending["event"].set()
                self.stop_lock.release()

        try:
            threading.Thread(target=stop_worker, name="m4speech-stop-speech", daemon=True).start()
            # Let HotkeyManager invoke us again after the key and modifiers are
            # released; reading a selection while Ctrl/Alt is still down can
            # interfere with clipboard-based selection capture.
            return False
        except Exception:
            self.stop_lock.release()
            self.pending_hotkey_switch = None
            self.log.exception("Could not start immediate speech stop")
            return False

    def _on_hotkey_press(self, started_at: float) -> None:
        """Start the preparation timer at the first key-down event."""
        self.hotkey_pressed_at = started_at
        self.selection_started_at = 0.0
        self.frozen_elapsed = None
        self.log.info("Hotkey press detected; spec=%s; preparation timer started", self.hotkey.spec)

    def _stop_from_menu(self) -> bool:
        """Manual tray Stop never replaces speech from the current selection."""
        if not self.speech.active_pid() or not self.stop_lock.acquire(blocking=False):
            self.log.info("Manual stop ignored; no active speech or stop already in progress")
            return False
        self.log.info("Manual speech stop requested")

        def stop_worker():
            try:
                stopped = self.speech.stop_speech()
                self.log.info("Manual speech stop finished; stopped=%s", stopped)
                if stopped:
                    self.current_selection_hash = None
            except Exception:
                self.log.exception("Tray stop failed")
                stopped = False
            finally:
                self.stop_lock.release()
            self.commands.put(("speech_stopped", stopped))

        try:
            threading.Thread(target=stop_worker, name="m4speech-tray-stop", daemon=True).start()
        except Exception:
            self.stop_lock.release()
            self.log.exception("Could not start tray stop")
            return False
        return True

    def _toggle_speech(self) -> None:
        pending = self.pending_hotkey_switch
        if pending is not None:
            self.log.info("Hotkey released after stop; checking whether selection changed")
            self.pending_hotkey_switch = None
            self.selection_pending = True
            self.selection_started_at = self.hotkey_pressed_at or time.time()
            self.hotkey_pressed_at = 0.0
            self.cancel_flash_until = 0.0
            self.frozen_elapsed = None
            self.cancel_pending = False
            self._update_activity()

            def read_replacement():
                switched = False
                stopped = False
                with self.worker_lock:
                    try:
                        # Verified process-tree termination can legitimately take
                        # several seconds; never abandon the replacement selection
                        # while the old worker is still being stopped.
                        pending["event"].wait()
                        stopped = bool(pending["stopped"])
                        if self.closing:
                            return
                        if not stopped and self.speech.active_pid():
                            return
                        from windows.clipboard import selected_text
                        text = selected_text(self.hotkey).strip()
                        self.log.info("Post-stop selection capture completed; characters=%s", len(text))
                        old_hash = pending["selection_hash"]
                        digest = hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None
                        self.log.info("Post-stop selection: stopped=%s present=%s unchanged=%s",
                                      stopped, bool(text), bool(text) and digest == old_hash)
                        should_start = bool(text) and (
                            not stopped or old_hash is None or digest != old_hash
                        )
                        if should_start and not self.cancel_pending and not self.closing:
                            self.log.info("Replacement speech start requested")
                            worker_pid = self.speech.start(text)
                            self.current_selection_hash = digest
                            switched = True
                            self.log.info("Hotkey selection changed; speech restarted pid=%s", worker_pid)
                    except Exception as exc:
                        self.log.exception("Selection toggle failed (%s)", type(exc).__name__)
                        self.commands.put(("notify_error", None))
                    finally:
                        self.selection_pending = False
                if stopped and not switched:
                    from windows.cues import play
                    play("speech-cancel", self.config.get("PLAYBACK_CUE_VOLUME", "1.0"))
                    self.commands.put(("speech_stopped", True))

            threading.Thread(target=read_replacement, name="m4speech-selection-toggle", daemon=True).start()
            return

        active = self.speech.active_pid()
        self.log.info("Toggle command received; active_worker=%s", bool(active))
        if active:
            self._stop_on_hotkey_press()
            return

        if self.selection_pending:
            already_cancelled = self.cancel_pending
            self.log.info("Hotkey pressed while selection is pending; cancellation_already_requested=%s",
                          already_cancelled)
            self.hotkey_pressed_at = 0.0
            self.cancel_pending = True
            if not already_cancelled:
                self._flash_cancel()
                if self.speech.active_pid():
                    self._stop_on_hotkey_press()
                else:
                    from windows.cues import play
                    play("speech-cancel", self.config.get("PLAYBACK_CUE_VOLUME", "1.0"))
            return
        self.selection_pending = True
        self.selection_started_at = self.hotkey_pressed_at or time.time()
        self.log.info("Selection capture started; timer_origin=%.3f", self.selection_started_at)
        self.hotkey_pressed_at = 0.0
        self.cancel_flash_until = 0.0
        self.frozen_elapsed = None
        self.cancel_pending = False
        self._update_activity()

        def read_and_speak():
            with self.worker_lock:
                if self.closing:
                    self.selection_pending = False
                    return
                if self.speech.active_pid():
                    self.selection_pending = False
                    return
                try:
                    from windows.clipboard import selected_text
                    text = selected_text(self.hotkey)
                    self.log.info("Selection capture completed; characters=%s", len(text.strip()))
                    if self.cancel_pending or self.closing:
                        self.selection_pending = False
                        return
                    if not text:
                        self.log.info("Selection capture returned no text")
                        self.commands.put(("notify_empty", None))
                        self.selection_pending = False
                        return
                    self.log.info("Speech start requested; engine=%s", self.config.get("TTS_ENGINE", "piper"))
                    worker_pid = self.speech.start(text)
                    self.current_selection_hash = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()
                    self.log.info("Selection accepted; speech worker started pid=%s", worker_pid)
                    if self.cancel_pending:
                        stopped = self.speech.stop_speech()
                        self.log.info("Pending toggle stop completed; stopped=%s", stopped)
                    self.selection_pending = False
                except Exception as exc:
                    self.log.exception("Selection/speech start failed (%s)", type(exc).__name__)
                    self.commands.put(("notify_error", None))
                    self.selection_pending = False
        threading.Thread(target=read_and_speak, name="m4speech-selection", daemon=True).start()

    def _dispatch(self) -> None:
        self.last_dispatch_at = time.monotonic()
        try:
            while True:
                command, payload = self.commands.get_nowait()
                if command == "overlay_debug_snapshot":
                    if self.activity_overlay:
                        self.activity_overlay.log_debug_snapshot(str(payload))
                elif command == "settings":
                    self.show()
                elif command == "background":
                    self.hide()
                elif command == "toggle_speech":
                    self._toggle_speech()
                elif command == "stop_speech":
                    self._stop_from_menu()
                elif command == "speech_stopped":
                    if payload and not self.speech.active_pid():
                        self._flash_cancel()
                elif command == "notify_empty":
                    if self.icon:
                        self.log.info("Native notification requested: selection is empty")
                        try:
                            self._notify(
                                f"Выдели текст и снова нажми {self.hotkey.spec or 'горячую клавишу'}",
                                "Текст не выделен",
                            )
                        except Exception:
                            self.log.exception("Native empty-selection notification failed")
                elif command == "notify_error":
                    if self.icon:
                        self._notify("Не удалось начать озвучивание. Проверь журнал.", "M4Speech")
                elif command == "startup_update_available":
                    if self.icon:
                        self._notify(f"Доступна версия {payload}. Открой настройки, чтобы посмотреть обновление.", "M4Speech")
                elif command == "update_result":
                    window, result, error = payload
                    window.finish_update_check(result, error)
                elif command == "update_progress":
                    window, percent = payload
                    window.update_progress(percent)
                elif command == "update_downloaded":
                    window, path, result, error = payload
                    window.finish_update_download(path, result, error)
                elif command == "voices_result":
                    callback, voices = payload
                    callback(voices)
                elif command == "voice_result":
                    callback, ok, message = payload
                    callback(ok, message)
                elif command == "tray_error":
                    self.show()
                elif command == "quit_after_update":
                    self.root.after(500, lambda: self.commands.put(("quit", "update")))
                elif command == "quit":
                    self.close(reason=str(payload or "unknown"))
                    return
        except queue.Empty:
            pass
        self.root.after(60, self._dispatch)

    def _flash_cancel(self):
        self.cancel_flash_until = time.monotonic() + 0.5
        self._update_activity()

    def _update_activity(self):
        if not self.activity_ready.is_set():
            return
        import math

        # Do not probe process/file state at the full display refresh rate.
        sample = getattr(self, "orb_state_sample", None)
        sampled_now = time.monotonic()
        if sample is None or sampled_now - sample[0] >= .025:
            pid = self.speech.active_pid()
            playing = bool(pid and self.speech.PLAYING.exists())
            from windows.audio_level import read_level
            from windows.orb_settings import system_audio_enabled
            system_audio = system_audio_enabled(self.config)
            raw = read_level(self.speech.AUDIO_LEVEL) if (playing or system_audio) and hasattr(self.speech, "AUDIO_LEVEL") else 0.0
            if getattr(self, "orb_renderer", None) is not None:
                self.orb_state_sample = (sampled_now, pid, playing, raw)
        else:
            _, pid, playing, raw = sample
        preparing = self.selection_pending or pid is not None or bool(self.hotkey_pressed_at)
        monotonic_now = time.monotonic()
        cancelled = monotonic_now < self.cancel_flash_until
        if playing:
            self.activity_was_playing = True
            self.activity_finished_until = 0.0
            self.activity_finished_elapsed = 0
        elif self.activity_was_playing and not self.selection_pending:
            self.activity_was_playing = False
            self.activity_finished_until = 0.0 if cancelled else monotonic_now + 1.0
        finishing = not playing and monotonic_now < self.activity_finished_until and not cancelled
        from windows.orb_settings import OrbSettings, active_color
        from windows.orb_transition import Transition
        orb_settings = OrbSettings.from_config(self.config)
        if not hasattr(self, "orb_active_transition"):
            self.orb_active_transition = Transition()
            self.orb_timer_transition = Transition()
            self.orb_timer_label = 0
            self.orb_timer_previous = None
            self.orb_timer_tick_at = 0.0
            self.orb_timer_tick_progress = 1.0
        from windows.orb_settings import system_audio_enabled
        system_audio = system_audio_enabled(self.config)
        raw_amplitude = raw
        amplitude_at = time.monotonic()
        current_amplitude = getattr(self, "activity_amplitude", 0.0)
        previous_at = getattr(self, "activity_amplitude_at", amplitude_at)
        amplitude_delta = min(0.25, max(0.001, amplitude_at - previous_at))
        response_time = 0.055 if raw_amplitude > current_amplitude else 0.12
        self.activity_amplitude = current_amplitude + (raw_amplitude - current_amplitude) * (
            1.0 - math.exp(-amplitude_delta / response_time)
        )
        self.activity_amplitude_at = amplitude_at
        # The speech state owns the timer. System playback only drives the orb:
        # a short hold protects transitions from dropping between quiet beats.
        if system_audio and raw_amplitude > 0.025:
            self.last_system_audio_at = monotonic_now
        system_reacting = bool(system_audio and
                               monotonic_now - getattr(self, "last_system_audio_at", -10.) < 0.3)
        audio_reacting = (playing or system_reacting) and not cancelled
        active_mix = self.orb_active_transition.update(float(audio_reacting), monotonic_now, orb_settings.transition_ms)
        amplitude = self.activity_amplitude if audio_reacting and self.activity_amplitude > 0.025 else 0.0
        filament_level = getattr(self, "activity_filament_level", 0.0)
        filament_response = 0.065 if amplitude > filament_level else 0.7
        filament_level += (amplitude - filament_level) * (1.0 - math.exp(-amplitude_delta / filament_response))
        self.activity_filament_level = filament_level
        scale_level = getattr(self, "activity_scale_level", 0.0)
        scale_target = raw_amplitude if audio_reacting else 0.0
        # Fast attack captures syllable peaks; soft release avoids jitter.
        scale_response = 0.065 if scale_target > scale_level else (0.19 if audio_reacting else max(.065, orb_settings.transition_ms / 3000))
        scale_level += (scale_target - scale_level) * (1.0 - math.exp(-amplitude_delta / scale_response))
        self.activity_scale_level = scale_level
        last_meter_log_at = getattr(self, "last_orb_meter_log_at", 0.0)
        if playing and monotonic_now - last_meter_log_at >= 1.0:
            self.last_orb_meter_log_at = monotonic_now
            getattr(self, "log", logging.getLogger("m4speech")).info(
                "Activity orb meter: raw=%.3f filtered=%.3f", raw_amplitude, filament_level)
        drive = max(0.0, min(1.0, filament_level)) ** 0.8
        motion_active = playing or finishing or system_reacting
        speed_factor = (orb_settings.idle_speed + (orb_settings.speech_speed - orb_settings.idle_speed) * active_mix) / 100
        animation_rate = (.24 + (.76 + drive * .65 * orb_settings.intensity / 100) * active_mix) * speed_factor
        self.activity_animation_time = getattr(self, "activity_animation_time", 0.0) + amplitude_delta * animation_rate
        # Port cPush's shared audio-reactive angular velocity and five
        # independent ribbon speed factors to the continuously rendered tray orb.
        animation_delta = amplitude_delta * speed_factor
        self.activity_surface_time = getattr(self, "activity_surface_time", 0.0) + animation_delta
        voice_drive = amplitude ** 1.15
        target_speed = 16.0 + voice_drive * 190.0 / 1.4 * orb_settings.intensity / 100
        self.activity_ribbon_speed = getattr(self, "activity_ribbon_speed", 16.0)
        self.activity_ribbon_angles = getattr(self, "activity_ribbon_angles", [31.0, 123.0, 236.0, 308.0, 98.0])
        speed_response = 1.4 if target_speed > self.activity_ribbon_speed else 0.45
        self.activity_ribbon_speed += (target_speed - self.activity_ribbon_speed) * (
            1.0 - math.exp(-speed_response * amplitude_delta)
        )
        ribbon_speed_factors = (0.97, 1.03, 1.01, 0.99, 1.02)
        for index, factor in enumerate(ribbon_speed_factors):
            from windows.tray import _simplex3d
            noise = _simplex3d(self.activity_surface_time * (0.08 + index * .004),
                               17.3 + index * 11, 39.1 + index * 7, 507)
            self.activity_ribbon_angles[index] += self.activity_ribbon_speed * factor * (1 + .04 * noise) * animation_delta
        started = self.selection_started_at or self.hotkey_pressed_at
        if not started and pid:
            try:
                started = float(self.speech.STARTED.read_text(encoding="ascii"))
            except (OSError, ValueError):
                pass
        elapsed = max(0, int(time.time() - started)) if started else 0
        if playing:
            if self.frozen_elapsed is None:
                try:
                    playback_started = float(self.speech.PLAYING.read_text(encoding="ascii"))
                except (OSError, ValueError):
                    playback_started = time.time()
                self.frozen_elapsed = max(0, int(playback_started - started)) if started else 0
            elapsed = self.frozen_elapsed
        if finishing:
            # Keep the last playback timer visible while the orb fades out.
            elapsed = self.activity_finished_elapsed
        elif playing:
            self.activity_finished_elapsed = elapsed
        # A worker may spend a short time exiting after removing PLAYING.
        # Do not show a second yellow preparation phase during that teardown.
        if self.frozen_elapsed is not None and not playing and not self.selection_pending:
            preparing = False
        visible = True  # Keep the orb in the notification area while idle.
        if not preparing and not playing and not finishing and not cancelled:
            elapsed = 0
            self.activity_finished_elapsed = 0
            if pid is None:
                self.selection_started_at = 0.0
        timer_visible = preparing and not playing and not cancelled
        timer_opacity = self.orb_timer_transition.update(float(timer_visible), monotonic_now, orb_settings.timer_transition_ms)
        if timer_visible:
            if elapsed != self.orb_timer_label:
                self.orb_timer_previous = self.orb_timer_label if self.orb_timer_tick_at else None
                self.orb_timer_label = elapsed
                self.orb_timer_tick_at = monotonic_now
            self.orb_timer_tick_progress = (min(1.0, (monotonic_now - self.orb_timer_tick_at) * 1000 / orb_settings.timer_tick_ms)
                                            if orb_settings.timer_tick_ms else 1.0)
        elif timer_opacity <= 0:
            self.orb_timer_previous = None
            self.orb_timer_tick_at = 0.0
            self.orb_timer_tick_progress = 1.0
        self.orb_visual_mix = active_mix
        self.orb_visual_timer = timer_opacity
        accent_color = active_color(self.config)
        idle_color = self.config.get("UI_IDLE_COLOR", "#32B8C7")
        frame_phase = round(self.activity_surface_time, 6) if speed_factor else 0
        key = (visible, cancelled, playing if not cancelled else False,
               round(filament_level, 3), elapsed if not cancelled else 0,
               frame_phase,
               accent_color, idle_color, orb_settings, round(scale_level, 3), preparing,
               round(active_mix, 5), round(timer_opacity, 5), self.orb_timer_label,
               self.orb_timer_previous, round(self.orb_timer_tick_progress, 4))
        if key == self.activity_key:
            # Even without a new animation frame, Windows may have hidden
            # the native overlay HWND during settings minimize/close.
            # Keep its visibility independent of the settings WebView.
            if self.activity_overlay:
                self.activity_overlay.ensure_visible()
            return
        self.activity_key = key
        if cancelled:
            state = "Озвучивание остановлено"
        elif playing:
            state = f"Идёт озвучивание — подготовка {elapsed} с"
        elif preparing:
            state = f"Подготовка озвучивания — {elapsed} с"
        else:
            state = "Готово"
            if pid is None:
                self.frozen_elapsed = None
        self.tray_status = state
        mode = "cancelled" if cancelled else "playing" if playing else "preparing" if preparing else "idle"
        if mode != getattr(self, "last_activity_mode", None):
            self.last_activity_mode = mode
            getattr(self, "log", logging.getLogger("m4speech")).info(
                "Activity orb state changed: %s", mode)
        title = f"M4Speech — {state.lower()}"
        if getattr(self.icon, "title", None) != title:
            self.icon.title = title
        from windows.tray import indicator_icon
        try:
            self.activity_overlay.configure_orb(orb_settings.window_size, orb_settings.offset)
            args = (self.orb_timer_label, motion_active and not cancelled, cancelled,
                    filament_level * active_mix,
                    self.activity_animation_time, scale_level)
            kwargs = dict(accent=accent_color, idle_color=idle_color,
                          show_timer=preparing and not playing,
                          ribbon_angles=tuple(self.activity_ribbon_angles),
                          surface_time=self.activity_surface_time, orb_settings=orb_settings,
                          active_mix=active_mix, timer_opacity=timer_opacity,
                          timer_previous=self.orb_timer_previous,
                          timer_tick_progress=self.orb_timer_tick_progress)
            renderer = getattr(self, "orb_renderer", None)
            if renderer is None:
                self.activity_overlay.set_indicator(indicator_icon(*args, **kwargs), visible)
            else:
                tag = (mode, orb_settings, accent_color, idle_color, visible)
                self.orb_frame_tag = tag
                renderer.submit(tag, args, kwargs)
        except Exception:
            self.log.exception("Activity orb render request failed mode=%s", mode)

    def _refresh_tray(self) -> None:
        from windows.orb_frames import monitor_refresh_rate, next_frame_delay
        self.last_refresh_at = time.monotonic()
        try:
            if self.activity_overlay and self.last_refresh_at >= self.orb_refresh_check:
                hz = monitor_refresh_rate(self.activity_overlay._window_hwnd)
                if hz != self.orb_refresh_hz:
                    self.log.info("Orb display target changed: %s Hz", hz)
                    self.orb_refresh_hz = hz
                self.orb_refresh_check = self.last_refresh_at + 2
            self._update_activity()
            if self.orb_renderer:
                frame = self.orb_renderer.take()
                if frame and frame[0] == self.orb_frame_tag:
                    self.activity_overlay.set_indicator(frame[1], frame[0][-1])
                    self.orb_last_frame = frame
                    self.orb_presented += 1
            if self.last_refresh_at - self.orb_measure_at >= 2:
                self.orb_actual_fps = self.orb_presented / (self.last_refresh_at - self.orb_measure_at)
                self.log.debug("Orb submitted FPS=%.1f target=%d backend=CPU",
                               self.orb_actual_fps, self.orb_refresh_hz)
                self.orb_presented = 0
                self.orb_measure_at = self.last_refresh_at
        except Exception:
            self.log.exception("Tray status update failed")
        if not self.closing:
            self.orb_frame_deadline, delay = next_frame_delay(
                self.orb_frame_deadline, time.perf_counter(), self.orb_refresh_hz)
            self.root.after(delay, self._refresh_tray)

    def _diagnostic_heartbeat(self) -> None:
        while not self.diagnostic_stop.wait(5):
            now = time.monotonic()
            threads = {thread.name for thread in threading.enumerate() if thread.is_alive()}
            self.log.info("Runtime heartbeat closing=%s dispatch_age=%.2fs refresh_age=%.2fs tray_thread=%s ipc_thread=%s tray_visible=%s", self.closing, now - self.last_dispatch_at, now - self.last_refresh_at, "m4speech-tray" in threads, "m4speech-ipc" in threads, getattr(self.icon, "visible", None))

    def close(self, reason: str = "runtime request") -> None:
        self.log.info("M4Speech runtime shutdown requested reason=%s", reason)
        self.closing = True
        self._dismiss_orb_context_menu()
        self.output_monitor_stop.set()
        self.diagnostic_stop.set()
        if self.orb_renderer:
            self.orb_renderer.close()
        if self.orb_timer_resolution:
            ctypes.windll.winmm.timeEndPeriod(1)
            self.orb_timer_resolution = False
        try:
            if self.window:
                self.window.close()
            self.hotkey.close()
            self.speech.stop_speech()
            if self.activity_overlay:
                self.activity_overlay.close()
            if self.icon:
                self.icon.stop()
            self.stop_server.set()
            try:
                self.listener.close()
            except Exception:
                pass
        except Exception:
            self.log.exception("Shutdown cleanup failed")
        finally:
            try:
                self.root.destroy()
            except Exception:
                pass
            if self.mutex_handle:
                kernel32.CloseHandle(self.mutex_handle)
                self.mutex_handle = None
            self.log.info("M4Speech runtime shutdown finished")

    def run(self) -> int:
        import tkinter as tk
        self.log.info("M4Speech runtime starting pid=%s initially_hidden=%s", os.getpid(), self.hidden)
        from windows.notifications import set_process_identity
        set_process_identity(self.log)
        self.root = tk.Tk()
        self.root.report_callback_exception = lambda typ, value, tb: self.log.error(
            "GUI callback failed", exc_info=(typ, value, tb)
        )
        self.window = WindowsSettingsController(self.pipe_name)
        self.root.withdraw()
        self._make_tray()
        from windows.audio_level import monitor_system_output

        def report_output_error(error, stage):
            now = time.monotonic()
            if now - self.output_monitor_last_error >= 30.0:
                self.output_monitor_last_error = now
                self.log.info("WASAPI output meter unavailable at %s (%s: %s)",
                              stage, type(error).__name__, error)

        threading.Thread(
            target=monitor_system_output,
            args=(self.speech.AUDIO_LEVEL, self.speech.PLAYING, self.output_monitor_stop,
                  report_output_error,
                  lambda: self.config.get("UI_ORB_SYSTEM_AUDIO", "false").lower() == "true"),
            name="m4speech-wasapi-output-meter", daemon=True,
        ).start()
        threading.Thread(target=self._serve_ipc, name="m4speech-ipc", daemon=True).start()
        threading.Thread(target=self._diagnostic_heartbeat, name="m4speech-diagnostics", daemon=True).start()
        self.root.after(60, self._dispatch)
        self.orb_timer_resolution = ctypes.windll.winmm.timeBeginPeriod(1) == 0
        self.orb_frame_deadline = time.perf_counter()
        self.root.after(1, self._refresh_tray)
        if not self.hidden:
            self.show()
        try:
            self.log.info("Tk mainloop entering")
            self.root.mainloop()
            self.log.info("Tk mainloop returned closing=%s", self.closing)
        except Exception as exc:
            _show_error(self.log, exc)
            self.close(reason="runtime exception")
            return 1
        return 0


def run_application(speech, background: bool = False, settings: bool = False) -> int:
    from settings_gui import migrate_autostart_shortcut
    from updates import CURRENT_VERSION
    try:
        from build_identity import COMMIT_SHA
    except Exception:
        COMMIT_SHA = "unknown"
    migrate_autostart_shortcut()
    log = _logger(speech)
    run_id = uuid.uuid4().hex
    def thread_error(args):
        log.error("Unhandled thread exception", exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
    threading.excepthook = thread_error
    try:
        crash_path = Path(next(h.baseFilename for h in log.handlers if isinstance(h, logging.FileHandler))).with_name(f"m4speech-crash-{run_id}.log")
        crash_stream = crash_path.open("a", encoding="utf-8")
        faulthandler.enable(file=crash_stream, all_threads=True)
        # Keep the stream alive for the lifetime of the interpreter.
        log._crash_stream = crash_stream
    except Exception:
        log.exception("Crash diagnostics initialization failed")
    session_id = "unknown"
    if os.name == "nt":
        current_session = ctypes.c_ulong()
        if kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(current_session)):
            session_id = str(current_session.value)
    log.info(
        "Application entry version=%s commit=%s exe=%s pid=%s ppid=%s session_id=%s run_id=%s frozen=%s",
        CURRENT_VERSION, COMMIT_SHA, Path(sys.executable).resolve(), os.getpid(),
        os.getppid(), session_id, run_id, getattr(sys, "frozen", False),
    )
    log.info("Crash diagnostics file=%s", crash_path)
    key = _profile_key()
    mutex_name = f"Local\\M4Speech-{key}"
    pipe_name = rf"\\.\pipe\M4Speech-{key}"
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, mutex_name)
    if not handle:
        error = OSError(ctypes.get_last_error(), "CreateMutexW failed")
        _show_error(log, error)
        return 1
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        # A second launch (including a tray/background shortcut) should reuse
        # the resident runtime and bring its settings GUI forward, never replace it.
        accepted = request_existing("settings", pipe_name)
        log.info("Existing runtime activation accepted=%s", accepted)
        return 0
    try:
        runtime = Runtime(speech, initially_hidden=background and not settings,
                          mutex_handle=handle, pipe_name=pipe_name)
        return runtime.run()
    except Exception as exc:
        _show_error(log, exc)
        kernel32.CloseHandle(handle)
        return 1
