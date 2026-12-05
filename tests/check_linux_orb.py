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
