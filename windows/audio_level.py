"""Small RMS meter shared by the Windows tray overlay and speech workers."""
from __future__ import annotations

import array
import math
import os
from pathlib import Path
import threading
import time
from collections.abc import Callable


def write_pcm_level(path: Path, pcm: bytes, volume: float = 1.0) -> float:
    count = len(pcm) // 2
    if count == 0:
        level = 0.0
    else:
        samples = array.array("h")
        samples.frombytes(pcm[:count * 2])
        rms = math.sqrt(sum(sample * sample for sample in samples) / count) / 32768.0
        audible = rms * max(0.0, min(1.0, volume))
        level = max(0.0, min(1.0, (audible - 0.018) * 7.0))
    write_level(path, level)
    return level


def write_level(path: Path, level: float) -> None:
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    temporary.write_text(f"{max(0.0, min(1.0, level)):.4f}\n", encoding="ascii")
    try:
        # Windows can refuse an atomic replacement while the UI briefly has
        # the previous sample open. Retry that transient sharing violation
        # instead of tearing down the WASAPI reader after a single collision.
        for attempt in range(8):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                if attempt == 7:
                    raise
                time.sleep(0.003)
    finally:
        temporary.unlink(missing_ok=True)


def read_level(path: Path) -> float:
    try:
        return max(0.0, min(1.0, float(path.read_text(encoding="ascii").strip())))
    except (OSError, ValueError):
        return 0.0


def clear_level(path: Path) -> None:
    # The GUI may have the sample open while a worker finishes. Windows can
    # briefly reject deletion with WinError 32; cleanup must not mask the
    # worker's real result or crash its finally/exception handlers.
    for candidate in (path, path.with_suffix(".tmp")):
        for attempt in range(8):
            try:
                candidate.unlink(missing_ok=True)
                break
            except PermissionError:
                if attempt == 7:
                    break  # A stale level is harmless; the next write replaces it.
                time.sleep(0.005)


def monitor_system_output(path: Path, playing_path: Path, stop: threading.Event,
                          on_error=None, system_audio_enabled: Callable[[], bool] | None = None) -> None:
    """Publish RMS from the default Windows render endpoint via WASAPI loopback.

    This deliberately measures the audio Windows is actually sending to its
    output device, rather than a source WAV or decoded TTS buffer.
    """
    # Reading the output device is explicitly opt-in outside speech playback.
    # No audio data is stored; only a bounded scalar RMS level is published.
    def should_capture():
        return playing_path.exists() or (
            system_audio_enabled is not None and system_audio_enabled()
        )

    while not stop.is_set():
        if not should_capture():
            clear_level(path)
            stop.wait(0.08)
            continue
        stage = "initialize"
        try:
            stage = "import audio backend"
            import numpy as np
            import soundcard as sc

            stage = "find default output"
            speaker = sc.default_speaker()
            stage = "find WASAPI loopback endpoint"
            loopback = sc.get_microphone(speaker.name, include_loopback=True)
            if not getattr(loopback, "isloopback", False):
                matches = [mic for mic in sc.all_microphones(include_loopback=True)
                           if getattr(mic, "isloopback", False)
                           and speaker.name.casefold() in mic.name.casefold()]
                if not matches:
                    raise RuntimeError("WASAPI loopback endpoint for the default speaker was not found")
                loopback = matches[0]
            channels = list(range(max(2, int(speaker.channels))))
            # 200 ms endpoint buffer, read in 100 ms chunks for responsive motion.
            stage = "open WASAPI recorder"
            with loopback.recorder(samplerate=48000, channels=channels, blocksize=9600) as recorder:
                stage = "read Windows output audio"
                while not stop.is_set() and should_capture():
                    samples = recorder.record(numframes=4800)
                    if samples is None or not samples.size:
                        write_level(path, 0.0)
                        continue
                    rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
                    level = max(0.0, min(1.0, (rms - 0.018) * 7.0))
                    write_level(path, level)
        except Exception as error:
            clear_level(path)
            if on_error is not None:
                on_error(error, stage)
            stop.wait(0.5)
    clear_level(path)
