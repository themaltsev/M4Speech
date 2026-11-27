"""Windows process identity checks for M4-TTS worker lifecycle."""
from __future__ import annotations

import ctypes
import json
import os
import sys
from ctypes import wintypes
from pathlib import Path

PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
STILL_ACTIVE = 259
WAIT_OBJECT_0 = 0
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel32.GetExitCodeProcess.restype = wintypes.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE, *([ctypes.c_void_p] * 4)]
kernel32.GetProcessTimes.restype = wintypes.BOOL
kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
kernel32.TerminateProcess.restype = wintypes.BOOL
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL


class FILETIME(ctypes.Structure):
    _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]


def _identity(pid: int, access: int = PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE) -> tuple[int, str] | None:
    handle = kernel32.OpenProcess(access, False, pid)
    if not handle:
        return None
    try:
        code = wintypes.DWORD()
        image = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(image))
        created, exited, kernel, user = FILETIME(), FILETIME(), FILETIME(), FILETIME()
        if not (kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                and kernel32.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size))
                and kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                             ctypes.byref(kernel), ctypes.byref(user))):
            return None
        creation = (created.high << 32) | created.low
        return (creation, str(Path(image.value).resolve())) if code.value == STILL_ACTIVE else None
    finally:
        kernel32.CloseHandle(handle)


def is_expected_worker(pid: int, created: int | None = None) -> bool:
    ident = _identity(pid)
    if not ident:
        return False
    current_exe = str(Path(sys.executable).resolve())
    if os.path.normcase(ident[1]) != os.path.normcase(current_exe):
        return False
    return created is None or ident[0] == created


def process_creation_time(pid: int) -> int | None:
    ident = _identity(pid)
    return ident[0] if ident else None


def terminate_worker(pid: int, created: int | None = None) -> bool:
    """Terminate only a still-running process with the expected executable identity."""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE | SYNCHRONIZE, False, pid)
    if not handle:
        return False
    try:
        image = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(image))
        code = wintypes.DWORD()
        created_time, exited, kernel, user = FILETIME(), FILETIME(), FILETIME(), FILETIME()
        if not (kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                and kernel32.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size))
                and kernel32.GetProcessTimes(handle, ctypes.byref(created_time), ctypes.byref(exited),
                                             ctypes.byref(kernel), ctypes.byref(user))):
            return False
        stamp = (created_time.high << 32) | created_time.low
        if (code.value != STILL_ACTIVE or os.path.normcase(str(Path(image.value).resolve())) != os.path.normcase(str(Path(sys.executable).resolve()))
                or (created is not None and stamp != created)):
            return False
        return bool(kernel32.TerminateProcess(handle, 1) and kernel32.WaitForSingleObject(handle, 5000) == WAIT_OBJECT_0)
    finally:
        kernel32.CloseHandle(handle)


def read_worker_state(path: Path) -> tuple[int, int | None] | None:
    try:
        raw = path.read_text(encoding="utf-8").strip()
        try:
            data = json.loads(raw)
            return int(data["pid"]), (int(data["created"]) if data.get("created") is not None else None)
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            # Legacy PID-only state is accepted only after executable identity checks.
            return int(raw), None
    except (OSError, ValueError):
        return None


def write_worker_state(path: Path, pid: int) -> None:
    created = process_creation_time(pid)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps({"pid": pid, "created": created}), encoding="utf-8")
    tmp.replace(path)
