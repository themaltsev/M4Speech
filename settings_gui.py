"""Small native settings window shared by the desktop launchers."""
from __future__ import annotations

import os
import math
import platform
import subprocess
import sys
import threading
import queue
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

from updates import CURRENT_VERSION, check_latest_release, RELEASES_PAGE

APP = "selected-text-speech"


class CardPanel(tk.Frame):
    """Rounded solid-fallback surface shared by the Linux and macOS settings."""

    def __init__(self, master, *, height: int, padding=(14, 12)):
        super().__init__(master, background="#eef0f4", borderwidth=0, highlightthickness=0, height=height)
        self.background, self.surface, self.border = "#eef0f4", "#ffffff", "#d7d9df"
        self.canvas = tk.Canvas(self, background=self.background, borderwidth=0, highlightthickness=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.content = ttk.Frame(self, style="Card.TFrame", padding=padding)
        self.content.place(x=6, y=6, relwidth=1, relheight=1, width=-12, height=-12)
        self.bind("<Configure>", self._draw, add=True)
        self._draw()

    def columnconfigure(self, index, **options):
        self.content.columnconfigure(index, **options)

    def set_palette(self, background: str, surface: str, border: str) -> None:
        self.background, self.surface, self.border = background, surface, border
        self.configure(background=background)
        self.canvas.configure(background=background)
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
        self.canvas.create_polygon(points, smooth=True, splinesteps=12, fill=self.surface,
                                   outline=self.border, width=1.25, tags="surface")
        self.canvas.tag_lower("surface")


def config_path() -> Path:
    system = platform.system()
    if system == "Windows":
        if getattr(sys, "frozen", False) and Path(sys.executable).name.lower() in {"m4-tts.exe", "m4speech.exe"}:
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
        return Path(os.environ.get("APPDATA", Path.home())) / "Microsoft/Windows/Start Menu/Programs/Startup/M4-TTS.lnk"
    if platform.system() == "Darwin":
        return Path.home() / "Library/LaunchAgents/com.themaltsev.selected-text-speech.plist"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart/selected-text-speech.desktop"


def enabled_at_startup() -> bool:
    return autostart_path().exists()


def set_autostart(enabled: bool) -> None:
    target = autostart_path()
    if not enabled:
        if platform.system() == "Darwin":
            subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}", str(target)], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        target.unlink(missing_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if platform.system() == "Windows":
        if getattr(sys, "frozen", False):
            executable = Path(sys.executable).resolve()
            arguments = "--background"
            working_dir = str(executable.parent)
        else:
            executable = Path(sys.executable).resolve()
            script = Path(__file__).resolve().parent / "windows" / "speech.py"
            arguments = f'"{script}" tray'
            working_dir = str(script.parent.parent)
        command = (
            "$w=New-Object -ComObject WScript.Shell; "
            "$s=$w.CreateShortcut($env:M4TTS_SHORTCUT); "
            "$s.TargetPath=$env:M4TTS_TARGET; $s.Arguments=$env:M4TTS_ARGS; "
            "$s.WorkingDirectory=$env:M4TTS_WORKDIR; $s.Save()"
        )
        env = dict(os.environ, M4TTS_SHORTCUT=str(target), M4TTS_TARGET=str(executable),
                   M4TTS_ARGS=arguments, M4TTS_WORKDIR=working_dir)
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                       check=True, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return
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
    path = config_path()
    values = current_values(path)
    root = tk.Tk()
    root.title("Настройки — M4Speech")
    root.resizable(False, False)
    system = platform.system()
    root.geometry("840x650")
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    theme_labels = {"system": "Как в системе", "dark": "Тёмная", "light": "Светлая"}
    theme_codes = {label: code for code, label in theme_labels.items()}
    theme_mode = values.get("APP_THEME", "system").lower()
    if theme_mode not in theme_labels:
        theme_mode = "system"
    theme = tk.StringVar(value=theme_labels[theme_mode])
    frame = ttk.Frame(root, padding=(26, 22))
    frame.grid(sticky="nsew")
    frame.columnconfigure((0, 1), weight=1, uniform="settings")
    header = ttk.Frame(frame)
    header.grid(row=0, column=0, columnspan=2, sticky="ew")
    header.columnconfigure(1, weight=1)
    brand = ttk.Frame(header)
    brand.grid(row=0, column=0, sticky="w")
    try:
        icon_path = Path(__file__).resolve().parent / "resources" / "m4-speech.png"
        icon = tk.PhotoImage(file=str(icon_path))
        icon = icon.subsample(max(1, round(icon.width() / 42)), max(1, round(icon.width() / 42)))
        ttk.Label(brand, image=icon, style="Brand.TLabel").pack(side="left", padx=(0, 10))
        root._brand_icon = icon
    except (OSError, tk.TclError):
        pass
    brand_copy = ttk.Frame(brand)
    brand_copy.pack(side="left")
    ttk.Label(brand_copy, text="M4Speech", style="Brand.TLabel", font=("TkDefaultFont", 25, "bold")).pack(anchor="w")
    ttk.Label(brand_copy, text="VOICE WORKSPACE", style="Eyebrow.TLabel").pack(anchor="w", pady=(1, 0))
    ttk.Label(header, text="MAKE IT YOURS  ·  НАСТРОЙКИ", style="HeaderSubtitle.TLabel").grid(row=0, column=1, sticky="e")
    ttk.Label(frame, text=f"Версия {CURRENT_VERSION}   ·   {('macOS' if system == 'Darwin' else 'Ubuntu GNOME')}", style="Status.TLabel").grid(row=1, column=0, columnspan=2, sticky="w", pady=(10, 16))
    voice_card = CardPanel(frame, height=190)
    voice_card.grid(row=2, column=0, sticky="nsew", padx=(0, 7), pady=(0, 12))
    playback_card = CardPanel(frame, height=160)
    playback_card.grid(row=2, column=1, sticky="nsew", padx=(7, 0), pady=(0, 12))
    system_card = CardPanel(frame, height=110)
    system_card.grid(row=3, column=0, columnspan=2, sticky="ew")
    for card in (voice_card, playback_card, system_card):
        card.columnconfigure(1, weight=1)
    panels = (voice_card, playback_card, system_card)
    for card, title in ((voice_card, "ГОЛОС И ОФОРМЛЕНИЕ"), (playback_card, "УПРАВЛЕНИЕ"),
                        (system_card, "СИСТЕМА И ОБНОВЛЕНИЯ")):
        ttk.Label(card.content, text=title, style="CardEyebrow.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 7))

    engine_codes = ("piper", "edge", "macos") if system == "Darwin" else ("piper", "edge")
    engine_labels = {
        "piper": "Локальная модель Piper",
        "edge": "Облачный голос Edge TTS",
        "macos": "Встроенный голос macOS",
    }
    engine_by_label = {engine_labels[code]: code for code in engine_codes}
    engine = tk.StringVar(value=engine_labels.get(values.get("TTS_ENGINE", "piper"), engine_labels["piper"]))
    hotkey = tk.StringVar(value=values.get("HOTKEY", "alt+esc" if system == "Windows" else "cmd+esc" if system == "Darwin" else "super+escape"))
    ttk.Label(voice_card.content, text="Тема", style="Card.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=4)
    theme_box = ttk.Combobox(voice_card.content, textvariable=theme, values=tuple(theme_labels.values()), state="readonly", width=24)
    theme_box.grid(row=1, column=1, sticky="ew", pady=4)
    ttk.Label(voice_card.content, text="Движок озвучки", style="Card.TLabel").grid(row=2, column=0, sticky="w", padx=(0, 12), pady=4)
    engine_values = tuple(engine_by_label)
    engine_box = ttk.Combobox(voice_card.content, textvariable=engine, values=engine_values, state="readonly", width=24)
    engine_box.grid(row=2, column=1, sticky="ew", pady=4)
    voice = tk.StringVar()
    voice_map: dict[str, str] = {}
    voice_box = None
    if system == "Darwin":
        from macos.speech import macos_voices

        voice_map = {"Системный голос": "", **macos_voices()}
        current_voice = values.get("MACOS_TTS_VOICE", "")
        voice.set(next((name for name, value in voice_map.items() if value == current_voice), "Системный голос"))
        ttk.Label(voice_card.content, text="Голос macOS", style="Card.TLabel").grid(row=3, column=0, sticky="w", padx=(0, 12), pady=4)
        voice_box = ttk.Combobox(voice_card.content, textvariable=voice, values=tuple(voice_map), state="readonly", width=24)
        voice_box.grid(row=3, column=1, sticky="ew", pady=4)
    ttk.Label(playback_card.content, text="Комбинация клавиш", style="Card.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=4)
    ttk.Entry(playback_card.content, textvariable=hotkey, width=27).grid(row=1, column=1, sticky="ew", pady=4)
    speed = tk.StringVar(value=values.get("MPV_PLAYBACK_SPEED", "1.35"))
    ttk.Label(playback_card.content, text="Скорость речи", style="Card.TLabel").grid(row=2, column=0, sticky="w", padx=(0, 12), pady=4)
    ttk.Entry(playback_card.content, textvariable=speed, width=27).grid(row=2, column=1, sticky="ew", pady=4)
    startup = tk.BooleanVar(value=enabled_at_startup())
    update_result: queue.Queue[tuple[dict[str, object] | None, str | None]] = queue.Queue()
    update_status = tk.StringVar(value=f"Версия {CURRENT_VERSION}")
    ttk.Checkbutton(system_card.content, text="Запускать вместе с системой", variable=startup, style="Card.TCheckbutton").grid(row=1, column=0, sticky="w", pady=4)
    ttk.Label(system_card.content, textvariable=update_status, style="Card.TLabel").grid(row=2, column=0, sticky="w", pady=(4, 0))

    def apply_theme(_event=None) -> None:
        nonlocal theme_mode
        theme_mode = theme_codes.get(theme.get(), "system")
        effective = theme_mode
        if effective == "system":
            try:
                if system == "Darwin":
                    result = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"], capture_output=True, text=True, timeout=1)
                    effective = "dark" if result.stdout.strip().lower() == "dark" else "light"
                elif system == "Linux":
                    result = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"], capture_output=True, text=True, timeout=1)
                    effective = "dark" if "dark" in result.stdout.lower() else "light"
                else:
                    effective = "light"
            except (OSError, subprocess.SubprocessError):
                effective = "light"
        if effective == "dark":
            colors = {"bg": "#101014", "card": "#1c1c23", "field": "#17171e", "fg": "#f4f4f5", "muted": "#b5b5bf", "border": "#303038", "control_border": "#45454e", "accent": "#ff8a00", "select": "#493018"}
        else:
            colors = {"bg": "#eef0f4", "card": "#ffffff", "field": "#ffffff", "fg": "#191a22", "muted": "#4b4d59", "border": "#d7d9df", "control_border": "#c6c8d0", "accent": "#ff8a00", "select": "#ffe2c2"}
        root.configure(background=colors["bg"])
        style.configure(".", background=colors["bg"], foreground=colors["fg"], fieldbackground=colors["field"], font=("TkDefaultFont", 11))
        style.configure("TFrame", background=colors["bg"])
        style.configure("Card.TFrame", background=colors["card"], relief="flat", borderwidth=0)
        style.configure("TLabel", background=colors["bg"], foreground=colors["fg"])
        style.configure("Brand.TLabel", background=colors["bg"], foreground=colors["fg"])
        style.configure("Eyebrow.TLabel", background=colors["bg"], foreground=colors["accent"], font=("TkDefaultFont", 9, "bold"))
        style.configure("HeaderSubtitle.TLabel", background=colors["bg"], foreground=colors["muted"], font=("TkDefaultFont", 9, "bold"))
        style.configure("Status.TLabel", background=colors["bg"], foreground=colors["accent"], font=("TkDefaultFont", 10, "bold"))
        style.configure("Card.TLabel", background=colors["card"], foreground=colors["fg"])
        style.configure("CardEyebrow.TLabel", background=colors["card"], foreground=colors["accent"], font=("TkDefaultFont", 9, "bold"))
        style.configure("Card.TCheckbutton", background=colors["card"], foreground=colors["fg"], indicatorcolor=colors["field"], focuscolor=colors["accent"])
        style.map("Card.TCheckbutton", indicatorcolor=[("selected", colors["accent"])], background=[("active", colors["card"])])
        style.configure("TEntry", fieldbackground=colors["field"], foreground=colors["fg"], insertcolor=colors["fg"], bordercolor=colors["control_border"], relief="flat", padding=(9, 7))
        style.configure("TCombobox", fieldbackground=colors["field"], background=colors["field"], foreground=colors["fg"], arrowcolor=colors["accent"], bordercolor=colors["control_border"], relief="flat", padding=(9, 7))
        style.map("TCombobox", fieldbackground=[("readonly", colors["field"])], foreground=[("readonly", colors["fg"])], selectbackground=[("readonly", colors["select"])], selectforeground=[("readonly", colors["fg"])])
        style.configure("TButton", background=colors["card"], foreground=colors["fg"], bordercolor=colors["control_border"], focuscolor=colors["accent"], relief="flat", padding=(12, 7))
        style.map("TButton", background=[("active", colors["select"]), ("pressed", colors["select"])])
        style.configure("Accent.TButton", background=colors["accent"], foreground="#191a22", bordercolor=colors["accent"], relief="flat", padding=(14, 8), font=("TkDefaultFont", 10, "bold"))
        style.map("Accent.TButton", background=[("active", "#ffb454"), ("pressed", "#e87900")])
        for panel in panels:
            panel.set_palette(colors["bg"], colors["card"], colors["border"])
        root.option_add("*TCombobox*Listbox.background", colors["field"])
        root.option_add("*TCombobox*Listbox.foreground", colors["fg"])

    theme_box.bind("<<ComboboxSelected>>", apply_theme)
    apply_theme()

    def finish_update_check() -> None:
        try:
            result, error = update_result.get_nowait()
        except queue.Empty:
            root.after(100, finish_update_check)
            return
        update_button.configure(state="normal")
        if error:
            update_status.set("Не удалось проверить обновления. Проверь подключение и повтори попытку.")
        elif result and result["available"]:
            update_status.set(f"Доступна новая версия {result['latest']} (сейчас {CURRENT_VERSION}).")
            if messagebox.askyesno("Доступно обновление", f"Выпущена версия {result['latest']}. Открыть страницу загрузки?", parent=root):
                webbrowser.open(str(result["url"]))
        elif result:
            update_status.set(f"Установлена последняя версия ({CURRENT_VERSION}).")

    def check_updates() -> None:
        update_button.configure(state="disabled")
        update_status.set("Проверяю последнюю версию…")
        def worker() -> None:
            try:
                update_result.put((check_latest_release(), None))
            except Exception as error:
                update_result.put((None, str(error)))
        threading.Thread(target=worker, name="m4speech-update-check", daemon=True).start()
        root.after(100, finish_update_check)

    update_button = ttk.Button(system_card.content, text="Проверить обновления", command=check_updates)
    update_button.grid(row=2, column=1, sticky="e", pady=(4, 0))

    def update_voice_state(_event=None) -> None:
        if voice_box is not None:
            voice_box.configure(state="readonly" if engine_by_label.get(engine.get()) == "macos" else "disabled")

    engine_box.bind("<<ComboboxSelected>>", update_voice_state)
    update_voice_state()

    def save() -> None:
        selected_engine = engine_by_label.get(engine.get())
        if selected_engine not in engine_codes or not hotkey.get().strip():
            messagebox.showerror("Проверь настройки", "Выбери движок и задай сочетание клавиш.", parent=root)
            return
        try:
            parsed_speed = float(speed.get())
            if not 0.25 <= parsed_speed <= 4:
                raise ValueError
        except ValueError:
            messagebox.showerror("Проверь настройки", "Скорость должна быть от 0.25 до 4.0.", parent=root)
            return
        values.update(TTS_ENGINE=selected_engine, HOTKEY=hotkey.get().strip(), MPV_PLAYBACK_SPEED=str(parsed_speed), APP_THEME=theme_mode)
        if system == "Darwin":
            values["MACOS_TTS_VOICE"] = voice_map.get(voice.get(), "")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Настройки M4Speech\n" + "".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")
        try:
            if platform.system() == "Linux":
                apply_linux_hotkey(hotkey.get().strip())
            set_autostart(startup.get())
        except Exception as error:
            messagebox.showerror("Не удалось сохранить автозапуск", str(error), parent=root)
            return
        messagebox.showinfo("Сохранено", "Настройки сохранены. Перезапусти приложение, чтобы применить новый хоткей.", parent=root)
        root.destroy()

    buttons = ttk.Frame(frame)
    buttons.grid(row=4, column=0, columnspan=2, sticky="e", pady=(16, 0))
    ttk.Button(buttons, text="Закрыть", command=root.destroy).pack(side="right", padx=(8, 0))
    ttk.Button(buttons, text="Сохранить настройки", command=save, style="Accent.TButton").pack(side="right")
    root.mainloop()


if __name__ == "__main__":
    main()
