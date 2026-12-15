"""Private runtime protocol between GTK and GNOME Shell."""
from __future__ import annotations
import json
import os
import time
from dataclasses import asdict
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from windows.orb_settings import OrbSettings, active_color

def directory():
    root = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    if not root.is_dir() or root.stat().st_uid != os.getuid():
        raise OSError("No private user runtime directory")
    path = root / "m4speech-orb"
    path.mkdir(mode=0o700, exist_ok=True)
    if path.is_symlink() or path.stat().st_uid != os.getuid():
        raise OSError("Invalid orb runtime directory")
    return path

def atomic(path, text):
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(text, encoding="utf-8")
    temp.chmod(0o600)
    os.replace(temp, path)

def level_for(pid):
    if not pid:
        return 0.0
    try:
        from .runtime import state_dir

        sample = json.loads((state_dir() / "orb-level.json").read_text())
        if sample["worker"] == pid and 0 <= time.monotonic() - sample["at"] < .25:
            return max(0., min(1., float(sample["level"])))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return 0.0

def snapshot(config, mode, elapsed, pid):
    settings = OrbSettings.from_config(config)
    return {**asdict(settings), "protocol": 1, "at": time.monotonic(),
            "mode": mode, "elapsed": elapsed, "level": level_for(pid),
            "idle_color": config.get("UI_IDLE_COLOR", "#32B8C7"), "active_color": active_color(config)}

def publish(state):
    try:
        atomic(directory() / "state.json", json.dumps(state, separators=(",", ":")))
    except OSError:
        pass

def extension_ready():
    try:
        age = time.monotonic() - float((directory() / "extension-heartbeat").read_text())
        return 0 <= age < 1.5
    except (OSError, ValueError):
        return False

def command():
    try:
        path = directory() / "command"
        value = path.read_text().strip()
        path.unlink(missing_ok=True)
        return value if value in {"settings", "stop", "quit"} else None
    except OSError:
        return None

def cleanup():
    try:
        (directory() / "state.json").unlink(missing_ok=True)
        (directory() / "command").unlink(missing_ok=True)
    except OSError:
        pass
