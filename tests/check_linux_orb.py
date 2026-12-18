"""The GNOME panel uses one persistent, animated glass-orb app indicator."""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path("linux-gnome/src").resolve()))
from selected_text_speech.orb import render_orb_svg

idle = render_orb_svg(0, False)
assert idle == render_orb_svg(9, False)
assert "#32B8C7" in idle
assert render_orb_svg(0, True) != render_orb_svg(1, True)
assert "#25C98A" in render_orb_svg(0, True)
ET.fromstring(idle)
ET.fromstring(render_orb_svg(7, True, "#12ab34", "#abcdef"))
assert "#12ab34" in render_orb_svg(7, True, "#12ab34", "#abcdef")
print("Ubuntu panel orb: idle glass state, animated playback frames and theme colors: OK")

# The fallback SVG contract remains unchanged; validate the new native bridge.
import json
if sys.platform.startswith("linux"):
    import struct
    from selected_text_speech.orb_meter import rms_level
    from selected_text_speech.orb_bridge import snapshot
    assert rms_level(b"\0\0" * 400) == 0
    assert .56 < rms_level(struct.pack("<h", 3277) * 400) < .59
    native = snapshot({"UI_ORB_ACTIVE_COLOR":"#FF3355", "UI_ORB_TRANSITION_MS":"500"}, "idle", 0, None)
    assert native["protocol"] == 1 and native["level"] == 0
    assert native["active_color"] == "#FF3355" and native["transition_ms"] == 500
extension = Path("linux-gnome/extension/m4speech@themaltsev")
assert json.loads((extension / "metadata.json").read_text(encoding="utf-8"))["uuid"] == "m4speech@themaltsev"
assert "Clutter.Timeline" in (extension / "extension.js").read_text(encoding="utf-8")
assert "monitor-stream" in Path("linux-gnome/src/selected_text_speech/orb_meter.py").read_text(encoding="utf-8")
print("GNOME orb native bridge, audio RMS, and fallback contract: OK")

# The compatibility backend renders the exact shared glass geometry instead of
# the old SVG. Its frames animate in idle and preserve alpha on icon boundaries.
from selected_text_speech.orb_fallback import FallbackMotion, render_frame
motion = FallbackMotion()
cfg = {"UI_IDLE_COLOR":"#32B8C7", "UI_ORB_IDLE_SPEED":"250"}
first = render_frame(motion,cfg,"idle",0,0.,1.)
second = render_frame(motion,cfg,"idle",0,0.,1.2)
assert first.size == second.size == (48,48)
assert first.tobytes() != second.tobytes()
assert first.getpixel((0,0))[3] == 0
assert "render_orb_svg" not in Path("linux-gnome/src/selected_text_speech/tray.py").read_text(encoding="utf-8")
print("Linux AppIndicator: shared glass renderer and animated idle: OK")

# System audio is off by default and uses a separate stale-safe RMS source.
from windows.orb_settings import system_audio_enabled
from selected_text_speech.orb_bridge import orb_level, system_level
assert not system_audio_enabled({})
assert system_audio_enabled({"UI_ORB_SYSTEM_AUDIO": "true"})
assert orb_level({"UI_ORB_SYSTEM_AUDIO":"true"}, None) == system_level()
assert not Path("linux-gnome/src/selected_text_speech/system_audio_meter.py").read_text().count("--monitor-stream")
assert "system_audio:s.system_audio===true" in (extension / "extension.js").read_text()
assert "state.system_audio===true" in (extension / "orb.js").read_text()

assert "lastSystemAudioAt" in (extension / "orb.js").read_text()
assert "last_system_audio_at" in Path("linux-gnome/src/selected_text_speech/orb_fallback.py").read_text()
