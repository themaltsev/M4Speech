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
        # A stale shortcut must not make the toggle report a working startup.
        return _windows_task_valid()
    return target.exists()


WINDOWS_TASK_NAME = "M4Speech Logon"


def _windows_launch_command() -> tuple[Path, str, Path]:
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve()
        return executable, "--background", executable.parent
    executable = Path(sys.executable).resolve()
    script = Path(__file__).resolve().parent / "windows" / "speech.py"
    return executable, f'"{script}" tray', script.parent.parent


def _windows_task(script: str, *, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env=dict(os.environ, M4SPEECH_TASK_NAME=WINDOWS_TASK_NAME),
        capture_output=True, text=True, check=check,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _windows_task_valid() -> bool:
    """A task is enabled only if its executable and arguments match this build."""
    executable, arguments, _ = _windows_launch_command()
    script = """
$task = Get-ScheduledTask -TaskName $env:M4SPEECH_TASK_NAME -TaskPath '\\' -ErrorAction SilentlyContinue
if ($null -eq $task -or $task.State -eq 'Disabled') { exit 1 }
$action = $task.Actions | Select-Object -First 1
if ($action.Execute -ne $env:M4SPEECH_TARGET -or $action.Arguments -ne $env:M4SPEECH_ARGS) { exit 1 }
"""
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            env=dict(os.environ, M4SPEECH_TASK_NAME=WINDOWS_TASK_NAME,
                     M4SPEECH_TARGET=str(executable), M4SPEECH_ARGS=arguments),
            capture_output=True, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.returncode == 0 and executable.is_file()
    except OSError:
        return False


def _windows_set_task(enabled: bool) -> None:
    if enabled:
        executable, arguments, working_dir = _windows_launch_command()
        if not executable.is_file():
            raise FileNotFoundError(executable)
        script = """
$ErrorActionPreference = 'Stop'
$action = New-ScheduledTaskAction -Execute $env:M4SPEECH_TARGET -Argument $env:M4SPEECH_ARGS -WorkingDirectory $env:M4SPEECH_WORKDIR
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName $env:M4SPEECH_TASK_NAME -TaskPath '\\' -Action $action -Principal $principal -Settings $settings -Force | Out-Null
"""
        env = dict(os.environ, M4SPEECH_TASK_NAME=WINDOWS_TASK_NAME,
                   M4SPEECH_TARGET=str(executable), M4SPEECH_ARGS=arguments,
                   M4SPEECH_WORKDIR=str(working_dir))
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                       check=True, env=env, capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if not _windows_task_valid():
            raise RuntimeError("Не удалось проверить задание автозапуска M4Speech")
        autostart_path().unlink(missing_ok=True)
        legacy_autostart_path().unlink(missing_ok=True)
    else:
        _windows_task("""
$ErrorActionPreference = 'Stop'
$task = Get-ScheduledTask -TaskName $env:M4SPEECH_TASK_NAME -TaskPath '\\' -ErrorAction SilentlyContinue
if ($null -ne $task) { Unregister-ScheduledTask -InputObject $task -Confirm:$false }
""")
        autostart_path().unlink(missing_ok=True)
        legacy_autostart_path().unlink(missing_ok=True)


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
    if platform.system() == "Windows":
        _windows_set_task(enabled)
        return
    target = autostart_path()
    if not enabled:
        if platform.system() == "Darwin":
            subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(target)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        target.unlink(missing_ok=True)
        if platform.system() == "Windows":
            legacy_autostart_path().unlink(missing_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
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
