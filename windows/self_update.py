"""Launch a small detached helper to replace the running Windows executable."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid


_POWERSHELL = r'''
$ErrorActionPreference = 'Stop'
$payload = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__PAYLOAD__')) | ConvertFrom-Json
# Restart the replaced one-file executable as a fresh PyInstaller instance.
# The old process's extraction environment may point to a _MEI directory that
# has already been removed when the new application starts.
$env:PYINSTALLER_RESET_ENVIRONMENT = '1'
$target = [IO.Path]::GetFullPath([string]$payload.target)
$download = [IO.Path]::GetFullPath([string]$payload.download)
$suffix = [Guid]::NewGuid().ToString('N')
$backup = $target + '.m4speech-previous-' + $suffix
$stage = $target + '.m4speech-' + $suffix + '.new'
$replaced = $false
try {
    $processIds = @([int]$payload.parentPid) + @($payload.waitPids | ForEach-Object { [int]$_ })
    foreach ($processId in ($processIds | Select-Object -Unique)) {
        $running = Get-Process -Id $processId -ErrorAction SilentlyContinue
        if ($running -and -not $running.WaitForExit(120000)) { throw 'Окно приложения не завершилось за 2 минуты.' }
    }

    Copy-Item -LiteralPath $download -Destination $stage -Force
    $actual = (Get-FileHash -LiteralPath $stage -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne ([string]$payload.sha256).ToLowerInvariant()) { throw 'Проверка SHA-256 не пройдена.' }

    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        try {
            if (Test-Path -LiteralPath $target) {
                [IO.File]::Replace($stage, $target, $backup, $true)
            } else {
                [IO.File]::Move($stage, $target)
            }
            $replaced = $true
            break
        } catch {
            if ($attempt -eq 29) { throw }
            Start-Sleep -Milliseconds 500
        }
    }
    if (-not $replaced) { throw 'Не удалось заменить файл приложения.' }

    $started = Start-Process -FilePath $target -ArgumentList '--settings' -PassThru
    Start-Sleep -Seconds 3
    $started.Refresh()
    if ($started.HasExited) { throw 'Обновлённая версия не запустилась.' }
    Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $download -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue
    exit 0
} catch {
    $message = $_.Exception.Message
    if (Test-Path -LiteralPath $backup) {
        try {
            Remove-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue
            Move-Item -LiteralPath $backup -Destination $target -Force
        } catch { $message += "`nНе удалось автоматически восстановить предыдущий файл." }
    }
    Remove-Item -LiteralPath $stage -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $download -Force -ErrorAction SilentlyContinue
    try { Start-Process -FilePath $target -ArgumentList '--settings' | Out-Null } catch { }
    try {
        Add-Type -AssemblyName System.Windows.Forms
        [Windows.Forms.MessageBox]::Show(
            "Не удалось завершить обновление M4Speech. Запущена предыдущая версия.`n`n$message",
            'M4Speech', [Windows.Forms.MessageBoxButtons]::OK, [Windows.Forms.MessageBoxIcon]::Warning
        ) | Out-Null
    } catch { }
    Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue
    exit 1
}
'''


def launch_replacement(downloaded_exe: Path, target_exe: Path, expected_sha256: str,
                       *, wait_pids: list[int] | None = None) -> None:
    """Start PowerShell, then let the current app exit before atomic replacement."""
    download = Path(downloaded_exe).resolve(strict=True)
    target = Path(target_exe).resolve()
    expected = expected_sha256.strip().lower()
    if len(expected) != 64 or any(char not in "0123456789abcdef" for char in expected):
        raise ValueError("Некорректная контрольная сумма обновления.")
    if not download.is_file() or download.name.lower() != "m4speech.exe":
        raise ValueError("Загруженный файл обновления не найден.")
    if os.name != "nt":
        raise OSError("Самообновление доступно только в Windows.")

    payload = {
        "target": str(target),
        "download": str(download),
        "sha256": expected,
        "parentPid": os.getpid(),
        "waitPids": [int(pid) for pid in (wait_pids or []) if int(pid) > 0],
    }
    encoded_payload = base64.b64encode(
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
    ).decode("ascii")
    script = Path(tempfile.gettempdir()) / f"m4speech-update-{uuid.uuid4().hex}.ps1"
    script.write_text(_POWERSHELL.replace("__PAYLOAD__", encoded_payload), encoding="utf-8-sig")
    executable = shutil.which("powershell.exe") or str(
        Path(os.environ.get("WINDIR", r"C:\Windows"))
        / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    )
    try:
        subprocess.Popen(
            [executable, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    except Exception:
        script.unlink(missing_ok=True)
        raise
