"""Deterministic per-second timer preview shared by Windows and Linux.

The settings UI owns the demo clock, so closing/reopening a preview or changing
an effect never accidentally keeps an older backend timer session alive.
"""
from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class PreviewTick:
    seconds: int
    previous: int | None
    progress: float


def preview_tick(elapsed_ms: object, animation_ms: object) -> PreviewTick:
    """Match the real timer's integer seconds and each tick's animation.

    Progress is measured from the actual second boundary rather than the
    arrival of an IPC request; slow rendering cannot extend or restart a tick.
    """
    try:
        elapsed = float(elapsed_ms)
        if not math.isfinite(elapsed):
            elapsed = 0.0
    except (ValueError, TypeError, OverflowError):
        elapsed = 0.0
    try:
        duration = float(animation_ms)
        if not math.isfinite(duration):
            duration = 0.0
    except (ValueError, TypeError, OverflowError):
        duration = 0.0

    elapsed = max(0.0, min(elapsed, 86400_000.0))
    duration = max(0.0, duration)
    seconds = int(elapsed // 1000)
    previous = seconds - 1 if seconds > 0 and duration > 0 else None
    fraction = elapsed - seconds * 1000
    progress = min(1.0, fraction / duration) if previous is not None else 1.0
    return PreviewTick(seconds, previous, progress)
