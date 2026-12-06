"""Keep the WebView fallback bridge in sync with the Python settings API."""
import ast
import logging
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

frontend = Path("frontend/app.js").read_text(encoding="utf-8")
fallback = frontend.split("createApi([", 1)[1].split("]);", 1)[0]
assert '{ func: "clear_logs", params: [] }' in fallback
assert '$("#copy-logs").addEventListener("click"' in frontend
assert 'navigator.clipboard.writeText(text)' in frontend
assert 'id="copy-logs"' in Path("frontend/index.html").read_text(encoding="utf-8")
python_api = Path("settings_webview.py").read_text(encoding="utf-8")
assert "    def clear_logs(self) -> dict[str, Any]:" in python_api
assert "report_settings_window_hidden" in python_api
assert 'self._parent({"action": "runtime_status"})' in python_api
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
