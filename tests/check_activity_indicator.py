"""State transitions without requiring a real Windows taskbar."""
import ast
import logging
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

source = ast.parse(Path('windows/app.py').read_text(encoding='utf-8'))
cls = next(n for n in source.body if isinstance(n, ast.ClassDef) and n.name == 'Runtime')
methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in {'_update_activity', '_flash_cancel'}]
ns = {'time': time, 'logging': logging}
exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ClassDef(name='Runtime', bases=[], keywords=[], body=methods, decorator_list=[])], type_ignores=[])), 'state', 'exec'), ns)
with TemporaryDirectory() as d:
    playing = Path(d) / 'playing'
    started = Path(d) / 'started'
    state = ns['Runtime']()
    state.activity_ready = Mock(is_set=lambda: True)
    state.speech = SimpleNamespace(active_pid=lambda: None, PLAYING=playing, STARTED=started)
    state.selection_pending = False
    state.selection_started_at = 0
    state.hotkey_pressed_at = 0
    state.cancel_flash_until = 0
    state.frozen_elapsed = None
    state.activity_was_playing = False
    state.activity_finished_until = 0
    state.activity_finished_elapsed = 0
    state.activity_key = None
    state.config = {"UI_ACCENT": "#25C98A", "UI_IDLE_COLOR": "#ffd43b"}
    state.icon = SimpleNamespace()
    state.activity_overlay = SimpleNamespace(set_indicator=Mock(), ensure_visible=Mock())
    with patch('windows.tray.indicator_icon', return_value=object()):
        state._update_activity()
        assert state.activity_overlay.set_indicator.call_args.args[1]  # Idle orb stays visible.
        state.selection_pending = True
        state.selection_started_at = time.time() - 3
        state._update_activity()
        assert state.activity_overlay.set_indicator.call_args.args[1] and state.activity_key[4] == 3
        playing.write_text(str(state.selection_started_at + 2))
        state.speech.active_pid = lambda: 123
        state.selection_pending = False
        state._update_activity()
        assert state.frozen_elapsed == 2 and state.activity_key[2]
        state.selection_started_at -= 10
        state._update_activity()
        assert state.frozen_elapsed == 2
        playing.unlink()
        state._update_activity()
        assert state.activity_overlay.set_indicator.call_args.args[1]  # Keep the final timer for one second.
        assert state.activity_finished_elapsed == 2
        state.activity_finished_until = time.monotonic() - 1
        state.speech.active_pid = lambda: None
        state._update_activity()
        assert state.activity_overlay.set_indicator.call_args.args[1]
        state._flash_cancel()
        assert state.activity_key[1] and state.activity_overlay.set_indicator.call_args.args[1]
        state.cancel_flash_until = time.monotonic() - 1
        state._update_activity()
        assert state.activity_overlay.set_indicator.call_args.args[1]
print('Activity indicator: prepare timer, frozen playback, cancel flash, persistent idle orb: OK')

overlay_source = ast.parse(Path('windows/tray_overlay.py').read_text(encoding='utf-8'))
overlay_cls = next(n for n in overlay_source.body if isinstance(n, ast.ClassDef)
                   and n.name == 'TrayActivityOverlay')
visible_method = next(n for n in overlay_cls.body if isinstance(n, ast.FunctionDef)
                      and n.name == '_rect_visible_on_screen')
overlay_module = ast.Module(body=[ast.ClassDef(
    name='TrayActivityOverlay', bases=[], keywords=[], body=[visible_method], decorator_list=[]
)], type_ignores=[])
overlay_ns = {}
exec(compile(ast.fix_missing_locations(overlay_module), 'tray-overlay-bounds', 'exec'), overlay_ns)
rect_visible = overlay_ns['TrayActivityOverlay']._rect_visible_on_screen
assert not rect_visible((1623, 1038, 1663, 1074), (0, 0, 1024, 768))
assert rect_visible((960, 728, 1024, 768), (0, 0, 1024, 768))
assert rect_visible((-1270, 10, -1230, 50), (-1280, 0, 1920, 1080))
print('Activity indicator placement: rejects off-screen UIA anchors and accepts visible monitor bounds: OK')


# Native renderer regression: transparent corners, accent-sensitive appearance,
# deterministic geometry, independent surface clock and full-scene voice expansion.
from windows.tray import indicator_icon, _simplex3d
from windows.audio_level import write_pcm_level
import struct
idle = indicator_icon(show_timer=False, idle_color="#32B8C7", animation_time=1)
active = indicator_icon(playing=True, accent="#32B8C7", amplitude=1,
                        scale_level=1, animation_time=1, show_timer=False)
assert idle.mode == active.mode == "RGBA" and idle.size == active.size == (68, 68)
assert idle.getpixel((0, 0))[3] == active.getpixel((0, 0))[3] == 0
assert idle.getchannel("A").getbbox() is not None
assert idle.tobytes() == indicator_icon(show_timer=False, idle_color="#32B8C7", animation_time=1).tobytes()
assert idle.tobytes() != indicator_icon(show_timer=False, idle_color="#FF5656", animation_time=1).tobytes()
assert active.tobytes() != indicator_icon(playing=True, accent="#32B8C7", amplitude=1,
                                         scale_level=1, animation_time=1, surface_time=3,
                                         show_timer=False).tobytes()
assert active.getchannel("A").getbbox()[0] < idle.getchannel("A").getbbox()[0]
# Check the visible body (ignore very faint outer glow) at the actual tray size.
from PIL import Image
def visible_bounds(image):
    return image.resize((48, 48), Image.Resampling.LANCZOS).getchannel("A").point(
        lambda a: 255 if a >= 32 else 0).getbbox()
quiet = indicator_icon(playing=True, accent="#32B8C7", amplitude=0,
                       scale_level=0, animation_time=1, show_timer=False)
medium = indicator_icon(playing=True, accent="#32B8C7", amplitude=0,
                        scale_level=.5, animation_time=1, show_timer=False)
peak = indicator_icon(playing=True, accent="#32B8C7", amplitude=0,
                      scale_level=1, animation_time=1, show_timer=False)
bounds = [visible_bounds(image) for image in (quiet, medium, peak)]
widths = [b[2] - b[0] for b in bounds]
assert widths[0] < widths[1] < widths[2], widths
assert widths[2] >= widths[0] * 1.35, widths
assert all(0 < b[0] < b[2] < 48 and 0 < b[1] < b[3] < 48 for b in bounds), bounds
assert abs(_simplex3d(0, 0, 0, 101)) < 1e-8
with TemporaryDirectory() as d:
    level_path = Path(d) / "level"
    assert write_pcm_level(level_path, b"\0\0" * 100) == 0
    level = write_pcm_level(level_path, struct.pack("<h", 3277) * 100)
    assert abs(level - (0.1 - .018) * 7) < .001
print("M4Proxy orb raster and RMS contract: OK")
