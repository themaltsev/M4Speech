"""Audio-reactive notification-area speech indicator (Windows scales it for the taskbar)."""
from __future__ import annotations

import ctypes
import colorsys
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


def _noise_fade(value: float) -> float:
    return value * value * value * (value * (value * 6.0 - 15.0) + 10.0)


def _noise3d(x: float, y: float, z: float, seed: int) -> float:
    """Small deterministic gradient-noise field for seamless animated ribbons."""
    x0, y0, z0 = math.floor(x), math.floor(y), math.floor(z)
    xf, yf, zf = x - x0, y - y0, z - z0
    u, v, w = _noise_fade(xf), _noise_fade(yf), _noise_fade(zf)
    gradients = ((1, 1, 0), (-1, 1, 0), (1, -1, 0), (-1, -1, 0),
                 (1, 0, 1), (-1, 0, 1), (1, 0, -1), (-1, 0, -1),
                 (0, 1, 1), (0, -1, 1), (0, 1, -1), (0, -1, -1))

    def corner(dx: int, dy: int, dz: int) -> float:
        value = (x0 + dx) * 374761393 ^ (y0 + dy) * 668265263
        value ^= (z0 + dz) * 2147483647 ^ seed * 1274126177
        value &= 0xFFFFFFFF
        value = (value ^ (value >> 13)) * 1274126177 & 0xFFFFFFFF
        gx, gy, gz = gradients[value % len(gradients)]
        return (gx * (xf - dx) + gy * (yf - dy) + gz * (zf - dz)) * 0.70710678

    def lerp(a: float, b: float, amount: float) -> float:
        return a + (b - a) * amount

    x00 = lerp(corner(0, 0, 0), corner(1, 0, 0), u)
    x10 = lerp(corner(0, 1, 0), corner(1, 1, 0), u)
    x01 = lerp(corner(0, 0, 1), corner(1, 0, 1), u)
    x11 = lerp(corner(0, 1, 1), corner(1, 1, 1), u)
    return max(-1.0, min(1.0, lerp(lerp(x00, x10, v), lerp(x01, x11, v), w) * 1.75))


def _membrane_color(color: tuple[int, int, int], layer: int) -> tuple[int, int, int]:
    hue, saturation, value = colorsys.rgb_to_hsv(*(channel / 255.0 for channel in color))
    hue_shift = (-0.025, -0.012, 0.0, 0.018, 0.034)[layer]
    saturation_shift = (0.10, -0.05, 0.0, 0.08, -0.03)[layer]
    value_scale = (0.86, 1.03, 0.92, 1.10, 0.98)[layer]
    rgb = colorsys.hsv_to_rgb((hue + hue_shift) % 1.0,
                              max(0.2, min(1.0, saturation + saturation_shift)),
                              max(0.12, min(1.0, value * value_scale)))
    return tuple(round(channel * 255) for channel in rgb)


def indicator_icon(elapsed_seconds: int = 0, playing: bool = False, cancelled: bool = False,
                   amplitude: float = 0.0, animation_time: float = 0.0,
                  scale_level: float | None = None, accent: str | None = None,
                  idle_color: str | None = None, show_timer: bool = True) -> Image.Image:
    """Render a glassy, audio-reactive five-membrane orb inspired by M4Proxy."""
    factor = 4
    size = 48 * factor
    canvas_size = 56 * factor
    center = size / 2
    level = max(0.0, min(1.0, amplitude))
    drive = level ** 0.8
    scale_drive = level if scale_level is None else max(0.0, min(1.0, scale_level))
    color_hex = _indicator_color(playing, cancelled, accent, idle_color)
    color = tuple(int(color_hex[index:index + 2], 16) for index in (1, 3, 5))

    orb = Image.new('RGBA', (size, size))
    # Soft glow, dark glass edge, and a radial highlight keep the small orb legible.
    glow = Image.new('RGBA', (size, size))
    glow_draw = ImageDraw.Draw(glow)
    halo_radius = (18.5 + level * 2.5) * factor
    glow_draw.ellipse((center - halo_radius, center - halo_radius,
                       center + halo_radius, center + halo_radius), fill=color + (76,))
    orb.alpha_composite(glow.filter(ImageFilter.GaussianBlur(3.8 * factor)))
    draw = ImageDraw.Draw(orb)
    sphere_radius = 16.8 * factor
    draw.ellipse((center - sphere_radius, center - sphere_radius,
                  center + sphere_radius, center + sphere_radius), fill=color + (120,))
    for step in range(12, 0, -1):
        radius = sphere_radius * step / 12
        highlight = 8 if step > 8 else 16
        draw.ellipse((center - radius * 0.92, center - radius,
                      center + radius * 0.92, center + radius),
                     fill=color + (min(170, 104 + (12 - step) * highlight),))
    draw.ellipse((center - 11.5 * factor, center - 14.0 * factor,
                  center + 5.0 * factor, center + 1.0 * factor),
                 fill=(236, 255, 249, 30 + int(level * 22)))

    # Five softly tinted, independently deformed membrane bands. Sampling each
    # profile around a circle makes its shape seamless at the 0/2π join.
    membrane_specs = ((0.34, 0.23, -0.44), (0.92, -0.48, 0.32),
                      (1.84, 0.60, -0.15), (2.52, -0.32, 0.49),
                      (0.66, 0.50, -0.61))
    vertex_count = 112
    for layer in range(5):
        phase, tilt_base, roll_base = membrane_specs[layer]
        radius = 15.0 - layer * 0.52
        spatial_scale = 0.65 + layer * 0.11
        noise_time = animation_time * (0.10 + layer * 0.004) + phase * 3.1
        noise_seed = 29 + layer * 47
        intensity = (0.10 + drive * 1.45) * (0.94 + layer * 0.025)
        turn = animation_time * (0.20 + drive * 0.16) * (0.97 + layer * 0.015) + phase
        tilt = tilt_base + math.sin(animation_time * 0.43 + phase) * 0.16
        sway = math.sin(animation_time * 0.31 + phase * 1.7) * 0.12
        roll = roll_base + math.sin(animation_time * 0.23 + phase) * 0.09
        ct, st = math.cos(turn), math.sin(turn)
        ci, si = math.cos(tilt), math.sin(tilt)
        cs, ss = math.cos(sway), math.sin(sway)
        cr, sr = math.cos(roll), math.sin(roll)
        vertices = []
        for step in range(vertex_count):
            angle = step / vertex_count * math.tau
            cos_a, sin_a = math.cos(angle), math.sin(angle)
            n1 = _noise3d(cos_a * spatial_scale, sin_a * spatial_scale,
                          noise_time, noise_seed)
            n2 = _noise3d(cos_a * 1.8 + 17.3, sin_a * 1.8,
                          noise_time * 0.8 + 13.7, noise_seed + 11)
            displacement = (n1 * 0.88 + n2 * 0.12) * intensity
            x = cos_a * radius + displacement
            y = sin_a * radius * (0.77 + layer * 0.025) + n2 * intensity
            z = math.sin(angle + noise_time * 0.4 + phase) * 3.2 + n1 * intensity * 1.1
            x1, z1 = x * ci - z * si, x * si + z * ci
            y1, z2 = y * cs - z1 * ss, y * ss + z1 * cs
            x2, y2 = x1 * ct - y1 * st, x1 * st + y1 * ct
            xr, yr = x2 * cr - y2 * sr, x2 * sr + y2 * cr
            perspective = 1.0 / (1.0 - z2 / 65.0)
            vertices.append((center + xr * factor * perspective,
                             center + yr * factor * perspective, z2, n1))

        shade = _membrane_color(color, layer)
        surface = Image.new('RGBA', (size, size))
        surface_draw = ImageDraw.Draw(surface)
        base_width = (0.30 + drive * 0.16) * factor
        for step, current in enumerate(vertices):
            following = vertices[(step + 1) % vertex_count]
            previous = vertices[(step - 1) % vertex_count]
            dx, dy = following[0] - previous[0], following[1] - previous[1]
            length = max(1.0, math.hypot(dx, dy))
            nx, ny = -dy / length, dx / length
            half_width = base_width * (1.0 + current[3] * 0.18)
            p0 = (current[0] + nx * half_width, current[1] + ny * half_width)
            p1 = (following[0] + nx * half_width, following[1] + ny * half_width)
            p2 = (following[0] - nx * half_width, following[1] - ny * half_width)
            p3 = (current[0] - nx * half_width, current[1] - ny * half_width)
            is_front = (current[2] + following[2]) >= 0.0
            alpha = (34 + int(drive * 24)) if not is_front else (70 + int(drive * 82))
            surface_draw.polygon((p0, p1, p2, p3), fill=shade + (alpha,))
            if is_front and step % 2 == 0:
                shine = tuple(round(channel * 0.58 + 255 * 0.42) for channel in shade)
                surface_draw.line((p0, p1), fill=shine + (96 + int(drive * 92),),
                                  width=max(1, factor // 3))
        orb.alpha_composite(surface)

    # Two very fine front/back fibers add the signature cPush depth without
    # the sharp, over-amplified wobble of the previous sine-wave polygons.
    for ribbon in range(2):
        phase = 1.3 + ribbon * 2.4
        radius = 14.4 - ribbon * 1.55
        spatial_scale = 0.65 + ribbon * 0.38
        ribbon_time = animation_time * (0.19 + ribbon * 0.025) + phase
        vertices = []
        for step in range(128):
            angle = step / 128 * math.tau
            cos_a, sin_a = math.cos(angle), math.sin(angle)
            noise = _noise3d(cos_a * spatial_scale, sin_a * spatial_scale,
                             ribbon_time, 101 + ribbon * 61)
            detail = _noise3d(cos_a * 1.8 + 39.1, sin_a * 1.8,
                              ribbon_time * 0.8 + 13.7, 117 + ribbon * 53)
            displacement = (noise * 0.88 + detail * 0.12) * (0.20 + drive * 1.4)
            x = cos_a * radius + displacement
            y = sin_a * radius * (0.82 + ribbon * 0.05) + detail * (0.12 + drive * 0.55)
            z = math.sin(angle + ribbon_time * 0.4 + phase) * 4.0 + noise * drive * 1.4
            tilt = (0.72 if ribbon == 0 else 1.94) + math.sin(animation_time * 0.4 + phase) * 0.12
            x2, z2 = x * math.cos(tilt) - z * math.sin(tilt), x * math.sin(tilt) + z * math.cos(tilt)
            perspective = 1.0 / (1.0 - z2 / 65.0)
            vertices.append((center + x2 * factor * perspective,
                             center + y * factor * perspective, z2))
        glow_line = Image.new('RGBA', (size, size))
        glow_draw = ImageDraw.Draw(glow_line)
        line_color = _membrane_color(color, 2 + ribbon)
        for step, current in enumerate(vertices):
            following = vertices[(step + 1) % len(vertices)]
            is_front = (current[2] + following[2]) >= 0.0
            alpha = (34 + int(drive * 30)) if not is_front else (105 + int(drive * 95))
            glow_draw.line((current[0], current[1], following[0], following[1]),
                           fill=line_color + (alpha,), width=max(1, factor // 2))
        orb.alpha_composite(glow_line.filter(ImageFilter.GaussianBlur(0.55 * factor)))
        orb.alpha_composite(glow_line)

    # A luminous off-centre core completes the glass sphere.
    core = Image.new('RGBA', (size, size))
    core_draw = ImageDraw.Draw(core)
    core_radius = (3.4 + drive * 2.2) * factor
    core_draw.ellipse((center - core_radius * .54, center - core_radius * .68,
                       center + core_radius * .54, center + core_radius * .68),
                      fill=(235, 255, 248, 72 + int(level * 74)))
    orb.alpha_composite(core.filter(ImageFilter.GaussianBlur(2.2 * factor)))
    orb.alpha_composite(core)

    # Keep transparent room around the orb so its audio-driven expansion is
    # not clipped by the fixed tray image bounds. The tray window is 36px.
    canvas = Image.new('RGBA', (canvas_size, canvas_size))
    offset = (canvas_size - size) // 2
    canvas.alpha_composite(orb, (offset, offset))
    idle_breathe = 0.018 * (0.5 + 0.5 * math.sin(animation_time * 1.3)) if not playing else 0.0
    scale = min(1.32, 1.0 + scale_drive * 0.32 + idle_breathe)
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
