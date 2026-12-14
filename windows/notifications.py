"""Branded Windows desktop toasts, using a stable Start-menu AppUserModelID."""
from __future__ import annotations

import base64
import ctypes
import os
import subprocess
import sys
import threading
from pathlib import Path
from functools import lru_cache
from xml.sax.saxutils import escape, quoteattr

APP_ID = "M4Speech.Desktop"


def set_process_identity(log):
    try:
        set_id = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        set_id.argtypes = [ctypes.c_wchar_p]
        set_id.restype = ctypes.c_long
        if set_id(APP_ID) != 0:
            raise OSError("SetCurrentProcessExplicitAppUserModelID failed")
    except Exception:
        log.exception("Could not set M4Speech notification identity")


@lru_cache(maxsize=1)
def _shortcut(logo):
    import pythoncom
    from PIL import Image
    from win32com.shell import shell
    from win32com.propsys import propsys
    programs = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
    programs.mkdir(parents=True, exist_ok=True)
    path = programs / "M4Speech.lnk"
    # Persist a branded icon for the shell; the one-file bundle is temporary.
    icon_dir = Path(os.environ["LOCALAPPDATA"]) / "M4Speech" / "notifications"
    icon_dir.mkdir(parents=True, exist_ok=True)
    icon_path = icon_dir / "M4Speech.ico"
    with Image.open(logo) as source:
        source.convert("RGBA").save(icon_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    pythoncom.CoInitialize()
    try:
        link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                          pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
        persist = link.QueryInterface(pythoncom.IID_IPersistFile)
        if path.exists():
            persist.Load(str(path))
        else:
            link.SetPath(sys.executable)
            link.SetWorkingDirectory(str(Path(sys.executable).parent))
            if not getattr(sys, "frozen", False):
                source = Path(__file__).resolve().parents[1]
                link.SetArguments(f'"{source / "windows/speech.py"}" tray')
                link.SetWorkingDirectory(str(source))
                link.SetIconLocation(str(source / "resources/m4-speech.ico"), 0)
            else:
                link.SetIconLocation(sys.executable, 0)
        link.SetIconLocation(str(icon_path), 0)
        store = link.QueryInterface(propsys.IID_IPropertyStore)
        key = (pythoncom.MakeIID("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"), 5)
        store.SetValue(key, propsys.PROPVARIANTType(APP_ID, 31))  # VT_LPWSTR
        store.Commit()
        persist.Save(str(path), 1)
    finally:
        pythoncom.CoUninitialize()


def notify(title, message, logo, log, fallback):
    """PowerShell hosts WinRT for native toasts; no shell or user-text execution."""
    def run():
        try:
            _shortcut(str(logo))
            xml = ('<toast><visual><binding template="ToastGeneric">'
                   f'<text>{escape(title)}</text><text>{escape(message)}</text>'
                   f'<image placement="appLogoOverride" src={quoteattr(Path(logo).resolve().as_uri())}/>'
                   '</binding></visual></toast>')
            payload = base64.b64encode(xml.encode("utf-8")).decode("ascii")
            script = (
                "$ErrorActionPreference='Stop';"
                "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] > $null;"
                "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime] > $null;"
                "[Windows.UI.Notifications.ToastNotification, Windows.UI.Notifications, ContentType=WindowsRuntime] > $null;"
                "$xml=New-Object Windows.Data.Xml.Dom.XmlDocument;"
                f"$xml.LoadXml([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{payload}')));"
                "$toast=[Windows.UI.Notifications.ToastNotification]::new($xml);"
                f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{APP_ID}').Show($toast);"
            )
            encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
            powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                           creationflags=subprocess.CREATE_NO_WINDOW, check=True, timeout=10,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except Exception:
            log.exception("Branded native toast failed; falling back to tray notification")
            try:
                fallback(message, title)
            except Exception:
                log.exception("Fallback tray notification failed")
    threading.Thread(target=run, name="m4speech-notification", daemon=True).start()
