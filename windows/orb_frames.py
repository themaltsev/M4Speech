"""Latest-frame CPU renderer; Tk/HWND presentation stays on the UI thread."""
from __future__ import annotations

import logging
import math
import threading
import time


class LatestFrameRenderer:
    def __init__(self, render):
        self.render = render
        self.condition = threading.Condition()
        self.pending = None
        self.ready = None
        self.closed = False
        self.thread = threading.Thread(target=self._loop, name="m4speech-orb-render", daemon=True)
        self.thread.start()

    def submit(self, tag, args, kwargs):
        with self.condition:
            if not self.closed:
                self.pending = (tag, args, kwargs)
                self.condition.notify()

    def take(self):
        with self.condition:
            result, self.ready = self.ready, None
            return result

    def close(self):
        with self.condition:
            self.closed = True
            self.pending = self.ready = None
            self.condition.notify_all()

    def _loop(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.closed or self.pending is not None)
                if self.closed:
                    return
                tag, args, kwargs = self.pending
                self.pending = None
            try:
                image = self.render(*args, **kwargs)
            except Exception:
                logging.getLogger("m4speech").exception("Orb frame rendering failed")
                continue
            with self.condition:
                if not self.closed:
                    self.ready = (tag, image)


def monitor_refresh_rate(hwnd):
    """Read the actual current mode of the display containing the tray."""
    try:
        import win32api
        monitor = win32api.MonitorFromWindow(hwnd, 2)
        device = win32api.GetMonitorInfo(monitor)["Device"]
        hz = int(win32api.EnumDisplaySettings(device, -1).DisplayFrequency)
        if 20 <= hz <= 1000:
            return hz
    except Exception:
        pass
    return 60


def next_frame_delay(deadline, now, hz):
    """Keep the deadline phase stable; skip missed slots rather than queueing."""
    interval = 1 / max(1, hz)
    if deadline <= now:
        deadline += (int((now - deadline) / interval) + 1) * interval
    return deadline, max(1, math.ceil((deadline - now) * 1000))
