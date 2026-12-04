"""Short non-blocking Windows cues for speech start and cancellation."""
from __future__ import annotations

import logging
import sys
from pathlib import Path


def play(name: str) -> None:
    """Play one of the bundled WAV cues without blocking the UI or hotkey thread."""
    if name not in {"speech-start", "speech-cancel"}:
        return
    logging.getLogger("m4speech").info("Playback cue requested: %s", name)
    bundle = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    path = bundle / "resources" / "sounds" / f"{name}.wav"
    try:
        import winsound

        winsound.PlaySound(
            str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT
        )
    except (OSError, RuntimeError) as exc:
        logging.getLogger("m4speech").warning("Could not play %s cue (%s)", name, type(exc).__name__)
