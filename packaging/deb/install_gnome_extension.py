#!/usr/bin/env python3
"""Install/reload the per-user GNOME renderer without restarting the shell."""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

UUID = "m4speech@themaltsev"
FILES = ("metadata.json", "extension.js", "orb.js", "stylesheet.css")


def shell_major(output: str) -> int | None:
    match = re.search(r"GNOME Shell\s+(\d+)", output)
    return int(match.group(1)) if match else None


def extension_state(output: str) -> str:
    match = re.search(r"^\s*State:\s*(.+?)\s*$", output, re.MULTILINE | re.IGNORECASE)
    return match.group(1).upper() if match else "UNKNOWN"


def reported_version(output: str) -> int | None:
    match = re.search(r"^\s*Version:\s*(\d+)\s*$", output, re.MULTILINE | re.IGNORECASE)
    return int(match.group(1)) if match else None


def _run(args: list[str], *, timeout: float = 8) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, text=True, capture_output=True, check=False, timeout=timeout)


def _status(runtime: Path, **fields: object) -> dict[str, object]:
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = runtime / "gnome-extension-status.json"
    record = {"uuid": UUID, "checked_at": datetime.now(timezone.utc).isoformat(), **fields}
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(record, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temp.chmod(0o600)
    os.replace(temp, path)
    print(json.dumps(record, ensure_ascii=False))
    return record


def _ensure_enabled_id(uuid: str) -> bool:
    current = _run(["gsettings", "get", "org.gnome.shell", "enabled-extensions"])
    if current.returncode:
        return False
    raw = current.stdout.strip()
    if raw.startswith("@as"):
        raw = raw[3:].strip()
    try:
        enabled = ast.literal_eval(raw)
    except (ValueError, SyntaxError):
        return False
    if not isinstance(enabled, list) or not all(isinstance(item, str) for item in enabled):
        return False
    if uuid not in enabled:
        enabled.append(uuid)
        update = _run(["gsettings", "set", "org.gnome.shell", "enabled-extensions", repr(enabled)])
        return update.returncode == 0
    return True


def install(source: Path, runtime: Path, data_home: Path) -> dict[str, object]:
    source = source.resolve()
    source_ext = source / "linux-gnome" / "extension" / UUID
    metadata = json.loads((source_ext / "metadata.json").read_text(encoding="utf-8"))
    if metadata.get("uuid") != UUID or any(not (source_ext / name).is_file() for name in FILES):
        return _status(runtime, state="fallback", reason="invalid-extension-payload")

    try:
        shell = _run(["gnome-shell", "--version"], timeout=4)
    except (OSError, subprocess.TimeoutExpired):
        return _status(runtime, state="fallback", reason="gnome-shell-unavailable")
    shell_text = shell.stdout.strip() or shell.stderr.strip()
    major = shell_major(shell_text)
    supported = {str(item) for item in metadata.get("shell-version", [])}
    if shell.returncode or major is None:
        return _status(runtime, state="fallback", reason="gnome-version-unavailable", gnome_shell=shell_text)
    if str(major) not in supported:
        return _status(runtime, state="fallback", reason="unsupported-gnome-version", gnome_shell=shell_text)

    target = data_home / "gnome-shell" / "extensions" / UUID
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.is_symlink():
        return _status(runtime, state="fallback", reason="unsafe-extension-path", gnome_shell=shell_text)

    try:
        before = _run(["gnome-extensions", "info", UUID])
    except (OSError, subprocess.TimeoutExpired):
        before = subprocess.CompletedProcess([], 127, "", "gnome-extensions unavailable")
    was_active = before.returncode == 0 and extension_state(before.stdout) in {"ACTIVE", "ENABLED"}
    if was_active:
        disabled = _run(["gnome-extensions", "disable", UUID])
        if disabled.returncode:
            return _status(runtime, state="fallback", reason="extension-disable-failed",
                           gnome_shell=shell_text, previous_state=extension_state(before.stdout))
        after_disable = _run(["gnome-extensions", "info", UUID])
        if after_disable.returncode == 0 and extension_state(after_disable.stdout) == "ACTIVE":
            return _status(runtime, state="fallback", reason="extension-still-active-after-disable",
                           gnome_shell=shell_text, previous_state="ACTIVE")

    stage: Path | None = None
    backup: Path | None = None
    try:
        stage = Path(tempfile.mkdtemp(prefix=f".{UUID}.", dir=target.parent))
        for name in FILES:
            shutil.copy2(source_ext / name, stage / name)
        if target.exists():
            backup = target.with_name(f".{UUID}.previous-{os.getpid()}")
            if backup.exists():
                shutil.rmtree(backup)
            target.replace(backup)
        stage.replace(target)
        stage = None
        if backup:
            shutil.rmtree(backup, ignore_errors=True)
            backup = None
    except OSError as error:
        if backup and backup.exists() and not target.exists():
            backup.replace(target)
        if stage:
            shutil.rmtree(stage, ignore_errors=True)
        return _status(runtime, state="fallback", reason="extension-copy-failed",
                       error=type(error).__name__, gnome_shell=shell_text)

    try:
        enabled = _run(["gnome-extensions", "enable", UUID])
    except (OSError, subprocess.TimeoutExpired):
        enabled = subprocess.CompletedProcess([], 127, "", "gnome-extensions unavailable")

    try:
        after = _run(["gnome-extensions", "info", UUID])
        state = extension_state(after.stdout) if after.returncode == 0 else "NOT_FOUND"
    except (OSError, subprocess.TimeoutExpired):
        after, state = None, "UNKNOWN"
    expected_extension_version = metadata.get("version")
    loaded_extension_version = reported_version(after.stdout) if after is not None and after.returncode == 0 else None
    if (after is not None and after.returncode == 0 and state == "ACTIVE"
            and isinstance(expected_extension_version, int) and loaded_extension_version == expected_extension_version):
        return _status(runtime, state="active", reason="", gnome_shell=shell_text,
                       extension_version=metadata.get("version-name", metadata.get("version")),
                       loaded_extension_version=loaded_extension_version,
                       path=str(target), reloaded=was_active)

    if after is not None and after.returncode == 0 and state == "ACTIVE":
        _run(["gnome-extensions", "disable", UUID])
        return _status(runtime, state="fallback", reason="loaded-extension-version-mismatch",
                       gnome_shell=shell_text, extension_version=metadata.get("version-name", metadata.get("version")),
                       expected_extension_version=expected_extension_version,
                       loaded_extension_version=loaded_extension_version, path=str(target))

    if state in {"ENABLED", "UNKNOWN", "NOT_FOUND"}:
        listed = _ensure_enabled_id(UUID)
        return _status(runtime, state="relogin-required" if listed else "fallback",
                       reason="extension-not-active-after-enable" if enabled.returncode == 0 else "extension-enable-unavailable",
                       gnome_shell=shell_text, extension_version=metadata.get("version-name", metadata.get("version")),
                       path=str(target), previous_state=extension_state(before.stdout), extension_state=state)
    return _status(runtime, state="fallback", reason="extension-activation-failed",
                   gnome_shell=shell_text, extension_state=state,
                   extension_version=metadata.get("version-name", metadata.get("version")), path=str(target))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--runtime", required=True, type=Path)
    parser.add_argument("--data-home", type=Path, default=Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")))
    args = parser.parse_args()
    try:
        install(args.source, args.runtime, args.data_home)
        return 0
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
        try:
            _status(args.runtime, state="fallback", reason="extension-install-error", error=type(error).__name__)
        except OSError:
            print(f"M4Speech GNOME extension install failed: {type(error).__name__}", file=sys.stderr)
        return 0  # The glass AppIndicator remains usable if GNOME cannot load this extension.


if __name__ == "__main__":
    raise SystemExit(main())
