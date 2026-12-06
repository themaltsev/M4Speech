"""Short non-blocking Windows cues for speech start and cancellation."""
from __future__ import annotations

import logging
import math
import os
import sys
import threading
import wave
from array import array
from pathlib import Path

_cache_lock = threading.Lock()


def _scaled_path(path: Path, name: str, percent: int) -> Path:
    cache = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "M4SPEECH" / "cache" / "cues"
    scaled = cache / f"{name}-{percent}.wav"
    with _cache_lock:
        if scaled.is_file():
            return scaled
        cache.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "rb") as source:
            params = source.getparams()
            frames = source.readframes(params.nframes)
        if params.sampwidth != 2:
            return path
        samples = array("h")
        samples.frombytes(frames)
        gain = percent / 100
        for index, value in enumerate(samples):
            samples[index] = max(-32768, min(32767, round(value * gain)))
        with wave.open(str(scaled), "wb") as target:
            target.setparams(params)
            target.writeframes(samples.tobytes())
    return scaled


def play(name: str, volume: float = 1.0) -> None:
    """Play one of the bundled WAV cues without blocking the UI or hotkey thread."""
    if name not in {"speech-start", "speech-cancel"}:
        return
    try:
        level = float(volume)
        if not math.isfinite(level):
            level = 1.0
    except (TypeError, ValueError):
        level = 1.0
    percent = round(max(0, min(1, level)) * 100)
    if percent == 0:
        return
    logging.getLogger("m4speech").info("Playback cue requested: %s", name)
    bundle = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    path = bundle / "resources" / "sounds" / f"{name}.wav"
    try:
        import winsound

        if percent < 100:
            path = _scaled_path(path, name, percent)
        winsound.PlaySound(
            str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT
        )
    except (OSError, RuntimeError, ValueError, wave.Error) as exc:
        logging.getLogger("m4speech").warning("Could not play %s cue (%s)", name, type(exc).__name__)
