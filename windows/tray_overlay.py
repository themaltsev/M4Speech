"""Activity marker positioned beside the Windows notification area."""
from __future__ import annotations

import ctypes
import os
import tkinter as tk
import time
import logging
import threading
from ctypes import wintypes

from PIL import ImageTk


class TrayActivityOverlay:
    """A compact non-activating window, anchored beside the tray chevron/area."""

    OFFSET = 44
    SIZE = 48
    TRANSPARENT = "#010203"

    def __init__(self, root: tk.Misc, context_menu_callback=None):
        self.root = root
        self._ui_thread_id = threading.get_ident()
        self._window_state_cache = "withdrawn"
        self.context_menu_callback = context_menu_callback
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        self.window.configure(background=self.TRANSPARENT)
        self.label = tk.Label(self.window, bd=0, highlightthickness=0,
                              background=self.TRANSPARENT)
        self.label.pack()
        if self.context_menu_callback:
            self.window.bind("<Button-3>", self._show_context_menu, add=True)
            self.label.bind("<Button-3>", self._show_context_menu, add=True)
        self.photo = None
        self.visible = False
        self._timer = None
        self._use_layered: bool | None = None
        self._last_rect = None
        self._last_rect_at = 0.0
        self._last_anchor_source = None
        self._last_anchor_failure_at = 0.0
        self._last_anchor_search_log_at = 0.0
        self._last_offscreen_warning_at = 0.0
        self._last_window_warning_at = 0.0
        self.log = logging.getLogger("m4speech")
        self._last_diagnostic_at = {}
        self._last_anchor_signature = None
        self._last_placement_signature = None
        self._tracking_started = False
        self._screen_rect = None
        self._fullscreen_hidden = False
        self._fullscreen_candidate = None
        self._fullscreen_candidate_since = 0.0
        self._raw_mouse_registered = False
        self._raw_mouse_hwnd = 0
        self._raw_mouse_old_proc = None
        self._raw_mouse_proc = None
        self._tk_hwnd = self.window.winfo_id()
        self._window_hwnd = self._resolve_native_hwnd()
        self.window.bind("<Map>", lambda _event: self._log_window_event("map"), add=True)
        self.window.bind("<Unmap>", lambda _event: self._log_window_event("unmap"), add=True)
        self.log.info("Activity orb overlay initialized hwnd=%s tk_hwnd=%s state=%s",
                      self._window_hwnd, self._tk_hwnd, self.window.state())
        self._install_foreground_hook()
        # Raw Input is delivered to our HWND without intercepting or delaying
        # system mouse events. The layered orb remains click-through.
        if self.context_menu_callback:
            self._install_raw_mouse_input()

    def _show_context_menu(self, event):
        if self.context_menu_callback:
            self.context_menu_callback(event.x_root, event.y_root)
        return "break"

    def _log_exception_throttled(self, key: str, message: str, interval: float = 10.0) -> None:
        now = time.monotonic()
        if now - self._last_diagnostic_at.get(key, 0.0) >= interval:
            self._last_diagnostic_at[key] = now
            self.log.exception(message)

    def _log_warning_throttled(self, key: str, message: str, *args,
                               interval: float = 10.0) -> None:
        now = time.monotonic()
        if now - self._last_diagnostic_at.get(key, 0.0) >= interval:
            self._last_diagnostic_at[key] = now
            self.log.warning(message, *args)

    def _log_window_event(self, event_name: str) -> None:
        try:
            import win32gui

            hwnd = self._resolve_native_hwnd()
            state = self.window.state()
            self._window_state_cache = state
            visible = bool(win32gui.IsWindowVisible(hwnd))
            rect = tuple(win32gui.GetWindowRect(hwnd)) if visible else None
            self.log.info("Activity orb Tk window event=%s state=%s hwnd=%s tk_hwnd=%s win32_visible=%s rect=%s",
                          event_name, state, hwnd, self._tk_hwnd, visible, rect)
            if os.environ.get("M4SPEECH_DEBUG") == "1":
                self.log_debug_snapshot(f"tk-{event_name}")
        except Exception:
            self._log_exception_throttled("window-event", "Activity orb Tk window event inspection failed")

    def log_debug_snapshot(self, reason: str) -> None:
        """Record native visibility/composition facts that ordinary logs omit."""
        if os.environ.get("M4SPEECH_DEBUG") != "1":
            return
        try:
            import ctypes
            import win32con
            import win32gui

            # This diagnostic is also requested by the WebView IPC thread. Do
            # not call Tk/Tcl from that thread: doing so can abort Python with
            # PyEval_RestoreThread during shutdown.
            hwnd = int(getattr(self, "_window_hwnd", 0) or self._tk_hwnd)
            state = self._window_state_cache
            exstyle = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            rect = tuple(win32gui.GetWindowRect(hwnd))
            previous = win32gui.GetWindow(hwnd, win32con.GW_HWNDPREV)
            previous_class = win32gui.GetClassName(previous) if previous else ""
            parent = win32gui.GetParent(hwnd)
            owner = win32gui.GetWindow(hwnd, win32con.GW_OWNER)
            try:
                cloaked = ctypes.c_uint()
                dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
                dwmapi.DwmGetWindowAttribute.argtypes = [
                    ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint,
                ]
                dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
                result = dwmapi.DwmGetWindowAttribute(
                    ctypes.c_void_p(hwnd), 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
                cloaked_value = cloaked.value if result == 0 else f"error:{result}"
            except Exception as error:
                cloaked_value = f"unavailable:{type(error).__name__}"
            self.log.debug(
                "Activity orb native snapshot reason=%s hwnd=%s tk_hwnd=%s class=%s state=%s "
                "visible=%s iconic=%s rect=%s exstyle=0x%08X topmost=%s layered=%s "
                "transparent=%s noactivate=%s parent=%s owner=%s previous=%s previous_class=%s cloaked=%s",
                reason, hwnd, self._tk_hwnd, win32gui.GetClassName(hwnd), state,
                bool(win32gui.IsWindowVisible(hwnd)), bool(win32gui.IsIconic(hwnd)), rect,
                exstyle, bool(exstyle & win32con.WS_EX_TOPMOST),
                bool(exstyle & win32con.WS_EX_LAYERED), bool(exstyle & win32con.WS_EX_TRANSPARENT),
                bool(exstyle & win32con.WS_EX_NOACTIVATE), parent, owner, previous,
                previous_class, cloaked_value,
            )
        except Exception:
            self._log_exception_throttled(
                "native-snapshot", "Activity orb debug native snapshot failed")

    def _resolve_native_hwnd(self) -> int:
        """Return Tk's outer window-manager HWND, not its drawable child HWND."""
        if threading.get_ident() != self._ui_thread_id:
            # Tk calls from WinEventHook callbacks (or other worker threads)
            # are unsafe. The HWND is initialized and refreshed on the Tk
            # thread; native Win32 calls can use this cached handle safely.
            return int(getattr(self, "_window_hwnd", 0) or self._tk_hwnd)
        tk_hwnd = int(self.window.winfo_id())
        self._tk_hwnd = tk_hwnd
        try:
            frame = str(self.window.wm_frame())
            hwnd = int(frame, 0)
        except (AttributeError, TypeError, ValueError, tk.TclError):
            hwnd = tk_hwnd
            if os.name == "nt":
                self._log_warning_throttled(
                    "native-hwnd-frame",
                    "Activity orb could not resolve Tk outer frame HWND; falling back to tk_hwnd=%s",
                    tk_hwnd,
                )
        previous = getattr(self, "_window_hwnd", None)
        self._window_hwnd = hwnd
        if previous is not None and previous != hwnd:
            self.log.info("Activity orb native HWND changed hwnd=%s tk_hwnd=%s previous=%s",
                          hwnd, tk_hwnd, previous)
        return hwnd

    def _install_foreground_hook(self) -> None:
        """Use fast Tk-thread tracking; never call Python from a native foreground hook."""
        self.log.info(
            "Activity orb foreground tracking mode=periodic interval_ms=250; WinEvent hook disabled"
        )

    def _remember_anchor(self, rect, now):
        previous = self._last_anchor_signature
        signature = (tuple(rect[:5]), rect[5], tuple(rect[6]) if len(rect) > 6 else None)
        self._last_rect = rect
        self._last_rect_at = now
        self._last_anchor_signature = signature
        if signature != previous:
            self.log.info("Activity orb anchor selected source=%s rect=%s horizontal=%s",
                          rect[5], tuple(rect[:4]), bool(rect[4]))
        return rect

    @staticmethod
    def _rect_visible_on_screen(rect, bounds) -> bool:
        """Reject stale taskbar rectangles whose center is outside all monitors."""
        if not rect or len(rect) < 4:
            return False
        left, top, right, bottom = rect[:4]
        if right <= left or bottom <= top:
            return False
        if bounds is None:
            return True
        screen_left, screen_top, screen_right, screen_bottom = bounds
        center_x, center_y = (left + right) // 2, (top + bottom) // 2
        return screen_left <= center_x < screen_right and screen_top <= center_y < screen_bottom

    def _virtual_screen_bounds(self):
        """Return the virtual desktop bounds, including monitors left/above primary."""
        user32 = ctypes.windll.user32
        set_dpi_context = getattr(user32, "SetThreadDpiAwarenessContext", None)
        previous_context = None
        try:
            if set_dpi_context is not None:
                set_dpi_context.argtypes = [ctypes.c_void_p]
                set_dpi_context.restype = ctypes.c_void_p
                previous_context = set_dpi_context(ctypes.c_void_p(-4))  # Per-monitor aware v2.
            import win32api
            import win32con

            left = win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN)
            top = win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN)
            width = win32api.GetSystemMetrics(win32con.SM_CXVIRTUALSCREEN)
            height = win32api.GetSystemMetrics(win32con.SM_CYVIRTUALSCREEN)
            if width > 0 and height > 0:
                return left, top, left + width, top + height
        except Exception:
            self._log_exception_throttled("screen-bounds", "Activity orb virtual-screen bounds lookup failed")
            pass
        finally:
            if previous_context:
                try:
                    set_dpi_context(ctypes.c_void_p(previous_context))
                except OSError:
                    pass
        return None

    def _warn_offscreen_anchor(self, rect, bounds) -> None:
        now = time.monotonic()
        if now - self._last_offscreen_warning_at >= 10.0:
            self._last_offscreen_warning_at = now
            self.log.warning("Activity orb ignored off-screen taskbar anchor rect=%s screen=%s",
                             tuple(rect[:4]), bounds)

    def _chevron_rect(self):
        """Find the native notification area without COM or UI Automation."""
        now = time.monotonic()
        screen_bounds = self._virtual_screen_bounds()
        if (self._last_rect is not None and now - self._last_rect_at < 1.0
                and self._rect_visible_on_screen(self._last_rect, screen_bounds)):
            return self._last_rect
        if self._last_rect is not None and not self._rect_visible_on_screen(self._last_rect, screen_bounds):
            self._warn_offscreen_anchor(self._last_rect, screen_bounds)
            self._last_rect = None
        search_started = time.monotonic()
        if now - self._last_anchor_search_log_at >= 5.0:
            self._last_anchor_search_log_at = now
            self.log.info("Activity orb anchor search started screen=%s", screen_bounds)
        # Never invoke UI Automation/COM from the Tk message loop.
        # Native geometry is sufficient and avoids RPC_E_CANTCALLOUT_ININPUTSYNCCALL.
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
                taskbar_anchor = (*taskbar_rect, horizontal, "win32-taskbar")
                if not self._rect_visible_on_screen(taskbar_anchor, screen_bounds):
                    self._warn_offscreen_anchor(taskbar_anchor, screen_bounds)
                    continue
                tray = win32gui.FindWindowEx(taskbar, 0, "TrayNotifyWnd", None)
                if tray:
                    rect = win32gui.GetWindowRect(tray)
                    candidate = (*rect, horizontal, "win32-tray-area", taskbar_rect)
                    if self._rect_visible_on_screen(candidate, screen_bounds):
                        self.log.debug("Activity orb Win32 tray anchor found in %.0f ms", (time.monotonic() - search_started) * 1000)
                        return self._remember_anchor(candidate, now)
                    self._warn_offscreen_anchor(candidate, screen_bounds)
                if taskbar_rect[2] > taskbar_rect[0] and taskbar_rect[3] > taskbar_rect[1]:
                    # The notification area is at the trailing edge of the
                    # taskbar. Anchor to that edge rather than the taskbar's
                    # far-left/top corner if TrayNotifyWnd is unavailable too.
                    if horizontal:
                        fallback = (taskbar_rect[2] - 40, taskbar_rect[1],
                                    taskbar_rect[2], taskbar_rect[3], horizontal,
                                    "win32-taskbar-edge", taskbar_rect)
                    else:
                        fallback = (taskbar_rect[0], taskbar_rect[3] - 40,
                                    taskbar_rect[2], taskbar_rect[3], horizontal,
                                    "win32-taskbar-edge", taskbar_rect)
                    self.log.info("Activity orb Win32 taskbar-edge fallback selected")
                    return self._remember_anchor(fallback, now)
        except Exception:
            self._log_exception_throttled("win32-anchor", "Activity orb Win32 taskbar anchor lookup failed")
        self._log_warning_throttled(
            "no-anchor", "Activity orb anchor search found nothing (screen=%s)",
            screen_bounds,
        )
        return None

    def _place(self) -> bool:
        try:
            return self._place_once()
        except Exception:
            self._log_exception_throttled("place", "Activity orb placement step raised")
            return False

    def _hide_for_fullscreen_foreground(self) -> bool:
        """Only hide for a sustained real fullscreen app, never a desktop focus flash.

        Closing WebView temporarily foregrounds Explorer/Progman or an animated
        transition HWND. Both can cover the entire monitor without being a
        fullscreen application. The orb must stay visible through that handoff.
        """
        foreground = None
        fullscreen = False
        try:
            import win32gui
            import win32api

            foreground = win32gui.GetForegroundWindow()
            if foreground and foreground not in {
                int(getattr(self, "_window_hwnd", 0) or 0), int(self._tk_hwnd)
            } and win32gui.IsWindowVisible(foreground) and not win32gui.IsIconic(foreground):
                # The desktop and shell windows are always monitor-sized.
                klass = win32gui.GetClassName(foreground)
                if klass not in {"Progman", "WorkerW", "Shell_TrayWnd",
                                 "Shell_SecondaryTrayWnd", "MultitaskingViewFrame"}:
                    monitor = win32api.MonitorFromWindow(foreground, 2)
                    monitor_rect = win32api.GetMonitorInfo(monitor)["Monitor"]
                    window_rect = win32gui.GetWindowRect(foreground)
                    left, top, right, bottom = monitor_rect
                    win_left, win_top, win_right, win_bottom = window_rect
                    tolerance = 3
                    fullscreen = (win_left <= left + tolerance and win_top <= top + tolerance
                                  and win_right >= right - tolerance
                                  and win_bottom >= bottom - tolerance)
        except Exception:
            self._log_exception_throttled(
                "fullscreen-detection", "Activity orb fullscreen-window detection failed")

        now = time.monotonic()
        if fullscreen:
            if self._fullscreen_candidate != foreground:
                self._fullscreen_candidate = foreground
                self._fullscreen_candidate_since = now
            # Require the same fullscreen foreground for half a second.
            # Do not withdraw the orb during a WebView close/focus transition.
            if not self._fullscreen_hidden and now - self._fullscreen_candidate_since < .5:
                return False
            if not self._fullscreen_hidden:
                self.log.info("Activity orb hidden for sustained fullscreen foreground hwnd=%s",
                              foreground)
            self._fullscreen_hidden = True
            if self.window.state() != "withdrawn":
                self.window.withdraw()
            return True

        self._fullscreen_candidate = None
        self._fullscreen_candidate_since = 0.0
        if self._fullscreen_hidden:
            self._fullscreen_hidden = False
            self.log.info("Activity orb restored after fullscreen window closed")
        return False

    def configure_orb(self, size: int, offset: int) -> None:
        if (self.SIZE, self.OFFSET) == (size, offset):
            return
        self.SIZE, self.OFFSET = size, offset
        if self.visible:
            self._place()

    def _place_once(self) -> bool:
        if self._hide_for_fullscreen_foreground():
            return False
        anchor = self._chevron_rect()
        if anchor is None:
            now = time.monotonic()
            if now - self._last_anchor_failure_at >= 10.0:
                self._last_anchor_failure_at = now
                self.log.warning("Activity orb placement failed; previous_rect=%s", self._screen_rect)
            return False
        left, top, right, bottom, horizontal, source = anchor[:6]
        if source != self._last_anchor_source:
            self._last_anchor_source = source
            self.log.info("Activity orb placement source changed to %s", source)
        from windows.orb_settings import orb_position
        x, y = orb_position(anchor, self.SIZE, self.OFFSET, self._virtual_screen_bounds())
        # Tk interprets negative coordinates relative to the screen edge.
        # Size in Tk; position in physical pixels only through SetWindowPos.
        self.window.geometry(f"{self.SIZE}x{self.SIZE}")
        self.window.update_idletasks()
        import win32con
        import win32gui

        hwnd = self._resolve_native_hwnd()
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
            self._log_warning_throttled("withdrawn", "Activity orb remained withdrawn after deiconify (anchor=%s)", source)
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
        self._screen_rect = (x, y, x + self.SIZE, y + self.SIZE)
        try:
            actual_rect = tuple(win32gui.GetWindowRect(hwnd))
            native_visible = bool(win32gui.IsWindowVisible(hwnd))
        except Exception:
            actual_rect, native_visible = None, None
        signature = (source, tuple(anchor[:4]), self._screen_rect,
                     self.window.state(), actual_rect, native_visible)
        if signature != self._last_placement_signature:
            self._last_placement_signature = signature
            self.log.info("Activity orb placement applied hwnd=%s anchor=%s requested=%s actual=%s state=%s win32_visible=%s",
                          hwnd, source, self._screen_rect, actual_rect,
                          self.window.state(), native_visible)
        if os.environ.get("M4SPEECH_DEBUG") == "1":
            self.log_debug_snapshot(f"placed:{source}")
        if was_withdrawn:
            self.log.info("Activity orb window restored from withdrawn state")
        # The Tk state can remain 'normal' even when Windows hides the HWND
        # during another window's minimize/close transition.
        if native_visible is False:
            self._log_warning_throttled("native-hidden", "Activity orb HWND hidden after placement; retrying")
            return False
        return True

    def _restore_last_position(self, reason: str) -> bool:
        """Keep the orb visible at its last known location during anchor outages."""
        if self._screen_rect is None:
            return False
        try:
            import win32con
            import win32gui

            left, top, right, bottom = self._screen_rect
            hwnd = self._resolve_native_hwnd()
            if self.window.state() != "normal":
                self.window.geometry(f"{right - left}x{bottom - top}+{left}+{top}")
                self.window.deiconify()
                self.window.update_idletasks()
            win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, left, top,
                                  right - left, bottom - top,
                                  win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW)
            actual_rect = tuple(win32gui.GetWindowRect(hwnd))
            self.log.info("Activity orb restored at last position reason=%s requested=%s actual=%s visible=%s",
                          reason, self._screen_rect, actual_rect,
                          bool(win32gui.IsWindowVisible(hwnd)))
            return True
        except Exception:
            self._log_exception_throttled("restore-last-position", "Activity orb could not restore its last position")
            return False

    def _install_raw_mouse_input(self) -> None:
        """Receive right-button events without a global low-level mouse hook."""
        try:
            import win32con
            import win32gui

            class RawInputDevice(ctypes.Structure):
                _fields_ = [("usage_page", wintypes.USHORT),
                            ("usage", wintypes.USHORT),
                            ("flags", wintypes.DWORD),
                            ("target", wintypes.HWND)]

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            # Raw Input is registered on Tk's top-level native HWND.
            hwnd = self._resolve_native_hwnd()
            pointer = ctypes.c_ssize_t
            proc_type = ctypes.WINFUNCTYPE(pointer, wintypes.HWND, wintypes.UINT,
                                          wintypes.WPARAM, wintypes.LPARAM)
            user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, pointer]
            user32.SetWindowLongPtrW.restype = pointer
            user32.CallWindowProcW.argtypes = [pointer, wintypes.HWND, wintypes.UINT,
                                                wintypes.WPARAM, wintypes.LPARAM]
            user32.CallWindowProcW.restype = pointer
            user32.GetRawInputData.argtypes = [wintypes.HANDLE, wintypes.UINT,
                                                ctypes.c_void_p, ctypes.POINTER(wintypes.UINT),
                                                wintypes.UINT]
            user32.GetRawInputData.restype = wintypes.UINT
            user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RawInputDevice),
                                                        wintypes.UINT, wintypes.UINT]
            user32.RegisterRawInputDevices.restype = wintypes.BOOL
            user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
            user32.GetCursorPos.restype = wintypes.BOOL
            header_size = ctypes.sizeof(wintypes.DWORD) * 2 + ctypes.sizeof(wintypes.HANDLE) * 2
            self._raw_mouse_hwnd = hwnd
            self._raw_mouse_user32 = user32

            def wndproc(window, message, wparam, lparam):
                if message == 0x00FF and self.visible and self._screen_rect:
                    try:
                        size = wintypes.UINT(0)
                        if user32.GetRawInputData(lparam, 0x10000003, None,
                                                 ctypes.byref(size), header_size) == 0 and size.value <= 4096:
                            data = ctypes.create_string_buffer(size.value)
                            if user32.GetRawInputData(lparam, 0x10000003, data,
                                                     ctypes.byref(size), header_size) == size.value:
                                # RAWINPUTHEADER.dwType=0 means mouse; the
                                # button flags are 4 bytes into RAWMOUSE.
                                if ctypes.c_uint32.from_buffer_copy(data.raw, 0).value == 0:
                                    flags = ctypes.c_ushort.from_buffer_copy(data.raw, header_size + 4).value
                                    if flags & 0x0004:  # RI_MOUSE_RIGHT_BUTTON_DOWN
                                        point = wintypes.POINT()
                                        if user32.GetCursorPos(ctypes.byref(point)):
                                            left, top, right, bottom = self._screen_rect
                                            if left <= point.x < right and top <= point.y < bottom:
                                                self.root.after_idle(self._show_context_menu_at,
                                                                     int(point.x), int(point.y))
                    except Exception:
                        self.log.exception("Orb raw mouse event failed")
                return user32.CallWindowProcW(self._raw_mouse_old_proc, window,
                                               message, wparam, lparam)

            self._raw_mouse_proc = proc_type(wndproc)
            ctypes.set_last_error(0)
            old_proc = user32.SetWindowLongPtrW(hwnd, -4, ctypes.cast(self._raw_mouse_proc, pointer).value)
            if not old_proc and ctypes.get_last_error():
                raise ctypes.WinError(ctypes.get_last_error())
            self._raw_mouse_old_proc = old_proc
            device = RawInputDevice(1, 2, 0x00000100, hwnd)  # mouse, INPUTSINK
            if not user32.RegisterRawInputDevices(ctypes.byref(device), 1, ctypes.sizeof(device)):
                raise ctypes.WinError(ctypes.get_last_error())
            self._raw_mouse_registered = True
            self.log.info("Orb context menu uses native Raw Input (no global mouse hook)")
        except Exception:
            self.log.exception("Could not enable orb native right-click")
            self._remove_raw_mouse_input()

    def _remove_raw_mouse_input(self) -> None:
        user32 = getattr(self, "_raw_mouse_user32", None)
        if user32 is not None:
            if self._raw_mouse_registered:
                try:
                    class RawInputDevice(ctypes.Structure):
                        _fields_ = [("usage_page", wintypes.USHORT),
                                    ("usage", wintypes.USHORT),
                                    ("flags", wintypes.DWORD),
                                    ("target", wintypes.HWND)]
                    device = RawInputDevice(1, 2, 0x00000001, None)  # RIDEV_REMOVE
                    user32.RegisterRawInputDevices(ctypes.byref(device), 1, ctypes.sizeof(device))
                except Exception:
                    self.log.exception("Could not unregister orb Raw Input")
                self._raw_mouse_registered = False
            if self._raw_mouse_old_proc is not None:
                try:
                    user32.SetWindowLongPtrW(self._raw_mouse_hwnd, -4, self._raw_mouse_old_proc)
                except Exception:
                    self.log.exception("Could not restore orb window procedure")
                self._raw_mouse_old_proc = None
        self._raw_mouse_proc = None

    def _show_context_menu_at(self, x: int, y: int) -> None:
        if self.visible and self.context_menu_callback:
            self.context_menu_callback(x, y)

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
            hwnd = self._resolve_native_hwnd()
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
                self._log_warning_throttled("layered-no-screen-dc", "Activity orb renderer failed to acquire screen DC")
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
                    self._log_warning_throttled(
                        "layered-no-bitmap",
                        "Activity orb renderer could not create backing bitmap (memory_dc=%s bitmap=%s bits=%s)",
                        bool(memory_dc), bool(bitmap), bool(bits.value),
                    )
                    return False
                previous = gdi32.SelectObject(memory_dc, bitmap)
                ctypes.memmove(bits.value, pixels, len(pixels))
                source = Point(0, 0)
                blend, size = BlendFunction(0, 0, 255, 1), Size(width, height)
                destination = Point(*self._screen_rect[:2]) if self._screen_rect else None
                updated = bool(user32.UpdateLayeredWindow(
                    hwnd, screen_dc, ctypes.byref(destination) if destination is not None else None, ctypes.byref(size),
                    memory_dc, ctypes.byref(source), 0, ctypes.byref(blend), 2,
                ))
                if os.environ.get("M4SPEECH_DEBUG") == "1":
                    alpha_min, alpha_max = alpha.getextrema()
                    self.log.debug(
                        "Activity orb layered frame submitted hwnd=%s result=%s size=%sx%s "
                        "alpha_range=%s..%s rect=%s",
                        hwnd, updated, width, height, alpha_min, alpha_max,
                        tuple(win32gui.GetWindowRect(hwnd)) if win32gui.IsWindow(hwnd) else None,
                    )
                if not updated:
                    self._log_warning_throttled(
                        "layered-update-window",
                        "Activity orb UpdateLayeredWindow returned false hwnd=%s",
                        hwnd,
                    )
                return updated
            finally:
                if previous and memory_dc:
                    gdi32.SelectObject(memory_dc, previous)
                if bitmap:
                    gdi32.DeleteObject(bitmap)
                if memory_dc:
                    gdi32.DeleteDC(memory_dc)
                user32.ReleaseDC(None, screen_dc)
        except Exception:
            self._log_exception_throttled("layered-render", "Activity orb layered-window rendering failed")
            return False

    def set_indicator(self, image, visible: bool) -> None:
        if bool(visible) != self.visible:
            self.log.info("Activity orb visibility request visible=%s previous=%s state=%s",
                          bool(visible), self.visible, self.window.state())
        if not visible:
            if self.visible:
                self.log.warning("Activity orb visibility request changed to hidden")
            self.visible = False
            self._screen_rect = None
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
            if self._use_layered is not True:
                self.log.info("Activity orb renderer selected: per-pixel layered window")
            self._use_layered = True
            needs_placement = not self.visible or self.window.state() == "withdrawn"
            self.visible = True
            if needs_placement and self._timer is None and not self._place():
                self._log_warning_throttled("initial-place", "Activity orb initial placement failed; keeping visibility retry active")
                if self._screen_rect is None:
                    self.window.withdraw()
            self._schedule_tracking()
            return

        if self._use_layered is not False:
            # UpdateLayeredWindow and the color-key API cannot be mixed without
            # resetting WS_EX_LAYERED. Switch only after the alpha path fails.
            import win32con
            import win32gui
            hwnd = self._resolve_native_hwnd()
            styles = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, styles & ~win32con.WS_EX_LAYERED)
            self.window.wm_attributes("-transparentcolor", self.TRANSPARENT)
            self._use_layered = False
            self.log.warning("Activity orb renderer switched to color-key fallback")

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
            self._log_warning_throttled("initial-place-fallback", "Activity orb initial placement failed on color-key renderer")
            if self._screen_rect is None:
                self.window.withdraw()
        self._schedule_tracking()

    def ensure_visible(self) -> None:
        """Keep the resident orb visible even when no animation frame changes."""
        if not self.visible:
            return
        try:
            if self._hide_for_fullscreen_foreground():
                return
            import win32gui
            hwnd = self._resolve_native_hwnd()
            if self.window.state() != "normal" or not win32gui.IsWindowVisible(hwnd):
                if not self._place() and self._screen_rect is not None:
                    self._restore_last_position("native overlay hidden")
        except Exception:
            self._log_exception_throttled(
                "ensure-visible", "Activity orb visibility check failed",
            )

    def _schedule_tracking(self) -> None:
        if self._timer is None:
            try:
                # Reassert TOPMOST/placement quickly after Shell or another
                # foreground window changes z-order; this stays on Tk's thread.
                self._timer = self.root.after(250, self._reposition_if_visible)
                if not self._tracking_started:
                    self._tracking_started = True
                    self.log.info("Activity orb tracking started interval_ms=250")
            except Exception:
                self._log_exception_throttled("tracking-schedule", "Activity orb tracking timer could not be scheduled")

    def _reposition_if_visible(self) -> None:
        self._timer = None
        if not self.visible:
            return
        try:
            if self._hide_for_fullscreen_foreground():
                return
            if not self._place():
                if self._screen_rect is None:
                    self._log_warning_throttled(
                        "no-prior-placement",
                        "Activity orb has no prior placement; keeping window withdrawn for retry",
                    )
                    self.window.withdraw()
                else:
                    import win32gui
                    hwnd = self._resolve_native_hwnd()
                    if self.window.state() != "normal" or not win32gui.IsWindowVisible(hwnd):
                        self._restore_last_position("anchor lookup failed or HWND hidden")
                    self._log_warning_throttled(
                        "tracking-anchor-miss",
                        "Activity orb anchor temporarily unavailable; keeping last visible position=%s",
                        self._screen_rect,
                    )
        except Exception:
            self._log_exception_throttled("tracking", "Activity orb tracking callback failed")
        finally:
            if self.visible:
                self._schedule_tracking()

    def close(self) -> None:
        self.log.info("Activity orb cleanup started visible=%s rect=%s", self.visible, self._screen_rect)
        self.visible = False
        self._remove_raw_mouse_input()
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
        self.log.info("Activity orb cleanup finished")
