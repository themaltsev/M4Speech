"""Native, suppressing Windows global hotkey manager."""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes
from typing import Callable

MODIFIERS = {"ctrl", "alt", "shift", "windows"}
ALIASES = {
    "control": "ctrl", "win": "windows", "meta": "windows", "esc": "esc",
    "return": "enter", "spacebar": "space", "del": "delete", "pgup": "page up",
    "pgdn": "page down",
}
PROTECTED = {
    frozenset(("ctrl", "alt", "delete")), frozenset(("ctrl", "shift", "esc")),
    frozenset(("windows", "l")), frozenset(("windows", "u")),
    frozenset(("windows", "tab")), frozenset(("alt", "tab")),
    frozenset(("windows", "d")), frozenset(("windows", "e")),
    frozenset(("windows", "i")), frozenset(("windows", "r")),
    frozenset(("windows", "x")), frozenset(("windows", "shift", "s")),
    frozenset(("windows", "ctrl", "shift", "b")),
}
VK_NAMES = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "shift": 0x10,
    "ctrl": 0x11, "alt": 0x12, "pause": 0x13, "caps lock": 0x14,
    "esc": 0x1B, "space": 0x20, "page up": 0x21, "page down": 0x22,
    "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26,
    "right": 0x27, "down": 0x28, "print screen": 0x2C, "insert": 0x2D,
    "delete": 0x2E, "windows": 0x5B, "menu": 0x5D,
    "num lock": 0x90, "scroll lock": 0x91,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE,
    "/": 0xBF, "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD,
    "'": 0xDE,
}
VK_MODIFIERS = {
    "ctrl": {0x11, 0xA2, 0xA3}, "alt": {0x12, 0xA4, 0xA5},
    "shift": {0x10, 0xA0, 0xA1}, "windows": {0x5B, 0x5C},
}
VK_TO_MODIFIER = {vk: mod for mod, values in VK_MODIFIERS.items() for vk in values}
WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
WM_QUIT = 0x0012
LLKHF_INJECTED = 0x10


def parse_hotkey(value: str) -> tuple[str, ...]:
    parts = tuple(ALIASES.get(part.strip().lower(), part.strip().lower())
                  for part in value.replace("-", "+").split("+") if part.strip())
    if len(parts) < 2 or not set(parts) & MODIFIERS or not any(p not in MODIFIERS for p in parts):
        raise ValueError("Хоткей должен содержать модификатор и обычную клавишу")
    if len(set(parts)) != len(parts) or any(" " in key and key not in {"page up", "page down", "caps lock", "num lock", "scroll lock", "print screen"} for key in parts):
        raise ValueError("Некорректное сочетание клавиш")
    if frozenset(parts) in PROTECTED:
        raise ValueError("Это защищённое системное сочетание Windows")
    return parts


def format_hotkey(parts: tuple[str, ...]) -> str:
    order = {"ctrl": 0, "alt": 1, "shift": 2, "windows": 3}
    modifiers = sorted((p for p in parts if p in MODIFIERS), key=order.get)
    keys = [p for p in parts if p not in MODIFIERS]
    return "+".join(modifiers + keys)


def _virtual_key(key: str) -> int:
    if key in VK_NAMES:
        return VK_NAMES[key]
    if len(key) == 1 and key.isascii() and key.isalpha():
        return ord(key.upper())
    if len(key) == 1 and key.isascii() and key.isdigit():
        return ord(key)
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        return 0x6F + int(key[1:])
    if key.startswith("num ") and key[4:].isdigit() and 0 <= int(key[4:]) <= 9:
        return 0x60 + int(key[4:])
    raise ValueError(f"Не поддерживается клавиша: {key}")


def _capture_key_name(vk: int) -> str | None:
    for name, value in VK_NAMES.items():
        if value == vk:
            return name
    if 0x41 <= vk <= 0x5A:
        return chr(vk).lower()
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x70 <= vk <= 0x87:
        return f"f{vk - 0x6F}"
    if 0x60 <= vk <= 0x69:
        return f"num {vk - 0x60}"
    return None


class HotkeyManager:
    """Use WH_KEYBOARD_LL to suppress only the configured terminal key."""

    def __init__(
        self,
        callback: Callable[[], None],
        press_callback: Callable[[], bool] | None = None,
        press_start_callback: Callable[[float], None] | None = None,
    ):
        self.callback = callback
        self.press_callback = press_callback
        self.press_start_callback = press_start_callback
        self._lock = threading.RLock()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._hook = None
        self._hook_proc = None
        self._hook_error: BaseException | None = None
        self._spec = ""
        self._parts: tuple[str, ...] = ()
        self._target_vk = 0
        self._required_mods: set[str] = set()
        self._suppress = True
        self._suspended = False
        self._capture_active = False
        self._captured_spec = ""
        self._pressed_vks: set[int] = set()
        self._pressed_mods: set[str] = set()
        self._modifier_started_at = 0.0
        self._active_vk = 0
        self._release_event: threading.Event | None = None
        self._closing = False

    @property
    def spec(self) -> str:
        return self._spec

    @property
    def suppress(self) -> bool:
        return self._suppress

    def apply(self, spec: str, suppress: bool = True) -> str:
        parts = parse_hotkey(spec)
        canonical = format_hotkey(parts)
        non_modifiers = [part for part in parts if part not in MODIFIERS]
        if len(non_modifiers) != 1:
            raise ValueError("Выбери ровно одну обычную клавишу с модификатором")
        target_vk = _virtual_key(non_modifiers[0])
        required_mods = {part for part in parts if part in MODIFIERS}
        self._ensure_hook()
        with self._lock:
            self._parts = parts
            self._spec = canonical
            self._target_vk = target_vk
            self._required_mods = required_mods
            self._suppress = bool(suppress)
            self._active_vk = 0
            self._release_event = None
        return canonical

    def ignore_injected_until(self, _seconds: float = 0.5) -> None:
        """Retain the clipboard helper interface; injected events are filtered by the native hook."""
        return None

    def _ensure_hook(self) -> None:
        if self._thread and self._thread.is_alive():
            if self._hook_error:
                raise RuntimeError("Не удалось установить Windows keyboard hook") from self._hook_error
            return
        self._ready.clear()
        self._hook_error = None
        self._closing = False
        self._thread = threading.Thread(target=self._hook_loop, name="m4speech-keyboard-hook", daemon=True)
        self._thread.start()
        if not self._ready.wait(3.0):
            raise RuntimeError("Таймаут установки Windows keyboard hook")
        if self._hook_error:
            raise RuntimeError("Не удалось установить Windows keyboard hook") from self._hook_error

    def _hook_loop(self) -> None:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            lresult = ctypes.c_ssize_t
            hookproc_type = ctypes.WINFUNCTYPE(lresult, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
            user32.SetWindowsHookExW.argtypes = [ctypes.c_int, hookproc_type, wintypes.HINSTANCE, wintypes.DWORD]
            user32.SetWindowsHookExW.restype = wintypes.HHOOK
            user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
            user32.CallNextHookEx.restype = lresult
            user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
            user32.UnhookWindowsHookEx.restype = wintypes.BOOL
            user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
            user32.GetMessageW.restype = ctypes.c_int
            user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
            user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
            user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.PostThreadMessageW.restype = wintypes.BOOL
            kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            kernel32.GetModuleHandleW.restype = wintypes.HMODULE
            self._thread_id = kernel32.GetCurrentThreadId()

            class KBDLLHOOKSTRUCT(ctypes.Structure):
                _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                            ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                            ("dwExtraInfo", ctypes.c_size_t)]

            def hook_callback(code, message, data):
                if code < 0:
                    return user32.CallNextHookEx(self._hook, code, message, data)
                try:
                    event = ctypes.cast(data, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    if event.flags & LLKHF_INJECTED:
                        return user32.CallNextHookEx(self._hook, code, message, data)
                    vk = int(event.vkCode)
                    down = message in (WM_KEYDOWN, WM_SYSKEYDOWN)
                    up = message in (WM_KEYUP, WM_SYSKEYUP)
                    with self._lock:
                        modifier = VK_TO_MODIFIER.get(vk)
                        if modifier:
                            if down:
                                if not self._pressed_vks:
                                    self._modifier_started_at = time.time()
                                self._pressed_vks.add(vk)
                            elif up:
                                self._pressed_vks.discard(vk)
                            self._pressed_mods = {VK_TO_MODIFIER[item] for item in self._pressed_vks}
                            if not self._pressed_mods:
                                self._modifier_started_at = 0.0
                            return user32.CallNextHookEx(self._hook, code, message, data)

                        if self._capture_active:
                            if down and self._pressed_mods:
                                key = _capture_key_name(vk)
                                if key:
                                    order = {"ctrl": 0, "alt": 1, "shift": 2, "windows": 3}
                                    modifiers = sorted(self._pressed_mods, key=order.get)
                                    self._captured_spec = "+".join([*modifiers, key])
                                    self._capture_active = False
                            return user32.CallNextHookEx(self._hook, code, message, data)

                        if vk != self._target_vk or not self._spec or self._suspended:
                            return user32.CallNextHookEx(self._hook, code, message, data)
                        if down:
                            if self._active_vk:
                                return 1 if self._suppress else user32.CallNextHookEx(self._hook, code, message, data)
                            if self._pressed_mods != self._required_mods:
                                return user32.CallNextHookEx(self._hook, code, message, data)
                            self._active_vk = vk
                            if self.press_start_callback:
                                try:
                                    self.press_start_callback(self._modifier_started_at or time.time())
                                except Exception:
                                    pass
                            if self.press_callback:
                                try:
                                    if self.press_callback():
                                        if self.press_start_callback:
                                            try:
                                                self.press_start_callback(0.0)
                                            except Exception:
                                                pass
                                        self._release_event = None
                                        return (1 if self._suppress else
                                                user32.CallNextHookEx(self._hook, code, message, data))
                                except Exception:
                                    pass
                            release_event = threading.Event()
                            self._release_event = release_event
                            threading.Thread(target=self._invoke_after_release, args=(release_event,),
                                             name="m4speech-hotkey-release", daemon=True).start()
                            return 1 if self._suppress else user32.CallNextHookEx(self._hook, code, message, data)
                        if up and self._active_vk == vk:
                            self._active_vk = 0
                            if self._release_event:
                                self._release_event.set()
                            return 1 if self._suppress else user32.CallNextHookEx(self._hook, code, message, data)
                    return user32.CallNextHookEx(self._hook, code, message, data)
                except Exception:
                    return user32.CallNextHookEx(self._hook, code, message, data)

            self._hook_proc = hookproc_type(hook_callback)
            hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_proc,
                                             kernel32.GetModuleHandleW(None), 0)
            if not hook:
                raise ctypes.WinError(ctypes.get_last_error())
            self._hook = hook
            self._ready.set()
            message = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(message))
                user32.DispatchMessageW(ctypes.byref(message))
            user32.UnhookWindowsHookEx(hook)
            self._hook = None
        except BaseException as exc:
            self._hook_error = exc
            self._ready.set()
            if self._hook:
                try:
                    ctypes.WinDLL("user32").UnhookWindowsHookEx(self._hook)
                except Exception:
                    pass
                self._hook = None

    def _invoke_after_release(self, event: threading.Event) -> None:
        if not event.wait(10.0):
            return
        deadline = time.monotonic() + 10.0
        while True:
            with self._lock:
                if self._closing or self._suspended or not self._spec:
                    return
                modifiers_down = bool(self._pressed_mods)
            if not modifiers_down:
                break
            if time.monotonic() >= deadline:
                return
            time.sleep(0.02)
        try:
            self.callback()
        except Exception:
            # Runtime callbacks should enqueue work; never let exceptions escape
            # a daemon thread or a Windows low-level hook callback.
            pass

    def suspend(self, suspended: bool) -> None:
        with self._lock:
            self._suspended = bool(suspended)
            self._capture_active = False
            self._captured_spec = ""
            self._pressed_vks.clear()
            self._pressed_mods.clear()
            self._active_vk = 0
            if self._release_event:
                self._release_event.set()
                self._release_event = None

    def begin_capture(self) -> None:
        self._ensure_hook()
        with self._lock:
            self._suspended = True
            self._capture_active = True
            self._captured_spec = ""
            self._pressed_vks.clear()
            self._pressed_mods.clear()
            self._active_vk = 0
            if self._release_event:
                self._release_event.set()
                self._release_event = None

    def captured_spec(self) -> str:
        with self._lock:
            return self._captured_spec

    def end_capture(self) -> None:
        self.suspend(False)

    def close(self) -> None:
        with self._lock:
            self._closing = True
            self._spec = ""
            if self._release_event:
                self._release_event.set()
                self._release_event = None
            thread_id = self._thread_id
        if thread_id:
            try:
                ctypes.WinDLL("user32", use_last_error=True).PostThreadMessageW(thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=2.0)
