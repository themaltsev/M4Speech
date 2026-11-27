"""48px notification-area speech indicator (Windows scales it for the taskbar)."""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont


def indicator_svg(elapsed_seconds: int = 0, playing: bool = False, cancelled: bool = False) -> str:
    color = '#26d979' if playing else '#ffd43b'
    label = '' if cancelled else str(max(0, elapsed_seconds))
    size = 28 if len(label) <= 2 else 22 if len(label) == 3 else 16
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 48 48">'
            f'<circle cx="24" cy="24" r="23" fill="{color}"/>'
            f'<text x="24" y="24" text-anchor="middle" dominant-baseline="central" '
            f'font-family="Arial,sans-serif" font-weight="bold" font-size="{size}" fill="#132017">{label}</text></svg>')


def indicator_icon(elapsed_seconds: int = 0, playing: bool = False, cancelled: bool = False) -> Image.Image:
    # Pillow renders the same simple SVG geometry without adding an SVG runtime.
    factor = 4
    image = Image.new('RGBA', (48 * factor, 48 * factor))
    draw = ImageDraw.Draw(image)
    color = '#26d979' if playing else '#ffd43b'
    draw.ellipse((factor, factor, 47 * factor, 47 * factor), fill=color)
    if not cancelled:
        label = str(max(0, elapsed_seconds))
        size = 28 if len(label) <= 2 else 22 if len(label) == 3 else 16
        try:
            font = ImageFont.truetype('arialbd.ttf', size * factor)
        except OSError:
            font = ImageFont.truetype('DejaVuSans-Bold.ttf', size * factor)
        draw.text((24 * factor, 24 * factor), label, font=font, anchor='mm', fill='#132017')
    return image.resize((48, 48), Image.Resampling.LANCZOS)


def status_icon(base: Image.Image, elapsed_seconds: int, playing: bool) -> Image.Image:
    """Compatibility for existing diagnostic render commands."""
    return indicator_icon(elapsed_seconds, playing)
