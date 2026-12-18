"""Optional system-output RMS meter for the Linux GNOME orb.

Captures ONLY the default sink's *.monitor source when explicitly enabled.
It never accesses input microphones, keeps no PCM recordings, and publishes
only a short-lived scalar RMS level to a private local state file.
"""
from __future__ import annotations

import json
import select
import subprocess
import threading
import time

from .orb_meter import rms_level, _pactl
from .runtime import state_dir


def default_output_monitor():
    sink_name = subprocess.check_output(
        ["pactl", "get-default-sink"], text=True, timeout=2,
        stderr=subprocess.DEVNULL).strip()
    sinks = _pactl("sinks")
    for sink in sinks:
        if sink.get("name") == sink_name:
            monitor = sink.get("monitor_source") or f"{sink_name}.monitor"
            if not isinstance(monitor, str) or not monitor.endswith(".monitor"):
                raise RuntimeError("Invalid output monitor")
            return monitor
    raise RuntimeError("Default PulseAudio/PipeWire sink was not found")


def start_system_audio_meter(enabled, stop):
    """Start a lazy daemon. Changes to enabled() take effect without restart."""
    from .orb_bridge import atomic
    target = state_dir() / "system-audio-level.json"

    def run():
        last_error_at = 0.0
        while not stop.is_set():
            if not enabled():
                target.unlink(missing_ok=True)
                stop.wait(.15)
                continue

            recorder = None
            pending = bytearray()
            try:
                monitor = default_output_monitor()
                recorder = subprocess.Popen(
                    ["parec", f"--device={monitor}", "--raw", "--format=s16le",
                     "--rate=16000", "--channels=1", "--latency-msec=50"],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
                assert recorder.stdout is not None
                last_sink_check = time.monotonic()
                while not stop.is_set() and enabled() and recorder.poll() is None:
                    if time.monotonic() - last_sink_check > 5:
                        # Follow the user's default speaker when it changes.
                        if default_output_monitor() != monitor:
                            break
                        last_sink_check = time.monotonic()
                    if not select.select([recorder.stdout], [], [], .15)[0]:
                        continue
                    chunk = os.read(recorder.stdout.fileno(), 1600)
                    if not chunk:
                        break
                    pending.extend(chunk)
                    # 50ms measurement frames, no persistent audio buffering.
                    while len(pending) >= 1600:
                        level = rms_level(pending[:1600])
                        del pending[:1600]
                        atomic(target, json.dumps({"at":time.monotonic(),
                                                   "level":round(level,4)}))
            except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
                if time.monotonic() - last_error_at > 30:
                    last_error_at = time.monotonic()
                    print(f"M4Speech system output meter: {type(exc).__name__}: {exc}",
                          file=__import__("sys").stderr, flush=True)
            finally:
                target.unlink(missing_ok=True)
                if recorder is not None:
                    if recorder.poll() is None:
                        recorder.terminate()
                    try:
                        recorder.wait(timeout=.5)
                    except subprocess.TimeoutExpired:
                        recorder.kill()
                        recorder.wait()
                    if recorder.stdout:
                        recorder.stdout.close()
            stop.wait(.5)

        target.unlink(missing_ok=True)

    thread = threading.Thread(target=run, name="m4speech-system-audio-meter", daemon=True)
    thread.start()
    return thread
