"""Audio-reactive notification-area speech indicator (Windows scales it for the taskbar)."""
from __future__ import annotations

import ctypes
import math
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFilter, ImageFont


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


def _indicator_color(playing: bool, cancelled: bool, accent: str | None = None,
                     idle_color: str | None = None) -> str:
    if playing:
        candidate, fallback = accent, "#26d979"
    else:
        # Stop/cancel is not a third visual mode: the orb returns to idle.
        candidate, fallback = idle_color, "#32b8c7"
    if (isinstance(candidate, str) and len(candidate) == 7 and candidate.startswith("#")
            and all(char in "0123456789abcdefABCDEF" for char in candidate[1:])):
        return candidate
    return fallback


def indicator_svg(elapsed_seconds: int = 0, playing: bool = False, cancelled: bool = False,
                  amplitude: float = 0.0, accent: str | None = None,
                  idle_color: str | None = None, show_timer: bool = True) -> str:
    color = _indicator_color(playing, cancelled, accent, idle_color)
    label = str(max(0, elapsed_seconds)) if show_timer and not cancelled else ''
    size = 20 if len(label) <= 2 else 16 if len(label) == 3 else 12
    radius = 21.2 + max(0.0, min(1.0, amplitude)) * 4.0
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 48 48">'
            f'<circle cx="24" cy="24" r="{radius:.2f}" fill="{color}"/>'
            f'<text x="24" y="24" text-anchor="middle" dominant-baseline="central" '
            f'font-family="Arial,sans-serif" font-weight="bold" font-size="{size}" fill="#ffffff">{label}</text></svg>')


def indicator_icon(elapsed_seconds: int = 0, playing: bool = False, cancelled: bool = False,
                   amplitude: float = 0.0, animation_time: float = 0.0,
                  scale_level: float | None = None, accent: str | None = None,
                  idle_color: str | None = None, show_timer: bool = True) -> Image.Image:
    """Render a compact cPush-derived orb; adapted from M4Desing/M4Proxy 974845d."""
    factor = 4
    size = 48 * factor
    canvas_size = 56 * factor
    center = size / 2
    level = max(0.0, min(1.0, amplitude))
    drive = level ** 0.8
    scale_drive = level if scale_level is None else max(0.0, min(1.0, scale_level))
    phase = animation_time
    color_hex = _indicator_color(playing, cancelled, accent, idle_color)
    color = tuple(int(color_hex[index:index + 2], 16) for index in (1, 3, 5))

    orb = Image.new('RGBA', (size, size))
    # Soft accent halo and glossy tinted sphere, matching the cPush orb's glassy surface.
    glow = Image.new('RGBA', (size, size))
    glow_draw = ImageDraw.Draw(glow)
    halo_radius = (18.5 + level * 2.5) * factor
    glow_draw.ellipse((center - halo_radius, center - halo_radius,
                       center + halo_radius, center + halo_radius), fill=color + (92,))
    orb.alpha_composite(glow.filter(ImageFilter.GaussianBlur(3.2 * factor)))
    draw = ImageDraw.Draw(orb)
    sphere_radius = 17.2 * factor
    draw.ellipse((center - sphere_radius, center - sphere_radius,
                  center + sphere_radius, center + sphere_radius), fill=color + (185,))
    draw.ellipse((center - 13.0 * factor, center - 15.0 * factor,
                  center + 13.0 * factor, center + 13.0 * factor), fill=color + (60,))

    # Five animated membranes echo cPush's overlapping organic ribbons.
    for layer in range(5):
        base_radius = (15.7 - layer * 1.35) * factor
        offset = layer * 1.17
        points = []
        for step in range(128):
            angle = step * math.tau / 128
            wave = (math.sin(angle * (2.0 + layer % 3) + phase * (1.3 + layer * .07) + offset) * .48 +
                    math.sin(angle * 3.0 - phase * .9 + layer * 1.8) * .30 +
                    math.sin(angle * 5.0 + phase * .55 + layer) * .22)
            distortion = (0.12 + drive * 2.1) * factor
            radius = base_radius + wave * distortion
            y_scale = .82 + layer * .035
            points.append((center + math.cos(angle) * radius,
                           center + math.sin(angle) * radius * y_scale))
        hue_shift = (layer - 2) * 0.045
        shade = tuple(max(0, min(255, int(channel * (1.0 + hue_shift)))) for channel in color)
        alpha = 26 + int(drive * 72)
        ImageDraw.Draw(orb).polygon(points, fill=shade + (alpha,))

    # Two luminous moving filaments are the visible voice-reactive detail.
    for ribbon in range(2):
        points = []
        radius = (15.8 - ribbon * 3.0) * factor
        for step in range(160):
            angle = step * math.tau / 160
            wave = (math.sin(angle * 3.0 + phase * (1.7 + ribbon * .12) + ribbon) * .55 +
                    math.sin(angle * 5.0 - phase * 1.1 + ribbon * 2.0) * .45)
            displacement = (0.35 + drive * 2.6) * factor
            r = radius + wave * displacement
            half_width = (0.32 + drive * .34) * factor
            points.append((center + math.cos(angle) * (r + half_width),
                           center + math.sin(angle) * (r + half_width) * .86))
        for step in range(159, -1, -1):
            angle = step * math.tau / 160
            wave = (math.sin(angle * 3.0 + phase * (1.7 + ribbon * .12) + ribbon) * .55 +
                    math.sin(angle * 5.0 - phase * 1.1 + ribbon * 2.0) * .45)
            displacement = (0.35 + drive * 2.6) * factor
            r = radius + wave * displacement
            half_width = (0.32 + drive * .34) * factor
            points.append((center + math.cos(angle) * (r - half_width),
                           center + math.sin(angle) * (r - half_width) * .86))
        ImageDraw.Draw(orb).polygon(points, fill=color + ((112 if ribbon == 0 else 72) + int(level * 70),))

    # A bright off-centre core gives the same soft inner glow as the web orb.
    core = Image.new('RGBA', (size, size))
    core_draw = ImageDraw.Draw(core)
    core_radius = (4.0 + drive * 2.5) * factor
    core_draw.ellipse((center - core_radius * .55, center - core_radius * .70,
                       center + core_radius * .55, center + core_radius * .70),
                      fill=(236, 255, 246, 90 + int(level * 90)))
    orb.alpha_composite(core.filter(ImageFilter.GaussianBlur(2.0 * factor)))

    # Keep transparent room around the orb so its audio-driven expansion is
    # not clipped by the fixed tray image bounds. The tray window is 36px.
    canvas = Image.new('RGBA', (canvas_size, canvas_size))
    offset = (canvas_size - size) // 2
    canvas.alpha_composite(orb, (offset, offset))
    scale = min(1.55, 1.0 + scale_drive * 0.9) if playing else 1.0
    if scale > 1.001:
        scaled_size = round(canvas_size * scale)
        scaled = canvas.resize((scaled_size, scaled_size), Image.Resampling.LANCZOS)
        canvas = scaled.crop(((scaled.width - canvas_size) // 2, (scaled.height - canvas_size) // 2,
                              (scaled.width + canvas_size) // 2, (scaled.height + canvas_size) // 2))

    result = canvas.resize((56, 56), Image.Resampling.LANCZOS)
    # Drop sub-visible Lanczos residue so the overlay edges stay truly transparent.
    result.putalpha(result.getchannel('A').point(lambda value: 0 if value < 2 else value))
    # Timer only during preparation (yellow phase). When playing, hide it.
    if show_timer and not cancelled and not playing:
        label = str(max(0, elapsed_seconds))
        font_size = 20 if len(label) <= 2 else 16 if len(label) == 3 else 12
        try:
            font = ImageFont.truetype('arialbd.ttf', font_size)
        except OSError:
            font = ImageFont.truetype('DejaVuSans-Bold.ttf', font_size)
        ImageDraw.Draw(result).text((28, 28), label, font=font, anchor='mm', fill='#ffffff')
    return result


def status_icon(base: Image.Image, elapsed_seconds: int, playing: bool) -> Image.Image:
    """Compatibility for existing diagnostic render commands."""
    return indicator_icon(elapsed_seconds, playing)
