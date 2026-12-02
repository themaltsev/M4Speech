"""Windows M4Speech settings/main window. All Tk calls stay on the UI thread."""
from __future__ import annotations

import ctypes
import math
import platform
from pathlib import Path
import sys
import threading
import webbrowser
import tkinter as tk
from tkinter import messagebox, ttk

from updates import CURRENT_VERSION, check_latest_release, download_windows_update, RELEASES_PAGE
from windows.self_update import launch_replacement

from windows.hotkeys import format_hotkey, parse_hotkey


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
WINDOWS_KEY_NAMES = {
    8: "backspace", 9: "tab", 13: "enter", 16: "shift", 17: "ctrl", 18: "alt",
    27: "esc", 32: "space", 33: "page up", 34: "page down", 35: "end",
    36: "home", 37: "left", 38: "up", 39: "right", 40: "down", 44: "print screen",
    45: "insert", 46: "delete", 91: "windows", 92: "windows",
    186: ";", 187: "=", 188: ",", 189: "-", 190: ".", 191: "/",
    192: "`", 219: "[", 220: "\\", 221: "]", 222: "'",
}
ENGINE_LABELS = {
    "edge": "Облако · Edge TTS",
    "piper": "Локально · Piper",
    "windows": "Система · Windows",
}
SELECT_FONT = ("Segoe UI", 13)
ENGINE_CODES = {label: code for code, label in ENGINE_LABELS.items()}
THEME_LABELS = {
    "system": "Как в системе",
    "light": "Светлая",
    "dark": "Тёмная",
}
THEME_CODES = {label: code for code, label in THEME_LABELS.items()}


class CardPanel(tk.Frame):
    """Quiet M4 glass surface with a rounded optical edge and solid fallback."""

    def __init__(self, master, *, surface: str, background: str, border: str, height: int, padding=(16, 14)):
        super().__init__(master, background=background, borderwidth=0, highlightthickness=0, height=height)
        self.surface, self.background, self.border = surface, background, border
        self.canvas = tk.Canvas(self, background=background, borderwidth=0, highlightthickness=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.content = ttk.Frame(self, style="Card.TFrame", padding=padding)
        self.content.place(x=6, y=6, relwidth=1, relheight=1, width=-12, height=-12)
        self.bind("<Configure>", self._draw, add=True)
        self._draw()

    def columnconfigure(self, index, **options):
        self.content.columnconfigure(index, **options)

    def set_palette(self, *, background: str, surface: str, border: str) -> None:
        self.background, self.surface, self.border = background, surface, border
        self.configure(background=background)
        self.canvas.configure(background=background)
        self.content.configure(style="Card.TFrame")
        self._draw()

    def _draw(self, _event=None) -> None:
        width, height = max(4, self.winfo_width()), max(4, self.winfo_height())
        radius = min(18, width / 4, height / 4)
        points = []
        for cx, cy, start in ((radius, radius, 180), (width-radius, radius, 270),
                              (width-radius, height-radius, 0), (radius, height-radius, 90)):
            for step in range(7):
                angle = math.radians(start + step * 15)
                points.extend((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
        self.canvas.delete("surface")
        self.canvas.create_polygon(
            points, smooth=True, splinesteps=12, fill=self.surface,
            outline=self.border, width=1.25, tags="surface",
        )
        self.canvas.tag_lower("surface")


def _system_theme() -> str:
    """Read the current Windows AppsUseLightTheme preference."""
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        )
        try:
            value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(value) else "dark"
        finally:
            winreg.CloseKey(key)
    except (OSError, ValueError, ImportError):
        return "light"


def _captured_key_name(event) -> str:
    """Prefer the Windows virtual key so the active keyboard layout can't yield `??`."""
    code = int(getattr(event, "keycode", 0) or 0)
    if 65 <= code <= 90:
        return chr(code).lower()
    if 48 <= code <= 57:
        return chr(code)
    if 112 <= code <= 135:
        return f"f{code - 111}"
    if 96 <= code <= 105:
        return f"num {code - 96}"
    if code in WINDOWS_KEY_NAMES:
        return WINDOWS_KEY_NAMES[code]
    keysym = getattr(event, "keysym", "")
    return KEY_NAMES.get(keysym, str(keysym).lower())


class SettingsWindow:
    def __init__(self, root: tk.Tk, app):
        self.root, self.app = root, app
        root.title("M4Speech")
        root.geometry("820x780")
        root.minsize(700, 700)
        root.protocol("WM_DELETE_WINDOW", self.hide)
        root.bind("<Map>", self._set_titlebar_theme, add=True)
        resource_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "resources"
        try:
            self._icon_photo = tk.PhotoImage(file=str(resource_dir / "m4-speech.png"))
            root.iconphoto(True, self._icon_photo)
        except tk.TclError:
            self._icon_photo = None
        self.style = ttk.Style(root)
        self.theme_mode = "system"
        self._effective_theme = ""
        self._theme_palette = {}
        self.frame = ttk.Frame(root, padding=(28, 24))
        self.frame.pack(fill="both", expand=True)
        self.frame.columnconfigure((0, 1), weight=1, uniform="content")

        header = ttk.Frame(self.frame)
        header.grid(row=0, column=0, columnspan=2, sticky="ew")
        header.columnconfigure(1, weight=1)
        brand = ttk.Frame(header)
        brand.grid(row=0, column=0, sticky="w")
        try:
            factor = max(1, round(self._icon_photo.width() / 42))
            self._brand_photo = self._icon_photo.subsample(factor, factor)
            ttk.Label(brand, image=self._brand_photo, style="Brand.TLabel").pack(side="left", padx=(0, 10))
        except (AttributeError, tk.TclError):
            self._brand_photo = None
        brand_copy = ttk.Frame(brand)
        brand_copy.pack(side="left")
        ttk.Label(brand_copy, text="M4Speech", font=("Segoe UI", 27, "bold"), style="Brand.TLabel").pack(anchor="w")
        ttk.Label(brand_copy, text="VOICE WORKSPACE", style="Eyebrow.TLabel").pack(anchor="w", pady=(0, 1))
        ttk.Label(
            header,
            text="MAKE IT YOURS  ·  НАСТРОЙКИ",
            style="HeaderSubtitle.TLabel",
            anchor="e",
            justify="right",
            wraplength=390,
        ).grid(row=0, column=1, sticky="e", padx=(12, 0))
        self.status = tk.StringVar(value="Запущено")
        ttk.Label(self.frame, textvariable=self.status, style="Status.TLabel").grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 18))
        voice_card = CardPanel(self.frame, surface="#1c1c23", background="#101014", border="#393941", height=204)
        voice_card.grid(row=2, column=0, sticky="nsew", padx=(0, 8), pady=(0, 12))
        audio_card = CardPanel(self.frame, surface="#1c1c23", background="#101014", border="#393941", height=204)
        audio_card.grid(row=2, column=1, sticky="nsew", padx=(8, 0), pady=(0, 12))
        hotkey_card = CardPanel(self.frame, surface="#1c1c23", background="#101014", border="#393941", height=138)
        hotkey_card.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        options_card = CardPanel(self.frame, surface="#1c1c23", background="#101014", border="#393941", height=82, padding=(16, 11))
        options_card.grid(row=4, column=0, columnspan=2, sticky="ew")
        self._cards = (voice_card, audio_card, hotkey_card, options_card)
        for card in (voice_card, audio_card, hotkey_card, options_card):
            card.columnconfigure(1, weight=1)
        for card, title in ((voice_card, "ГОЛОС И ОФОРМЛЕНИЕ"), (audio_card, "ЗВУЧАНИЕ"),
                            (hotkey_card, "УПРАВЛЕНИЕ"), (options_card, "ПОВЕДЕНИЕ")):
            ttk.Label(card.content, text=title, style="CardEyebrow.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))

        config = app.current_settings()
        self.theme_mode = config.get("APP_THEME", "system").strip().lower()
        if self.theme_mode not in THEME_LABELS:
            self.theme_mode = "system"
        self.theme = tk.StringVar(value=THEME_LABELS[self.theme_mode])
        engine_code = config.get("TTS_ENGINE", "piper")
        self.engine = tk.StringVar(value=ENGINE_LABELS.get(engine_code, ENGINE_LABELS["piper"]))
        self.voice = tk.StringVar()
        self.voice_label = tk.StringVar(value="Голос")
        self.voice_maps = {
            "edge": {config.get("EDGE_TTS_VOICE", "ru-RU-SvetlanaNeural"): config.get("EDGE_TTS_VOICE", "ru-RU-SvetlanaNeural")},
            "windows": {"Выбранный голос (загрузка…)" if config.get("WINDOWS_TTS_VOICE") else "Системный голос по умолчанию": config.get("WINDOWS_TTS_VOICE", "")},
            "piper": {},
        }
        self.voice_names = {
            "edge": config.get("EDGE_TTS_VOICE", "ru-RU-SvetlanaNeural"),
            "windows": "Выбранный голос (загрузка…)" if config.get("WINDOWS_TTS_VOICE") else "Системный голос по умолчанию",
            "piper": "",
        }
        self._active_engine = engine_code
        self.hotkey = tk.StringVar(value=config.get("HOTKEY", "alt+esc"))
        self.speed = tk.DoubleVar(value=self._number(config.get("MPV_PLAYBACK_SPEED"), 1.0))
        self.volume = tk.DoubleVar(value=self._number(config.get("PIPER_VOLUME"), 1.0) * 100)
        self.suppress = tk.BooleanVar(value=config.get("HOTKEY_SUPPRESS", "true").lower() not in {"0", "false", "no"})
        self.startup = tk.BooleanVar(value=app.autostart_enabled())
        self.voice_options = []
        self._capture = False
        self._capture_modifiers: set[str] = set()

        self._row_label(1, "Тема", voice_card.content)
        theme_box = ttk.Combobox(
            voice_card.content,
            textvariable=self.theme,
            state="readonly",
            values=tuple(THEME_LABELS.values()),
        )
        theme_box.grid(row=1, column=1, sticky="ew", pady=4)
        theme_box.bind("<<ComboboxSelected>>", self._theme_changed)

        self._row_label(2, "Движок", voice_card.content)
        engine_box = ttk.Combobox(voice_card.content, textvariable=self.engine, state="readonly",
                                  values=(ENGINE_LABELS["edge"], ENGINE_LABELS["piper"], ENGINE_LABELS["windows"]))
        engine_box.grid(row=2, column=1, sticky="ew", pady=4)
        engine_box.bind("<<ComboboxSelected>>", lambda _e: self._engine_changed())

        ttk.Label(voice_card.content, textvariable=self.voice_label, style="Card.TLabel").grid(row=3, column=0, sticky="w", padx=(0, 12), pady=4)
        self.voice_box = ttk.Combobox(voice_card.content, textvariable=self.voice, values=self.voice_options)
        self.voice_box.grid(row=3, column=1, sticky="ew", pady=4)
        self.cloud_note = tk.Label(voice_card.content, text="Edge TTS отправляет текст во внешний сервис Microsoft.",
                                   wraplength=360, anchor="w", justify="left", background="#f0f0f0")
        self.cloud_note.grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))

        self._row_label(1, "Скорость", audio_card.content)
        self.speed_value = tk.StringVar(value=f"{self.speed.get():.2f}×")
        speed_row = ttk.Frame(audio_card.content, style="Card.TFrame")
        speed_row.grid(row=1, column=1, sticky="ew", pady=4)
        speed_row.columnconfigure(0, weight=1)
        ttk.Scale(speed_row, from_=0.5, to=2.5, variable=self.speed, command=self._speed_changed).grid(row=0, column=0, sticky="ew")
        ttk.Label(speed_row, textvariable=self.speed_value, width=6, style="Card.TLabel").grid(row=0, column=1, padx=(8, 0))

        self._row_label(2, "Громкость", audio_card.content)
        volume_row = ttk.Frame(audio_card.content, style="Card.TFrame")
        volume_row.grid(row=2, column=1, sticky="ew", pady=4)
        volume_row.columnconfigure(0, weight=1)
        ttk.Scale(volume_row, from_=0, to=100, variable=self.volume, command=self._volume_changed).grid(row=0, column=0, sticky="ew")
        self.volume_value = tk.StringVar(value=f"{round(self.volume.get())}%")
        ttk.Label(volume_row, textvariable=self.volume_value, width=6, style="Card.TLabel").grid(row=0, column=1, padx=(8, 0))

        self._row_label(1, "Глобальный хоткей", hotkey_card.content)
        hotkey_row = ttk.Frame(hotkey_card.content, style="Card.TFrame")
        hotkey_row.grid(row=1, column=1, sticky="ew", pady=4)
        hotkey_row.columnconfigure(0, weight=1)
        self.hotkey_display = ttk.Entry(hotkey_row, textvariable=self.hotkey, state="readonly")
        self.hotkey_display.grid(row=0, column=0, sticky="ew")
        self.record_button = ttk.Button(hotkey_row, text="Записать…", command=self.begin_capture)
        self.record_button.grid(row=0, column=1, padx=(8, 0))
        ttk.Checkbutton(hotkey_card.content, text="Перехватывать занятое сочетание Windows или приложения", variable=self.suppress, style="Card.TCheckbutton").grid(row=2, column=0, columnspan=2, sticky="w", pady=(8, 3))
        ttk.Checkbutton(options_card.content, text="Запускать вместе с Windows (в фоне)", variable=self.startup, style="Card.TCheckbutton").grid(row=1, column=0, columnspan=2, sticky="w")

        ttk.Separator(self.frame).grid(row=5, column=0, columnspan=2, sticky="ew", pady=(18, 12))
        self.hint = tk.StringVar(value=app.startup_warning or "Изменения действуют сразу после нажатия «Применить».")
        self.hint_label = tk.Label(self.frame, textvariable=self.hint, wraplength=570, anchor="w", justify="left")
        self.hint_label.grid(row=6, column=0, columnspan=2, sticky="w")
        buttons = ttk.Frame(self.frame)
        buttons.grid(row=7, column=0, columnspan=2, sticky="e", pady=(14, 0))
        self.update_button = ttk.Button(buttons, text="Проверить обновления", command=self.check_updates)
        self.update_button.pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Проверить голос", command=self.test_voice).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Применить", command=self.apply, style="Accent.TButton").pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Закрыть", command=self.hide).pack(side="left")

        self.root.bind_all("<KeyPress>", self._capture_key, add=True)
        self._engine_changed()
        self.refresh_status()
        self._apply_theme()
        self._poll_system_theme()

    def _theme_changed(self, _event=None) -> None:
        self.theme_mode = THEME_CODES.get(self.theme.get(), "system")
        self._apply_theme()

    def _apply_theme(self) -> None:
        effective = _system_theme() if self.theme_mode == "system" else self.theme_mode
        if effective == self._effective_theme and self._theme_palette:
            return
        self._effective_theme = effective
        if effective == "dark":
            colors = {
                "bg": "#101014", "card": "#1c1c23", "field": "#17171e", "fg": "#f4f4f5",
                "muted": "#b5b5bf", "border": "#303038", "control_border": "#45454e",
                "accent": "#ff8a00", "select": "#493018", "trough": "#383840",
            }
        else:
            colors = {
                "bg": "#eef0f4", "card": "#ffffff", "field": "#ffffff", "fg": "#191a22",
                "muted": "#4b4d59", "border": "#d7d9df", "control_border": "#c6c8d0",
                "accent": "#ff8a00", "select": "#ffe2c2", "trough": "#d9dbe1",
            }
        self._theme_palette = colors
        try:
            self.style.theme_use("clam")
        except tk.TclError:
            pass
        self.root.configure(background=colors["bg"])
        self.root.after_idle(self._set_titlebar_theme)
        self.style.configure(".", background=colors["bg"], foreground=colors["fg"],
                             fieldbackground=colors["field"], bordercolor=colors["border"],
                             font=("Segoe UI", 11))
        self.style.configure("TFrame", background=colors["bg"])
        self.style.configure("Card.TFrame", background=colors["card"], relief="flat", borderwidth=0)
        self.style.configure("TLabel", background=colors["bg"], foreground=colors["fg"])
        self.style.configure("Card.TLabel", background=colors["card"], foreground=colors["fg"])
        self.style.configure("CardEyebrow.TLabel", background=colors["card"], foreground=colors["accent"], font=("Segoe UI", 9, "bold"))
        self.style.configure("Card.TCheckbutton", background=colors["card"], foreground=colors["fg"], indicatorcolor=colors["field"], focuscolor=colors["accent"])
        self.style.map("Card.TCheckbutton", indicatorcolor=[("selected", colors["accent"])], background=[("active", colors["card"])])
        self.style.configure("Brand.TLabel", background=colors["bg"], foreground=colors["fg"])
        self.style.configure("Status.TLabel", background=colors["bg"], foreground=colors["accent"], font=("Segoe UI", 10, "bold"))
        self.style.configure("Eyebrow.TLabel", background=colors["card"], foreground=colors["accent"], font=("Segoe UI", 9, "bold"))
        self.style.configure("HeaderSubtitle.TLabel", background=colors["bg"],
                             foreground=colors["muted"], font=("Segoe UI", 10))
        self.style.configure("TButton", background=colors["card"], foreground=colors["fg"],
                             bordercolor=colors["control_border"], focuscolor=colors["accent"],
                             relief="flat", borderwidth=1, padding=(12, 7))
        self.style.map("TButton", background=[("active", colors["select"]), ("pressed", colors["select"]), ("disabled", colors["card"])],
                       bordercolor=[("focus", colors["accent"])])
        self.style.configure("Accent.TButton", background=colors["accent"], foreground="#191a22",
                             bordercolor=colors["accent"], relief="flat", borderwidth=0,
                             padding=(15, 8), font=("Segoe UI", 10, "bold"))
        self.style.map("Accent.TButton", background=[("active", "#ffb454"), ("pressed", "#e87900")],
                       foreground=[("disabled", colors["muted"])])
        self.style.configure("TCheckbutton", background=colors["bg"], foreground=colors["fg"],
                             indicatorcolor=colors["field"], focuscolor=colors["accent"])
        self.style.map("TCheckbutton", indicatorcolor=[("selected", colors["accent"])],
                       background=[("active", colors["bg"])])
        self.style.configure("TCombobox", fieldbackground=colors["field"], background=colors["bg"],
                             foreground=colors["fg"], arrowcolor=colors["accent"], bordercolor=colors["control_border"],
                             font=SELECT_FONT, relief="flat", padding=(9, 7))
        self.style.map("TCombobox", fieldbackground=[("readonly", colors["field"])],
                       foreground=[("readonly", colors["fg"])], selectbackground=[("readonly", colors["select"])],
                       selectforeground=[("readonly", colors["fg"])])
        self.style.configure("TEntry", fieldbackground=colors["field"], foreground=colors["fg"],
                             insertcolor=colors["fg"], bordercolor=colors["control_border"], relief="flat", padding=(9, 7))
        self.style.configure("Horizontal.TScale", background=colors["card"], troughcolor=colors["trough"],
                             sliderthickness=16)
        self.style.configure("TSeparator", background=colors["border"])
        for card in getattr(self, "_cards", ()):
            card.set_palette(background=colors["bg"], surface=colors["card"], border=colors["border"])
        self.root.option_add("*TCombobox*Listbox.font", SELECT_FONT)
        self.root.option_add("*TCombobox*Listbox.background", colors["field"])
        self.root.option_add("*TCombobox*Listbox.foreground", colors["fg"])
        if hasattr(self, "cloud_note"):
            self.cloud_note.configure(background=colors["card"], foreground=colors["muted"], font=("Segoe UI", 10))
            self.hint_label.configure(background=colors["bg"], foreground=colors["fg"])
            self._engine_changed_style_only()

    def _set_titlebar_theme(self, _event=None) -> None:
        """Ask DWM to theme the decorated top-level window, not Tk's child HWND."""
        if platform.system() != "Windows":
            return
        try:
            user32 = ctypes.windll.user32
            user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            user32.GetAncestor.restype = ctypes.c_void_p
            hwnd = user32.GetAncestor(self.root.winfo_id(), 2)  # GA_ROOT
            if not hwnd:
                native_frame = self.root.tk.call("wm", "frame", self.root._w)
                hwnd = int(native_frame, 0) if isinstance(native_frame, str) else int(native_frame)
            value = ctypes.c_int(self._effective_theme == "dark")
            dwm = ctypes.windll.dwmapi
            dwm.DwmSetWindowAttribute.argtypes = [
                ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint,
            ]
            dwm.DwmSetWindowAttribute.restype = ctypes.c_long
            # DWMWA_USE_IMMERSIVE_DARK_MODE: 20 on current Windows, 19 on older builds.
            for attribute in (20, 19):
                result = dwm.DwmSetWindowAttribute(
                    hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
                )
                if result == 0:
                    break
        except (AttributeError, OSError, TypeError, ValueError, tk.TclError):
            pass

    def _engine_changed_style_only(self) -> None:
        engine = ENGINE_CODES.get(self.engine.get(), self.engine.get())
        self.cloud_note.configure(foreground="#e5914a" if engine == "edge" and self._effective_theme == "dark"
                                  else "#9b4d00" if engine == "edge" else self._theme_palette["muted"])

    def _poll_system_theme(self) -> None:
        if self.theme_mode == "system":
            self._apply_theme()
        try:
            self.root.after(1800, self._poll_system_theme)
        except tk.TclError:
            pass

    @staticmethod
    def _number(value: str | None, fallback: float) -> float:
        try:
            return float(value or fallback)
        except (TypeError, ValueError):
            return fallback

    def _row_label(self, row: int, title: str, parent=None) -> None:
        ttk.Label(parent or self.frame, text=title, style="Card.TLabel" if parent else "TLabel").grid(row=row, column=0, sticky="w", padx=(0, 12), pady=4)

    def _engine_changed(self) -> None:
        engine = ENGINE_CODES.get(self.engine.get(), self.engine.get())
        if engine != self._active_engine:
            self.voice_names[self._active_engine] = self.voice.get()
            self._active_engine = engine
        self.voice_label.set({"edge": "Голос Edge TTS", "windows": "Голос Windows", "piper": "Голос Piper"}.get(engine, "Голос"))
        self.cloud_note.configure(
            text="Edge TTS передаёт текст во внешний сервис Microsoft." if engine == "edge" else "Windows использует установленные в системе голоса." if engine == "windows" else "Piper синтезирует речь локально на этом компьютере.",
            foreground="#9b4d00" if engine == "edge" else "#555555")
        self._show_voice_options(engine)
        if self._theme_palette:
            self._engine_changed_style_only()
        self.app.fetch_voices(engine, lambda voices, selected=engine: self.set_voices(selected, voices))

    def _show_voice_options(self, engine: str) -> None:
        options = self.voice_maps.get(engine, {})
        names = sorted(options)
        current = self.voice_names.get(engine, "")
        if current and current not in names:
            names.insert(0, current)
        self.voice_box.configure(values=names, state="readonly" if names else "disabled")
        if current:
            self.voice.set(current)
        elif names:
            self.voice.set(names[0])
        else:
            self.voice.set("Загрузка голосов…")

    def _speed_changed(self, _value=None) -> None:
        self.speed_value.set(f"{self.speed.get():.2f}×")

    def _volume_changed(self, _value=None) -> None:
        self.volume_value.set(f"{round(self.volume.get())}%")

    def begin_capture(self) -> None:
        self._capture = True
        self._capture_modifiers.clear()
        self.app.pause_hotkey()
        self.record_button.configure(text="Нажмите сочетание…")
        self.hotkey_display.configure(state="normal")
        self.hotkey.set("ожидание клавиш…")
        self.hotkey_display.configure(state="readonly")
        self.hotkey_display.focus_force()
        self.hint.set("Нажми или удерживай Ctrl, Alt, Shift или Win, затем нажми вторую клавишу.")

    def _capture_key(self, event) -> str | None:
        if not self._capture:
            return None
        key = _captured_key_name(event)
        # Use physical key state instead of event.state, which can report
        # phantom Alt during Ctrl+Space on Windows (WM_SYSKEYDOWN quirk).
        mods: list[str] = []
        try:
            user32 = ctypes.windll.user32
            if user32.GetAsyncKeyState(0x11) & 0x8000:  # VK_CONTROL
                mods.append("ctrl")
            if user32.GetAsyncKeyState(0x12) & 0x8000:  # VK_MENU (Alt)
                mods.append("alt")
            if user32.GetAsyncKeyState(0x10) & 0x8000:  # VK_SHIFT
                mods.append("shift")
            if user32.GetAsyncKeyState(0x5B) & 0x8000 or user32.GetAsyncKeyState(0x5C) & 0x8000:
                mods.append("windows")
        except Exception:
            # Fallback to event.state if GetAsyncKeyState unavailable
            if event.state & 0x0004:
                mods.append("ctrl")
            if event.state & 0x0008:
                mods.append("alt")
            if event.state & 0x0001:
                mods.append("shift")
        if key in {"ctrl", "alt", "shift", "windows"}:
            self._capture_modifiers.add(key)
            self.hint.set("Модификатор записан. Теперь нажми вторую клавишу.")
            return "break"
        if len(key) == 1 or key.startswith("f") and key[1:].isdigit():
            key = key.lower()
        mods = list(dict.fromkeys([*self._capture_modifiers, *mods]))
        if mods:
            try:
                candidate = format_hotkey(parse_hotkey("+".join([*mods, key])))
            except ValueError as exc:
                self.hint.set(str(exc))
                return "break"
            self.hotkey_display.configure(state="normal")
            self.hotkey.set(candidate)
            self.hotkey_display.configure(state="readonly")
            self._capture = False
            self._capture_modifiers.clear()
            self.record_button.configure(text="Записать…")
            self.root.after(120, self.app.resume_hotkey)
            self.hint.set("Сочетание записано; нажми «Применить».")
        else:
            self.hint.set("Нужно сочетание с Ctrl, Alt, Shift или Win.")
        return "break"

    def set_voices(self, engine: str, voices: dict[str, str]) -> None:
        previous = self.voice_names.get(engine, "")
        selected_token = self.voice_maps.get(engine, {}).get(previous, previous)
        voices = dict(voices)
        if engine == "windows":
            voices["Системный голос по умолчанию"] = ""
        self.voice_maps[engine] = voices
        if engine == "piper":
            configured = self.app.current_settings().get("PIPER_MODEL", "")
            match = next((name for name, path in voices.items() if path.casefold() == configured.casefold()), "")
            if match:
                self.voice_names[engine] = match
        elif engine == "windows":
            match = next((name for name, token in voices.items()
                          if token.casefold() == selected_token.casefold() or name == previous), "")
            if not match and selected_token:
                match = "Сохранённый голос (недоступен)"
                voices[match] = selected_token
            self.voice_names[engine] = match or "Системный голос по умолчанию"
        if ENGINE_CODES.get(self.engine.get(), self.engine.get()) == engine:
            self._show_voice_options(engine)

    def values(self) -> dict[str, str]:
        engine = ENGINE_CODES.get(self.engine.get(), self.engine.get())
        self.voice_names[engine] = self.voice.get()
        speed = max(0.5, min(2.5, self.speed.get()))
        volume = max(0, min(100, round(self.volume.get())))
        rate = round((speed - 1.0) * 100)
        return {
            "APP_THEME": THEME_CODES.get(self.theme.get(), "system"),
            "TTS_ENGINE": engine,
            "EDGE_TTS_VOICE": self.voice_maps.get("edge", {}).get(self.voice_names.get("edge", ""), self.voice_names.get("edge", "")),
            "WINDOWS_TTS_VOICE": self.voice_maps.get("windows", {}).get(self.voice_names.get("windows", ""), self.voice_names.get("windows", "")),
            "PIPER_MODEL": self._piper_model_value(),
            "EDGE_TTS_RATE": f"{rate:+d}%",
            "MPV_PLAYBACK_SPEED": f"{speed:.2f}",
            "MPV_PLAYBACK_VOLUME": str(volume),
            "PIPER_VOLUME": f"{volume / 100:.2f}",
            "HOTKEY": self.hotkey.get().strip(),
            "HOTKEY_SUPPRESS": "true" if self.suppress.get() else "false",
            "AUTOSTART": "true" if self.startup.get() else "false",
        }

    def _piper_model_value(self) -> str:
        model = self.voice_maps.get("piper", {}).get(
            self.voice_names.get("piper", ""), self.app.current_settings().get("PIPER_MODEL", ""))
        if model and getattr(self.app.speech, "PORTABLE", False):
            bundled_models = (Path(sys._MEIPASS) / "models").resolve()
            try:
                if Path(model).resolve().parent == bundled_models:
                    return f"models\\{Path(model).name}"
            except OSError:
                pass
        return model

    def apply(self, silent: bool = False) -> bool:
        error = self.app.apply_settings(self.values())
        if error:
            self.hint.set(error)
            return False
        self.hint.set("Настройки применены.")
        self.refresh_status()
        return True

    def check_updates(self) -> None:
        self.update_button.configure(state="disabled")
        self.hint.set("Проверяю последнюю версию…")
        def worker() -> None:
            try:
                result = check_latest_release()
                payload = (self, result, None)
            except Exception as error:
                payload = (self, None, str(error))
            self.app.commands.put(("update_result", payload))
        threading.Thread(target=worker, name="m4speech-update-check", daemon=True).start()

    def finish_update_check(self, result: dict[str, object] | None, error: str | None) -> None:
        self.update_button.configure(state="normal")
        if error:
            self.hint.set("Не удалось проверить обновления. Проверь подключение и повтори попытку.")
        elif result and result["available"]:
            latest = str(result["latest"])
            self.hint.set(f"Доступна новая версия {latest} (сейчас {CURRENT_VERSION}).")
            if getattr(self.app.speech, "PORTABLE", False):
                size = int(result.get("windows_asset_size", 0) or 0)
                size_mb = max(1, round(size / (1024 * 1024)))
                prompt = (
                    f"Доступна M4Speech {latest} (сейчас {CURRENT_VERSION}).\n\n"
                    f"Загрузить и установить обновление (~{size_mb} МБ)? "
                    "Программа закроется и запустится снова."
                )
                if messagebox.askyesno("Обновление M4Speech", prompt, parent=self.root):
                    self._download_update(result)
            elif messagebox.askyesno(
                "Доступно обновление",
                f"Выпущена версия {latest}. Эта сборка не поддерживает самообновление. Открыть страницу релиза?",
                parent=self.root,
            ):
                webbrowser.open(str(result.get("url") or RELEASES_PAGE))
        else:
            self.hint.set(f"Установлена последняя версия ({CURRENT_VERSION}).")

    def _download_update(self, result: dict[str, object]) -> None:
        if not result.get("windows_asset_url") or not result.get("windows_asset_digest"):
            self.hint.set("В релизе отсутствует проверяемый Windows-файл обновления.")
            return
        self.update_button.configure(state="disabled")
        self.hint.set("Скачиваю обновление… 0%")

        def worker() -> None:
            try:
                path = download_windows_update(
                    result,
                    lambda percent: self.app.commands.put(("update_progress", (self, percent))),
                )
                self.app.commands.put(("update_downloaded", (self, path, result, None)))
            except Exception as exc:
                self.app.commands.put(("update_downloaded", (self, None, result, str(exc))))

        threading.Thread(target=worker, name="m4speech-self-update", daemon=True).start()

    def update_progress(self, percent: int) -> None:
        self.hint.set(f"Скачиваю обновление… {max(0, min(100, int(percent)))}%")

    def finish_update_download(self, path, result: dict[str, object], error: str | None) -> None:
        if error or path is None:
            self.update_button.configure(state="normal")
            self.hint.set("Не удалось загрузить обновление. Текущая версия не изменена.")
            messagebox.showerror("Обновление M4Speech", error or "Файл обновления не получен.", parent=self.root)
            return
        digest = str(result.get("windows_asset_digest", "")).partition(":")[2]
        try:
            launch_replacement(Path(path), Path(sys.executable), digest)
        except Exception as exc:
            self.update_button.configure(state="normal")
            self.hint.set("Не удалось запустить установщик обновления.")
            messagebox.showerror("Обновление M4Speech", str(exc), parent=self.root)
            try:
                Path(path).unlink(missing_ok=True)
                Path(path).parent.rmdir()
            except OSError:
                pass
            return
        self.update_button.configure(state="disabled")
        self.hint.set("Файл проверен. Перезапускаю M4Speech для установки…")
        self.root.after(150, lambda: self.app.commands.put(("quit", None)))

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
        self._capture_modifiers.clear()
        self.app.resume_hotkey()
        self.root.withdraw()
