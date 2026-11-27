"""Windows M4-TTS settings/main window. All Tk calls stay on the UI thread."""
from __future__ import annotations

import platform
import tkinter as tk
from tkinter import ttk


KEY_NAMES = {
    "Escape": "esc", "Return": "enter", "KP_Enter": "enter", "space": "space",
    "BackSpace": "backspace", "Delete": "delete", "Insert": "insert",
    "Prior": "page up", "Next": "page down", "Page_Up": "page up", "Page_Down": "page down",
    "Left": "left", "Right": "right", "Up": "up", "Down": "down",
    "Tab": "tab", "Home": "home", "End": "end", "Print": "print screen",
    "Control_L": "ctrl", "Control_R": "ctrl", "Alt_L": "alt", "Alt_R": "alt",
    "Shift_L": "shift", "Shift_R": "shift", "Super_L": "windows", "Super_R": "windows",
    "Win_L": "windows", "Win_R": "windows",
}


class SettingsWindow:
    def __init__(self, root: tk.Tk, app):
        self.root, self.app = root, app
        root.title("M4-TTS")
        root.geometry("620x570")
        root.minsize(580, 520)
        root.protocol("WM_DELETE_WINDOW", self.hide)
        self.frame = ttk.Frame(root, padding=(22, 18))
        self.frame.pack(fill="both", expand=True)
        self.frame.columnconfigure(1, weight=1)

        ttk.Label(self.frame, text="M4-TTS", font=("Segoe UI", 20, "bold")).grid(row=0, column=0, columnspan=2, sticky="w")
        self.status = tk.StringVar(value="Запущено")
        ttk.Label(self.frame, textvariable=self.status).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 14))

        config = app.current_settings()
        self.engine = tk.StringVar(value=config.get("TTS_ENGINE", "piper"))
        self.voice = tk.StringVar(value=config.get("EDGE_TTS_VOICE", "ru-RU-SvetlanaNeural"))
        self.hotkey = tk.StringVar(value=config.get("HOTKEY", "alt+esc"))
        self.speed = tk.DoubleVar(value=self._number(config.get("MPV_PLAYBACK_SPEED"), 1.0))
        self.volume = tk.DoubleVar(value=self._number(config.get("PIPER_VOLUME"), 1.0) * 100)
        self.suppress = tk.BooleanVar(value=config.get("HOTKEY_SUPPRESS", "true").lower() not in {"0", "false", "no"})
        self.startup = tk.BooleanVar(value=app.autostart_enabled())
        self.voice_options = [self.voice.get(), "ru-RU-DmitryNeural", "ru-RU-DariyaNeural", "ru-RU-SvetlanaNeural"]
        self._capture = False

        self._row_label(2, "Движок озвучки")
        engine_box = ttk.Combobox(self.frame, textvariable=self.engine, state="readonly", values=("piper", "edge"))
        engine_box.grid(row=2, column=1, sticky="ew", pady=5)
        engine_box.bind("<<ComboboxSelected>>", lambda _e: self._engine_changed())

        self._row_label(3, "Голос Edge TTS")
        self.voice_box = ttk.Combobox(self.frame, textvariable=self.voice, values=self.voice_options)
        self.voice_box.grid(row=3, column=1, sticky="ew", pady=5)
        self.cloud_note = tk.Label(self.frame, text="Edge TTS отправляет текст во внешний сервис Microsoft.",
                                   wraplength=360, anchor="w", justify="left", background="#f0f0f0")
        self.cloud_note.grid(row=4, column=1, sticky="w", pady=(0, 4))

        self._row_label(5, "Скорость речи")
        self.speed_value = tk.StringVar(value=f"{self.speed.get():.2f}×")
        speed_row = ttk.Frame(self.frame)
        speed_row.grid(row=5, column=1, sticky="ew", pady=5)
        speed_row.columnconfigure(0, weight=1)
        ttk.Scale(speed_row, from_=0.5, to=2.5, variable=self.speed, command=self._speed_changed).grid(row=0, column=0, sticky="ew")
        ttk.Label(speed_row, textvariable=self.speed_value, width=6).grid(row=0, column=1, padx=(8, 0))

        self._row_label(6, "Громкость")
        volume_row = ttk.Frame(self.frame)
        volume_row.grid(row=6, column=1, sticky="ew", pady=5)
        volume_row.columnconfigure(0, weight=1)
        ttk.Scale(volume_row, from_=0, to=100, variable=self.volume, command=self._volume_changed).grid(row=0, column=0, sticky="ew")
        self.volume_value = tk.StringVar(value=f"{round(self.volume.get())}%")
        ttk.Label(volume_row, textvariable=self.volume_value, width=6).grid(row=0, column=1, padx=(8, 0))

        self._row_label(7, "Глобальный хоткей")
        hotkey_row = ttk.Frame(self.frame)
        hotkey_row.grid(row=7, column=1, sticky="ew", pady=5)
        hotkey_row.columnconfigure(0, weight=1)
        self.hotkey_display = ttk.Entry(hotkey_row, textvariable=self.hotkey, state="readonly")
        self.hotkey_display.grid(row=0, column=0, sticky="ew")
        self.record_button = ttk.Button(hotkey_row, text="Записать…", command=self.begin_capture)
        self.record_button.grid(row=0, column=1, padx=(8, 0))
        ttk.Checkbutton(self.frame, text="Перехватывать занятое сочетание Windows или приложения", variable=self.suppress).grid(row=8, column=0, columnspan=2, sticky="w", pady=5)
        ttk.Checkbutton(self.frame, text="Запускать вместе с Windows (в фоне)", variable=self.startup).grid(row=9, column=0, columnspan=2, sticky="w", pady=5)

        ttk.Separator(self.frame).grid(row=10, column=0, columnspan=2, sticky="ew", pady=(12, 10))
        self.hint = tk.StringVar(value=app.startup_warning or "Изменения действуют сразу после нажатия «Применить».")
        tk.Label(self.frame, textvariable=self.hint, wraplength=540, anchor="w", justify="left",
                 background="#f0f0f0").grid(row=11, column=0, columnspan=2, sticky="w")
        buttons = ttk.Frame(self.frame)
        buttons.grid(row=12, column=0, columnspan=2, sticky="e", pady=(16, 0))
        ttk.Button(buttons, text="Проверить голос", command=self.test_voice).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Применить", command=self.apply).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Закрыть", command=self.hide).pack(side="left")

        self.root.bind_all("<KeyPress>", self._capture_key, add=True)
        self._engine_changed()
        app.fetch_voices(self.set_voices)
        self.refresh_status()

    @staticmethod
    def _number(value: str | None, fallback: float) -> float:
        try:
            return float(value or fallback)
        except (TypeError, ValueError):
            return fallback

    def _row_label(self, row: int, title: str) -> None:
        ttk.Label(self.frame, text=title).grid(row=row, column=0, sticky="w", padx=(0, 18), pady=5)

    def _engine_changed(self) -> None:
        self.voice_box.configure(state="readonly" if self.engine.get() == "edge" else "disabled")
        self.cloud_note.configure(foreground="#9b4d00" if self.engine.get() == "edge" else "#777777")

    def _speed_changed(self, _value=None) -> None:
        self.speed_value.set(f"{self.speed.get():.2f}×")

    def _volume_changed(self, _value=None) -> None:
        self.volume_value.set(f"{round(self.volume.get())}%")

    def begin_capture(self) -> None:
        self._capture = True
        self.app.pause_hotkey()
        self.record_button.configure(text="Нажмите сочетание…")
        self.hotkey_display.configure(state="normal")
        self.hotkey.set("ожидание клавиш…")
        self.hotkey_display.configure(state="readonly")
        self.root.focus_force()

    def _capture_key(self, event) -> str | None:
        if not self._capture:
            return None
        key = KEY_NAMES.get(event.keysym, event.keysym.lower())
        mods: list[str] = []
        if event.state & 0x0004:
            mods.append("ctrl")
        if event.state & 0x0008:
            mods.append("alt")
        if event.state & 0x0001:
            mods.append("shift")
        if key in {"ctrl", "alt", "shift", "windows"}:
            if key not in mods:
                mods.append(key)
            self.hint.set("Продолжай удерживать модификатор и нажми вторую клавишу.")
            return "break"
        if len(key) == 1 or key.startswith("f") and key[1:].isdigit():
            key = key.lower()
        if mods:
            self.hotkey_display.configure(state="normal")
            self.hotkey.set("+".join(mods + [key]))
            self.hotkey_display.configure(state="readonly")
            self._capture = False
            self.record_button.configure(text="Записать…")
            self.root.after(120, self.app.resume_hotkey)
            self.hint.set("Сочетание записано; нажми «Применить».")
        else:
            self.hint.set("Нужно сочетание с Ctrl, Alt, Shift или Win.")
        return "break"

    def set_voices(self, voices: list[str]) -> None:
        current = self.voice.get()
        self.voice_options = sorted(set(voices) | {current})
        self.voice_box.configure(values=self.voice_options)

    def values(self) -> dict[str, str]:
        speed = max(0.5, min(2.5, self.speed.get()))
        volume = max(0, min(100, round(self.volume.get())))
        rate = round((speed - 1.0) * 100)
        return {
            "TTS_ENGINE": self.engine.get(),
            "EDGE_TTS_VOICE": self.voice.get().strip(),
            "EDGE_TTS_RATE": f"{rate:+d}%",
            "MPV_PLAYBACK_SPEED": f"{speed:.2f}",
            "MPV_PLAYBACK_VOLUME": str(volume),
            "PIPER_VOLUME": f"{volume / 100:.2f}",
            "HOTKEY": self.hotkey.get().strip(),
            "HOTKEY_SUPPRESS": "true" if self.suppress.get() else "false",
            "AUTOSTART": "true" if self.startup.get() else "false",
        }

    def apply(self, silent: bool = False) -> bool:
        error = self.app.apply_settings(self.values())
        if error:
            self.hint.set(error)
            return False
        self.hint.set("Настройки применены.")
        self.refresh_status()
        return True

    def test_voice(self) -> None:
        if not self.apply(silent=True):
            return
        self.hint.set("Генерирую тестовую фразу…")
        self.app.test_voice(lambda ok, msg: self.root.after(0, lambda: self.hint.set(msg)))

    def refresh_status(self) -> None:
        self.status.set(self.app.status_text())
        self.root.after(700, self.refresh_status)

    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide(self) -> None:
        self._capture = False
        self.app.resume_hotkey()
        self.root.withdraw()
