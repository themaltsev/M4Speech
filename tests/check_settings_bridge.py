"""Keep the WebView fallback bridge in sync with the Python settings API."""
from pathlib import Path

frontend = Path("frontend/app.js").read_text(encoding="utf-8")
fallback = frontend.split("createApi([", 1)[1].split("]);", 1)[0]
assert '{ func: "clear_logs", params: [] }' in fallback
assert '$("#copy-logs").addEventListener("click"' in frontend
assert 'navigator.clipboard.writeText(text)' in frontend
assert 'id="copy-logs"' in Path("frontend/index.html").read_text(encoding="utf-8")
python_api = Path("settings_webview.py").read_text(encoding="utf-8")
assert "    def clear_logs(self) -> dict[str, Any]:" in python_api
assert "report_settings_window_hidden" in python_api
print("Settings WebView API: diagnostics, copy action, and window lifecycle are exposed: OK")
