"""Keep the WebView fallback bridge in sync with the Python settings API."""
import ast
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

frontend = Path("frontend/app.js").read_text(encoding="utf-8")
settings_html = Path("frontend/index.html").read_text(encoding="utf-8")
fallback = frontend.split("createApi([", 1)[1].split("]);", 1)[0]
assert '{ func: "clear_logs", params: [] }' in fallback
assert '$("#copy-logs").addEventListener("click"' in frontend
assert 'navigator.clipboard.writeText(text)' in frontend
assert 'id="copy-logs"' in Path("frontend/index.html").read_text(encoding="utf-8")
assert 'id="playback-cue-volume"' in settings_html
assert 'id="playback-cue-volume-row"' in settings_html
assert 'id="orb-studio-image"' in settings_html
assert 'await decoded.decode()' in frontend and '$("#orb-studio-image").src = preview.data_url;' in frontend
assert "playback_cue_volume: state.playbackCueVolume" in frontend
assert "playSaveCue();" not in frontend
assert 'id="save-bar"' not in settings_html
assert 'id="test-voice"' in settings_html
assert "savedSnapshot" in frontend and "savePromise" in frontend
assert 'if (!await applySettings()) return;' in frontend
for name in ("low-battery-np.mp3", "charging-np.mp3", "trusted-np.mp3"):
    assert (Path("frontend/sounds") / name).is_file() and name in frontend
python_api = Path("settings_webview.py").read_text(encoding="utf-8")
assert '"PLAYBACK_CUE_VOLUME"' in python_api
assert "    def clear_logs(self) -> dict[str, Any]:" in python_api
assert "report_settings_window_hidden" in python_api
assert 'api._parent({"action": "runtime_status"})' not in python_api
assert "_watch_runtime_shutdown" not in python_api
assert "_hide_native_settings_window(os.getpid())" in python_api
assert "self.pipe_lock = threading.Lock()" in python_api
assert "Window-close must not depend on a synchronous IPC round trip." in python_api
assert "IPC client disconnected before response" in Path("windows/app.py").read_text(encoding="utf-8")
assert "self.process.terminate()" not in python_api.split("    def show(self) -> None:", 1)[1].split("    @staticmethod", 1)[0]
assert 'title.value == "M4Speech — Настройки"' in python_api
print("Settings WebView API: diagnostics, copy action, and window lifecycle are exposed: OK")

# Exercise clear-logs against temporary paths without importing the Win32
# runtime module on non-Windows build hosts.
app_tree = ast.parse(Path("windows/app.py").read_text(encoding="utf-8"))
runtime_class = next(node for node in app_tree.body if isinstance(node, ast.ClassDef) and node.name == "Runtime")
clear_method = next(node for node in runtime_class.body if isinstance(node, ast.FunctionDef) and node.name == "_clear_logs")
test_module = ast.Module(body=[clear_method], type_ignores=[])
test_scope = {"logging": logging, "os": os, "Path": Path}
exec(compile(ast.fix_missing_locations(test_module), "clear-logs-check", "exec"), test_scope)
with tempfile.TemporaryDirectory() as temp_dir:
    base = Path(temp_dir)
    app_root, tts_log, local_app_data = base / "portable", base / "state" / "tts.log", base / "local"
    app_log = app_root / "logs" / "m4speech.log"
    legacy_log = local_app_data / "M4SPEECH" / "m4speech.log"
    for path in (app_log, legacy_log, tts_log):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("old log data", encoding="utf-8")
    fake_runtime = SimpleNamespace(speech=SimpleNamespace(ROOT=app_root, LOG=tts_log))
    with patch.dict(os.environ, {"LOCALAPPDATA": str(local_app_data)}):
        result = test_scope["_clear_logs"](fake_runtime)
    assert result["ok"] and result["cleared"] == 3
    assert all(path.stat().st_size == 0 for path in (app_log, legacy_log, tts_log))
print("Windows clear-logs: all runtime/speech log paths truncate without Win32: OK")

# Simulate the AF_PIPE instance-not-ready race. Only connection establishment
# is retried; the request is sent once after a successful connection.
api_class = next(node for node in ast.parse(Path("settings_webview.py").read_text(encoding="utf-8")).body
                 if isinstance(node, ast.ClassDef) and node.name == "SettingsApi")
parent_method = next(node for node in api_class.body if isinstance(node, ast.FunctionDef) and node.name == "_parent")
parent_module = ast.Module(body=[parent_method], type_ignores=[])
connect_attempts, sent = [], []

class FakeConnection:
    def __enter__(self): return self
    def __exit__(self, *_args): return False
    def send(self, value): sent.append(value)
    def recv(self): return {"ok": True}

def fake_client(_pipe, family):
    connect_attempts.append(family)
    if len(connect_attempts) < 3:
        raise FileNotFoundError(2, "pipe not ready")
    return FakeConnection()

parent_scope = {"Any": Any, "Client": fake_client, "time": time}
exec(compile(ast.fix_missing_locations(parent_module), "settings-parent-check", "exec"), parent_scope)
fake_api = SimpleNamespace(pipe_name="test-pipe", pipe_lock=threading.Lock())
assert parent_scope["_parent"](fake_api, {"action": "get_state"}) == {"ok": True}
assert len(connect_attempts) == 3 and len(sent) == 1
print("Windows settings IPC: retries transient AF_PIPE connect failure without replaying request: OK")

# A client disappearing must not terminate the resident accept loop.
serve_method = next(node for node in runtime_class.body if isinstance(node, ast.FunctionDef) and node.name == "_serve_ipc")
serve_module = ast.Module(body=[serve_method], type_ignores=[])
exec(compile(ast.fix_missing_locations(serve_module), "runtime-ipc-check", "exec"), {"time": time})
stop = SimpleNamespace(value=False, is_set=lambda: stop.value)
received_commands, responses = [], []

class FakeServerConnection:
    def __init__(self, command=None): self.command, self.closed = command, False
    def recv(self):
        if self.command is None: raise EOFError("client disconnected")
        return self.command
    def send(self, response): responses.append(response)
    def close(self): self.closed = True

connections = [FakeServerConnection(), FakeServerConnection("quit")]
issued_connections = []
class FakeListener:
    def accept(self):
        connection = connections.pop(0)
        issued_connections.append(connection)
        return connection
class FakeCommands:
    def put(self, command):
        received_commands.append(command)
        stop.value = True

fake_runtime = SimpleNamespace(
    stop_server=stop, listener=FakeListener(), commands=FakeCommands(),
    log=logging.getLogger("m4speech-ipc-check"),
)
serve_scope = {"time": time}
exec(compile(ast.fix_missing_locations(serve_module), "runtime-ipc-check", "exec"), serve_scope)
serve_scope["_serve_ipc"](fake_runtime)
assert received_commands == [("quit", None)] and responses == ["ok"]
assert len(issued_connections) == 2 and all(connection.closed for connection in issued_connections)
print("Windows settings IPC: disconnected client no longer kills listener: OK")

assert 'get_voice_test_status' in fallback
assert 'finished.wait(90)' not in Path("windows/app.py").read_text(encoding="utf-8")
assert 'id="m4-logo-accent"' in settings_html
assert 'logo-tone-${channel}' in frontend
print("Voice test status polling and accent logo contract: OK")

for name in ("orb-idle-size", "orb-offset", "orb-peak-scale", "orb-intensity", "orb-idle-speed", "orb-speech-speed"):
    assert f'id="{name}"' in settings_html and name in frontend
assert 'normalize_orb_values(values)' in python_api
assert 'orb_settings=orb_settings' in Path("windows/app.py").read_text(encoding="utf-8")

assert settings_html.index('id="orb-studio"') < settings_html.index('id="idle-orb-color"') < settings_html.index('id="orb-windows-controls"')

for name in ("orb-timer-size", "orb-timer-color", "orb-timer-demo"):
    assert f'id="{name}"' in settings_html and name in frontend

assert settings_html.count('id="orb-active-color"') == 1
assert settings_html.count('id="orb-timer-color"') == 1
assert settings_html.index('class="orb-palette"') < settings_html.index('id="orb-windows-controls"')
assert 'orb_active_color: $("#orb-active-color").value' in frontend
assert 'callApi("get_orb_preview", $("#orb-active-color").value' in frontend

assert 'id="orb-transition-ms"' in settings_html and "UI_ORB_TRANSITION_MS" in frontend

# Demo timer uses one caller-owned monotonic clock and a backend-rendered digit
# transition. The same elapsed value is forwarded to Windows and Linux.
assert 'id="orb-demo-clock"' in settings_html
assert 'orbTimerDemoStartedAt = orbTimerDemo ? performance.now() : 0;' in frontend
assert 'requestedMode, elapsedMs' in frontend
assert '"demo_seconds": tick.seconds' in python_api
assert '"timer_elapsed_ms": timer_elapsed_ms' in python_api

assert 'if (requestedMode !== (orbTimerDemo ? "timer" : orbDemo) || !orbPreviewVisible()) continue;' in frontend

# Audio-reactive orb is opt-in for system playback and independently saved.
assert 'id="orb-system-audio"' in settings_html
assert 'orb_system_audio: $("#orb-system-audio").getAttribute("aria-checked") === "true"' in frontend
assert 'setToggle("#orb-system-audio", values.UI_ORB_SYSTEM_AUDIO === "true")' in frontend

# The former tall taskbar preview was replaced by the fourth palette card.
assert 'class="orb-studio-demo"' not in settings_html
assert 'id="orb-preview-card"' in settings_html
assert settings_html.index('id="orb-preview-card"') < settings_html.index('id="orb-windows-controls"')
for name in ("orb-timer-demo", "orb-demo-toggle"):
    assert f'id="{name}" type="checkbox"' in settings_html
assert "event.currentTarget.checked" in frontend
assert 'orbTimerDemoStartedAt = orbTimerDemo ? performance.now() : 0;' in frontend
assert 'id="orb-studio-image"' in settings_html
assert '.orb-palette-grid{display:grid;grid-template-columns:repeat(4' in Path("frontend/app.css").read_text()

# Preview is demand-driven and slider persistence is coalesced.
assert "const orbPreviewVisible = () =>" in frontend
assert "rect.bottom > 0 && rect.top < window.innerHeight" in frontend
assert "event?.type === \"input\" ? 420 : 0" in frontend
assert 'id="orb-preview-card" role="group"' in settings_html
assert ".orb-studio-demo{" not in Path("frontend/app.css").read_text()

# Advanced timer controls remain in the DOM and can be expanded without JS.
assert 'id="orb-advanced"' in settings_html
assert 'class="orb-advanced-summary"' in settings_html
assert 'class="orb-advanced-grid"' in settings_html
for key in ("orb-timer-size", "orb-timer-animation", "orb-timer-tick-animation", "orb-timer-tick-ms", "orb-timer-animation-strength", "orb-timer-transition-ms"):
    assert f'id="{key}"' in settings_html
assert "body{min-width:360px}" in Path("frontend/app.css").read_text()
