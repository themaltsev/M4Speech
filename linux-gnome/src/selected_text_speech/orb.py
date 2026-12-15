from __future__ import annotations

import math
import re


def _color(value: str, fallback: str) -> str:
    return value if re.fullmatch(r"#[0-9a-fA-F]{6}", value or "") else fallback


def contrast_text_color(background: str) -> str:
    """Choose whichever of black/white has stronger contrast on the orb."""
    value = _color(background, "#32b8c7").lstrip("#")
    channels = [int(value[index:index + 2], 16) / 255 for index in (0, 2, 4)]
    linear = [channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
              for channel in channels]
    luminance = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    black_contrast = (luminance + 0.05) / 0.05
    white_contrast = 1.05 / (luminance + 0.05)
    return "#000000" if black_contrast >= white_contrast else "#FFFFFF"


def _mix_with_white(color: str, amount: float) -> str:
    value = _color(color, "#32b8c7").lstrip("#")
    channels = [int(value[index:index + 2], 16) for index in (0, 2, 4)]
    mixed = [round(channel + (255 - channel) * amount) for channel in channels]
    return "#" + "".join(f"{channel:02X}" for channel in mixed)


def _timer_label(seconds: int) -> tuple[str, int]:
    elapsed = max(0, seconds)
    if elapsed < 100:
        label = str(elapsed)
    elif elapsed < 3600:
        label = f"{elapsed // 60}:{elapsed % 60:02d}"
    else:
        label = f"{elapsed // 3600}:{(elapsed // 60) % 60:02d}"
    # Tray icons are commonly rendered at 24×24 from this 48×48 SVG. Use a
    # bolder, larger label so elapsed time remains legible at panel scale.
    size = 32 if len(label) <= 2 else 24 if len(label) == 3 else 18 if len(label) == 4 else 14
    return label, size


def render_orb_svg(frame: int, playing: bool, accent: str = "#25C98A",
                   idle_color: str = "#32B8C7", timer_seconds: int | None = None,
                   timer_color: str = "#FFFFFF", timer_size: int = 14) -> str:
    """Render a compact, Windows-style glass orb for the GNOME panel."""
    base_color = _color(accent, "#26d979") if playing else _color(idle_color, "#32b8c7")
    color = base_color if playing else _mix_with_white(base_color, 0.38)
    phase = (frame % 16) * math.tau / 16 if playing else 0.0
    center = 24.0
    sphere_radius = 22.0
    timer = ""
    if timer_seconds is not None:
        label, _ = _timer_label(timer_seconds)
        foreground = _color(timer_color, "#FFFFFF")
        outline = "#FFFFFF" if foreground == "#000000" else "#000000"
        size = max(6, round(max(8, min(28, timer_size)) * 48 / 44 * min(1, 2 / len(label))))
        timer = (
            f'<text x="24" y="24" text-anchor="middle" dominant-baseline="central" '
            f'font-family="Arial,sans-serif" font-size="{size}" font-weight="800" '
            f'fill="{foreground}" stroke="{outline}" stroke-opacity=".48" stroke-width="1.5" '
            f'paint-order="stroke fill">{label}</text>'
        )
    membranes: list[str] = []
    for layer in range(5):
        base_radius = 19.2 - layer * 1.55
        points: list[str] = []
        for step in range(80):
            angle = step * math.tau / 80
            wave = (
                math.sin(angle * (2 + layer % 3) + phase * (1.3 + layer * 0.07) + layer * 1.17) * 0.48
                + math.sin(angle * 3 - phase * 0.9 + layer * 1.8) * 0.30
                + math.sin(angle * 5 + phase * 0.55 + layer) * 0.22
            )
            radius = base_radius + wave * (0.25 if playing else 0.04)
            y_scale = 0.84 + layer * 0.035
            x = center + math.cos(angle) * radius
            y = center + math.sin(angle) * radius * y_scale
            points.append(f"{x:.2f},{y:.2f}")
        shade = 1.0 + (layer - 2) * 0.045
        membranes.append(
            f'<polygon points="{" ".join(points)}" fill="{color}" '
            f'fill-opacity="{0.12 + (0.12 if playing else 0.04):.2f}" '
            f'opacity="{min(1.0, shade):.2f}"/>'
        )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 48 48">'
        '<defs>'
        f'<radialGradient id="orb" cx="35%" cy="28%" r="72%">'
        '<stop offset="0" stop-color="#ffffff" stop-opacity=".72"/>'
        f'<stop offset=".38" stop-color="{color}" stop-opacity=".95"/>'
        f'<stop offset="1" stop-color="{color}" stop-opacity=".82"/>'
        '</radialGradient>'
        '</defs>'
        f'<circle cx="{center:g}" cy="{center:g}" r="{sphere_radius + 1.4:g}" '
        f'fill="{base_color}" fill-opacity=".34"/>'
        f'<circle cx="{center:g}" cy="{center:g}" r="{sphere_radius:g}" fill="url(#orb)" '
        f'stroke="#ffffff" stroke-opacity=".68" stroke-width="1.25"/>'
        f'{"".join(membranes)}'
        '<ellipse cx="17" cy="14" rx="9" ry="5" fill="#ffffff" fill-opacity=".32"/>'
        '<ellipse cx="24" cy="39" rx="12" ry="2.2" fill="#08101c" fill-opacity=".18"/>'
        f'{timer}'
        '</svg>'
    )
