"""M4Speech's cross-platform WebView settings frontend and native API."""
from __future__ import annotations

import asyncio
import atexit
import base64
import ctypes
import io
import json
import logging
import os
import platform
import re
import signal
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from multiprocessing.connection import Client
from pathlib import Path
from typing import Any

from updates import (CURRENT_VERSION, RELEASES_PAGE, check_latest_release,
                     download_linux_update, download_windows_update)

ROOT = Path(__file__).resolve().parent
_settings_lock_file = None
_settings_pid_file: Path | None = None
_settings_activation_socket: socket.socket | None = None
_settings_activation_path: Path | None = None
_linux_glib = None
_linux_window = None
_linux_activation_pending = False
_linux_activation_time = 0
_linux_activation_id = ""


def _reactivate_linux_settings(activation_time: int = 0, activation_id: str = "") -> None:
    global _linux_activation_pending, _linux_activation_time, _linux_activation_id
    if _linux_glib is None or _linux_window is None:
        _linux_activation_pending = True
        _linux_activation_time = activation_time
        _linux_activation_id = activation_id
        return
    def show_window() -> bool:
        try:
            native = _linux_window.native
            if native is None:
                return True
            if activation_id:
                # On Wayland, a recent input timestamp alone cannot activate
                # another client's surface. Transfer the token made by the
                # tray's actual menu click before asking GTK to present it.
                try:
                    native.set_startup_id(activation_id)
                except Exception:
                    logging.getLogger("m4speech").warning(
                        "GTK could not apply the window activation token", exc_info=True
                    )
            if not native.get_visible():
                native.show_all()
            if native.get_iconified():
                native.deiconify()
            if activation_time > 0:
                native.present_with_time(activation_time)
            else:
                native.present()
        except Exception:
            logging.getLogger("m4speech").exception("Could not reactivate settings window")
        return False
    _linux_glib.idle_add(show_window)


def _serve_linux_activation(server: socket.socket) -> None:
    while True:
        try:
            connection, _ = server.accept()
        except OSError:
            return
        with connection:
            try:
                payload = connection.recv(4096).decode("utf-8", errors="ignore").strip()
                try:
                    message = json.loads(payload)
                    activation_time = max(0, int(message.get("time", 0)))
                    activation_id = str(message.get("startup_id", ""))[:2048]
                except (AttributeError, TypeError, ValueError, json.JSONDecodeError):
                    activation_time, activation_id = max(0, int(payload or "0")), ""
            except (OSError, ValueError):
                activation_time = 0
                activation_id = ""
        _reactivate_linux_settings(activation_time, activation_id)


def _request_linux_activation(path: Path, activation_time: int, activation_id: str = "") -> bool:
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(0.25)
                client.connect(str(path))
                payload = json.dumps({"time": max(0, activation_time), "startup_id": activation_id})
                client.sendall(payload.encode("utf-8"))
            return True
        except OSError:
            time.sleep(0.05)
    return False


def _acquire_linux_settings_instance() -> bool:
    """Keep one settings WebView per user and reactivate it from tray launches."""
    global _settings_lock_file, _settings_pid_file, _settings_activation_socket, _settings_activation_path
    if not sys.platform.startswith("linux"):
        return True
    import fcntl
    runtime = ROOT / ".runtime"
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = runtime / "settings-gui.lock"
    pid_path = runtime / "settings-gui.pid"
    activation_path = runtime / "settings-gui.sock"
    handle = lock_path.open("a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        try:
            activation_time = int(os.environ.get("M4SPEECH_ACTIVATION_TIME", "0"))
        except ValueError:
            activation_time = 0
        activation_id = os.environ.get("M4SPEECH_ACTIVATION_ID", "")[:2048]
        _request_linux_activation(activation_path, activation_time, activation_id)
        return False
    handle.seek(0)
    handle.truncate()
    handle.write(f"{os.getpid()}\n")
    handle.flush()
    _settings_lock_file, _settings_pid_file = handle, pid_path
    pid_path.write_text(f"{os.getpid()}\n", encoding="ascii")
    pid_path.chmod(0o600)
    activation_path.unlink(missing_ok=True)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(str(activation_path))
        activation_path.chmod(0o600)
        server.listen(4)
    except OSError:
        server.close()
        handle.close()
        pid_path.unlink(missing_ok=True)
        raise
    _settings_activation_socket, _settings_activation_path = server, activation_path
    threading.Thread(target=_serve_linux_activation, args=(server,),
                     name="m4speech-settings-activation", daemon=True).start()
    def release() -> None:
        try:
            if pid_path.read_text(encoding="ascii").strip() == str(os.getpid()):
                pid_path.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            server.close()
            activation_path.unlink(missing_ok=True)
        except OSError:
            pass
        handle.close()
    atexit.register(release)
    return True


def frontend_path() -> Path:
    return Path(getattr(sys, "_MEIPASS", ROOT)) / "frontend" / "index.html"


def _hide_native_settings_window(process_id: int) -> bool:
    """Hide the settings HWND without turning a close request into process exit."""
    if os.name != "nt":
        return False
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    user32.EnumWindows.argtypes = [callback_type, ctypes.c_void_p]
    user32.EnumWindows.restype = ctypes.c_bool
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.ShowWindow.restype = ctypes.c_bool
    hidden = False

    def hide(hwnd, _):
        nonlocal hidden
        window_pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
        title = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title, len(title))
        if window_pid.value == process_id and title.value == "M4Speech — Настройки":
            user32.ShowWindow(hwnd, 0)  # SW_HIDE; keep the WebView process resident.
            hidden = True
        return True

    user32.EnumWindows(callback_type(hide), None)
    return hidden


def _exclude_framework_windows_from_task_switcher() -> int:
    """Hide WebView/.NET helper windows from Alt+Tab without hiding them."""
    if os.name != "nt":
        return 0
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    enum_windows = user32.EnumWindows
    enum_windows.argtypes = [callback_type, ctypes.c_void_p]
    enum_windows.restype = ctypes.c_bool
    get_window_pid = user32.GetWindowThreadProcessId
    get_window_pid.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    get_window_pid.restype = ctypes.c_ulong
    get_title = user32.GetWindowTextW
    get_title.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    get_title.restype = ctypes.c_int
    get_long = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    set_long = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    get_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
    get_long.restype = ctypes.c_ssize_t
    set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    set_long.restype = ctypes.c_ssize_t
    set_pos = user32.SetWindowPos
    set_pos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                        ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    set_pos.restype = ctypes.c_bool

    owner_pid = os.getpid()
    hidden = 0

    def inspect(hwnd, _lparam):
        nonlocal hidden
        pid = ctypes.c_ulong()
        get_window_pid(hwnd, ctypes.byref(pid))
        if pid.value != owner_pid:
            return True
        title_buffer = ctypes.create_unicode_buffer(256)
        get_title(hwnd, title_buffer, len(title_buffer))
        title = title_buffer.value.casefold()
        if not title.startswith(("gdi+ window", ".net-broadcasteventwindow")):
            return True
        exstyle = get_long(hwnd, -20)  # GWL_EXSTYLE
        new_exstyle = (exstyle | 0x00000080) & ~0x00040000  # TOOLWINDOW, not APPWINDOW
        if new_exstyle == exstyle:
            return True
        set_long(hwnd, -20, new_exstyle)
        set_pos(hwnd, None, 0, 0, 0, 0,
                0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)  # framechanged, no move/size/z-order/focus
        hidden += 1
        return True

    enum_windows(callback_type(inspect), None)
    return hidden


def defaults(system: str) -> dict[str, str]:
    return {"APP_THEME": "system", "TTS_ENGINE": "macos" if system == "Darwin" else "piper",
            "UI_ACCENT": "#25C98A", "UI_IDLE_COLOR": "#32B8C7",
            "UI_ORB_ACTIVE_COLOR": "", "UI_ORB_TIMER_COLOR": "#FFFFFF", "UI_ORB_TIMER_SIZE": "14",
            "UI_ORB_TIMER_ANIMATION": "fade", "UI_ORB_TIMER_ANIMATION_STRENGTH": "65",
            "UI_ORB_TIMER_TICK_ANIMATION": "slide", "UI_ORB_TIMER_TICK_MS": "350",
            "UI_ORB_SYSTEM_AUDIO": "false",
            "UI_SOUNDS": "true", "UI_SOUND_VOLUME": "0.5", "PLAYBACK_CUE_VOLUME": "1.0",
            "MPV_PLAYBACK_SPEED": "1.35", "PIPER_VOLUME": "1.0", "MPV_PLAYBACK_VOLUME": "100",
            "HOTKEY": "alt+esc" if system == "Windows" else "cmd+esc" if system == "Darwin" else "super+escape",
            "HOTKEY_SUPPRESS": "true", "EDGE_TTS_VOICE": "ru-RU-SvetlanaNeural", "WINDOWS_TTS_VOICE": "",
            "MACOS_TTS_VOICE": "", "PIPER_MODEL": "", "CHECK_UPDATES_ON_STARTUP": "false"}


class SettingsApi:
    def __init__(self, pipe_name: str | None = None):
        self.system, self.pipe_name, self._window = platform.system(), pipe_name, None
        self.update_state: dict[str, Any] = {"percent": 0, "message": "", "done": False, "error": ""}
        self.update_lock = threading.Lock()
        self.pipe_lock = threading.Lock()
        self.allow_window_close = False

    def _parent(self, request: dict[str, Any]) -> dict[str, Any]:
        if not self.pipe_name:
            raise RuntimeError("Не найдено активное приложение M4Speech.")
        # A single AF_PIPE listener serves one connection at a time. Serialize
        # helper threads and retry only connection establishment; never replay
        # an operation after sending it, since saves/tests may have side effects.
        with self.pipe_lock:
            connection = None
            for attempt in range(5):
                try:
                    connection = Client(self.pipe_name, family="AF_PIPE")
                    break
                except OSError as exc:
                    winerror = getattr(exc, "winerror", None)
                    if exc.errno not in {2, 11, 16, 32} and winerror not in {2, 231, 233}:
                        raise
                    if attempt == 4:
                        raise RuntimeError(
                            "Не удалось связаться с M4Speech. Проверь, что приложение запущено в трее, и повтори."
                        ) from exc
                    time.sleep(0.08 * (attempt + 1))
            if connection is None:
                raise RuntimeError("Не удалось связаться с M4Speech.")
            with connection:
                try:
                    connection.send({"m4speech_webview": request})
                    response = connection.recv()
                except (OSError, EOFError) as exc:
                    raise RuntimeError(
                        "Связь с M4Speech прервалась. Проверь, что приложение запущено, и повтори."
                    ) from exc
        if not isinstance(response, dict):
            raise RuntimeError("Приложение вернуло некорректный ответ.")
        if response.get("error"):
            raise RuntimeError(str(response["error"]))
        return response

    def get_state(self) -> dict[str, Any]:
        if self.system == "Windows":
            return self._parent({"action": "get_state"})
        from settings_gui import enabled_at_startup, config_path, current_values
        config = defaults(self.system)
        config.update(current_values(config_path()))
        if not config.get("PIPER_MODEL"):
            config["PIPER_MODEL"] = str(ROOT / "models" / "ru_RU-irina-medium.onnx")
        state = {"platform": self.system, "version": CURRENT_VERSION, "settings": config,
                "engine_options": ["piper", "edge", "macos"] if self.system == "Darwin" else ["piper", "edge"],
                "autostart": enabled_at_startup(), "status": "Приложение готово", "startup_warning": "",
                "capabilities": {
                    "self_update": self.system == "Windows" or (
                        self.system == "Linux" and bool(shutil.which("pkexec") and shutil.which("apt-get"))
                    ),
                    "update_requires_auth": self.system == "Linux",
                    "test_voice": False,
                }}
        return state

    def get_linux_diagnostics(self) -> dict[str, str]:
        if self.system != "Linux":
            return {}

        def read_text(path: Path, default: str = "не определена") -> str:
            try:
                return path.read_text(encoding="utf-8").strip() or default
            except OSError:
                return default

        def process_output(args: list[str], timeout: float = 3) -> str:
            try:
                result = subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False)
                return (result.stdout or result.stderr).strip()
            except (OSError, subprocess.TimeoutExpired):
                return ""

        package_version = read_text(Path("/usr/lib/m4speech/VERSION"), "не установлен")
        user_version = read_text(ROOT.parent / "VERSION")
        tray_path = ROOT / ".runtime/tray-health.json"
        extension_path = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "gnome-shell/extensions/m4speech@themaltsev"
        try:
            extension_meta = json.loads((extension_path / "metadata.json").read_text(encoding="utf-8"))
            extension_version = str(extension_meta.get("version-name", extension_meta.get("version", "не определена")))
        except (OSError, ValueError, TypeError):
            extension_version = "не установлено"

        info = process_output(["gnome-extensions", "info", "m4speech@themaltsev"])
        match = re.search(r"^\s*State:\s*(.+?)\s*$", info, re.MULTILINE | re.IGNORECASE)
        extension_state = match.group(1) if match else ("не найдено" if "doesn't exist" in info else "не определено")
        version_match = re.search(r"^\s*Version:\s*(\d+)\s*$", info, re.MULTILINE | re.IGNORECASE)
        if version_match:
            extension_version += f" (модуль GNOME: {version_match.group(1)})"
        try:
            extension_install = json.loads((ROOT / ".runtime/gnome-extension-status.json").read_text(encoding="utf-8"))
            if extension_install.get("state") != "active" and extension_install.get("reason"):
                extension_state += f" · {extension_install['reason']}"
        except (OSError, ValueError, TypeError):
            pass
        shell_version = process_output(["gnome-shell", "--version"])

        session_type = os.environ.get("XDG_SESSION_TYPE", "").strip()
        if not session_type:
            try:
                for entry in Path("/proc").iterdir():
                    if not entry.name.isdigit() or entry.stat().st_uid != os.getuid():
                        continue
                    cmdline = (entry / "cmdline").read_bytes().replace(b"\0", b" ")
                    if b"gnome-shell" not in cmdline:
                        continue
                    values = (entry / "environ").read_bytes().split(b"\0")
                    env = dict(item.split(b"=", 1) for item in values if b"=" in item)
                    session_type = os.fsdecode(env.get(b"XDG_SESSION_TYPE", b""))
                    if session_type:
                        break
            except (OSError, PermissionError):
                pass
        if not session_type:
            session_type = "не определён из процесса приложения"

        try:
            bridge_root = str(ROOT / "linux-gnome" / "src")
            if bridge_root not in sys.path:
                sys.path.insert(0, bridge_root)
            from selected_text_speech.orb_bridge import extension_status
            heartbeat = extension_status()
        except (ImportError, OSError):
            heartbeat = None
        try:
            tray = json.loads(tray_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            tray = {}
        if tray:
            try:
                from linux_update_restart import tray_matches
                if not tray_matches(int(tray.get("pid", 0)), ROOT):
                    tray = {}
            except (OSError, TypeError, ValueError):
                tray = {}
        renderer = str((heartbeat or {}).get("renderer") or tray.get("renderer") or "AppIndicator fallback")
        fps_value = (heartbeat or {}).get("fps")
        if fps_value is None:
            fps_value = tray.get("fps")
        fps = f"{float(fps_value):.1f}" if isinstance(fps_value, (int, float)) else "не измерено"
        refresh_value = (heartbeat or {}).get("refresh_hz")
        if refresh_value is None:
            refresh_value = tray.get("refresh_hz")
        if refresh_value is None:
            display_modes = process_output(["xrandr", "--current"])
            active_mode = re.search(r"^\s*\d+x\d+\s+([0-9]+(?:\.[0-9]+)?)\*", display_modes, re.MULTILINE)
            if active_mode:
                try:
                    refresh_value = float(active_mode.group(1))
                except ValueError:
                    pass
        refresh = f"{float(refresh_value):.1f} Гц" if isinstance(refresh_value, (int, float)) else "не определена"
        try:
            update = json.loads((ROOT / ".runtime/update-diagnostics.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            update = {}
        update_time = str(update.get("last_success_at") or "нет успешных обновлений")
        update_error = str(update.get("error") or "нет")
        update_status = str(update.get("status") or "нет данных")

        return {
            "Пакет / системная версия": package_version,
            "Пользовательская копия": user_version,
            "Запущенный процесс": str(tray.get("version") or CURRENT_VERSION),
            "GNOME Shell": shell_version or "не определён",
            "Графический сеанс": session_type,
            "Версия расширения": extension_version,
            "Состояние расширения": extension_state,
            "Активный рендерер": renderer,
            "Фактический FPS": fps,
            "Герцовка дисплея": refresh,
            "Статус обновления": update_status,
            "Последнее успешное обновление": update_time,
            "Ошибка обновления": update_error,
        }

    def get_audio_activity(self) -> dict[str, Any]:
        if self.system != "Windows":
            return {"playing": False, "level": 0.0}
        # The tray runtime continuously samples the active WASAPI loopback
        # endpoint and shares its output level with the settings WebView.
        from windows.speech import AUDIO_LEVEL, PLAYING
        from windows.audio_level import read_level
        playing = PLAYING.exists()
        return {"playing": playing, "level": read_level(AUDIO_LEVEL) if playing else 0.0}

    def get_orb_preview(self, accent: str = "#25C98A",
                        idle_color: str = "#32B8C7", demo: bool | str = False,
                        timer_elapsed_ms: float | None = None) -> dict[str, Any]:
        """Ask the resident tray process for a preview of its current orb frame."""
        if self.system == "Linux":
            from settings_gui import config_path, current_values
            from windows.orb_settings import OrbSettings
            from windows.tray import indicator_icon
            import base64, io, math
            cfg = OrbSettings.from_config(current_values(config_path()))
            now = time.monotonic()
            if not hasattr(self, "_linux_orb_preview_at"):
                self._linux_orb_preview_at = now
            t = now - self._linux_orb_preview_at
            from windows.orb_transition import Transition
            from windows.orb_preview_timer import preview_tick
            if not hasattr(self, "_linux_orb_mix"):
                self._linux_orb_mix, self._linux_orb_timer = Transition(), Transition()
                self._linux_orb_phase = 0.
                self._linux_orb_frame_at = now
            mix = self._linux_orb_mix.update(float(demo is True), now, cfg.transition_ms)
            opacity = self._linux_orb_timer.update(float(demo == "timer"), now, cfg.timer_transition_ms)
            dt = min(.25, max(0., now - self._linux_orb_frame_at))
            self._linux_orb_frame_at = now
            self._linux_orb_phase += dt * (cfg.idle_speed + (cfg.speech_speed-cfg.idle_speed)*mix)/100
            pulse = .1 + .9 * (.5 + .5 * math.sin(t * 3.2)) ** 2
            if demo == "timer":
                if timer_elapsed_ms is None:
                    if not hasattr(self, "_linux_preview_tick_started"):
                        self._linux_preview_tick_started = now
                    timer_elapsed_ms = (now - self._linux_preview_tick_started) * 1000
                tick = preview_tick(timer_elapsed_ms, cfg.timer_tick_ms)
                self._linux_preview_last_tick = tick
            else:
                self._linux_preview_tick_started = now
                tick = getattr(self, "_linux_preview_last_tick", None) if opacity > 0 else None
                if opacity <= 0:
                    self._linux_preview_last_tick = None
            digits = tick.seconds if tick else 0
            if isinstance(demo, str) and demo.startswith("palette-"):
                palette_active = demo == "palette-active"
                palette_timer = demo == "palette-timer"
                image = indicator_icon(
                    12, playing=palette_active, amplitude=.65 if palette_active else 0.,
                    scale_level=.65 if palette_active else 0., animation_time=1.,
                    active_mix=float(palette_active), timer_opacity=float(palette_timer),
                    accent=accent, idle_color=idle_color, show_timer=palette_timer,
                    orb_settings=cfg)
            else:
                image = indicator_icon(digits, playing=demo is True, amplitude=pulse*mix, scale_level=pulse,
                                   animation_time=self._linux_orb_phase, active_mix=mix, timer_opacity=opacity,
                                   accent=accent, idle_color=idle_color, show_timer=opacity > 0,
                                   timer_previous=tick.previous if tick else None,
                                   timer_tick_progress=tick.progress if tick else 1.,
                                       orb_settings=cfg)
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            native_state = None
            bridge_root = str(ROOT / "linux-gnome" / "src")
            if bridge_root not in sys.path:
                sys.path.insert(0, bridge_root)
            try:
                from selected_text_speech.orb_bridge import extension_status
                native_state = extension_status()
            except ImportError:
                pass
            return {"data_url": "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii"),
                    "size": cfg.window_size,
                    "demo_seconds": tick.seconds if demo == "timer" and tick else None,
                    "backend": "gnome-native" if native_state else "appindicator-glass",
                    "fps": native_state.get("fps") if native_state else None,
                    "target_hz": native_state.get("refresh_hz") if native_state else None}
        if self.system != "Windows":
            return {"data_url": ""}
        return self._parent({"action": "get_orb_preview", "accent": accent,
                             "idle_color": idle_color, "demo": demo if isinstance(demo, str) else bool(demo),
                             "timer_elapsed_ms": timer_elapsed_ms})

    def get_logs(self) -> dict[str, Any]:
        """Fetch bounded runtime and speech logs for the diagnostics panel."""
        if self.system == "Windows" and self.pipe_name:
            return self._parent({"action": "get_logs"})
        if self.system == "Linux":
            paths = (("TTS", ROOT / ".runtime" / "tts.log"),
                     ("GUI", ROOT / ".runtime" / "settings-open.log"),
                     ("APP", ROOT / ".runtime" / "deb-launch.log"),
                     ("UPDATE", ROOT / ".runtime" / "update.log"),
                     ("CUE", ROOT / ".runtime" / "cues.log"),
                     ("TICK", ROOT / ".runtime" / "tick.log"))
            entries: list[tuple[str, str]] = []
            for label, path in paths:
                try:
                    with path.open("rb") as stream:
                        stream.seek(0, os.SEEK_END)
                        size = stream.tell()
                        stream.seek(max(0, size - 128 * 1024))
                        chunk = stream.read().decode("utf-8", errors="replace")
                    lines = chunk.splitlines()
                    if size > 128 * 1024 and lines:
                        lines = lines[1:]
                    entries.extend((line[:25], f"[{label}] {line}") for line in lines[-160:] if line.strip())
                except OSError:
                    continue
            entries.sort(key=lambda item: item[0])
            return {"available": True, "lines": [line for _, line in entries[-400:]]}
        if self.system == "Darwin":
            path = Path.home() / "Library" / "Application Support" / "selected-text-speech" / "state" / "tts.log"
            try:
                with path.open("rb") as stream:
                    stream.seek(0, os.SEEK_END)
                    size = stream.tell()
                    stream.seek(max(0, size - 128 * 1024))
                    lines = stream.read().decode("utf-8", errors="replace").splitlines()
                return {"available": True, "lines": [f"[TTS] {line}" for line in lines[-400:]]}
            except OSError:
                return {"available": True, "lines": []}
        return {"available": False, "lines": []}

    def report_settings_window_hidden(self, reason: str) -> None:
        """Report settings-window lifecycle events to the resident runtime."""
        if self.system != "Windows" or not self.pipe_name:
            return
        try:
            self._parent({"action": "settings_window_event", "event": str(reason)[:32]})
        except Exception:
            # Hiding the GUI must still succeed if the resident runtime is
            # already shutting down or its local IPC endpoint is unavailable.
            pass

    def clear_logs(self) -> dict[str, Any]:
        """Clear the Windows runtime and speech logs shown in diagnostics."""
        if self.system == "Windows" and self.pipe_name:
            try:
                return self._parent({"action": "clear_logs"})
            except RuntimeError as exc:
                return {"error": str(exc)}
        if self.system == "Linux":
            paths = (ROOT / ".runtime" / name for name in
                     ("tts.log", "settings-open.log", "deb-launch.log", "update.log", "cues.log", "tick.log"))
            errors = []
            for path in paths:
                try:
                    if path.exists():
                        path.write_bytes(b"")
                except OSError as exc:
                    errors.append(f"{path.name}: {type(exc).__name__}")
            return {"ok": not errors, "warning": "; ".join(errors)}
        if self.system == "Darwin":
            path = Path.home() / "Library" / "Application Support" / "selected-text-speech" / "state" / "tts.log"
            try:
                if path.exists():
                    path.write_bytes(b"")
                return {"ok": True, "warning": ""}
            except OSError as exc:
                return {"ok": False, "warning": f"{path.name}: {type(exc).__name__}"}
        return {"available": False}

    def get_voices(self, engine: str) -> dict[str, str]:
        if engine == "edge":
            import edge_tts
            known = {name: name for name in ("ru-RU-SvetlanaNeural", "ru-RU-DmitryNeural")}
            try:
                voices = asyncio.run(asyncio.wait_for(edge_tts.list_voices(), timeout=8))
                known.update({v["ShortName"]: v["ShortName"] for v in voices
                              if v.get("Locale", "").lower().startswith("ru-")})
            except Exception:
                # Voice discovery is optional; synthesis can still use a known voice.
                pass
            return known
        if self.system == "Windows":
            import windows.speech as speech
            return speech.piper_models() if engine == "piper" else speech.windows_voices() if engine == "windows" else {}
        if engine == "macos" and self.system == "Darwin":
            from macos.speech import macos_voices
            return {"Системный голос": "", **macos_voices()}
        if engine == "piper":
            from settings_gui import config_path, current_values
            configured = current_values(config_path()).get("PIPER_MODEL", "")
            candidates = list((ROOT / "models").glob("*.onnx"))
            if configured:
                path = Path(configured).expanduser()
                if not path.is_absolute(): path = ROOT / path
                if path.is_file() and path not in candidates: candidates.insert(0, path)
            result = {p.stem.replace("_", " "): str(p) for p in candidates}
            if configured and configured not in result.values(): result["Выбранная модель"] = configured
            return result
        return {}

    @staticmethod
    def _normalize(values: dict[str, Any], system: str) -> dict[str, str]:
        engine, voice = str(values.get("engine", "piper")), str(values.get("voice", ""))
        speed = max(.5, min(2.5, float(values.get("speed", 1.35))))
        volume = max(0, min(100, int(float(values.get("volume", 100)))))
        accent = str(values.get("accent", "#25C98A"))
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", accent): accent = "#25C98A"
        idle_color = str(values.get("idle_orb_color", "#32B8C7"))
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", idle_color): idle_color = "#32B8C7"
        sound_volume = max(0, min(1, float(values.get("sound_volume", .5))))
        playback_cue_volume = max(0, min(1, float(values.get("playback_cue_volume", 1))))
        result = {"APP_THEME": str(values.get("theme", "system")), "UI_ACCENT": accent.upper(),
                  "UI_IDLE_COLOR": idle_color.upper(),
                  "UI_SOUNDS": str(values.get("sounds") is True).lower(),
                  "UI_SOUND_VOLUME": f"{sound_volume:.2f}", "PLAYBACK_CUE_VOLUME": f"{playback_cue_volume:.2f}", "TTS_ENGINE": engine,
                  "MPV_PLAYBACK_SPEED": f"{speed:.2f}", "EDGE_TTS_RATE": f"{round((speed-1)*100):+d}%",
                  "AUTOSTART": str(values.get("autostart") is True).lower(),
                  "CHECK_UPDATES_ON_STARTUP": str(values.get("check_updates_on_startup") is True).lower(),
                  "HOTKEY": str(values.get("hotkey", "alt+esc"))}
        result["MPV_PLAYBACK_VOLUME"] = str(volume)
        if system == "Windows":
            from windows.orb_settings import normalize_orb_values
            result.update(normalize_orb_values(values))
            result.update(PIPER_VOLUME=f"{volume / 100:.2f}",
                          HOTKEY_SUPPRESS=str(values.get("suppress") is True).lower())
        elif system == "Linux":
            result["CUE_VOLUME"] = str(round(playback_cue_volume * 100))
            from windows.orb_settings import normalize_orb_values
            result.update(normalize_orb_values(values))
        if engine == "piper":
            if system == "Windows" and getattr(sys, "frozen", False):
                try:
                    model_path = Path(voice).resolve()
                    bundled_models = (Path(sys._MEIPASS) / "models").resolve()
                    if model_path.parent == bundled_models:
                        voice = f"models\\{model_path.name}"
                except (OSError, TypeError, ValueError):
                    pass
            result["PIPER_MODEL"] = voice
        elif engine == "edge":
            if voice.strip(): result["EDGE_TTS_VOICE"] = voice.strip()
        elif engine == "windows": result["WINDOWS_TTS_VOICE"] = voice
        elif engine == "macos": result["MACOS_TTS_VOICE"] = voice
        return result

    def set_native_theme(self, theme: str, accent: str = "#25C98A") -> bool:
        """Synchronize Windows' native caption with the theme, not the accent."""
        if self.system != "Windows": return False
        try:
            hwnd = ctypes.windll.user32.FindWindowW(None, "M4Speech — Настройки")
            if not hwnd: return False
            dark = 1 if theme == "dark" else 0
            dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
            for attribute in (20, 19):
                value = ctypes.c_int(dark)
                if dwm(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0: break
            caption_rgb = (16, 16, 20) if dark else (238, 240, 244)
            text_rgb = (244, 244, 245) if dark else (25, 26, 34)
            caption_color = ctypes.c_uint(caption_rgb[0] | (caption_rgb[1] << 8) | (caption_rgb[2] << 16))
            text_color = ctypes.c_uint(text_rgb[0] | (text_rgb[1] << 8) | (text_rgb[2] << 16))
            dwm(hwnd, 35, ctypes.byref(caption_color), ctypes.sizeof(caption_color))
            dwm(hwnd, 36, ctypes.byref(text_color), ctypes.sizeof(text_color))
            ctypes.windll.user32.RedrawWindow(hwnd, None, None, 0x0001 | 0x0080 | 0x0100)
            return True
        except Exception:
            return False

    def set_hotkey_capture(self, enabled: bool) -> bool:
        if self.system != "Windows" or not self.pipe_name: return False
        return bool(self._parent({"action": "set_hotkey_capture", "enabled": bool(enabled)}).get("ok"))

    def get_hotkey_capture(self) -> str:
        if self.system != "Windows" or not self.pipe_name: return ""
        return str(self._parent({"action": "get_hotkey_capture"}).get("hotkey") or "")

    def apply_settings(self, values: dict[str, Any]) -> dict[str, Any]:
        normalized = self._normalize(values, self.system)
        if self.system == "Windows":
            return self._parent({"action": "apply_settings", "values": normalized})
        from settings_gui import config_path, current_values, enabled_at_startup, set_autostart
        path, merged = config_path(), current_values(config_path())
        old_hotkey = merged.get("HOTKEY", defaults(self.system)["HOTKEY"])
        merged.update({k:v for k,v in normalized.items() if k != "AUTOSTART"})
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text("# Настройки M4Speech\n" + "".join(f"{k}={v}\n" for k,v in merged.items()), encoding="utf-8")
        temp.replace(path)
        if enabled_at_startup() != (values.get("autostart") is True):
            set_autostart(values.get("autostart") is True)
        if self.system == "Linux" and values.get("hotkey") and old_hotkey != values["hotkey"]:
            from settings_gui import apply_linux_hotkey
            apply_linux_hotkey(str(values["hotkey"]))
        return {"settings": merged, "autostart": enabled_at_startup(),
                "restart_required": self.system == "Darwin" and old_hotkey != values.get("hotkey", old_hotkey)}

    def test_voice(self) -> dict[str, Any]:
        return self._parent({"action": "test_voice"}) if self.system == "Windows" else {
            "ok": False, "message": "Проверка голоса доступна в Windows."}

    def get_voice_test_status(self) -> dict[str, Any]:
        return self._parent({"action": "get_voice_test_status"}) if self.system == "Windows" else {
            "running": False, "ok": False, "message": "Проверка голоса доступна в Windows."}

    def check_updates(self) -> dict[str, Any]:
        release = check_latest_release()
        asset_prefix = {"Windows": "windows", "Linux": "linux"}.get(self.system, "windows")
        asset_url = str(release.get(f"{asset_prefix}_asset_url", ""))
        asset_digest = str(release.get(f"{asset_prefix}_asset_digest", ""))
        size = int(release.get(f"{asset_prefix}_asset_size", 0) or 0)
        can_install = bool(asset_url and asset_digest)
        if self.system == "Linux":
            can_install = can_install and bool(shutil.which("pkexec") and shutil.which("apt-get"))
        result = {"current": str(release["current"]), "latest": str(release["latest"]),
                  "available": bool(release["available"]), "url": str(release.get("url") or RELEASES_PAGE),
                  "size": size,
                  "can_install": self.system in {"Windows", "Linux"} and can_install}
        self.update_state["release"] = release
        return result

    def open_release(self, url: str) -> bool:
        return webbrowser.open(url or RELEASES_PAGE)

    def start_update(self) -> dict[str, bool]:
        release = self.update_state.get("release")
        supported = (self.system == "Windows" and bool(self.pipe_name)) or self.system == "Linux"
        if not supported or not release:
            raise RuntimeError("Сначала проверь доступность обновления.")
        if self.update_state.get("running"): return {"started": True}
        with self.update_lock:
            self.update_state = {"percent": 0, "message": "Подготовка загрузки…", "done": False,
                                 "error": "", "running": True, "release": release}
        threading.Thread(target=self._download_update, daemon=True).start()
        return {"started": True}

    def _run_linux_update_command(self, command: list[str], timeout: int, step: str) -> subprocess.CompletedProcess[Any]:
        runtime = ROOT / ".runtime"
        runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
        log_path = runtime / "update.log"
        with log_path.open("a", encoding="utf-8") as log:
            os.chmod(log_path, 0o600)
            log.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S %z')}] {step}\n")
            log.flush()
            return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                  check=False, timeout=timeout)

    def _download_update(self) -> None:
        update_lock_file = None
        try:
            if self.system == "Linux" and sys.platform.startswith("linux"):
                import fcntl
                runtime = ROOT / ".runtime"
                runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
                update_lock_file = (runtime / "linux-update.lock").open("a+")
                os.chmod(runtime / "linux-update.lock", 0o600)
                try:
                    fcntl.flock(update_lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    update_lock_file.close()
                    update_lock_file = None
                    raise RuntimeError("Другое обновление M4Speech уже выполняется.") from error
            release = self.update_state["release"]
            if self.system == "Linux":
                if not shutil.which("pkexec") or not shutil.which("apt-get"):
                    raise RuntimeError("Не найден системный установщик apt/pkexec.")
                path = download_linux_update(release, lambda percent: self._progress(percent * 80 // 100))
                self.update_state.update(percent=80, message="Пакет проверен. Ожидаю подтверждения системы…")
                try:
                    result = self._run_linux_update_command(
                        [shutil.which("pkexec"), shutil.which("apt-get"), "install", "-y", "--reinstall", str(path)],
                        900, "Install system package",
                    )
                finally:
                    shutil.rmtree(path.parent, ignore_errors=True)
                if result.returncode:
                    if result.returncode in {126, 127}:
                        raise RuntimeError("Установка отменена или не удалось получить системные права.")
                    raise RuntimeError(f"Системный установщик завершился с кодом {result.returncode}.")
                setup_user = Path("/usr/lib/m4speech/setup-user")
                if not setup_user.is_file():
                    raise RuntimeError("Пакет установлен, но отсутствует программа настройки пользователя.")
                if setup_user.is_file():
                    self.update_state.update(
                        percent=85, message="Системный пакет обновлён. Обновляю файлы приложения и голоса…"
                    )
                    setup_result = self._run_linux_update_command(
                        [str(setup_user), "--no-launch"], 1800,
                        "Synchronize user app, dependencies, and GNOME extension",
                    )
                    if setup_result.returncode:
                        raise RuntimeError(
                            "Пакет установлен, но пользовательскую копию не удалось обновить. "
                            "Открой M4Speech из меню для завершения настройки."
                        )
                self.update_state.update(
                    percent=100,
                    message="Обновление установлено. Перезапускаю M4Speech…",
                )
                from linux_update_restart import record_update
                record_update(ROOT, "installed-awaiting-restart", "")
            else:
                path = download_windows_update(release, self._progress)
                digest = str(release["windows_asset_digest"]).partition(":")[2]
                self.update_state.update(percent=100, message="Файл проверен. Перезапускаю приложение…")
                self._parent({"action": "begin_update", "download": str(path), "sha256": digest, "child_pid": os.getpid()})
            self.update_state["done"] = True
        except Exception as error:
            if self.system == "Linux":
                try:
                    runtime = ROOT / ".runtime"
                    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
                    with (runtime / "update.log").open("a", encoding="utf-8") as log:
                        os.chmod(runtime / "update.log", 0o600)
                        log.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S %z')}] ERROR: {error}\n")
                except OSError:
                    pass
                try:
                    from linux_update_restart import record_update
                    record_update(ROOT, "error", str(error))
                except OSError:
                    pass
            self.update_state.update(error=str(error), message="Не удалось установить обновление", done=True)
        finally:
            self.update_state["running"] = False
            if update_lock_file is not None:
                try:
                    import fcntl
                    fcntl.flock(update_lock_file.fileno(), fcntl.LOCK_UN)
                finally:
                    update_lock_file.close()

    def _progress(self, percent: int) -> None:
        with self.update_lock:
            self.update_state.update(percent=int(percent), message=f"Загрузка обновления… {int(percent)}%")

    def update_status(self) -> dict[str, Any]:
        with self.update_lock:
            return {k:v for k,v in self.update_state.items() if k not in {"release", "running"}}

    def close_for_update(self) -> bool:
        if self._window and self.system != "Linux":
            self.allow_window_close = True
            threading.Timer(.2, self._window.destroy).start()
        return True

    def restart_after_update(self) -> bool:
        if self.system != "Linux":
            return False
        if not self.update_state.get("done") or self.update_state.get("error"):
            raise RuntimeError("Обновление ещё не завершено успешно.")
        if getattr(self, "_linux_restart_requested", False):
            return True
        from linux_update_restart import request_restart
        request_restart(ROOT)
        self._linux_restart_requested = True
        if self._window:
            self.allow_window_close = True
            threading.Timer(.3, self._window.destroy).start()
        return True


class WindowsSettingsController:
    """Launch settings in a helper WebView while the main process owns tray state."""
    def __init__(self, pipe_name: str):
        self.pipe_name, self.process, self.updating = pipe_name, None, False

    def show(self) -> None:
        if self.process and self.process.poll() is None:
            if self._activate_window(self.process.pid):
                return
            # One-file PyInstaller helpers can take several seconds before
            # Edge creates its top-level HWND. Never kill a live helper just
            # because it was not enumerable yet: Windows then reports a
            # failed _MEI temp-directory cleanup and the user gets a warning.
            logging.getLogger("m4speech").warning(
                "Settings helper remains alive but its main window is not discoverable; keeping pid=%s",
                self.process.pid,
            )
            return
        if getattr(sys, "frozen", False): command = [sys.executable, "--settings-webview", self.pipe_name]
        else: command = [sys.executable, str(ROOT / "settings_webview.py"), "--windows", self.pipe_name]
        self.process = subprocess.Popen(command, cwd=str(ROOT), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    @staticmethod
    def _activate_window(process_id: int) -> bool:
        if os.name != "nt":
            return False
        user32 = ctypes.windll.user32
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        user32.EnumWindows.argtypes = [callback_type, ctypes.c_void_p]
        user32.EnumWindows.restype = ctypes.c_bool
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
        user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.ShowWindow.restype = ctypes.c_bool
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        user32.SetForegroundWindow.restype = ctypes.c_bool
        user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
        user32.BringWindowToTop.restype = ctypes.c_bool
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            windows: list[int] = []

            def collect(hwnd, _):
                window_pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
                title = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, title, len(title))
                # Only restore the actual settings window. Showing every
                # HWND owned by Edge/WebView also exposes framework helpers
                # such as GDI+/BroadcastEvent windows in Alt+Tab.
                if window_pid.value == process_id and title.value == "M4Speech — Настройки":
                    windows.append(hwnd)
                return True

            user32.EnumWindows(callback_type(collect), None)
            if windows:
                for hwnd in windows:
                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE reveals minimized windows.
                    user32.ShowWindow(hwnd, 5)  # SW_SHOW reveals close-to-tray windows.
                    user32.BringWindowToTop(hwnd)
                    user32.SetForegroundWindow(hwnd)
                return True
            time.sleep(0.05)
        return False

    def hide(self) -> None:
        if not self.process or self.process.poll() is not None or os.name != "nt":
            return
        user32 = ctypes.windll.user32
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        user32.EnumWindows.argtypes = [callback_type, ctypes.c_void_p]
        user32.EnumWindows.restype = ctypes.c_bool
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.PostMessageW.restype = ctypes.c_bool

        def request_close(hwnd, _):
            window_pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title, len(title))
            if window_pid.value == self.process.pid and title.value == "M4Speech — Настройки":
                user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE: the helper hides, not exits.
            return True

        user32.EnumWindows(callback_type(request_close), None)

    def close(self) -> None:
        if self.updating or not self.process or self.process.poll() is not None:
            return
        # Ask the helper to close its window. Its closing handler distinguishes
        # runtime shutdown from a user close, so the former exits cleanly while
        # the latter only hides the window.
        self.hide()
        try:
            self.process.wait(timeout=12.0)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=1.0)


def run_settings_webview(pipe_name: str | None = None) -> None:
    global _linux_glib, _linux_window, _linux_activation_pending, _linux_activation_time
    if not _acquire_linux_settings_instance():
        return
    try:
        import webview
        api = SettingsApi(pipe_name)
        assets = Path(getattr(sys, "_MEIPASS", ROOT)) / "resources"
        if sys.platform.startswith("linux"):
            import gi
            gi.require_version("Gdk", "3.0")
            gi.require_version("Gtk", "3.0")
            from gi.repository import Gdk, GLib, Gtk
            _linux_glib = GLib
            GLib.set_prgname("M4Speech")
            GLib.set_application_name("M4Speech")
            Gdk.set_program_class("M4Speech")
            Gtk.Window.set_default_icon_from_file(str(assets / "m4-speech.png"))
        api._window = webview.create_window("M4Speech — Настройки", frontend_path().as_uri(), js_api=api,
                                            width=1060, height=850, min_size=(760, 620), resizable=True)
        if sys.platform.startswith("linux"):
            _linux_window = api._window
            if _linux_activation_pending:
                _linux_activation_pending = False
                activation_time = _linux_activation_time
                activation_id = _linux_activation_id
                _linux_activation_time = 0
                _linux_activation_id = ""
                _reactivate_linux_settings(activation_time, activation_id)
        if os.name == "nt":
            def hide_to_tray(*_args) -> bool:
                if api.allow_window_close:
                    return True
                # Window-close must not depend on a synchronous IPC round trip.
                # The resident tray process owns application shutdown and can
                # terminate this helper explicitly on actual Exit.
                # The settings window is only a view onto the resident tray
                # runtime. Closing must hide the view, never quit the runtime.
                try:
                    if not _hide_native_settings_window(os.getpid()):
                        api._window.hide()
                except Exception:
                    # A WebView failure must not turn a user close into Exit.
                    logging.getLogger("m4speech").exception("Could not hide settings window")
                    return False
                threading.Thread(target=api.report_settings_window_hidden,
                                 args=("close-requested",), daemon=True).start()
                return False

            def on_minimized(*_args) -> None:
                # Match M4Dash: keep normal minimization and the taskbar button.
                threading.Thread(target=api.report_settings_window_hidden,
                                 args=("minimized",), daemon=True).start()

            def on_restored(*_args) -> None:
                api.report_settings_window_hidden("restored")
                try:
                    count = _exclude_framework_windows_from_task_switcher()
                    api.report_settings_window_hidden(f"restored-alt-tab-helpers:{count}")
                except Exception as error:
                    api.report_settings_window_hidden(f"restored-alt-tab-error:{type(error).__name__}")

            def on_shown(*_args) -> None:
                try:
                    count = _exclude_framework_windows_from_task_switcher()
                    api.report_settings_window_hidden(f"shown-alt-tab-helpers:{count}")
                except Exception as error:
                    api.report_settings_window_hidden(f"shown-alt-tab-error:{type(error).__name__}")

            def on_closed(*_args) -> None:
                api.report_settings_window_hidden("closed")

            api._window.events.closing += hide_to_tray
            api._window.events.minimized += on_minimized
            api._window.events.restored += on_restored
            api._window.events.shown += on_shown
            api._window.events.closed += on_closed
            webview.start(debug=False, gui="edgechromium")
        elif sys.platform.startswith("linux"):
            webview.start(debug=False, gui="gtk", icon=str(assets / "m4-speech.png"))
        else: webview.start(debug=False)
    except Exception as error:
        message = "Не удалось открыть окно настроек M4Speech."
        if os.name == "nt":
            message += "\nПроверь, что установлен Microsoft Edge WebView2 Runtime."
            try:
                ctypes.windll.user32.MessageBoxW(None, message, "M4Speech", 0x10)
            except Exception:
                pass
        else:
            print(f"{message} {error}", file=sys.stderr)
        raise


def main() -> int:
    args = sys.argv[1:]
    if args and args[0] == "--windows" and len(args) == 2:
        run_settings_webview(args[1])
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
