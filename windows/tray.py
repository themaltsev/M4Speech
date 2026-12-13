"""Audio-reactive notification-area speech indicator (Windows scales it for the taskbar)."""
from __future__ import annotations

import ctypes
import colorsys
import math
from functools import lru_cache
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont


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
                  idle_color: str | None = None, show_timer: bool = True,
                  ribbon_angles: tuple[float, ...] | list[float] | None = None) -> Image.Image:
    """Render a glassy, audio-reactive five-membrane orb inspired by M4Proxy."""
    factor = 3
    size = 48 * factor
    canvas_size = 56 * factor
    center = size / 2
    level = max(0.0, min(1.0, amplitude))
    drive = level ** 0.8
    scale_drive = level if scale_level is None else max(0.0, min(1.0, scale_level))
    color_hex = _indicator_color(playing, cancelled, accent, idle_color)
    color = tuple(int(color_hex[index:index + 2], 16) for index in (1, 3, 5))

    orb = Image.new('RGBA', (size, size))
    sphere_radius = 17.2 * factor
    sphere_mask = Image.new('L', (size, size))
    mask_draw = ImageDraw.Draw(sphere_mask)
    mask_draw.ellipse((center - sphere_radius, center - sphere_radius,
                       center + sphere_radius, center + sphere_radius), fill=255)

    # cPush-style glass body: a tinted radial surface, broad reflected light,
    # and a soft breathing core. Avoid a hard center spot at taskbar scale.
    glow = Image.new('RGBA', (size, size))
    glow_draw = ImageDraw.Draw(glow)
    halo_radius = (19.5 + level * 2.5) * factor
    glow_draw.ellipse((center - halo_radius, center - halo_radius,
                       center + halo_radius, center + halo_radius), fill=color + (92,))
    orb.alpha_composite(glow.filter(ImageFilter.GaussianBlur(3.8 * factor)))

    draw = ImageDraw.Draw(orb)
    draw.ellipse((center - sphere_radius, center - sphere_radius,
                  center + sphere_radius, center + sphere_radius), fill=color + (224,))
    # Layered translucent highlights create a smooth radial falloff after downsampling.
    for step in range(30, 0, -1):
        radius = sphere_radius * step / 30
        amount = max(0, 30 - step) / 30
        highlight_color = tuple(round(channel + (255 - channel) * amount * 0.42)
                                for channel in color)
        offset_x, offset_y = -2.0 * factor * amount, -3.0 * factor * amount
        draw.ellipse((center - radius * 0.94 + offset_x, center - radius + offset_y,
                      center + radius * 0.94 + offset_x, center + radius + offset_y),
                     fill=highlight_color + (round(18 + amount * 30),))

    # Wide blurred reflections (not a dot) move with the cPush breathing phase.
    core = Image.new('RGBA', (size, size))
    core_draw = ImageDraw.Draw(core)
    reflection_phase = math.sin(animation_time * 1.1)
    core_draw.ellipse((center - 9 * factor + reflection_phase * factor,
                       center - 9 * factor, center + 3 * factor + reflection_phase * factor,
                       center + 4 * factor), fill=(218, 255, 249, 42 + int(level * 18)))
    core_draw.ellipse((center - 2 * factor, center - 2 * factor,
                       center + 8 * factor, center + 8 * factor),
                      fill=tuple(round(channel * .68 + 255 * .32) for channel in color) + (26,))
    core = core.filter(ImageFilter.GaussianBlur(3.6 * factor))
    core.putalpha(ImageChops.multiply(core.getchannel('A'), sphere_mask))
    orb.alpha_composite(core)
    orb.putalpha(ImageChops.multiply(orb.getchannel('A'), sphere_mask))

    # Port of M4Proxy cPush's five animated, bent membrane surfaces. The
    # taskbar uses a raster overlay rather than SVG, but keeps the same
    # cylindrical bend, 3-D projection, orbiting angle and membrane palette.
    curvature_base = (0.35, 0.8, 1.1, 0.55, 0.95)
    tilt_base = (0.25, 0.9, 1.9, 2.6, 0.55)
    sway_base = (-0.5, 0.65, -0.85, 0.3, 0.9)
    roll_base = (-0.65, 0.8, -0.3, 1.2, -1.05)
    angle_offsets = (0.54, 2.15, 4.12, 5.38, 1.72)
    for layer in range(5):
        phase = layer * 1.37
        # Match cPush's independently integrated ribbon angles (degrees/sec),
        # falling back to an equivalent deterministic idle animation for
        # callers that don't supply a live audio-driven angle.
        turn = (math.radians(ribbon_angles[layer]) if ribbon_angles and layer < len(ribbon_angles)
                else angle_offsets[layer] + animation_time * (0.17 + drive * 0.12))
        tilt = tilt_base[layer] + math.sin(animation_time * 0.43 + phase) * 0.22
        sway = sway_base[layer] + math.sin(animation_time * 0.31 + phase) * 0.20
        roll = roll_base[layer] + math.sin(animation_time * 0.23 + phase) * 0.12
        curvature = curvature_base[layer] + math.sin(animation_time * (0.38 + layer * 0.06) + phase) * 0.22
        radius = 12.5 + layer * 0.35
        ct, st = math.cos(turn), math.sin(turn)
        ci, si = math.cos(tilt), math.sin(tilt)
        cs, ss = math.cos(sway), math.sin(sway)
        cr, sr = math.cos(roll), math.sin(roll)
        shade = _membrane_color(color, layer)
        surface = Image.new('RGBA', (size, size))
        surface_draw = ImageDraw.Draw(surface)
        def project(x: float, y: float) -> tuple[float, float, float]:
            bent_x = math.sin(curvature * x) / curvature
            z = (1.0 - math.cos(curvature * x)) / curvature - curvature / 6.0
            rx, ry = bent_x * ct - y * st, bent_x * st + y * ct
            ty, tz = ry * ci - z * si, ry * si + z * ci
            tx, depth = rx * cs + tz * ss, -rx * ss + tz * cs
            perspective = 1.0 / (1.0 - depth * 0.18)
            px = (tx * cr - ty * sr) * radius * perspective
            py = (tx * sr + ty * cr) * radius * perspective
            return center + px * factor, center + py * factor, depth

        # Match cPush's 32 bands by 24 samples after
        # supersampled 56px taskbar icon is downscaled, at a low repaint cost.
        for strip in range(32):
            y0, y1 = -1.0 + strip / 16.0, -1.0 + (strip + 1) / 16.0
            points: list[tuple[float, float]] = []
            depth_total = 0.0
            for y, direction in ((y0, 1.0), (y1, -1.0)):
                half_width = math.sqrt(max(0.0, 1.0 - y * y))
                for step in range(25):
                    x = half_width * (-1.0 + step / 12.0) * direction
                    px, py, depth = project(x, y)
                    points.append((px, py))
                    depth_total += depth
            depth = depth_total / len(points)
            midpoint_x = sum(point[0] for point in points) / len(points)
            midpoint_y = sum(point[1] for point in points) / len(points)
            light_distance = math.hypot(midpoint_x - (center - 5 * factor),
                                        midpoint_y - (center - 6 * factor)) / (24 * factor)
            reflected = math.exp(-light_distance * light_distance * 1.7)
            shade_scale = max(0.62, min(1.42, 0.88 + depth * 0.026 + (0.16 - abs(y0)) * 0.12))
            lit = tuple(max(0, min(255, round(
                channel * shade_scale + (255 - channel) * min(0.82, reflected * (0.42 + max(0, depth) * 0.22))
            ))) for channel in shade)
            alpha = int((106 + drive * 66) * (0.68 + (layer % 2) * 0.12))
            surface_draw.polygon(points, fill=lit + (alpha,))
        edge = [project(math.cos(step / 128 * math.tau), math.sin(step / 128 * math.tau))
                for step in range(128)]
        edge_points = [(point[0], point[1]) for point in edge]
        edge_alpha = 27 + int(drive * 34)
        surface_draw.line(edge_points + [edge_points[0]], fill=shade + (edge_alpha + 24,),
                          width=max(1, factor // 3), joint='curve')
        # CSS mix-blend-mode:screen from cPush, constrained to the glass sphere.
        surface_mask = ImageChops.multiply(surface.getchannel('A'), sphere_mask)
        surface_mask = surface_mask.point(lambda value: min(220, round(value * 0.82)))
        base_rgb = orb.convert('RGB')
        screened = ImageChops.screen(base_rgb, surface.convert('RGB'))
        mixed = Image.composite(screened, base_rgb, surface_mask)
        mixed_rgba = mixed.convert('RGBA')
        mixed_rgba.putalpha(orb.getchannel('A'))
        orb = mixed_rgba

    # Two very fine front/back fibers add the signature cPush depth without
    # the sharp, over-amplified wobble of the previous sine-wave polygons.
    for ribbon in range(2):
        phase = 1.3 + ribbon * 2.4
        radius = 18.1 - ribbon * 1.55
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
            intensity = (0.12 + drive * 2.1) * (1 + ribbon * 0.08)
            displacement = (noise * 0.88 + detail * 0.12) * intensity
            x = cos_a * radius + displacement
            y = sin_a * radius * (0.84 + ribbon * 0.05) + detail * intensity
            z = math.sin(angle + ribbon_time * 0.4 + phase) * 4.0 + noise * intensity * 1.5
            perspective = 1.0 / (1.0 - z / 65.0)
            vertices.append((center + x * factor * perspective,
                             center + y * factor * perspective, z))
        glow_line = Image.new('RGBA', (size, size))
        glow_draw = ImageDraw.Draw(glow_line)
        line_color = _membrane_color(color, 2 + ribbon)
        for step, current in enumerate(vertices):
            following = vertices[(step + 1) % len(vertices)]
            is_front = (current[2] + following[2]) >= 0.0
            alpha = (62 + int(drive * 48)) if not is_front else (150 + int(drive * 90))
            glow_draw.line((current[0], current[1], following[0], following[1]),
                           fill=line_color + (alpha,), width=max(2, factor))
        orb.alpha_composite(glow_line.filter(ImageFilter.GaussianBlur(0.55 * factor)))
        orb.alpha_composite(glow_line)

    # The taskbar raster is much smaller than cPush's DOM orb. Preserve its
    # signature flowing membranes as tapered, voice-driven ribbons instead of
    # letting their translucent sheet edges disappear during the 56px downscale.
    for layer in range(5):
        angle_degrees = (ribbon_angles[layer] if ribbon_angles and layer < len(ribbon_angles)
                         else math.degrees(animation_time * (0.17 + drive * 0.12) + layer * 1.37))
        turn = math.radians(angle_degrees)
        ct, st = math.cos(turn), math.sin(turn)
        phase = layer * 1.37 + animation_time * (0.22 + layer * 0.015)
        shade = _membrane_color(color, layer)
        highlight = tuple(round(channel * .48 + 255 * .52) for channel in shade)
        ribbon_layer = Image.new('RGBA', (size, size))
        ribbon_draw = ImageDraw.Draw(ribbon_layer)
        prior = None
        for step in range(97):
            t = -0.96 + step * 1.92 / 96
            edge = math.sqrt(max(0.0, 1.0 - t * t))
            wave = (math.sin(t * 2.55 + phase) * 0.26
                    + math.sin(t * 4.1 - phase * 0.62) * 0.08)
            x = t * 0.98
            y = (wave + (layer - 2) * 0.095) * edge
            x, y = x * ct - y * st, x * st + y * ct
            perspective = 1.0 / max(0.5, 1.0 - math.sqrt(max(0.0, 1.0 - t * t - y * y)) * 0.11)
            point = (center + x * sphere_radius * perspective,
                     center + y * sphere_radius * perspective)
            if prior is not None:
                taper = max(0.22, edge)
                width = max(2, round(factor * (2.0 + level * 0.58) * taper))
                opacity = round((104 + drive * 70) * (0.72 + (layer % 3) * 0.08) * taper)
                ribbon_draw.line((prior, point), fill=shade + (opacity,), width=width)
                ribbon_draw.line((prior, point), fill=highlight + (min(220, opacity + 34),),
                                 width=max(1, round(width * 0.34)))
            prior = point
        ribbon_layer.putalpha(ImageChops.multiply(ribbon_layer.getchannel('A'), sphere_mask))
        orb.alpha_composite(ribbon_layer.filter(ImageFilter.GaussianBlur(0.9 * factor)))
        orb.alpha_composite(ribbon_layer)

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
