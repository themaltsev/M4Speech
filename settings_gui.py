"""Settings, config storage and autostart helpers shared by M4Speech launchers."""
from __future__ import annotations

import os
import platform
import subprocess
import sys
from pathlib import Path


APP = "selected-text-speech"


def config_path() -> Path:
    system = platform.system()
    if system == "Windows":
        if getattr(sys, "frozen", False) and Path(sys.executable).name.lower() in {
            "m4speech.exe", "m4speech-portable.exe"
        }:
            return Path(sys.executable).resolve().parent / "config.env"
        return Path(os.environ.get("APPDATA", Path.home())) / APP / "config.env"
    if system == "Darwin":
        return Path.home() / "Library/Application Support" / APP / "config.env"
    if system == "Linux":
        user_config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP / "config.env"
        if user_config.is_file():
            return user_config
        root = Path(__file__).resolve().parent
        for candidate in (root / "config.local.env", root / "config.env"):
            if candidate.is_file():
                return candidate
        return user_config
    return Path.home() / ".config" / APP / "config.env"


def current_values(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip("\"'")
    except FileNotFoundError:
        pass
    return values


def autostart_path() -> Path:
    if platform.system() == "Windows":
        return Path(os.environ.get("APPDATA", Path.home())) / "Microsoft/Windows/Start Menu/Programs/Startup/M4Speech.lnk"
    if platform.system() == "Darwin":
        return Path.home() / "Library/LaunchAgents/com.themaltsev.selected-text-speech.plist"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart/selected-text-speech.desktop"


def enabled_at_startup() -> bool:
    target = autostart_path()
    if platform.system() == "Windows":
        return target.exists() or legacy_autostart_path().exists()
    return target.exists()


def legacy_autostart_path() -> Path:
    if platform.system() == "Windows":
        return Path(os.environ.get("APPDATA", Path.home())) / "Microsoft/Windows/Start Menu/Programs/Startup/M4-TTS.lnk"
    return autostart_path()


def migrate_autostart_shortcut() -> None:
    """Rename the previous Windows startup link without changing its target."""
    if platform.system() != "Windows":
        return
    old, new = legacy_autostart_path(), autostart_path()
    if not old.exists():
        return
    try:
        if new.exists():
            old.unlink(missing_ok=True)
        else:
            old.replace(new)
    except OSError:
        pass


def set_autostart(enabled: bool) -> None:
    migrate_autostart_shortcut()
    target = autostart_path()
    if not enabled:
        if platform.system() == "Darwin":
            subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(target)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        target.unlink(missing_ok=True)
        if platform.system() == "Windows":
            legacy_autostart_path().unlink(missing_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if platform.system() == "Windows":
        if getattr(sys, "frozen", False):
            executable = Path(sys.executable).resolve()
            arguments = "--background"
            working_dir = str(executable.parent)
        else:
            executable = Path(sys.executable).resolve()
            script = Path(__file__).resolve().parent / "windows" / "speech.py"
            arguments = f'"{script}" tray'
            working_dir = str(script.parent.parent)
        command = (
            "$w=New-Object -ComObject WScript.Shell; "
            "$s=$w.CreateShortcut($env:M4SPEECH_SHORTCUT); "
            "$s.TargetPath=$env:M4SPEECH_TARGET; $s.Arguments=$env:M4SPEECH_ARGS; "
            "$s.WorkingDirectory=$env:M4SPEECH_WORKDIR; $s.Save()"
        )
        env = dict(os.environ, M4SPEECH_SHORTCUT=str(target), M4SPEECH_TARGET=str(executable),
                   M4SPEECH_ARGS=arguments, M4SPEECH_WORKDIR=working_dir)
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                       check=True, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return
    if platform.system() == "Linux":
        root = Path(__file__).resolve().parent
        tray = root / "linux-gnome/bin/speak-tray"
        target.write_text(f"[Desktop Entry]\nType=Application\nName=M4Speech\nExec={tray}\nX-GNOME-Autostart-enabled=true\n", encoding="utf-8")
    elif platform.system() == "Darwin":
        import plistlib
        script = Path(__file__).resolve().parent / "speech.py"
        target.write_bytes(plistlib.dumps({"Label": "com.themaltsev.selected-text-speech", "ProgramArguments": [sys.executable, str(script), "tray"], "RunAtLoad": True, "ProcessType": "Interactive", "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"}}))
        subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(target)], check=False)


def apply_linux_hotkey(shortcut: str) -> None:
    aliases = {"super": "Super", "meta": "Super", "ctrl": "Control", "control": "Control",
               "alt": "Alt", "shift": "Shift", "escape": "Escape", "esc": "Escape",
               "space": "space", "enter": "Return"}
    parts = [item.strip().lower() for item in shortcut.split("+") if item.strip()]
    if len(parts) < 2:
        raise ValueError("Хоткей должен содержать модификатор и клавишу")
    binding = "".join(f"<{aliases.get(part, part.title())}>" for part in parts[:-1]) + aliases.get(parts[-1], parts[-1].upper() if len(parts[-1]) == 1 else parts[-1].title())
    schema = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
    root_schema = "org.gnome.settings-daemon.plugins.media-keys"
    raw = subprocess.run(["gsettings", "get", root_schema, "custom-keybindings"], check=True, capture_output=True, text=True).stdout
    import ast
    paths = ast.literal_eval(raw.removeprefix("@as "))
    for item in paths:
        full = f"{schema}:{item}"
        command = subprocess.run(["gsettings", "get", full, "command"], capture_output=True, text=True).stdout
        if "speak-selection" in command:
            subprocess.run(["gsettings", "set", full, "binding", binding], check=True)
            return


def main() -> None:
    if platform.system() == "Windows":
        import windows.speech as speech
        from windows.app import run_application
        run_application(speech, settings=True)
        return
    from settings_webview import run_settings_webview
    run_settings_webview()


if __name__ == "__main__":
    main()
