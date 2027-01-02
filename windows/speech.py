"""Small Windows runtime for selected-text-speech."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

APP = "selected-text-speech"
APP_DIR = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
           else Path(__file__).resolve().parents[1])
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
PORTABLE = getattr(sys, "frozen", False) and Path(sys.executable).name.lower() in {
    "m4speech.exe", "m4speech-portable.exe"
}
ROOT = APP_DIR if PORTABLE else Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP
STATE = ROOT / "state"
CONFIG = ROOT / "config.env" if PORTABLE else Path(os.environ.get("APPDATA", Path.home())) / APP / "config.env"
PID = STATE / "worker.pid"
TRAY_PID = STATE / "tray.pid"
STARTED = STATE / "started-at"
# Keep this timestamp file between workers. The UI reads it while a worker is
# active; deleting it during that read can raise WinError 32 on Windows. The
# next start overwrites it, and readers only consult it while a PID is active.
PLAYING = STATE / "playing"
AUDIO_LEVEL = STATE / "audio-level"
LOG = STATE / "tts.log"
START_LOCK = STATE / "worker-start.lock"
AUDIO_PATH = STATE / "audio.path"
_worker_start_lock = threading.Lock()


def console_print(*args: object, file=None, **kwargs: object) -> None:
    """Print diagnostics when a console exists; tolerate windowed builds."""
    stream = sys.stdout if file is None else file
    if stream is not None:
        print(*args, file=stream, **kwargs)


def _clear_audio_level() -> None:
    from windows.audio_level import clear_level
    clear_level(AUDIO_LEVEL)


def read_config_text(path: Path) -> str:
    """Read current UTF-8 configs and legacy Russian Inno Setup ANSI configs."""
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Older installers created Russian comments using the active Windows
        # ANSI code page (CP1251 on the original Russian Windows setup).
        return raw.decode("cp1251")

# One-file PyInstaller puts pygame's native extensions and DLLs in separate
# directories. Add both explicitly to the Windows DLL search path before any
# audio-backend module is imported.
_DLL_DIRECTORY_HANDLES = []
if sys.platform == "win32" and getattr(sys, "frozen", False) and hasattr(os, "add_dll_directory"):
    for _directory in (Path(sys._MEIPASS), Path(sys._MEIPASS) / "pygame"):
        if _directory.is_dir():
            _DLL_DIRECTORY_HANDLES.append(os.add_dll_directory(str(_directory)))


def settings() -> dict[str, str]:
    bundle_dir = Path(sys._MEIPASS) if PORTABLE else APP_DIR
    from windows.orb_settings import ORB_DEFAULTS
    values = {
        **ORB_DEFAULTS,
        "APP_THEME": "system",
        "UI_ACCENT": "#25C98A", "UI_IDLE_COLOR": "#32B8C7",
        "UI_SOUNDS": "true", "UI_SOUND_VOLUME": "0.5", "PLAYBACK_CUE_VOLUME": "1.0",
        "TTS_ENGINE": "piper",
        "PIPER_MODEL": str(bundle_dir / "models" / "ru_RU-irina-medium.onnx"),
        "PIPER_LENGTH_SCALE": "",
        "PIPER_VOLUME": "1.0",
        "EDGE_TTS_VOICE": "ru-RU-SvetlanaNeural", "EDGE_TTS_RATE": "+0%",
        "EDGE_TTS_VOLUME": "+0%", "EDGE_TTS_PITCH": "+0Hz",
        "WINDOWS_TTS_VOICE": "",
        "MPV_PLAYBACK_SPEED": "1.35", "MPV_PLAYBACK_VOLUME": "100",
        "HOTKEY_SUPPRESS": "true",
        "EDGE_FIRST_AUDIO_TIMEOUT": "8",
        "API_MAX_ATTEMPTS": "3", "API_RETRY_BASE_SECONDS": "1.5",
        "API_RETRY_MAX_SECONDS": "8", "MPV_PATH": "mpv",
        "HOTKEY": "alt+esc", "CHECK_UPDATES_ON_STARTUP": "false",
    }
    explicit_keys = set()
    try:
        config_path = CONFIG
        if PORTABLE and not config_path.exists():
            legacy = Path(os.environ.get("APPDATA", Path.home())) / APP / "config.env"
            if legacy.exists():
                config_path = legacy
        for line in read_config_text(config_path).splitlines():
            line = line.strip().lstrip("\ufeff")
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("\"'")
                explicit_keys.add(key.strip())
    except FileNotFoundError:
        pass
    env = {k: v for k, v in os.environ.items() if k in values or k == "UI_ORB_SPEED"}
    values.update(env)
    explicit_keys.update(env)
    # Preserve the previous speed until each new slider is saved.
    if "UI_ORB_SPEED" in values:
        for key in ("UI_ORB_IDLE_SPEED", "UI_ORB_SPEECH_SPEED"):
            if key not in explicit_keys:
                values[key] = values["UI_ORB_SPEED"]
    model_path = Path(values["PIPER_MODEL"]).expanduser()
    if not model_path.is_absolute():
        bundled = bundle_dir / "models" / model_path.name
        model_path = bundled if PORTABLE and bundled.is_file() else APP_DIR / model_path
    values["PIPER_MODEL"] = str(model_path)
    if not values["EDGE_TTS_VOICE"].strip():
        values["EDGE_TTS_VOICE"] = "ru-RU-SvetlanaNeural"
    if not values["PIPER_LENGTH_SCALE"].strip():
        values["PIPER_LENGTH_SCALE"] = str(1.0 / float(values["MPV_PLAYBACK_SPEED"]))
    return values


def frozen_child_environment(*, outlives_parent: bool = False) -> dict[str, str] | None:
    if not getattr(sys, "frozen", False):
        return None
    env = os.environ.copy()
    # The app owns its worker and remains alive until it has stopped it. Reuse
    # the app's one-file extraction instead of unpacking the 300+ MB bundle on
    # every hotkey press. Only detached children that outlive the app need an
    # independent extraction directory.
    if outlives_parent:
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    else:
        env.pop("PYINSTALLER_RESET_ENVIRONMENT", None)
    return env


def active_pid() -> int | None:
    if os.name != "nt":
        return None
    from windows.processes import is_expected_worker, read_worker_state
    worker = read_worker_state(PID)
    if worker and is_expected_worker(*worker):
        return worker[0]
    PID.unlink(missing_ok=True)
    return None


def stop_speech(*, play_cancel: bool = True) -> bool:
    if os.name != "nt":
        return False
    stop_started = time.monotonic()
    from windows.processes import read_worker_state, terminate_worker
    worker = read_worker_state(PID)
    if not worker:
        with LOG.open("a", encoding="utf-8") as log:
            log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} STOP_NO_WORKER\n")
        active_pid()  # Clear only stale or mismatched state.
        return False
    if not terminate_worker(*worker):
        with LOG.open("a", encoding="utf-8") as log:
            elapsed_ms = (time.monotonic() - stop_started) * 1000
            log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} STOP_FAILED pid={worker[0]} elapsed_ms={elapsed_ms:.0f}\n")
        active_pid()  # Clear only stale or mismatched state.
        return False
    with LOG.open("a", encoding="utf-8") as log:
        elapsed_ms = (time.monotonic() - stop_started) * 1000
        log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} STOPPED pid={worker[0]} elapsed_ms={elapsed_ms:.0f}\n")
    PID.unlink(missing_ok=True)
    _cleanup_audio_temp()
    PLAYING.unlink(missing_ok=True)
    _clear_audio_level()
    if play_cancel:
        from windows.cues import play as play_cue
        play_cue("speech-cancel", settings().get("PLAYBACK_CUE_VOLUME", "1.0"))
    return True


def _cleanup_audio_temp() -> None:
    try:
        path = Path(AUDIO_PATH.read_text(encoding="utf-8").strip()).resolve()
        if path.parent == Path(tempfile.gettempdir()).resolve() and path.suffix.lower() in {".wav", ".mp3"} and path.name.startswith("tmp"):
            path.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass
    try:
        AUDIO_PATH.unlink(missing_ok=True)
    except OSError:
        pass


def start(text: str, *, outlives_parent: bool = False, play_start: bool = True,
          return_process: bool = False) -> int | subprocess.Popen:
    text = text.strip()
    if not text:
        raise ValueError("Выдели текст или передай его команде speak")
    STATE.mkdir(parents=True, exist_ok=True)
    with _worker_start_lock:
        if active_pid():
            raise RuntimeError("Озвучивание уже запущено; повторное нажатие его остановит")
        if START_LOCK.exists() and time.time() - START_LOCK.stat().st_mtime < 10:
            raise RuntimeError("Запуск озвучивания уже выполняется")
        START_LOCK.unlink(missing_ok=True)
        with START_LOCK.open("x", encoding="ascii") as reservation:
            reservation.write(str(os.getpid()))
        STARTED.write_text(str(time.time()), encoding="ascii")
        PLAYING.unlink(missing_ok=True)
        try:
            worker_command = ([sys.executable, "--worker"] if getattr(sys, "frozen", False)
                              else [sys.executable, str(Path(__file__).resolve()), "--worker"])
            env = frozen_child_environment(outlives_parent=outlives_parent) or os.environ.copy()
            env["M4SPEECH_WORKER_TEXT"] = text
            with LOG.open("a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} WORKER_SPAWN engine={settings()['TTS_ENGINE']} parent_pid={os.getpid()}\n")
                proc = subprocess.Popen(worker_command, stdin=subprocess.DEVNULL, stdout=log,
                                        stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
                                        env=env)
                log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} WORKER_PROCESS pid={proc.pid}\n")
            from windows.processes import write_worker_state
            write_worker_state(PID, proc.pid)
            if play_start:
                from windows.cues import play as play_cue
                play_cue("speech-start", settings().get("PLAYBACK_CUE_VOLUME", "1.0"))
            console_print(f"Озвучивание запущено (PID {proc.pid})")
            return proc if return_process else proc.pid
        except Exception:
            PID.unlink(missing_ok=True)
            raise
        finally:
            START_LOCK.unlink(missing_ok=True)


def piper_audio_file(text: str, cfg: dict[str, str]) -> Path:
    from piper import PiperVoice, SynthesisConfig

    model = Path(cfg["PIPER_MODEL"])
    if not model.is_file():
        raise FileNotFoundError(f"Модель Piper не найдена: {model}")
    voice = PiperVoice.load(str(model))
    syn_config = SynthesisConfig(
        length_scale=float(cfg["PIPER_LENGTH_SCALE"]),
        volume=float(cfg["PIPER_VOLUME"]),
    )
    fd, name = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    path = Path(name)
    try:
        with wave.open(str(path), "wb") as wav_file:
            voice.synthesize_wav(text, wav_file, syn_config=syn_config)
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise


def piper_models() -> dict[str, str]:
    """Return available Piper model display names mapped to model paths."""
    bundle_dir = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else APP_DIR
    candidates = (bundle_dir / "models", APP_DIR / "models", ROOT / "models")
    voice_names = {"irina": "Ирина", "denis": "Денис", "dmitri": "Дмитрий", "ruslan": "Руслан"}
    models: dict[str, str] = {}
    for directory in candidates:
        try:
            for model in directory.glob("*.onnx"):
                if model.with_suffix(model.suffix + ".json").is_file():
                    voice = model.stem.removeprefix("ru_RU-").removesuffix("-medium")
                    label = voice_names.get(voice, voice.replace("_", " ").title())
                    models.setdefault(label, str(model.resolve()))
        except OSError:
            continue
    return models


def windows_voices() -> dict[str, str]:
    """Enumerate installed Windows SAPI voices (the built-in System.Speech engine)."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    try:
        synthesizer = win32com.client.Dispatch("SAPI.SpVoice")
        voices = synthesizer.GetVoices()
        result = {}
        for index in range(voices.Count):
            token = voices.Item(index)
            name = str(token.GetDescription())
            result[name] = str(token.Id)
        return result
    finally:
        pythoncom.CoUninitialize()


def windows_speech(text: str, cfg: dict[str, str]) -> None:
    """Render the Windows SAPI voice to WAV, then play it with a live RMS meter."""
    import pythoncom
    import win32com.client
    import winsound

    fd, name = tempfile.mkstemp(prefix="tmp-m4speech-", suffix=".wav")
    os.close(fd)
    audio_path = Path(name)
    output_stream = None
    pythoncom.CoInitialize()
    try:
        synthesizer = win32com.client.Dispatch("SAPI.SpVoice")
        selected = cfg.get("WINDOWS_TTS_VOICE", "").strip()
        if selected:
            tokens = synthesizer.GetVoices()
            matched = False
            for index in range(tokens.Count):
                token = tokens.Item(index)
                if str(token.Id) == selected or str(token.GetDescription()) == selected:
                    synthesizer.Voice = token
                    matched = True
                    break
            if not matched:
                raise RuntimeError("Выбранный голос Windows больше не установлен")
        speed = float(cfg.get("MPV_PLAYBACK_SPEED", "1.0"))
        synthesizer.Rate = max(-10, min(10, round((speed - 1.0) * 10)))
        synthesizer.Volume = max(0, min(100, int(cfg.get("MPV_PLAYBACK_VOLUME", "100"))))
        output_stream = win32com.client.Dispatch("SAPI.SpFileStream")
        output_stream.Open(str(audio_path), 3, False)  # SSFMCreateForWrite
        synthesizer.AudioOutputStream = output_stream
        synthesizer.Speak(text, 0)
        output_stream.Close()
        output_stream = None

        AUDIO_PATH.write_text(str(audio_path), encoding="utf-8")
        PLAYING.write_text(str(time.time()), encoding="ascii")
        winsound.PlaySound(str(audio_path), winsound.SND_FILENAME)
    finally:
        if output_stream is not None:
            try:
                output_stream.Close()
            except Exception:
                pass
        _clear_audio_level()
        PLAYING.unlink(missing_ok=True)
        AUDIO_PATH.unlink(missing_ok=True)
        audio_path.unlink(missing_ok=True)
        pythoncom.CoUninitialize()


async def worker(text: str) -> int:
    # `--worker` normally inherits a directory created by `start()`, but the
    # GUI's voice-test path runs the worker directly in the UI process.
    STATE.mkdir(parents=True, exist_ok=True)
    cfg = settings()
    ready_ms = 0.0
    try:
        ready_ms = max(0.0, (time.time() - float(STARTED.read_text(encoding="ascii"))) * 1000)
    except (OSError, ValueError):
        pass
    with LOG.open("a", encoding="utf-8") as log:
        log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} WORKER_READY delay_ms={ready_ms:.0f} engine={cfg['TTS_ENGINE']}\n")
    max_attempts = max(1, min(8, int(cfg["API_MAX_ATTEMPTS"])))
    for attempt in range(1, max_attempts + 1):
        audio_path: Path | None = None
        pygame = None
        try:
            engine = cfg["TTS_ENGINE"].strip().lower()
            if engine == "piper":
                audio_path = piper_audio_file(text, cfg)
                AUDIO_PATH.write_text(str(audio_path), encoding="utf-8")
                if os.name == "nt":
                    import winsound
                    PLAYING.write_text(str(time.time()), encoding="ascii")
                    winsound.PlaySound(str(audio_path), winsound.SND_FILENAME)
                    return 0
            elif engine == "windows":
                started = time.perf_counter()
                with LOG.open("a", encoding="utf-8") as log:
                    log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} SAPI_START pid={os.getpid()}\n")
                windows_speech(text, cfg)
                elapsed_ms = (time.perf_counter() - started) * 1000
                with LOG.open("a", encoding="utf-8") as log:
                    log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} SAPI_DONE elapsed_ms={elapsed_ms:.0f}\n")
                return 0
            elif engine == "edge":
                from windows.edge_stream import speak, PlaybackStartedError

                def report(event, **metrics):
                    with LOG.open("a", encoding="utf-8") as log:
                        log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} {event} "
                                  + " ".join(f"{k}={v}" for k, v in metrics.items()) + "\n")
                try:
                    await speak(text, cfg, PLAYING, report)
                except PlaybackStartedError as exc:
                    report("EDGE_STREAM_INTERRUPTED", error=type(exc.__cause__).__name__)
                    return 1  # Never repeat the beginning after audible playback.
                return 0
            else:
                raise ValueError("TTS_ENGINE должен быть piper, windows или edge")

            import pygame
            pygame.mixer.init()
            pygame.mixer.music.load(str(audio_path))
            pygame.mixer.music.set_volume(max(0, min(100, int(cfg["MPV_PLAYBACK_VOLUME"]))) / 100)
            PLAYING.write_text(str(time.time()), encoding="ascii")
            pygame.mixer.music.play()
            while pygame.mixer.music.get_busy():
                await asyncio.sleep(0.15)
            pygame.mixer.quit()
            return 0
        except Exception as exc:
            PLAYING.unlink(missing_ok=True)
            _clear_audio_level()
            if pygame is not None:
                try:
                    pygame.mixer.quit()
                except Exception:
                    pass
            with LOG.open("a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} ATTEMPT {attempt} {type(exc).__name__}: {exc}\n")
            if attempt >= max_attempts:
                return 1
            delay = min(float(cfg["API_RETRY_MAX_SECONDS"]), float(cfg["API_RETRY_BASE_SECONDS"]) * 2 ** (attempt - 1))
            if engine == "edge":
                delay = min(delay, 0.5)
                with LOG.open("a", encoding="utf-8") as log:
                    log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} EDGE_RETRY next_attempt={attempt + 1} delay={delay:.2f}s\n")
            await asyncio.sleep(delay)
        finally:
            if audio_path is not None:
                audio_path.unlink(missing_ok=True)
                AUDIO_PATH.unlink(missing_ok=True)
            PLAYING.unlink(missing_ok=True)
            _clear_audio_level()
    return 1


def selection(notify_empty=None) -> int:
    from windows.clipboard import selected_text
    text = selected_text()
    if not text.strip():
        if notify_empty is not None:
            notify_empty()
        else:
            console_print("Сначала выдели текст", file=sys.stderr)
        return 0
    start(text, outlives_parent=True); return 0


def hotkey() -> None:
    import keyboard
    shortcut = settings()["HOTKEY"].strip()
    if not shortcut:
        raise ValueError("HOTKEY не может быть пустым")
    console_print(f"Горячая клавиша активна: {shortcut}")
    keyboard.add_hotkey(shortcut, selection)
    keyboard.wait()


def tray() -> None:
    from windows.app import run_application
    run_application(sys.modules[__name__], background=True)


def main() -> int:
    args = sys.argv[1:]
    if "--debug" in args:
        args.remove("--debug")
        os.environ["M4SPEECH_DEBUG"] = "1"
    if args and args[0] == "--settings-webview" and len(args) == 2:
        from settings_webview import run_settings_webview
        run_settings_webview(args[1])
        return 0
    if not args or args in (["--settings"], ["settings"], ["--background"], ["tray"]):
        from windows.app import run_application
        return run_application(
            sys.modules[__name__],
            background=args in (["--background"], ["tray"]),
            settings=args in (["--settings"], ["settings"]),
        )
    if args == ["--verify-audio-backend"]:
        import winsound
        import av
        import pygame
        import soundcard
        av.CodecContext.create("mp3", "r")
        console_print(f"winsound ready; pygame {pygame.version.ver}; WASAPI loopback module ready")
        return 0
    if args == ["--verify-win32-backend"]:
        import pythoncom
        import pywintypes
        import win32api
        import win32con
        import win32gui
        import win32process
        import win32com.client
        if not win32api.GetWindowsDirectory() or not win32gui.GetDesktopWindow():
            raise RuntimeError("Win32 API smoke test failed")
        console_print(f"pywin32 from {pywintypes.__file__}; pythoncom {pythoncom.__name__} ready")
        return 0
    if args == ["--verify-edge-tts"]:
        import edge_tts
        if not callable(getattr(edge_tts, "Communicate", None)):
            raise RuntimeError("Edge TTS Communicate API is not bundled")
        console_print("Edge TTS package and Communicate API ready")
        return 0
    if args == ["--verify-webview-runtime"]:
        import webview
        if not callable(getattr(webview, "create_window", None)):
            raise RuntimeError("pywebview create_window API is not bundled")
        console_print("pywebview package and create_window API ready")
        return 0
    if args == ["--verify-tray-icon"]:
        import pystray
        from PIL import Image
        assets = Path(getattr(sys, "_MEIPASS", APP_DIR)) / "resources"
        images = []
        for filename in ("m4-speech.png", "m4-speech-playing.png"):
            with Image.open(assets / filename) as source:
                image = source.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
            if image.size != (64, 64):
                raise RuntimeError(f"Invalid tray icon dimensions: {filename}")
            images.append(image)
        menu = pystray.Menu(pystray.MenuItem("Smoke test", lambda _icon, _item: None))
        pystray.Icon("m4speech-smoke-test", images[0], "M4Speech", menu)
        console_print("pystray icon object and both bundled tray images ready")
        return 0
    if args == ["--verify-ui-runtime"]:
        import tkinter
        console_print(f"Tk {tkinter.Tcl().eval('info patchlevel')} ready")
        return 0
    if args == ["--verify-windows-voices"]:
        voices = windows_voices()
        if not voices:
            raise RuntimeError("Windows не вернула установленные SAPI-голоса")
        console_print("Windows SAPI voices: " + ", ".join(voices))
        return 0
    if args == ["--verify-windows-speech"]:
        windows_speech("Проверка встроенного голоса Windows", settings())
        return 0
    if args and args[0] == "--verify-local-piper" and len(args) <= 2:
        audio_path = piper_audio_file("Проверка локального голоса", settings())
        try:
            console_print(f"Piper WAV ready: {audio_path.stat().st_size} bytes")
        finally:
            audio_path.unlink(missing_ok=True)
        if len(args) == 2:
            Path(args[1]).write_text("ok", encoding="ascii")
        return 0
    if args == ["--verify-piper-voices"]:
        available = piper_models()
        if not available:
            raise RuntimeError("Не найдено ни одной модели Piper")
        for name, model in sorted(available.items()):
            cfg = settings()
            cfg["PIPER_MODEL"] = model
            audio_path = piper_audio_file("Проверка голоса", cfg)
            try:
                console_print(f"Piper {name}: {audio_path.stat().st_size} bytes")
            finally:
                audio_path.unlink(missing_ok=True)
        return 0
    if args and args[0] == "--verify-detached-worker" and len(args) == 2:
        command = [sys.executable, "--verify-local-piper", args[1]]
        subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                         creationflags=subprocess.CREATE_NO_WINDOW,
                         env=frozen_child_environment(outlives_parent=True))
        return 0
    if args == ["--worker"]:
        text = os.environ.pop("M4SPEECH_WORKER_TEXT", "")
        if not text and sys.stdin is not None:
            text = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        try:
            exit_code = asyncio.run(worker(text))
            with LOG.open("a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} WORKER_EXIT code={exit_code}\n")
            return exit_code
        finally:
            try:
                from windows.processes import read_worker_state
                state = read_worker_state(PID)
                if state and state[0] == os.getpid(): PID.unlink()
            except (OSError, ValueError):
                pass
            PLAYING.unlink(missing_ok=True)
            _clear_audio_level()
            _cleanup_audio_temp()
    if args == ["stop"]:
        stopped = stop_speech()
        console_print("Озвучивание остановлено" if stopped else "Озвучивание не запущено")
        return 0
    if args == ["status"]:
        pid = active_pid(); console_print(f"Озвучивание запущено (PID {pid})" if pid else "Озвучивание не запущено")
        return 0 if pid else 1
    if args == ["selection"]: return selection()
    if args == ["hotkey"]: hotkey(); return 0
    if args == ["tray"]: tray(); return 0
    if args and args[0] == "speak": args = args[1:]
    if not args: console_print("Использование: speak TEXT | stop | status | selection | hotkey"); return 2
    return 0 if start(" ".join(args), outlives_parent=True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
