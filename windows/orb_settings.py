"""Numeric contract for Windows Orb Studio."""
from __future__ import annotations
import math
import re
from dataclasses import dataclass

ORB_FIELDS = {
    "orb_idle_size": ("UI_ORB_IDLE_SIZE", 25, 16, 40),
    "orb_offset": ("UI_ORB_OFFSET", 44, 15, 180),
    "orb_peak_scale": ("UI_ORB_PEAK_SCALE", 150, 100, 200),
    "orb_intensity": ("UI_ORB_INTENSITY", 100, 0, 200),
    "orb_idle_speed": ("UI_ORB_IDLE_SPEED", 100, 0, 250),
    "orb_speech_speed": ("UI_ORB_SPEECH_SPEED", 100, 0, 250),
    "orb_timer_size": ("UI_ORB_TIMER_SIZE", 14, 8, 28),
    "orb_transition_ms": ("UI_ORB_TRANSITION_MS", 350, 0, 1500),
    "orb_timer_transition_ms": ("UI_ORB_TIMER_TRANSITION_MS", 350, 0, 1500),
    "orb_timer_animation_strength": ("UI_ORB_TIMER_ANIMATION_STRENGTH", 65, 0, 100),
    "orb_timer_tick_ms": ("UI_ORB_TIMER_TICK_MS", 350, 0, 900),
}
ORB_DEFAULTS = {key: str(default) for key, default, _, _ in ORB_FIELDS.values()}
ORB_DEFAULTS["UI_ORB_TIMER_COLOR"] = "#FFFFFF"
ORB_DEFAULTS["UI_ORB_SYSTEM_AUDIO"] = "false"
ORB_DEFAULTS["UI_ORB_TIMER_ANIMATION"] = "fade"
ORB_DEFAULTS["UI_ORB_TIMER_TICK_ANIMATION"] = "slide"
# Empty means inherit the existing interface accent on older installations.
ORB_DEFAULTS["UI_ORB_ACTIVE_COLOR"] = ""


def system_audio_enabled(config):
    """Explicit opt-in; the default monitors only M4Speech playback."""
    return str(config.get("UI_ORB_SYSTEM_AUDIO", "false")).strip().lower() == "true"


def active_color(config):
    for value in (config.get("UI_ORB_ACTIVE_COLOR"), config.get("UI_ACCENT")):
        if isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
            return value.upper()
    return "#25C98A"


def timer_color(value):
    return value.upper() if isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value) else "#FFFFFF"

def _bounded(value, default, low, high):
    try:
        number = float(value)
        if math.isfinite(number):
            return round(max(low, min(high, number)))
    except (TypeError, ValueError, OverflowError):
        pass
    return default

def normalize_orb_values(values):
    result = {key: str(_bounded(values[field], default, low, high))
              for field, (key, default, low, high) in ORB_FIELDS.items() if field in values}
    if "orb_system_audio" in values:
        result["UI_ORB_SYSTEM_AUDIO"] = str(values["orb_system_audio"] is True).lower()
    if "orb_timer_animation" in values:
        mode = str(values["orb_timer_animation"])
        result["UI_ORB_TIMER_ANIMATION"] = mode if mode in {"fade", "zoom", "slide", "pulse", "none"} else "fade"
    if "orb_timer_tick_animation" in values:
        mode = str(values["orb_timer_tick_animation"])
        result["UI_ORB_TIMER_TICK_ANIMATION"] = mode if mode in {"fade", "zoom", "slide", "pulse", "none"} else "slide"
    if "orb_timer_color" in values:
        result["UI_ORB_TIMER_COLOR"] = timer_color(values["orb_timer_color"])
    if "orb_active_color" in values:
        result["UI_ORB_ACTIVE_COLOR"] = active_color({"UI_ORB_ACTIVE_COLOR": values["orb_active_color"], "UI_ACCENT": values.get("accent")})
    return result

@dataclass(frozen=True)
class OrbSettings:
    idle_size: int = 25
    offset: int = 44
    peak_scale: int = 150
    intensity: int = 100
    idle_speed: int = 100
    speech_speed: int = 100
    timer_size: int = 14
    transition_ms: int = 350
    timer_transition_ms: int = 350
    timer_animation_strength: int = 65
    timer_tick_ms: int = 350
    timer_color: str = "#FFFFFF"
    timer_animation: str = "fade"
    timer_tick_animation: str = "slide"

    @classmethod
    def from_config(cls, config):
        return cls(*(_bounded(config.get(key, config.get("UI_ORB_SPEED") if key in {"UI_ORB_IDLE_SPEED", "UI_ORB_SPEECH_SPEED"} else None), default, low, high)
                     for key, default, low, high in ORB_FIELDS.values()),
                   timer_color=timer_color(config.get("UI_ORB_TIMER_COLOR")),
                   timer_animation=config.get("UI_ORB_TIMER_ANIMATION") if config.get("UI_ORB_TIMER_ANIMATION") in {"fade", "zoom", "slide", "pulse", "none"} else "fade",
                   timer_tick_animation=config.get("UI_ORB_TIMER_TICK_ANIMATION") if config.get("UI_ORB_TIMER_TICK_ANIMATION") in {"fade", "zoom", "slide", "pulse", "none"} else "slide")

    @property
    def frame_view(self):
        return math.ceil(68 * max(1.0, self.peak_scale / 150)
                         + max(0, self.intensity - 100) * .10)

    @property
    def window_size(self):
        return math.ceil(self.idle_size * self.frame_view / 36)

    def scale(self, amplitude):
        level = max(0.0, min(1.0, amplitude))
        return 1 + (self.peak_scale / 100 - 1) * level ** .8

def orb_position(anchor, size, offset, bounds):
    left, top, right, bottom, horizontal, *extra = anchor
    # Across the bar, center on Shell_TrayWnd, not TrayNotifyWnd.
    bar = extra[1] if len(extra) > 1 else (left, top, right, bottom)
    if horizontal:
        x = left - offset - size // 2
        y = (bar[1] + bar[3] - size) // 2
    else:
        x = (bar[0] + bar[2] - size) // 2
        y = top - offset - size // 2
    # Clip only along the taskbar axis. Transparent margins can extend
    # past the screen edge without moving the visual center of the orb.
    if bounds is not None:
        bx, by, br, bb = bounds
        if horizontal:
            x = max(bx, min(x, br - size))
        else:
            y = max(by, min(y, bb - size))
    return x, y
