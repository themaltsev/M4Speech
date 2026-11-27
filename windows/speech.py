"""Small Windows runtime for selected-text-speech."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

APP = "selected-text-speech"
APP_DIR = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
           else Path(__file__).resolve().parents[1])
PORTABLE = getattr(sys, "frozen", False) and Path(sys.executable).name.lower() == "m4-tts.exe"
ROOT = APP_DIR if PORTABLE else Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP
STATE = ROOT / "state"
CONFIG = ROOT / "config.env" if PORTABLE else Path(os.environ.get("APPDATA", Path.home())) / APP / "config.env"
PID = STATE / "worker.pid"
TRAY_PID = STATE / "tray.pid"
STARTED = STATE / "started-at"
PLAYING = STATE / "playing"
LOG = STATE / "tts.log"


def console_print(*args: object, file=None, **kwargs: object) -> None:
    """Print diagnostics when a console exists; tolerate windowed builds."""
    stream = sys.stdout if file is None else file
    if stream is not None:
        print(*args, file=stream, **kwargs)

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
    values = {
        "TTS_ENGINE": "piper",
        "PIPER_MODEL": str(bundle_dir / "models" / "ru_RU-irina-medium.onnx"),
        "PIPER_LENGTH_SCALE": "",
        "PIPER_VOLUME": "1.0",
        "EDGE_TTS_VOICE": "ru-RU-SvetlanaNeural", "EDGE_TTS_RATE": "+0%",
        "EDGE_TTS_VOLUME": "+0%", "EDGE_TTS_PITCH": "+0Hz",
        "MPV_PLAYBACK_SPEED": "1.35", "MPV_PLAYBACK_VOLUME": "100",
        "API_MAX_ATTEMPTS": "3", "API_RETRY_BASE_SECONDS": "1.5",
        "API_RETRY_MAX_SECONDS": "8", "MPV_PATH": "mpv",
        "HOTKEY": "alt+esc",
    }
    try:
        for line in CONFIG.read_text(encoding="utf-8").splitlines():
            line = line.strip().lstrip("\ufeff")
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("\"'")
    except FileNotFoundError:
        pass
    values.update({k: v for k, v in os.environ.items() if k in values})
    model_path = Path(values["PIPER_MODEL"]).expanduser()
    if not model_path.is_absolute():
        model_path = APP_DIR / model_path
    values["PIPER_MODEL"] = str(model_path)
    if not values["PIPER_LENGTH_SCALE"].strip():
        values["PIPER_LENGTH_SCALE"] = str(1.0 / float(values["MPV_PLAYBACK_SPEED"]))
    return values


def frozen_child_environment() -> dict[str, str] | None:
    if not getattr(sys, "frozen", False):
        return None
    env = os.environ.copy()
    # This child outlives its one-file parent; give it an independent _MEIPASS.
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def active_pid() -> int | None:
    try:
        pid = int(PID.read_text().strip())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        PID.unlink(missing_ok=True)
        return None


def stop_speech() -> bool:
    pid = active_pid()
    if pid is None:
        return False
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    PID.unlink(missing_ok=True)
    PLAYING.unlink(missing_ok=True)
    STARTED.unlink(missing_ok=True)
    return True


def start(text: str) -> int:
    text = text.strip()
    if not text:
        raise ValueError("Выдели текст или передай его команде speak")
    STATE.mkdir(parents=True, exist_ok=True)
    try:
        with PID.open("x", encoding="ascii") as reservation:
            reservation.write(str(os.getpid()))
    except FileExistsError:
        if active_pid():
            raise RuntimeError("Озвучивание уже запущено; используй stop-speech")
        with PID.open("x", encoding="ascii") as reservation:
            reservation.write(str(os.getpid()))
    STARTED.write_text(str(time.time()), encoding="ascii")
    PLAYING.unlink(missing_ok=True)
    try:
        worker_command = ([sys.executable, "--worker"] if getattr(sys, "frozen", False)
                          else [sys.executable, str(Path(__file__).resolve()), "--worker"])
        with LOG.open("a", encoding="utf-8") as log:
            proc = subprocess.Popen(worker_command,
                                    stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
                                    creationflags=subprocess.CREATE_NO_WINDOW,
                                    env=frozen_child_environment())
        PID.write_text(str(proc.pid), encoding="ascii")
    except Exception:
        PID.unlink(missing_ok=True)
        raise
    assert proc.stdin is not None
    proc.stdin.write(text.encode("utf-8")); proc.stdin.close()
    console_print(f"Озвучивание запущено (PID {proc.pid})")
    return proc.pid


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


async def worker(text: str) -> int:
    cfg = settings()
    max_attempts = max(1, min(8, int(cfg["API_MAX_ATTEMPTS"])))
    for attempt in range(1, max_attempts + 1):
        audio_path: Path | None = None
        pygame = None
        try:
            engine = cfg["TTS_ENGINE"].strip().lower()
            if engine == "piper":
                audio_path = piper_audio_file(text, cfg)
                if os.name == "nt":
                    import winsound
                    PLAYING.write_text(str(time.time()), encoding="ascii")
                    winsound.PlaySound(str(audio_path), winsound.SND_FILENAME)
                    return 0
            elif engine == "edge":
                import edge_tts
                audio = bytearray()
                communicate = edge_tts.Communicate(
                    text, voice=cfg["EDGE_TTS_VOICE"], rate=cfg["EDGE_TTS_RATE"],
                    volume=cfg["EDGE_TTS_VOLUME"], pitch=cfg["EDGE_TTS_PITCH"])
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        audio.extend(chunk["data"])
                if not audio:
                    raise RuntimeError("Edge TTS не вернул аудио")
                with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as out:
                    out.write(audio)
                    audio_path = Path(out.name)
            else:
                raise ValueError("TTS_ENGINE должен быть piper или edge")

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
            if pygame is not None:
                try:
                    pygame.mixer.quit()
                except Exception:
                    pass
            with LOG.open("a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} ATTEMPT {attempt} {type(exc).__name__}: {exc}\n")
            if attempt >= max_attempts:
                return 1
            await asyncio.sleep(min(float(cfg["API_RETRY_MAX_SECONDS"]), float(cfg["API_RETRY_BASE_SECONDS"]) * 2 ** (attempt - 1)))
        finally:
            if audio_path is not None:
                audio_path.unlink(missing_ok=True)
    return 1


def selection(notify_empty=None) -> int:
    # Ctrl+C is used only on explicit hotkey; restore clipboard text afterwards.
    import keyboard
    import tkinter as tk
    root = tk.Tk(); root.withdraw()
    try:
        try: previous = root.clipboard_get()
        except tk.TclError: previous = ""
        root.clipboard_clear(); root.update()
        keyboard.press_and_release("ctrl+c")
        time.sleep(0.18)
        try: text = root.clipboard_get()
        except tk.TclError: text = ""
        root.clipboard_clear()
        if previous:
            root.clipboard_append(previous)
        root.update()
    finally:
        root.destroy()
    if not text.strip():
        if notify_empty is not None:
            notify_empty()
        else:
            console_print("Сначала выдели текст", file=sys.stderr)
        return 0
    start(text); return 0


def hotkey() -> None:
    import keyboard
    shortcut = settings()["HOTKEY"].strip()
    if not shortcut:
        raise ValueError("HOTKEY не может быть пустым")
    console_print(f"Горячая клавиша активна: {shortcut}")
    keyboard.add_hotkey(shortcut, selection)
    keyboard.wait()


def tray() -> None:
    import keyboard
    import pystray
    from PIL import Image

    STATE.mkdir(parents=True, exist_ok=True)
    try:
        with TRAY_PID.open("x", encoding="ascii") as tray_file:
            tray_file.write(str(os.getpid()))
    except FileExistsError:
        try:
            old_pid = int(TRAY_PID.read_text(encoding="ascii"))
            os.kill(old_pid, 0)
            raise RuntimeError("Значок утилиты уже запущен")
        except (OSError, ValueError):
            TRAY_PID.unlink(missing_ok=True)
            TRAY_PID.write_text(str(os.getpid()), encoding="ascii")
    cfg = settings()

    def make_icon(mode: str) -> Image.Image:
        asset_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "resources"
        asset = asset_root / ("m4-tts-playing.png" if mode == "playing" else "m4-tts.png")
        with Image.open(asset) as source:
            return source.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)

    def stop_item(_icon: object, _item: object) -> None:
        stop_speech()

    def quit_item(icon: object, _item: object) -> None:
        keyboard.unhook_all_hotkeys()
        icon.stop()

    def settings_item(_icon: object, _item: object) -> None:
        from settings_gui import main as show_settings
        threading.Thread(target=show_settings, daemon=True).start()

    icon = pystray.Icon(
        "m4-tts", make_icon("waiting"), "M4-TTS — готово",
        menu=pystray.Menu(
            pystray.MenuItem("Остановить озвучивание", stop_item),
            pystray.MenuItem(f"Хоткей: {cfg['HOTKEY']}", None, enabled=False),
            pystray.MenuItem("Настройки…", settings_item),
            pystray.MenuItem("Выход", quit_item),
        ),
    )

    def on_hotkey() -> None:
        try:
            selection(lambda: icon.notify("Сначала выдели текст", "Озвучивание"))
        except Exception as exc:
            with LOG.open("a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} HOTKEY_ERROR {type(exc).__name__}: {exc}\n")

    keyboard.add_hotkey(cfg["HOTKEY"], on_hotkey)

    def update_status() -> None:
        while True:
            if not icon.visible:
                time.sleep(0.2)
                continue
            pid = active_pid()
            if pid:
                try:
                    started = float(STARTED.read_text(encoding="ascii"))
                except (OSError, ValueError):
                    started = time.time()
                elapsed = max(0, int(time.time() - started))
                playing = PLAYING.exists()
                icon.icon = make_icon("playing" if playing else "waiting")
                icon.title = f"{'Идёт озвучивание' if playing else 'Ожидание TTS'} • {elapsed} с"
            else:
                icon.icon = make_icon("waiting")
                icon.title = "Озвучивание текста • готово"
            time.sleep(1)

    import threading
    threading.Thread(target=update_status, daemon=True).start()
    try:
        icon.run()
    finally:
        keyboard.unhook_all_hotkeys()
        try:
            if TRAY_PID.read_text(encoding="ascii").strip() == str(os.getpid()): TRAY_PID.unlink()
        except (OSError, ValueError):
            pass


def main() -> int:
    args = sys.argv[1:]
    # A portable copy is launched directly from Explorer with no arguments.
    # Start the tray in that case; the old CLI usage path just exited.
    if not args:
        tray()
        return 0
    if args == ["settings"]:
        from settings_gui import main as show_settings
        show_settings()
        return 0
    if args == ["--verify-audio-backend"]:
        import winsound
        import pygame
        console_print(f"winsound ready; pygame {pygame.version.ver}")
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
    if args and args[0] == "--verify-detached-worker" and len(args) == 2:
        command = [sys.executable, "--verify-local-piper", args[1]]
        subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                         creationflags=subprocess.CREATE_NO_WINDOW,
                         env=frozen_child_environment())
        return 0
    if args == ["--worker"]:
        text = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        try: return asyncio.run(worker(text))
        finally:
            try:
                if PID.read_text(encoding="ascii").strip() == str(os.getpid()): PID.unlink()
            except (OSError, ValueError):
                pass
            PLAYING.unlink(missing_ok=True)
            STARTED.unlink(missing_ok=True)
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
    return 0 if start(" ".join(args)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
