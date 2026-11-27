"""Windows notification-area badge matching M4Speech speech-state cues."""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont


def status_icon(base: Image.Image, elapsed_seconds: int, playing: bool) -> Image.Image:
    """Show a blue elapsed-time badge while preparing, green signal while speaking."""
    icon = base.convert("RGBA").copy()
    draw = ImageDraw.Draw(icon)
    scale = min(icon.size) / 64
    left, top, right, bottom = (round(value * scale) for value in (38, 40, 63, 63))
    radius = max(2, round(7 * scale))
    if playing:
        draw.ellipse((left, top, right, bottom), fill="#061226", outline="#20d987", width=max(1, round(2 * scale)))
        center_x, center_y = (left + right) // 2, (top + bottom) // 2
        bar_width = max(1, round(2 * scale))
        for offset, height in ((-round(5 * scale), round(6 * scale)), (0, round(12 * scale)), (round(5 * scale), round(8 * scale))):
            draw.rounded_rectangle((center_x + offset - bar_width // 2, center_y - height // 2,
                                    center_x + offset + bar_width // 2, center_y + height // 2),
                                   radius=max(1, round(scale)), fill="#45f59a")
    else:
        draw.rounded_rectangle((left, top, right, bottom), radius=radius,
                               fill="#061226", outline="#168fff", width=max(1, round(2 * scale)))
        label = str(elapsed_seconds % 100)
        try:
            font = ImageFont.truetype("arial.ttf", max(7, round(13 * scale)))
        except OSError:
            font = ImageFont.load_default()
        draw.text(((left + right) // 2, (top + bottom) // 2), label, fill="#ffffff",
                  font=font, anchor="mm", stroke_width=0)
    return icon
