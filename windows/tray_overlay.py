"""Activity marker positioned beside the Windows notification area."""
from __future__ import annotations

import ctypes
import tkinter as tk
import time
import logging
from ctypes import wintypes

from PIL import ImageTk


_ARROW_NAMES = (
    "show hidden icons",
    "показать скрытые значки",
    "hidden icons",
    "скрытые значки",
)


class TrayActivityOverlay:
    """A compact non-activating window, anchored beside the tray chevron/area."""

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
        self.label = tk.Label(self.window, bd=0, highlightthickness=0,
                              background=self.TRANSPARENT)
        self.label.pack()
        self.photo = None
        self.visible = False
        self._timer = None
        self._use_layered: bool | None = None
        self._last_rect = None
        self._last_rect_at = 0.0
        self._last_anchor_source = None
        self._last_anchor_failure_at = 0.0
        self._last_window_warning_at = 0.0
        self.log = logging.getLogger("m4speech")

    def _chevron_rect(self):
        """Find the overflow button, falling back to the native tray area.

        UI Automation names differ between Windows builds and languages; if the
        arrow is hidden or UIA is unavailable, the orb must still stay visible.
        """
        now = time.monotonic()
        if self._last_rect is not None and now - self._last_rect_at < 5.0:
            return self._last_rect
        try:
            from pywinauto import Desktop

            desktop = Desktop(backend="uia")
            for class_name in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
                for taskbar in desktop.windows(class_name=class_name):
                    try:
                        taskbar_rect = taskbar.rectangle()
                        horizontal = taskbar_rect.width() >= taskbar_rect.height()
                    except Exception:
                        horizontal = True
                    for control in taskbar.descendants():
                        try:
                            name = (control.window_text() or "").strip().casefold()
                        except Exception:
                            continue
                        if any(candidate in name for candidate in _ARROW_NAMES):
                            rect = control.rectangle()
                            if rect.width() > 0 and rect.height() > 0:
                                self._last_rect = (rect.left, rect.top, rect.right,
                                                   rect.bottom, horizontal, "uia-chevron")
                                self._last_rect_at = now
                                return self._last_rect
        except Exception:
            pass

        # Use native screen coordinates when UIA cannot identify the localized
        # chevron (common on recent Windows builds and when the arrow is hidden).
        try:
            import win32gui

            taskbars = []

            def collect(hwnd, _):
                if win32gui.GetClassName(hwnd) in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
                    taskbars.append(hwnd)
                return True

            win32gui.EnumWindows(collect, None)
            for taskbar in taskbars:
                taskbar_rect = win32gui.GetWindowRect(taskbar)
                horizontal = (taskbar_rect[2] - taskbar_rect[0]
                              >= taskbar_rect[3] - taskbar_rect[1])
                tray = win32gui.FindWindowEx(taskbar, 0, "TrayNotifyWnd", None)
                if tray:
                    rect = win32gui.GetWindowRect(tray)
                    if rect[2] > rect[0] and rect[3] > rect[1]:
                        self._last_rect = (*rect, horizontal, "win32-tray-area")
                        self._last_rect_at = now
                        return self._last_rect
                if taskbar_rect[2] > taskbar_rect[0] and taskbar_rect[3] > taskbar_rect[1]:
                    # The notification area is at the trailing edge of the
                    # taskbar. Anchor to that edge rather than the taskbar's
                    # far-left/top corner if TrayNotifyWnd is unavailable too.
                    if horizontal:
                        fallback = (taskbar_rect[2] - 40, taskbar_rect[1],
                                    taskbar_rect[2], taskbar_rect[3], horizontal,
                                    "win32-taskbar-edge")
                    else:
                        fallback = (taskbar_rect[0], taskbar_rect[3] - 40,
                                    taskbar_rect[2], taskbar_rect[3], horizontal,
                                    "win32-taskbar-edge")
                    self._last_rect = fallback
                    self._last_rect_at = now
                    return self._last_rect
        except Exception:
            pass
        return None

    def _place(self) -> bool:
        anchor = self._chevron_rect()
        if anchor is None:
            now = time.monotonic()
            if now - self._last_anchor_failure_at >= 10.0:
                self._last_anchor_failure_at = now
                self.log.warning("Activity orb placement failed: no UIA chevron or Win32 taskbar anchor")
            return False
        left, top, right, bottom, horizontal, source = anchor
        if source != self._last_anchor_source:
            self._last_anchor_source = source
            self.log.info("Activity orb positioned using %s", source)
        if horizontal:
            x = left - self.GAP - self.SIZE
            y = top + ((bottom - top) - self.SIZE) // 2
        else:
            x = left + ((right - left) - self.SIZE) // 2
            y = top - self.GAP - self.SIZE
        self.window.geometry(f"{self.SIZE}x{self.SIZE}+{x}+{y}")
        import win32con
        import win32gui

        hwnd = self.window.winfo_id()
        was_withdrawn = self.window.state() == "withdrawn"
        if was_withdrawn:
            styles = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            # Add WS_EX_LAYERED for per-pixel alpha support
            win32gui.SetWindowLong(
                hwnd,
                win32con.GWL_EXSTYLE,
                styles | win32con.WS_EX_NOACTIVATE | win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_TRANSPARENT | win32con.WS_EX_LAYERED,
            )
            self.window.deiconify()
            self.window.update_idletasks()
        if self.window.state() == "withdrawn":
            now = time.monotonic()
            if now - self._last_window_warning_at >= 10.0:
                self._last_window_warning_at = now
                self.log.warning("Activity orb stayed withdrawn after deiconify (anchor=%s)", source)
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
        if was_withdrawn:
            self.log.info("Activity orb window shown at %s,%s (anchor=%s)", x, y, source)
        return True

    def _update_layered_window(self, image) -> bool:
        """Update window content using per-pixel alpha via UpdateLayeredWindow."""
        try:
            from PIL import Image, ImageChops

            width, height = self.SIZE, self.SIZE
            rgba = image.resize((width, height), Image.Resampling.LANCZOS).convert('RGBA')
            red, green, blue, alpha = rgba.split()
            # UpdateLayeredWindow requires premultiplied BGRA, not straight-alpha pixels.
            premultiplied = Image.merge('RGBA', (
                ImageChops.multiply(red, alpha), ImageChops.multiply(green, alpha),
                ImageChops.multiply(blue, alpha), alpha,
            ))
            pixels = premultiplied.tobytes('raw', 'BGRA')

            class Point(ctypes.Structure):
                _fields_ = [('x', ctypes.c_long), ('y', ctypes.c_long)]

            class Size(ctypes.Structure):
                _fields_ = [('cx', ctypes.c_long), ('cy', ctypes.c_long)]

            class BlendFunction(ctypes.Structure):
                _fields_ = [('BlendOp', ctypes.c_ubyte), ('BlendFlags', ctypes.c_ubyte),
                            ('SourceConstantAlpha', ctypes.c_ubyte), ('AlphaFormat', ctypes.c_ubyte)]

            class BitmapInfoHeader(ctypes.Structure):
                _fields_ = [('biSize', ctypes.c_uint32), ('biWidth', ctypes.c_long),
                            ('biHeight', ctypes.c_long), ('biPlanes', ctypes.c_ushort),
                            ('biBitCount', ctypes.c_ushort), ('biCompression', ctypes.c_uint32),
                            ('biSizeImage', ctypes.c_uint32), ('biXPelsPerMeter', ctypes.c_long),
                            ('biYPelsPerMeter', ctypes.c_long), ('biClrUsed', ctypes.c_uint32),
                            ('biClrImportant', ctypes.c_uint32)]

            class RgbQuad(ctypes.Structure):
                _fields_ = [('rgbBlue', ctypes.c_ubyte), ('rgbGreen', ctypes.c_ubyte),
                            ('rgbRed', ctypes.c_ubyte), ('rgbReserved', ctypes.c_ubyte)]

            class BitmapInfo(ctypes.Structure):
                _fields_ = [('bmiHeader', BitmapInfoHeader), ('bmiColors', RgbQuad * 1)]

            user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
            hwnd = self.window.winfo_id()
            import win32con
            import win32gui
            styles = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            if not styles & win32con.WS_EX_LAYERED:
                win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, styles | win32con.WS_EX_LAYERED)
            user32.GetDC.argtypes = [wintypes.HWND]
            user32.GetDC.restype = wintypes.HDC
            user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
            user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC,
                ctypes.POINTER(Point), ctypes.POINTER(Size), wintypes.HDC,
                ctypes.POINTER(Point), wintypes.COLORREF, ctypes.POINTER(BlendFunction), wintypes.DWORD]
            user32.UpdateLayeredWindow.restype = wintypes.BOOL
            gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
            gdi32.CreateCompatibleDC.restype = wintypes.HDC
            gdi32.DeleteDC.argtypes = [wintypes.HDC]
            gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(BitmapInfo),
                wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
            gdi32.CreateDIBSection.restype = wintypes.HBITMAP
            gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
            gdi32.SelectObject.restype = wintypes.HGDIOBJ
            gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]

            info = BitmapInfo()
            info.bmiHeader = BitmapInfoHeader(
                ctypes.sizeof(BitmapInfoHeader), width, -height, 1, 32, 0,
                len(pixels), 0, 0, 0, 0,
            )
            info.bmiColors[0] = RgbQuad(0, 0, 0, 0)
            screen_dc = user32.GetDC(None)
            if not screen_dc:
                return False
            memory_dc = None
            bitmap = None
            previous = None
            try:
                memory_dc = gdi32.CreateCompatibleDC(screen_dc)
                bits = ctypes.c_void_p()
                bitmap = gdi32.CreateDIBSection(screen_dc, ctypes.byref(info), 0,
                                                ctypes.byref(bits), None, 0)
                if not memory_dc or not bitmap or not bits.value:
                    return False
                previous = gdi32.SelectObject(memory_dc, bitmap)
                ctypes.memmove(bits.value, pixels, len(pixels))
                source = Point(0, 0)
                blend, size = BlendFunction(0, 0, 255, 1), Size(width, height)
                return bool(user32.UpdateLayeredWindow(
                    hwnd, screen_dc, None, ctypes.byref(size),
                    memory_dc, ctypes.byref(source), 0, ctypes.byref(blend), 2,
                ))
            finally:
                if previous and memory_dc:
                    gdi32.SelectObject(memory_dc, previous)
                if bitmap:
                    gdi32.DeleteObject(bitmap)
                if memory_dc:
                    gdi32.DeleteDC(memory_dc)
                user32.ReleaseDC(None, screen_dc)
        except Exception:
            return False

    def set_indicator(self, image, visible: bool) -> None:
        if not visible:
            if self.visible:
                self.log.warning("Activity orb hidden by caller")
            self.visible = False
            self.window.withdraw()
            if self._timer is not None:
                try:
                    self.root.after_cancel(self._timer)
                except tk.TclError:
                    pass
                self._timer = None
            return

        # Try layered window approach first (true per-pixel alpha)
        if self._use_layered is not False and self._update_layered_window(image):
            self._use_layered = True
            needs_placement = not self.visible or self.window.state() == "withdrawn"
            self.visible = True
            if needs_placement and self._timer is None and not self._place():
                self.window.withdraw()
            self._schedule_tracking()
            return

        if self._use_layered is not False:
            # UpdateLayeredWindow and the color-key API cannot be mixed without
            # resetting WS_EX_LAYERED. Switch only after the alpha path fails.
            import win32con
            import win32gui
            hwnd = self.window.winfo_id()
            styles = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, styles & ~win32con.WS_EX_LAYERED)
            self.window.wm_attributes("-transparentcolor", self.TRANSPARENT)
            self._use_layered = False

        # Fallback to color-key approach (may show dark edges)
        from PIL import Image

        resized = image.resize((self.SIZE, self.SIZE), Image.Resampling.LANCZOS).convert("RGBA")
        key = tuple(int(self.TRANSPARENT[index:index + 2], 16) for index in (1, 3, 5))
        matte = Image.new("RGBA", resized.size, key + (255,))
        keyed_image = Image.alpha_composite(matte, resized).convert("RGB")
        self.photo = ImageTk.PhotoImage(keyed_image, master=self.window)
        self.label.configure(image=self.photo)
        needs_placement = not self.visible or self.window.state() == "withdrawn"
        self.visible = True
        if needs_placement and self._timer is None and not self._place():
            self.window.withdraw()
        self._schedule_tracking()

    def _schedule_tracking(self) -> None:
        if self._timer is None:
            self._timer = self.root.after(1200, self._reposition_if_visible)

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
