"""Linux update handoff. Only target a verified M4Speech tray of this source tree."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from pathlib import Path


def tray_matches(pid: int, root: Path, proc: Path = Path("/proc")) -> bool:
    if pid <= 1 or pid == os.getpid():
        return False
    try:
        entry = proc / str(pid)
        if entry.stat().st_uid != os.getuid():
            return False
        argv = (entry / "cmdline").read_bytes().split(b"\0")
        if b"-m" not in argv or b"selected_text_speech.tray" not in argv:
            return False
        env = (entry / "environ").read_bytes().split(b"\0")
        paths = next((os.fsdecode(x[11:]).split(os.pathsep)
                      for x in env if x.startswith(b"PYTHONPATH=")), [])
        expected = (root / "linux-gnome/src").resolve()
        return any(Path(p).resolve() == expected for p in paths if p)
    except (OSError, ValueError):
        return False


def find_tray(root: Path, proc: Path = Path("/proc")) -> int | None:
    candidates = [os.getppid()]
    try:
        candidates.append(int((root / ".runtime/tray.pid").read_text()))
    except (OSError, ValueError):
        pass
    for pid in dict.fromkeys(candidates):
        if tray_matches(pid, root, proc):
            return pid
    matches = [int(p.name) for p in proc.iterdir() if p.name.isdigit()
               and tray_matches(int(p.name), root, proc)]
    if len(matches) > 1:
        raise RuntimeError("Найдено несколько процессов M4Speech. Закрой лишние экземпляры.")
    return matches[0] if matches else None


def request_restart(root: Path) -> None:
    root = root.resolve()
    installed = (Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
                 / "m4speech/source").resolve()
    if root != installed:
        raise RuntimeError("Пакет обновлён. Открой установленный M4Speech из меню приложений; исходный checkout не заменяется.")
    pid = find_tray(root)
    runtime = root / ".runtime"
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = runtime / "reopen-after-update.json"
    temp = marker.with_suffix(".tmp")
    temp.write_text(json.dumps({"at": time.monotonic(), "settings_pid": os.getpid()}), encoding="utf-8")
    temp.chmod(0o600)
    os.replace(temp, marker)
    try:
        if pid is not None:
            if not tray_matches(pid, root):
                raise RuntimeError("Процесс M4Speech изменился; повтори запуск из меню.")
            # A pidfd avoids signalling an unrelated process if the PID is reused.
            if hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
                fd = os.pidfd_open(pid)
                try:
                    if not tray_matches(pid, root):
                        raise RuntimeError("Процесс M4Speech изменился.")
                    signal.pidfd_send_signal(fd, signal.SIGUSR1)
                finally:
                    os.close(fd)
            else:
                os.kill(pid, signal.SIGUSR1)
        else:
            subprocess.Popen(["/usr/lib/m4speech/launch"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
    except Exception:
        marker.unlink(missing_ok=True)
        raise


def consume_reopen(root: Path) -> bool:
    """Wait for the old settings lock to be released, not an arbitrary sleep."""
    import fcntl
    runtime = root / ".runtime"
    marker = runtime / "reopen-after-update.json"
    try:
        state = json.loads(marker.read_text())
        age = time.monotonic() - float(state["at"])
        if not 0 <= age < 120:
            marker.unlink(missing_ok=True)
            return False
        with (runtime / "settings-gui.lock").open("a+") as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            marker.unlink(missing_ok=True)
            return True
    except (OSError, ValueError, TypeError, KeyError):
        return False
