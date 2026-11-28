"""48px notification-area speech indicator (Windows scales it for the taskbar)."""
from __future__ import annotations

import ctypes
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFont


@lru_cache(maxsize=1)
def accent_color() -> str:
    try:
        color = ctypes.c_uint()
        # Win32 BOOL is a 32-bit integer (not C's one-byte bool).
        opaque = ctypes.c_int()
        result = ctypes.windll.dwmapi.DwmGetColorizationColor(ctypes.byref(color), ctypes.byref(opaque))
        if result == 0:
            value = color.value
            return f"#{(value >> 16) & 0xff:02x}{(value >> 8) & 0xff:02x}{value & 0xff:02x}"
    except (AttributeError, OSError):
        pass
    return "#0078d7"


def _indicator_color(playing: bool, cancelled: bool) -> str:
    if playing:
        return "#26d979"
    if cancelled:
        return "#ffd43b"
    return accent_color()


def indicator_svg(elapsed_seconds: int = 0, playing: bool = False, cancelled: bool = False, amplitude: float = 0.0) -> str:
    color = _indicator_color(playing, cancelled)
    label = '' if cancelled else str(max(0, elapsed_seconds))
    size = 28 if len(label) <= 2 else 22 if len(label) == 3 else 16
    radius = 21.2 + max(0.0, min(1.0, amplitude)) * 1.3
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 48 48">'
            f'<circle cx="24" cy="24" r="{radius:.2f}" fill="{color}"/>'
            f'<text x="24" y="24" text-anchor="middle" dominant-baseline="central" '
            f'font-family="Arial,sans-serif" font-weight="bold" font-size="{size}" fill="#ffffff">{label}</text></svg>')


def indicator_icon(elapsed_seconds: int = 0, playing: bool = False, cancelled: bool = False, amplitude: float = 0.0) -> Image.Image:
    # Pillow renders the same simple SVG geometry without adding an SVG runtime.
    factor = 4
    image = Image.new('RGBA', (48 * factor, 48 * factor))
    draw = ImageDraw.Draw(image)
    color = _indicator_color(playing, cancelled)
    radius = (21.2 + max(0.0, min(1.0, amplitude)) * 1.3) * factor
    draw.ellipse((24 * factor - radius, 24 * factor - radius,
                  24 * factor + radius, 24 * factor + radius), fill=color)
    if not cancelled:
        label = str(max(0, elapsed_seconds))
        size = 28 if len(label) <= 2 else 22 if len(label) == 3 else 16
        try:
            font = ImageFont.truetype('arialbd.ttf', size * factor)
        except OSError:
            font = ImageFont.truetype('DejaVuSans-Bold.ttf', size * factor)
        draw.text((24 * factor, 24 * factor), label, font=font, anchor='mm', fill='#ffffff')
    return image.resize((48, 48), Image.Resampling.LANCZOS)


def status_icon(base: Image.Image, elapsed_seconds: int, playing: bool) -> Image.Image:
    """Compatibility for existing diagnostic render commands."""
    return indicator_icon(elapsed_seconds, playing)
