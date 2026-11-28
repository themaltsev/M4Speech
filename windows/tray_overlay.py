"""Activity marker positioned immediately before the Windows tray overflow arrow."""
from __future__ import annotations

import ctypes
import tkinter as tk

from PIL import ImageTk


_ARROW_NAMES = (
    "show hidden icons",
    "показать скрытые значки",
    "hidden icons",
    "скрытые значки",
)


class TrayActivityOverlay:
    """A compact non-activating window, anchored 20px before the tray chevron."""

    GAP = 20
    SIZE = 30
    TRANSPARENT = "#010203"

    def __init__(self, root: tk.Misc):
        self.root = root
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        self.window.configure(background=self.TRANSPARENT)
        self.window.wm_attributes("-transparentcolor", self.TRANSPARENT)
        self.label = tk.Label(self.window, bd=0, highlightthickness=0,
                              background=self.TRANSPARENT)
        self.label.pack()
        self.photo = None
        self.visible = False
        self._timer = None

    @staticmethod
    def _chevron_rect():
        """Find the localized overflow button in the notification area's UIA tree."""
        try:
            from pywinauto import Desktop

            desktop = Desktop(backend="uia")
            for taskbar in desktop.windows(class_name="Shell_TrayWnd"):
                for control in taskbar.descendants():
                    try:
                        name = (control.window_text() or "").strip().casefold()
                    except Exception:
                        continue
                    if any(candidate in name for candidate in _ARROW_NAMES):
                        rect = control.rectangle()
                        if rect.width() > 0 and rect.height() > 0:
                            return rect
        except Exception:
            return None
        return None

    def _place(self) -> bool:
        rect = self._chevron_rect()
        if rect is None:
            return False
        x = rect.left - self.GAP - self.SIZE
        y = rect.top + (rect.height() - self.SIZE) // 2
        self.window.geometry(f"{self.SIZE}x{self.SIZE}+{x}+{y}")
        import win32con
        import win32gui

        hwnd = self.window.winfo_id()
        if self.window.state() == "withdrawn":
            styles = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            win32gui.SetWindowLong(
                hwnd,
                win32con.GWL_EXSTYLE,
                styles | win32con.WS_EX_NOACTIVATE | win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_TRANSPARENT,
            )
            self.window.deiconify()
            self.window.update_idletasks()
        if self.window.state() == "withdrawn":
            return False
        user32 = ctypes.windll.user32
        set_dpi_context = getattr(user32, "SetThreadDpiAwarenessContext", None)
        previous_context = None
        if set_dpi_context is not None:
            set_dpi_context.argtypes = [ctypes.c_void_p]
            set_dpi_context.restype = ctypes.c_void_p
            try:
                previous_context = set_dpi_context(ctypes.c_void_p(-4))  # Per-monitor aware v2.
            except OSError:
                pass
        try:
            win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, x, y,
                                  self.SIZE, self.SIZE,
                                  win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW)
        finally:
            if previous_context:
                user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(previous_context))
        return True

    def set_indicator(self, image, visible: bool) -> None:
        if not visible:
            self.visible = False
            self.window.withdraw()
            if self._timer is not None:
                try:
                    self.root.after_cancel(self._timer)
                except tk.TclError:
                    pass
                self._timer = None
            return
        from PIL import Image

        # Tk's transparentcolor window mode is a color-key, not per-pixel alpha.
        # Passing RGBA directly can make Windows paint transparent pixels black.
        # Flatten onto the exact key color so the surrounding square keys out.
        resized = image.resize((self.SIZE, self.SIZE), Image.Resampling.LANCZOS).convert("RGBA")
        key = tuple(int(self.TRANSPARENT[index:index + 2], 16) for index in (1, 3, 5))
        matte = Image.new("RGBA", resized.size, key + (255,))
        keyed_image = Image.alpha_composite(matte, resized).convert("RGB")
        self.photo = ImageTk.PhotoImage(keyed_image, master=self.window)
        self.label.configure(image=self.photo)
        needs_placement = not self.visible or self.window.state() == "withdrawn"
        self.visible = True
        # Do not query Explorer's accessibility tree for every animation frame.
        if needs_placement and self._timer is None and not self._place():
            # Explorer may still be rebuilding its UIA tree after a taskbar restart.
            self.window.withdraw()
        self._schedule_tracking()

    def _schedule_tracking(self) -> None:
        if self._timer is None:
            self._timer = self.root.after(500, self._reposition_if_visible)

    def _reposition_if_visible(self) -> None:
        self._timer = None
        if not self.visible:
            return
        if not self._place():
            self.window.withdraw()
        self._schedule_tracking()

    def close(self) -> None:
        self.visible = False
        if self._timer is not None:
            try:
                self.root.after_cancel(self._timer)
            except tk.TclError:
                pass
            self._timer = None
        try:
            self.window.destroy()
        except tk.TclError:
            pass
