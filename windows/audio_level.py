"""Small RMS meter shared by the Windows tray overlay and speech workers."""
from __future__ import annotations

import array
import math
import os
from pathlib import Path


def write_pcm_level(path: Path, pcm: bytes, volume: float = 1.0) -> float:
    count = len(pcm) // 2
    if count == 0:
        level = 0.0
    else:
        samples = array.array("h")
        samples.frombytes(pcm[:count * 2])
        rms = math.sqrt(sum(sample * sample for sample in samples) / count) / 32768.0
        audible = max(0.0, rms * max(0.0, min(1.0, volume)) - 0.002)
        # Match the web analyser's gain: ordinary speech should drive the orb
        # visibly rather than changing its radius by a fraction of one pixel.
        level = max(0.0, min(1.0, audible * 10.0)) ** 0.8
    temporary = path.with_suffix(".tmp")
    temporary.write_text(f"{level:.4f}\n", encoding="ascii")
    os.replace(temporary, path)
    return level


def read_level(path: Path) -> float:
    try:
        return max(0.0, min(1.0, float(path.read_text(encoding="ascii").strip())))
    except (OSError, ValueError):
        return 0.0


def clear_level(path: Path) -> None:
    path.unlink(missing_ok=True)
    path.with_suffix(".tmp").unlink(missing_ok=True)
