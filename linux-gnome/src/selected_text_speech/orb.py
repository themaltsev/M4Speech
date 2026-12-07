from __future__ import annotations

import math
import re


def _color(value: str, fallback: str) -> str:
    return value if re.fullmatch(r"#[0-9a-fA-F]{6}", value or "") else fallback


def render_orb_svg(frame: int, playing: bool, accent: str = "#25C98A",
                   idle_color: str = "#32B8C7") -> str:
    """Render a compact, Windows-style glass orb for the GNOME panel."""
    color = _color(accent, "#26d979") if playing else _color(idle_color, "#32b8c7")
    phase = (frame % 16) * math.tau / 16 if playing else 0.0
    center = 24.0
    sphere_radius = 22.0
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
        f'fill="{color}" fill-opacity=".28"/>'
        f'<circle cx="{center:g}" cy="{center:g}" r="{sphere_radius:g}" fill="url(#orb)"/>'
        f'{"".join(membranes)}'
        '<ellipse cx="17" cy="14" rx="9" ry="5" fill="#ffffff" fill-opacity=".32"/>'
        '<ellipse cx="24" cy="39" rx="12" ry="2.2" fill="#08101c" fill-opacity=".18"/>'
        '</svg>'
    )
