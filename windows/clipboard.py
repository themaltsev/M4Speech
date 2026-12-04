"""Selection retrieval with UI Automation first and rich clipboard rollback."""
from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes

log = logging.getLogger("m4speech.clipboard")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.restype = wintypes.BOOL
user32.EnumClipboardFormats.argtypes = [wintypes.UINT]
user32.EnumClipboardFormats.restype = wintypes.UINT
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.CopyImage.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.CopyImage.restype = wintypes.HANDLE
gdi32.CopyEnhMetaFileW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR]
gdi32.CopyEnhMetaFileW.restype = wintypes.HANDLE
gdi32.GetPaletteEntries.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.UINT, ctypes.c_void_p]
gdi32.GetPaletteEntries.restype = wintypes.UINT
gdi32.CreatePalette.argtypes = [ctypes.c_void_p]
gdi32.CreatePalette.restype = wintypes.HANDLE
kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalSize.restype = ctypes.c_size_t
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.restype = wintypes.HGLOBAL

CF_UNICODETEXT = 13
CF_TEXT = 1
CF_BITMAP = 2
CF_PALETTE = 9
CF_ENHMETAFILE = 14
CF_DSPBITMAP = 0x82
CF_DSPPALETTE = 0x8F
CF_DSPENHMETAFILE = 0x8E
IMAGE_BITMAP = 0
LR_CREATEDIBSECTION = 0x2000
GMEM_MOVEABLE = 0x0002
_GDI_FORMATS = {CF_BITMAP: "bitmap", CF_DSPBITMAP: "bitmap",
                CF_PALETTE: "palette", CF_DSPPALETTE: "palette",
                CF_ENHMETAFILE: "enhmetafile", CF_DSPENHMETAFILE: "enhmetafile"}


class _PALETTEENTRY(ctypes.Structure):
    _fields_ = [("red", wintypes.BYTE), ("green", wintypes.BYTE),
                ("blue", wintypes.BYTE), ("flags", wintypes.BYTE)]


class _LOGPALETTE(ctypes.Structure):
    _fields_ = [("version", wintypes.WORD), ("count", wintypes.WORD),
                ("entries", _PALETTEENTRY * 256)]


def _copy_palette(source):
    palette = _LOGPALETTE()
    palette.version = 0x300
    count = int(gdi32.GetPaletteEntries(source, 0, 256, ctypes.byref(palette.entries)))
    if not count:
        return None
    palette.count = count
    return gdi32.CreatePalette(ctypes.byref(palette))


def sequence_number() -> int:
    return int(user32.GetClipboardSequenceNumber())


def _open() -> None:
    for _ in range(30):
        if user32.OpenClipboard(None):
            return
        time.sleep(0.01)
    raise OSError(ctypes.get_last_error(), "OpenClipboard failed")


def snapshot_clipboard() -> list[tuple[int, str, object]]:
    """Copy all currently materialized clipboard formats we can safely restore.

    HGLOBAL formats include text, DIB/image formats and CF_HDROP file lists.
    GDI-owned bitmap, palette and enhanced-metafile formats are duplicated via
    their native copy APIs so ownership remains valid after EmptyClipboard().
    """
    result: list[tuple[int, str, object]] = []
    _open()
    try:
        fmt = 0
        while True:
            fmt = int(user32.EnumClipboardFormats(fmt))
            if not fmt:
                break
            source = user32.GetClipboardData(fmt)
            if not source:
                continue
            kind = _GDI_FORMATS.get(fmt, "global")
            if kind == "bitmap":
                copy = user32.CopyImage(source, IMAGE_BITMAP, 0, 0, LR_CREATEDIBSECTION)
                if copy:
                    result.append((fmt, kind, copy))
            elif kind == "palette":
                copy = _copy_palette(source)
                if copy:
                    result.append((fmt, kind, copy))
            elif kind == "enhmetafile":
                copy = gdi32.CopyEnhMetaFileW(source, None)
                if copy:
                    result.append((fmt, kind, copy))
            else:
                size = int(kernel32.GlobalSize(source))
                pointer = kernel32.GlobalLock(source)
                if pointer:
                    try:
                        result.append((fmt, kind, ctypes.string_at(pointer, size)))
                    finally:
                        kernel32.GlobalUnlock(source)
    finally:
        user32.CloseClipboard()
    return result


def read_unicode_text() -> str:
    _open()
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        encoding = "utf-16-le"
        if not handle:
            handle = user32.GetClipboardData(CF_TEXT)
            encoding = f"cp{kernel32.GetACP()}"
        if not handle:
            return ""
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return ""
        try:
            size = int(kernel32.GlobalSize(handle))
            raw = ctypes.string_at(pointer, size)
            return raw.decode(encoding, errors="replace").split("\0", 1)[0]
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _dispose_gdi(snapshot: list[tuple[int, str, object]], transferred: set[int] | None = None) -> None:
    transferred = transferred or set()
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    gdi.DeleteObject.argtypes = [wintypes.HANDLE]
    gdi.DeleteObject.restype = wintypes.BOOL
    gdi.DeleteEnhMetaFile.argtypes = [wintypes.HANDLE]
    gdi.DeleteEnhMetaFile.restype = wintypes.BOOL
    for _fmt, kind, payload in snapshot:
        if kind != "global" and id(payload) not in transferred:
            try:
                (gdi.DeleteEnhMetaFile if kind == "enhmetafile" else gdi.DeleteObject)(payload)
            except Exception:
                pass


def restore_clipboard(snapshot: list[tuple[int, str, object]], expected_sequence: int) -> bool:
    """Restore only if no user/application copy replaced our temporary selection."""
    _open()
    transferred: set[int] = set()
    try:
        if sequence_number() != expected_sequence:
            _dispose_gdi(snapshot)
            return False
        if not user32.EmptyClipboard():
            raise OSError(ctypes.get_last_error(), "EmptyClipboard failed")
        for fmt, kind, payload in snapshot:
            if kind == "global":
                raw = payload if isinstance(payload, bytes) else b""
                handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, max(1, len(raw)))
                if not handle:
                    continue
                pointer = kernel32.GlobalLock(handle)
                if not pointer:
                    kernel32.GlobalFree(handle)
                    continue
                try:
                    if raw:
                        ctypes.memmove(pointer, raw, len(raw))
                finally:
                    kernel32.GlobalUnlock(handle)
            else:
                handle = payload
            if user32.SetClipboardData(fmt, handle):
                transferred.add(id(payload))
            elif kind == "global":
                kernel32.GlobalFree(handle)
    finally:
        user32.CloseClipboard()
    _dispose_gdi(snapshot, transferred)
    return True


def _uia_selection() -> str:
    """Read the focused control's selected TextPattern range, without clipboard."""
    try:
        from pywinauto import Desktop
        desktop = Desktop(backend="uia")
        for window in desktop.windows():
            try:
                if not window.is_active():
                    continue
                focused = window.get_focus()
                pattern = getattr(focused, "iface_text", None)
                if pattern is None:
                    continue
                ranges = pattern.GetSelection()
                parts = [item.GetText(-1) for item in ranges]
                text = "\n".join(part for part in parts if part).strip()
                if text:
                    return text
            except Exception:
                continue
        return ""
    except Exception as exc:
        log.debug("UIA selection unavailable (%s)", type(exc).__name__)
        return ""


def selected_text(hotkey_manager=None, force_clipboard: bool = False) -> str:
    if not force_clipboard:
        text = _uia_selection()
        if text:
            return text
    original = snapshot_clipboard()
    before = sequence_number()
    copied_sequence = before
    try:
        if hotkey_manager is not None:
            hotkey_manager.ignore_injected_until(1.0)
        # Copy is a virtual-key shortcut, independent of the current layout.
        # keyboard.press_and_release resolves character names through the
        # calling thread's keyboard layout, which need not be the browser's.
        user32.keybd_event(0x11, 0, 0, 0)  # Ctrl down
        user32.keybd_event(0x43, 0, 0, 0)  # C down
        user32.keybd_event(0x43, 0, 2, 0)  # C up
        user32.keybd_event(0x11, 0, 2, 0)  # Ctrl up
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline and sequence_number() == before:
            time.sleep(0.02)
        copied_sequence = sequence_number()
        text = read_unicode_text().strip() if copied_sequence != before else ""
    finally:
        if copied_sequence != before:
            try:
                restore_clipboard(original, copied_sequence)
            except Exception as exc:
                _dispose_gdi(original)
                log.exception("Clipboard restoration failed (%s)", type(exc).__name__)
        else:
            _dispose_gdi(original)
    return text
