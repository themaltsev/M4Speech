"""Windows process identity checks for M4Speech worker lifecycle."""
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

TH32CS_SNAPPROCESS = 0x00000002
toolhelp32 = ctypes.WinDLL("kernel32", use_last_error=True)
toolhelp32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
toolhelp32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
toolhelp32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
toolhelp32.Process32FirstW.restype = wintypes.BOOL
toolhelp32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
toolhelp32.Process32NextW.restype = wintypes.BOOL


class FILETIME(ctypes.Structure):
    _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
    ]


def _process_parents() -> dict[int, int]:
    snapshot = toolhelp32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        return {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        result: dict[int, int] = {}
        if toolhelp32.Process32FirstW(snapshot, ctypes.byref(entry)):
            while True:
                result[int(entry.th32ProcessID)] = int(entry.th32ParentProcessID)
                if not toolhelp32.Process32NextW(snapshot, ctypes.byref(entry)):
                    break
        return result
    finally:
        kernel32.CloseHandle(snapshot)


def _descendants(root_pid: int, parents: dict[int, int]) -> list[int]:
    """Return a process subtree in child-before-parent order."""
    depths = {root_pid: 0}
    changed = True
    while changed:
        changed = False
        for pid, parent in parents.items():
            if pid not in depths and parent in depths:
                depths[pid] = depths[parent] + 1
                changed = True
    return [pid for pid, _depth in sorted(depths.items(), key=lambda item: item[1], reverse=True)]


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
    """Terminate this worker and its verified PyInstaller one-file child tree.

    `Popen()` returns PyInstaller's extraction/bootstrap PID. Terminating only
    that PID leaves its Python child alive (and still speaking), so walk only
    descendants of the recorded worker and require every target to be the same
    M4Speech executable before terminating it.
    """
    expected_image = os.path.normcase(str(Path(sys.executable).resolve()))
    parents = _process_parents()
    tree = _descendants(pid, parents)
    if not tree:
        return False
    root_identity = _identity(pid, PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE)
    if (not root_identity or os.path.normcase(root_identity[1]) != expected_image
            or (created is not None and root_identity[0] != created)):
        return False
    root_creation = root_identity[0]
    terminated = True
    for target in tree:
        handle = kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE | SYNCHRONIZE, False, target
        )
        if not handle:
            if target == pid:
                return False
            continue
        try:
            image = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(image))
            code = wintypes.DWORD()
            created_time, exited, kernel, user = FILETIME(), FILETIME(), FILETIME(), FILETIME()
            if not (kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                    and kernel32.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size))
                    and kernel32.GetProcessTimes(handle, ctypes.byref(created_time), ctypes.byref(exited),
                                                 ctypes.byref(kernel), ctypes.byref(user))):
                if target == pid:
                    return False
                continue
            stamp = (created_time.high << 32) | created_time.low
            path_ok = os.path.normcase(str(Path(image.value).resolve())) == expected_image
            if target == pid:
                if code.value != STILL_ACTIVE or not path_ok or stamp != root_creation:
                    return False
            else:
                # A PID may have been recycled since the snapshot. Only act on
                # same-image descendants created after this worker bootstrap.
                if (code.value != STILL_ACTIVE or not path_ok or stamp < root_creation
                        or parents.get(target) not in tree):
                    continue
            if code.value == STILL_ACTIVE:
                if not kernel32.TerminateProcess(handle, 1):
                    terminated = False
                elif kernel32.WaitForSingleObject(handle, 5000) != WAIT_OBJECT_0:
                    terminated = False
        finally:
            kernel32.CloseHandle(handle)
    return terminated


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
