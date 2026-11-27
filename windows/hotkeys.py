"""Transactional Windows hotkey registration using the existing keyboard hook."""
from __future__ import annotations

import threading
import time
from typing import Callable

MODIFIERS = {"ctrl", "alt", "shift", "windows"}
ALIASES = {
    "control": "ctrl", "win": "windows", "meta": "windows", "esc": "esc",
    "return": "enter", "spacebar": "space", "del": "delete", "pgup": "page up",
    "pgdn": "page down",
}
PROTECTED = {
    frozenset(("ctrl", "alt", "delete")),
    frozenset(("ctrl", "shift", "esc")),
    frozenset(("windows", "l")),
    frozenset(("windows", "u")),
    frozenset(("windows", "tab")),
    frozenset(("alt", "tab")),
    frozenset(("windows", "d")),
    frozenset(("windows", "e")),
    frozenset(("windows", "i")),
    frozenset(("windows", "r")),
    frozenset(("windows", "x")),
    frozenset(("windows", "shift", "s")),
    frozenset(("windows", "ctrl", "shift", "b")),
}


def parse_hotkey(value: str) -> tuple[str, ...]:
    parts = tuple(ALIASES.get(part.strip().lower(), part.strip().lower())
                  for part in value.replace("-", "+").split("+") if part.strip())
    if len(parts) < 2 or not set(parts) & MODIFIERS:
        raise ValueError("Хоткей должен содержать модификатор и клавишу")
    if len(set(parts)) != len(parts) or any(" " in key and key not in {"page up", "page down"} for key in parts):
        raise ValueError("Некорректное сочетание клавиш")
    if frozenset(parts) in PROTECTED:
        raise ValueError("Это защищённое системное сочетание Windows")
    return parts


def format_hotkey(parts: tuple[str, ...]) -> str:
    order = {"ctrl": 0, "alt": 1, "shift": 2, "windows": 3}
    modifiers = sorted((p for p in parts if p in MODIFIERS), key=order.get)
    keys = [p for p in parts if p not in MODIFIERS]
    return "+".join(modifiers + keys)


class HotkeyManager:
    """Own exactly one hook; failed changes restore the previous registration."""

    def __init__(self, callback: Callable[[], None]):
        self.callback = callback
        self._keyboard = None
        self._hook = None
        self._spec = ""
        self._suppress = True
        self._lock = threading.RLock()
        self._suspended = False
        self._ignore_until = 0.0
        self._last_trigger = 0.0

    @property
    def spec(self) -> str:
        return self._spec

    @property
    def suppress(self) -> bool:
        return self._suppress

    def ignore_injected_until(self, seconds: float = 0.5) -> None:
        # keyboard's hook already filters Unicode SendInput. This guard also
        # prevents our clipboard Ctrl+C fallback from recursively firing M4-TTS.
        with self._lock:
            self._ignore_until = max(self._ignore_until, time.monotonic() + seconds)

    def _fire(self) -> None:
        with self._lock:
            now = time.monotonic()
            if self._suspended or now < self._ignore_until or now - self._last_trigger < 0.35:
                return
            self._last_trigger = now
            spec = self._spec
        # Let the low-level hook suppress the chord on key-down, but do not
        # start clipboard/UIA work until the physical chord has been released.
        # Waiting in a separate thread keeps keyboard's hook listener responsive.
        threading.Thread(target=self._after_release, args=(spec,),
                         name="m4tts-hotkey-release", daemon=True).start()

    def _after_release(self, spec: str) -> None:
        deadline = time.monotonic() + 2.0
        released_at = None
        while time.monotonic() < deadline:
            try:
                import keyboard
                pressed = keyboard.is_pressed(spec)
            except Exception:
                pressed = False
            if pressed:
                released_at = None
                time.sleep(0.02)
                continue
            # A small floor handles hooks that don't expose suppressed keys via
            # is_pressed(), while still giving the user time to release modifiers.
            released_at = released_at or time.monotonic()
            if time.monotonic() - released_at >= 0.12:
                break
            time.sleep(0.02)
        with self._lock:
            if self._suspended or self._spec != spec:
                return
        self.callback()

    def apply(self, spec: str, suppress: bool = True) -> str:
        canonical = format_hotkey(parse_hotkey(spec))
        with self._lock:
            old_spec, old_suppress, old_hook = self._spec, self._suppress, self._hook
            if old_hook is not None:
                self._keyboard.remove_hotkey(old_hook)
            try:
                import keyboard
                new_hook = keyboard.add_hotkey(
                    canonical, self._fire, suppress=bool(suppress), trigger_on_release=False
                )
            except Exception:
                self._hook = None
                if old_spec:
                    try:
                        self._hook = self._register(old_spec, old_suppress)
                    except Exception:
                        self._spec = ""
                        self._suppress = True
                        raise RuntimeError("Не удалось зарегистрировать новый или восстановить прежний хоткей")
                raise
            self._keyboard = keyboard
            self._hook, self._spec, self._suppress = new_hook, canonical, bool(suppress)
            return canonical

    def _register(self, spec: str, suppress: bool):
        import keyboard
        self._keyboard = keyboard
        return keyboard.add_hotkey(spec, self._fire, suppress=suppress, trigger_on_release=False)

    def suspend(self, suspended: bool) -> None:
        with self._lock:
            if suspended == self._suspended:
                return
            self._suspended = suspended
            if self._hook is not None:
                self._keyboard.remove_hotkey(self._hook)
                self._hook = None
            if not suspended and self._spec:
                self._hook = self._register(self._spec, self._suppress)

    def close(self) -> None:
        with self._lock:
            if self._hook is not None:
                try:
                    self._keyboard.remove_hotkey(self._hook)
                except Exception:
                    pass
                self._hook = None
            self._spec = ""
