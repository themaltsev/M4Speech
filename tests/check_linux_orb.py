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
