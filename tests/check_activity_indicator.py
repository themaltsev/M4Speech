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
    state.activity_overlay = SimpleNamespace(set_indicator=Mock(), ensure_visible=Mock(), configure_orb=Mock())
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

from windows.orb_settings import OrbSettings, normalize_orb_values, orb_position
assert OrbSettings().window_size == 48
assert OrbSettings().scale(1) == 1.5
custom = OrbSettings.from_config(normalize_orb_values({
    "orb_idle_size": 40, "orb_offset": 80, "orb_peak_scale": 200,
    "orb_intensity": 200, "orb_idle_speed": 0, "orb_speech_speed": 175,
}))
assert custom.idle_size == 40 and custom.offset == 80 and custom.idle_speed == 0 and custom.speech_speed == 175
assert custom.scale(0) == 1 and custom.scale(1) == 2
assert custom.frame_view > 68
assert OrbSettings.from_config({"UI_ORB_IDLE_SIZE": "nan"}).idle_size == 25
assert OrbSettings.from_config({"UI_ORB_OFFSET": "-999"}).offset == 15
anchor = (1703, 1032, 1920, 1080, True, "tray")
screen = (0, 0, 1920, 1080)
assert orb_position(anchor, 48, 44, screen) == (1635, 1032)
assert orb_position(anchor, 48, 80, screen)[0] == 1599
# A large transparent frame must stay centered even when extending off-screen.
for size in (32, 48, 80, 112):
    x, y = orb_position(anchor, size, 80, screen)
    assert y + size / 2 == 1056
    assert x + size / 2 == 1623
# The notification area can be shorter than the taskbar.
different = (1703, 1040, 1920, 1070, True, "tray", (0, 1032, 1920, 1080))
assert orb_position(different, 80, 44, screen)[1] == 1016
top_bar = (1703, 0, 1920, 48, True, "tray", (0, 0, 1920, 48))
assert orb_position(top_bar, 80, 44, screen)[1] == -16
vertical = (0, 900, 48, 1080, False, "tray", (0, 0, 48, 1080))
assert orb_position(vertical, 80, 44, screen)[0] == -16
legacy = OrbSettings.from_config({"UI_ORB_SPEED": "135"})
assert legacy.idle_speed == legacy.speech_speed == 135
assert OrbSettings.from_config({"UI_ORB_SPEED": "135", "UI_ORB_IDLE_SPEED": "0"}).idle_speed == 0
custom_image = indicator_icon(playing=True, amplitude=1, scale_level=1,
                              orb_settings=custom, show_timer=False)
assert custom_image.size == (custom.frame_view, custom.frame_view)
assert custom_image.getpixel((0, 0))[3] == 0
print("Orb Studio: settings bounds, tray placement and configurable pulse: OK")

from windows.orb_frames import next_frame_delay, LatestFrameRenderer
from windows.orb_settings import normalize_orb_values
assert OrbSettings.from_config({"UI_ORB_TIMER_SIZE": "999"}).timer_size == 28
assert OrbSettings.from_config({"UI_ORB_TIMER_COLOR": "bad"}).timer_color == "#FFFFFF"
assert normalize_orb_values({"orb_timer_color": "#12ab34"})["UI_ORB_TIMER_COLOR"] == "#12AB34"
assert 6 <= next_frame_delay(1.0, 1.0, 144)[1] <= 8
assert 16 <= next_frame_delay(1.0, 1.0, 60)[1] <= 17
timer = OrbSettings.from_config({"UI_ORB_TIMER_COLOR": "#FF0000", "UI_ORB_TIMER_SIZE": "18"})
assert indicator_icon(12, show_timer=True, orb_settings=timer).tobytes() != indicator_icon(12, show_timer=True).tobytes()

# A slow frame must not accumulate a backlog of obsolete animation states.
import threading
started = threading.Event()
release = threading.Event()
def slow_render(value):
    if value == 1:
        started.set()
        assert release.wait(2)
    return value
renderer = LatestFrameRenderer(slow_render)
try:
    renderer.submit("orb", (1,), {})
    assert started.wait(2)
    for value in (2, 3, 4):
        renderer.submit("orb", (value,), {})
    release.set()
    deadline = time.monotonic() + 2
    latest = None
    while time.monotonic() < deadline:
        latest = renderer.take() or latest
        if latest == ("orb", 4):
            break
        time.sleep(.005)
    assert latest == ("orb", 4)
finally:
    release.set()
    renderer.close()

from windows.orb_settings import active_color
assert active_color({"UI_ACCENT": "#438EFF"}) == "#438EFF"
assert active_color({"UI_ACCENT": "#438EFF", "UI_ORB_ACTIVE_COLOR": "#F45D85"}) == "#F45D85"
assert normalize_orb_values({"orb_active_color": "#aabbcc"})["UI_ORB_ACTIVE_COLOR"] == "#AABBCC"

from windows.orb_transition import Transition
assert OrbSettings().transition_ms == 350
assert normalize_orb_values({"orb_transition_ms": 9999})["UI_ORB_TRANSITION_MS"] == "1500"
transition = Transition()
assert transition.update(1, 10.0, 400) == 0
assert abs(transition.value(10.2) - .5) < 1e-8
assert abs(transition.update(0, 10.2, 400) - .5) < 1e-8
assert abs(transition.value(10.4) - .25) < 1e-8
assert transition.value(10.61) == 0
assert transition.update(1, 11.0, 0) == 1
# Endpoint and intermediate frames; use cached endpoint glass textures only.
from windows.tray import _glass_assets
base_frame = indicator_icon(show_timer=False, idle_color="#32B8C7", accent="#FF5656", active_mix=0)
active_frame = indicator_icon(show_timer=False, idle_color="#32B8C7", accent="#FF5656", active_mix=1)
cache_before = _glass_assets.cache_info().misses
mid_frame = indicator_icon(show_timer=False, idle_color="#32B8C7", accent="#FF5656", active_mix=.5)
assert _glass_assets.cache_info().misses == cache_before
assert mid_frame.tobytes() not in (base_frame.tobytes(), active_frame.tobytes())
timer_mid = indicator_icon(12, show_timer=True, timer_opacity=.5)
assert timer_mid.tobytes() != indicator_icon(12, show_timer=True, timer_opacity=0).tobytes()
assert timer_mid.tobytes() != indicator_icon(12, show_timer=True, timer_opacity=1).tobytes()
# Each integer tick has its own animated crossfade, independently of timer entry.
tick_cfg = OrbSettings.from_config({"UI_ORB_TIMER_TICK_ANIMATION":"slide","UI_ORB_TIMER_TICK_MS":"400"})
assert tick_cfg.timer_tick_ms == 400 and tick_cfg.timer_tick_animation == "slide"
assert normalize_orb_values({"orb_timer_tick_ms":9999})["UI_ORB_TIMER_TICK_MS"] == "900"
assert normalize_orb_values({"orb_timer_tick_animation":"invalid"})["UI_ORB_TIMER_TICK_ANIMATION"] == "slide"
tick_start = indicator_icon(13, show_timer=True, timer_previous=12, timer_tick_progress=0, orb_settings=tick_cfg)
tick_mid = indicator_icon(13, show_timer=True, timer_previous=12, timer_tick_progress=.5, orb_settings=tick_cfg)
tick_end = indicator_icon(13, show_timer=True, timer_previous=12, timer_tick_progress=1, orb_settings=tick_cfg)
assert tick_start.tobytes() != tick_mid.tobytes() != tick_end.tobytes()
assert tick_end.tobytes() == indicator_icon(13, show_timer=True, orb_settings=tick_cfg).tobytes()
print("Orb transitions and per-second digit animations: OK")

# Low-level mouse hooks must never be installed by default: a Python callback
# runs for every mouse event and can block system-wide pointer input under GIL
# contention with the Pillow renderer. The normal tray menu remains available.
from pathlib import Path as _Path
_overlay_source = _Path("windows/tray_overlay.py").read_text(encoding="utf-8")
assert 'self._install_raw_mouse_input()' in _overlay_source
assert 'RegisterRawInputDevices' in _overlay_source
assert 'self._remove_raw_mouse_input()' in _overlay_source
assert 'SetWindowsHookExW' not in _overlay_source
assert 'self.icon = pystray.Icon' in _Path("windows/app.py").read_text(encoding="utf-8")
print("Cursor safety: global mouse hook opt-in only; standard tray menu retained: OK")

# A pure, monotonic demo timeline must animate every second without waiting
# on IPC scheduling, and changing a duration must not reset the count.
from windows.orb_preview_timer import preview_tick
assert preview_tick(0, 350).seconds == 0
assert preview_tick(999, 350).previous is None
assert preview_tick(1000, 350).seconds == 1
assert preview_tick(1000, 350).previous == 0
assert preview_tick(1000, 350).progress == 0
assert abs(preview_tick(1175, 350).progress - .5) < 1e-9
assert preview_tick(1350, 350).progress == 1
assert preview_tick(2000, 350).previous == 1
assert preview_tick(2060, 200).seconds == 2
assert preview_tick(2060, 200).progress == .3
assert preview_tick(2500, 0).progress == 1
assert preview_tick(float("nan"), 350).seconds == 0
assert preview_tick(None, 350).seconds == 0
print("Timer demo: second boundaries and live tick duration updates: OK")

from windows.orb_settings import system_audio_enabled
assert not system_audio_enabled({})
assert not system_audio_enabled({"UI_ORB_SYSTEM_AUDIO": "false"})
assert system_audio_enabled({"UI_ORB_SYSTEM_AUDIO": "true"})
assert normalize_orb_values({"orb_system_audio": True})["UI_ORB_SYSTEM_AUDIO"] == "true"
assert normalize_orb_values({"orb_system_audio": False})["UI_ORB_SYSTEM_AUDIO"] == "false"
assert "system_audio_enabled is not None and system_audio_enabled()" in Path("windows/audio_level.py").read_text()

# Even with NO speech worker, opting into system audio must pass the reactive
# boolean to the renderer; preparation/timer state remains unchanged.
with TemporaryDirectory() as d:
    audio = Path(d) / "audio-level"
    mock_playing = Path(d) / "playing"
    sample = ns["Runtime"]()
    sample.activity_ready = Mock(is_set=lambda: True)
    sample.speech = SimpleNamespace(active_pid=lambda: None, PLAYING=mock_playing, STARTED=Path(d) / "started", AUDIO_LEVEL=audio)
    sample.selection_pending = False
    sample.selection_started_at = 0
    sample.hotkey_pressed_at = 0
    sample.cancel_flash_until = 0
    sample.frozen_elapsed = None
    sample.activity_was_playing = False
    sample.activity_finished_until = 0
    sample.activity_finished_elapsed = 0
    sample.activity_key = None
    sample.config = {"UI_ORB_SYSTEM_AUDIO":"true", "UI_IDLE_COLOR":"#32B8C7"}
    sample.icon = SimpleNamespace()
    sample.activity_overlay = SimpleNamespace(set_indicator=Mock(), ensure_visible=Mock(), configure_orb=Mock())
    with patch("windows.audio_level.read_level", return_value=.72), patch("windows.tray.indicator_icon", return_value=object()) as icon:
        sample._update_activity()
        assert icon.call_args.args[1] is True, "Music without a speech worker should animate the orb"
        assert sample.activity_key[2] is False, "Music must not spoof speech playback"
        assert sample.orb_timer_label == 0, "Music must not start the speech timer"
        sample.config["UI_ORB_SYSTEM_AUDIO"] = "false"
        sample.orb_state_sample = None
        sample._update_activity()
        assert icon.call_args.args[1] is False, "Disabling system mode must restore speech-only behavior"
print("System-audio orb: idle music, speech-only toggle and timer isolation: OK")

# The orb's context menu intentionally exposes only settings and close.
assert '("Настройки", "settings", None)' in Path("windows/app.py").read_text(encoding="utf-8")
assert '("Закрыть", "quit", "orb-menu")' in Path("windows/app.py").read_text(encoding="utf-8")

# Orb context menu is a topmost transient window with outside-click dismissal.
_menu_source = Path("windows/app.py").read_text(encoding="utf-8")
assert 'popup.attributes("-topmost", True)' in _menu_source
assert 'popup.grab_set()' in _menu_source
assert 'popup.bind("<Escape>"' in _menu_source
assert 'popup.bind("<ButtonPress>", dismiss_if_outside' in _menu_source
