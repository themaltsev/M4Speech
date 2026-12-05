"""Keep the WebView fallback bridge in sync with the Python settings API."""
from pathlib import Path

frontend = Path("frontend/app.js").read_text(encoding="utf-8")
fallback = frontend.split("createApi([", 1)[1].split("]);", 1)[0]
assert '{ func: "clear_logs", params: [] }' in fallback
python_api = Path("settings_webview.py").read_text(encoding="utf-8")
assert "    def clear_logs(self) -> dict[str, Any]:" in python_api
print("Settings WebView API: clear_logs is exposed in the fallback bridge: OK")
