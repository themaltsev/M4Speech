"""Interruptible, time-based easing for the orb's visual state."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Transition:
    start: float = 0.0
    target: float = 0.0
    started: float = 0.0
    duration: float = 0.0

    def value(self, now: float) -> float:
        if self.duration <= 0:
            return self.target
        t = max(0.0, min(1.0, (now - self.started) / self.duration))
        eased = t * t * (3 - 2 * t)
        return self.start + (self.target - self.start) * eased

    def update(self, target: float, now: float, duration_ms: int) -> float:
        current = self.value(now)
        duration = max(0.0, duration_ms / 1000)
        if duration == 0:
            self.start = self.target = target
            self.started = now
            self.duration = 0.0
            return target
        if target != self.target or (duration != self.duration and current != self.target):
            self.start = current
            self.target = target
            self.started = now
            self.duration = duration
        return self.value(now)
