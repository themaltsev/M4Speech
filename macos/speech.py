"""macOS menu-bar runtime for selected-text-speech."""
from __future__ import annotations

import asyncio
import fcntl
import hashlib
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
from itertools import chain
import time
from pathlib import Path

APP = "selected-text-speech"
SUPPORT = Path.home() / "Library" / "Application Support" / APP
CONFIG = SUPPORT / "config.env"
STATE = SUPPORT / "state"
PID = STATE / "worker.pid"
STARTED = STATE / "started-at"
PLAYING = STATE / "playing"
SELECTION = STATE / "worker-selection"
LOG = STATE / "tts.log"
TRAY_ICON = Path(__file__).resolve().parent / "resources" / "m4-speech-template.png"


def settings() -> dict[str, str]:
    values = {
        "TTS_ENGINE": "piper",
        "PIPER_MODEL": str(SUPPORT / "models" / "ru_RU-irina-medium.onnx"),
        "PIPER_LENGTH_SCALE": "",
        "PIPER_VOLUME": "1.0",
        "EDGE_TTS_VOICE": "ru-RU-SvetlanaNeural", "EDGE_TTS_RATE": "+0%",
        "EDGE_TTS_VOLUME": "+0%", "EDGE_TTS_PITCH": "+0Hz",
        "EDGE_TTS_CONNECT_TIMEOUT": "10", "EDGE_TTS_RECEIVE_TIMEOUT": "60",
        "MACOS_TTS_VOICE": "",
        "MPV_PLAYBACK_SPEED": "1.35", "MPV_PLAYBACK_VOLUME": "100",
        "PLAYBACK_CUE_VOLUME": "1.0",
        "API_MAX_ATTEMPTS": "3", "API_RETRY_BASE_SECONDS": "1.5",
        "API_RETRY_MAX_SECONDS": "8", "HOTKEY": "cmd+esc", "CHECK_UPDATES_ON_STARTUP": "false",
    }
    try:
        for line in CONFIG.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                if key.strip() in values:
                    values[key.strip()] = value.strip().strip("\"'")
    except FileNotFoundError:
        pass
    values.update({key: value for key, value in os.environ.items() if key in values})
    model_path = Path(values["PIPER_MODEL"]).expanduser()
    if not model_path.is_absolute():
        model_path = SUPPORT / model_path
    values["PIPER_MODEL"] = str(model_path)
    if not values["PIPER_LENGTH_SCALE"].strip():
        values["PIPER_LENGTH_SCALE"] = str(1.0 / float(values["MPV_PLAYBACK_SPEED"]))
    return values


def state_dir() -> None:
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        STATE.chmod(0o700)
    except OSError:
        pass


def active_pid() -> int | None:
    try:
        pid = int(PID.read_text(encoding="ascii").strip())
        os.kill(pid, 0)
        if os.getpgid(pid) != pid:
            raise ValueError("not an isolated speech process")
        cmd = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=2).stdout
        if str(Path(__file__).resolve()) not in cmd:
            raise ValueError("PID no longer belongs to speech process")
        return pid
    except (OSError, ValueError, subprocess.TimeoutExpired):
        PID.unlink(missing_ok=True)
        return None


def selection_hash(pid: int) -> str | None:
    try:
        owner, digest = SELECTION.read_text(encoding="ascii").split()
        return digest if int(owner) == pid else None
    except (OSError, ValueError):
        return None


def clear_selection_hash(pid: int) -> None:
    try:
        owner, _digest = SELECTION.read_text(encoding="ascii").split()
        if int(owner) == pid:
            SELECTION.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass


def play_cancel_cue() -> None:
    source_dir = Path(__file__).resolve().parent
    cue = next((candidate for candidate in (
        source_dir / "resources" / "sounds" / "speech-cancel.wav",
        source_dir.parent / "resources" / "sounds" / "speech-cancel.wav",
    ) if candidate.is_file()), None)
    if cue is None:
        return
    try:
        volume = max(0.0, min(1.0, float(settings()["PLAYBACK_CUE_VOLUME"])))
        subprocess.Popen(["/usr/bin/afplay", "-v", str(volume), str(cue)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, ValueError):
        pass


def start(text: str) -> int:
    text = text.strip()
    if not text:
        raise ValueError("Выдели текст или передай его команде speak")
    state_dir()
    with (STATE / "lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if active_pid():
            raise RuntimeError("Озвучивание уже запущено; останови текущую речь")
        STARTED.write_text(str(time.time()), encoding="ascii")
        PLAYING.unlink(missing_ok=True)
        with LOG.open("a", encoding="utf-8") as log:
            proc = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "--worker"],
                stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        PID.write_text(str(proc.pid), encoding="ascii")
        PID.chmod(0o600)
        digest = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()
        SELECTION.write_text(f"{proc.pid} {digest}\n", encoding="ascii")
        SELECTION.chmod(0o600)
        assert proc.stdin is not None
        try:
            proc.stdin.write(text.encode("utf-8"))
            proc.stdin.close()
        except BrokenPipeError as error:
            PID.unlink(missing_ok=True)
            clear_selection_hash(proc.pid)
            raise RuntimeError("Не удалось запустить процесс озвучивания") from error
    return proc.pid


def stop() -> bool:
    pid = active_pid()
    if pid is None:
        return False
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    PID.unlink(missing_ok=True)
    clear_selection_hash(pid)
    PLAYING.unlink(missing_ok=True)
    STARTED.unlink(missing_ok=True)
    return True


class Cancelled(Exception):
    pass


def _cancel(_signum: int, _frame: object) -> None:
    raise Cancelled


def piper_worker(text: str, cfg: dict[str, str]) -> int:
    from piper import PiperVoice, SynthesisConfig

    voice = PiperVoice.load(cfg["PIPER_MODEL"])
    synthesis = SynthesisConfig(
        length_scale=float(cfg["PIPER_LENGTH_SCALE"]),
        volume=float(cfg["PIPER_VOLUME"]),
    )
    chunks = iter(voice.synthesize(text, syn_config=synthesis))
    first = next(chunks, None)
    if first is None:
        raise RuntimeError("Piper не вернул аудио")
    with LOG.open("ab") as player_log:
        player = subprocess.Popen(
            ["mpv", "--no-video", "--really-quiet", "--cache=no",
             "--demuxer=rawaudio", "--demuxer-rawaudio-format=s16le",
             f"--demuxer-rawaudio-rate={first.sample_rate}",
             f"--demuxer-rawaudio-channels={first.sample_channels}", "-"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=player_log,
        )
    assert player.stdin is not None
    try:
        for chunk in chain((first,), chunks):
            player.stdin.write(chunk.audio_int16_bytes)
            player.stdin.flush()
            if not PLAYING.exists():
                PLAYING.write_text(str(time.time()), encoding="ascii")
        player.stdin.close()
        player.stdin = None
        result = player.wait()
        if result:
            raise RuntimeError(f"mpv exited with status {result}")
        return 0
    except Exception:
        if player.poll() is None:
            player.terminate()
            try:
                player.wait(timeout=2)
            except subprocess.TimeoutExpired:
                player.kill()
        raise


def macos_voices() -> dict[str, str]:
    """Return voices installed in the macOS Speech system preference."""
    result = subprocess.run(
        ["/usr/bin/say", "-v", "?"], capture_output=True, text=True,
        check=False, timeout=10,
    )
    voices: dict[str, str] = {}
    for line in result.stdout.splitlines():
        columns = re.split(r"\s{2,}", line.strip(), maxsplit=2)
        if len(columns) >= 2 and re.fullmatch(r"[A-Za-z]{2,3}_[A-Za-z0-9-]+", columns[1]):
            name = columns[0].strip()
            if name:
                voices[name] = name
    return voices


def macos_worker(text: str, cfg: dict[str, str]) -> int:
    """Synthesize with macOS `say`, then play through CoreAudio's `afplay`."""
    fd, filename = tempfile.mkstemp(prefix="m4speech-speech-", suffix=".aiff", dir=STATE)
    os.close(fd)
    audio_file = Path(filename)
    try:
        speed = max(0.5, min(2.5, float(cfg["MPV_PLAYBACK_SPEED"])))
        rate = max(80, min(450, round(175 * speed)))
        command = ["/usr/bin/say"]
        voice = cfg.get("MACOS_TTS_VOICE", "").strip()
        if voice:
            command.extend(["-v", voice])
        command.extend(["-r", str(rate), "-o", str(audio_file), text])
        with LOG.open("ab") as log:
            result = subprocess.run(
                command, stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, check=False,
            )
        if result.returncode:
            with LOG.open("a", encoding="utf-8") as log:
                log.write(f"MACOS_SAY_ERROR exit={result.returncode}\n")
            return result.returncode
        volume = max(0, min(100, int(cfg["MPV_PLAYBACK_VOLUME"]))) / 100
        PLAYING.write_text(str(time.time()), encoding="ascii")
        with LOG.open("ab") as log:
            return subprocess.run(
                ["/usr/bin/afplay", "-v", str(volume), str(audio_file)],
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                check=False,
            ).returncode
    finally:
        audio_file.unlink(missing_ok=True)


async def worker(text: str) -> int:
    cfg = settings()
    engine = cfg["TTS_ENGINE"].strip().lower()
    if engine == "macos":
        try:
            return macos_worker(text, cfg)
        except Cancelled:
            raise
        except Exception as error:
            with LOG.open("a", encoding="utf-8") as log:
                log.write(f"MACOS_TTS_ERROR {type(error).__name__}: {error}\n")
            return 1
    if engine == "piper":
        try:
            return piper_worker(text, cfg)
        except Cancelled:
            raise
        except Exception as error:
            with LOG.open("a", encoding="utf-8") as log:
                log.write(f"PIPER_ERROR {type(error).__name__}: {error}\n")
            return 1
    if engine != "edge":
        with LOG.open("a", encoding="utf-8") as log:
            log.write(f"CONFIG_ERROR unsupported TTS_ENGINE={engine}\n")
        return 1
    import edge_tts
    attempts = max(1, min(8, int(cfg["API_MAX_ATTEMPTS"])))
    log_path = LOG
    for attempt in range(1, attempts + 1):
        audio_started = False
        player: subprocess.Popen[bytes] | None = None
        try:
            client = edge_tts.Communicate(
                text, voice=cfg["EDGE_TTS_VOICE"], rate=cfg["EDGE_TTS_RATE"],
                volume=cfg["EDGE_TTS_VOLUME"], pitch=cfg["EDGE_TTS_PITCH"],
                connect_timeout=int(cfg["EDGE_TTS_CONNECT_TIMEOUT"]),
                receive_timeout=int(cfg["EDGE_TTS_RECEIVE_TIMEOUT"]),
            )
            async for chunk in client.stream():
                if chunk["type"] != "audio":
                    continue
                if player is None:
                    with log_path.open("ab") as player_log:
                        player = subprocess.Popen(
                            ["mpv", "--no-video", "--really-quiet",
                             f"--speed={cfg['MPV_PLAYBACK_SPEED']}",
                             f"--volume={cfg['MPV_PLAYBACK_VOLUME']}", "--cache=no", "-"],
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                            stderr=player_log,
                        )
                assert player.stdin is not None
                player.stdin.write(chunk["data"])
                player.stdin.flush()
                if not audio_started:
                    audio_started = True
                    PLAYING.write_text(str(time.time()), encoding="ascii")
            if player is None:
                raise RuntimeError("Edge TTS did not return audio")
            assert player.stdin is not None
            player.stdin.close()
            player.stdin = None
            player_code = player.wait()
            if player_code == 0:
                return 0
            raise RuntimeError(f"mpv exited with status {player_code}")
        except Cancelled:
            raise
        except Exception as error:
            if player is not None and player.poll() is None:
                player.terminate()
                try:
                    player.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    player.kill()
            with log_path.open("a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} ATTEMPT {attempt} "
                          f"audio_started={audio_started} {type(error).__name__}: {error}\n")
            if audio_started or attempt >= attempts:
                return 1
            PLAYING.unlink(missing_ok=True)
            delay = min(float(cfg["API_RETRY_MAX_SECONDS"]), float(cfg["API_RETRY_BASE_SECONDS"]) * 2 ** (attempt - 1))
            await asyncio.sleep(delay)
    return 1


def notify_no_selection() -> None:
    subprocess.run(
        ["osascript", "-e", 'display notification "Сначала выдели текст" with title "Озвучивание"'],
        check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
    )


def _check_startup_updates(cfg: dict[str, str]) -> None:
    if cfg.get("CHECK_UPDATES_ON_STARTUP", "false").strip().lower() not in {"1", "true", "yes"}:
        return

    def check() -> None:
        try:
            app_root = Path(__file__).resolve().parent
            if not (app_root / "updates.py").is_file():
                app_root = app_root.parent
            sys.path.insert(0, str(app_root))
            from updates import check_latest_release
            release = check_latest_release()
            if release.get("available"):
                subprocess.run(
                    ["osascript", "-e", 'display notification "Доступна новая версия. Открой настройки M4Speech." with title "M4Speech"'],
                    check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
                )
        except Exception as error:
            with LOG.open("a", encoding="utf-8") as log:
                log.write(f"STARTUP_UPDATE_CHECK_ERROR {type(error).__name__}: {error}\n")

    threading.Thread(target=check, name="m4speech-update-check", daemon=True).start()


def selection() -> None:
    active = active_pid()
    current_hash = selection_hash(active) if active is not None else None
    if active is not None:
        stop()

    import pynput.keyboard

    previous = subprocess.run(["pbpaste"], capture_output=True, check=False).stdout
    try:
        subprocess.run(["pbcopy"], input=b"", check=False)
        controller = pynput.keyboard.Controller()
        with controller.pressed(pynput.keyboard.Key.cmd):
            controller.press("c")
            controller.release("c")
        time.sleep(0.18)
        selected = subprocess.run(["pbpaste"], capture_output=True, check=False).stdout.decode("utf-8", errors="replace").strip()
    finally:
        subprocess.run(["pbcopy"], input=previous, check=False)

    selected_hash = hashlib.sha256(selected.encode("utf-8")).hexdigest() if selected else None
    if selected and (active is None or current_hash is None or selected_hash != current_hash):
        start(selected)
    elif active is not None:
        play_cancel_cue()
    else:
        notify_no_selection()


def hotkey_listener(shortcut: str) -> None:
    from pynput import keyboard

    aliases = {"cmd": "cmd", "command": "cmd", "ctrl": "ctrl", "control": "ctrl",
               "alt": "alt", "option": "alt", "shift": "shift", "esc": "esc",
               "escape": "esc", "space": "space", "return": "enter"}
    parts = [part.strip().lower() for part in shortcut.split("+") if part.strip()]
    if len(parts) < 2:
        raise ValueError("HOTKEY должен содержать минимум модификатор и клавишу, например cmd+esc")
    normalized = [aliases.get(part, part) for part in parts]
    hotkey = "+".join(token if len(token) == 1 and token.isalnum() else f"<{token}>"
                       for token in normalized)
    listener = keyboard.GlobalHotKeys({hotkey: selection})
    listener.daemon = True
    listener.start()


def tray() -> None:
    import rumps

    cfg = settings()
    _check_startup_updates(cfg)
    try:
        hotkey_listener(cfg["HOTKEY"])
    except Exception as error:
        with LOG.open("a", encoding="utf-8") as log:
            log.write(f"HOTKEY_ERROR {type(error).__name__}: {error}\n")

    class SpeechApp(rumps.App):
        def __init__(self) -> None:
            super().__init__("M4Speech", title=None, icon=str(TRAY_ICON), template=True, quit_button=None)
            self.stop_item = rumps.MenuItem("Остановить озвучивание", callback=self.stop_speech)
            self.hotkey_item = rumps.MenuItem(f"Хоткей: {cfg['HOTKEY']}")
            self.hotkey_item.set_callback(None)
            self.settings_item = rumps.MenuItem("Настройки…", callback=self.open_settings)
            self.quit_item = rumps.MenuItem("Выход", callback=lambda _sender: rumps.quit_application())
            self.menu = [self.stop_item, self.hotkey_item, self.settings_item, None, self.quit_item]
            self.timer = rumps.Timer(self.update_status, 1)
            self.timer.start()

        def update_status(self, _timer: object) -> None:
            pid = active_pid()
            if pid is None:
                self.title = None
                self.stop_item.set_callback(None)
                return
            try:
                elapsed = max(0, int(time.time() - float(STARTED.read_text(encoding="ascii"))))
            except (OSError, ValueError):
                elapsed = 0
            if PLAYING.exists():
                self.title = f"{elapsed}s"
            else:
                self.title = f"{elapsed}s"
            self.stop_item.set_callback(self.stop_speech)

        def stop_speech(self, _sender: object) -> None:
            stop()
            self.title = None

        def open_settings(self, _sender: object) -> None:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve().with_name("settings_gui.py"))])

    SpeechApp().run()


def main() -> int:
    args = sys.argv[1:]
    state_dir()
    if args == ["--worker"]:
        text = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        signal.signal(signal.SIGTERM, _cancel)
        signal.signal(signal.SIGINT, _cancel)
        try:
            return asyncio.run(worker(text))
        except Cancelled:
            return 143
        finally:
            try:
                if PID.read_text(encoding="ascii").strip() == str(os.getpid()):
                    PID.unlink()
            except (OSError, ValueError):
                pass
            PLAYING.unlink(missing_ok=True)
            STARTED.unlink(missing_ok=True)
            clear_selection_hash(os.getpid())
    if args == ["tray"]:
        tray()
        return 0
    if args == ["stop"]:
        print("Озвучивание остановлено" if stop() else "Озвучивание не запущено")
        return 0
    if args == ["status"]:
        pid = active_pid()
        print(f"Озвучивание запущено (PID {pid})" if pid else "Озвучивание не запущено")
        return 0 if pid else 1
    if args == ["selection"]:
        selection()
        return 0
    if args and args[0] == "speak":
        args = args[1:]
    if args:
        print(f"Озвучивание запущено (PID {start(' '.join(args))})")
        return 0
    if not sys.stdin.isatty():
        print(f"Озвучивание запущено (PID {start(sys.stdin.read())})")
        return 0
    print("Использование: speak TEXT | speak-selection | stop-speech | speak-status", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
