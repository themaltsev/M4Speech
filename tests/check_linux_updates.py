"""Ubuntu updater selects, verifies, and installs only the exact tagged .deb."""
import hashlib
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

import updates
from settings_webview import SettingsApi

digest_bytes = b"verified deb payload"
digest = "sha256:" + hashlib.sha256(digest_bytes).hexdigest()
asset_url = "https://github.com/themaltsev/M4Speech/releases/download/v1.3.58/M4Speech_1.3.58_all.deb"
metadata = {
    "tag_name": "v1.3.58",
    "html_url": "https://github.com/themaltsev/M4Speech/releases/tag/v1.3.58",
    "assets": [
        {"name": "M4SPEECH.exe", "browser_download_url": "https://github.com/example.exe",
         "size": 500, "digest": digest},
        {"name": "M4Speech_1.3.58_all.deb", "browser_download_url": asset_url,
         "size": len(digest_bytes), "digest": digest},
    ],
}


class MetadataResponse:
    def __enter__(self): return self
    def __exit__(self, *_args): pass
    def read(self): return json.dumps(metadata).encode()


release = None
with patch.object(updates, "urlopen", return_value=MetadataResponse()):
    release = updates.check_latest_release()
assert release["linux_asset_url"] == asset_url
assert release["linux_asset_digest"] == digest
assert release["linux_asset_size"] == len(digest_bytes)
assert release["available"] is True


class DownloadResponse:
    headers = {"Content-Length": str(len(digest_bytes))}
    def __init__(self): self._read = False
    def __enter__(self): return self
    def __exit__(self, *_args): pass
    def geturl(self): return asset_url
    def read(self, _size):
        if self._read: return b""
        self._read = True
        return digest_bytes


with patch.object(updates, "urlopen", return_value=DownloadResponse()):
    package = updates.download_linux_update(release)
    try:
        assert package.name == "M4Speech_1.3.58_all.deb"
        assert package.read_bytes() == digest_bytes
    finally:
        import shutil
        shutil.rmtree(package.parent)

bad_release = dict(release, linux_asset_url="https://evil.example/M4Speech_1.3.58_all.deb")
try:
    updates.download_linux_update(bad_release)
except RuntimeError as error:
    assert "доверенный пакет" in str(error)
else:
    raise AssertionError("An untrusted .deb URL was accepted")

api = SettingsApi()
api.system = "Linux"
with patch("settings_webview.check_latest_release", return_value=release), \
     patch("settings_webview.shutil.which", return_value="/usr/bin/tool"):
    result = api.check_updates()
assert result["can_install"] is True
assert result["size"] == len(digest_bytes)

with tempfile.TemporaryDirectory() as root:
    package_dir = Path(root) / "download"
    package_dir.mkdir()
    package = package_dir / "M4Speech_1.3.58_all.deb"
    package.write_bytes(digest_bytes)
    api.update_state = {"release": release}
    with patch("settings_webview.download_linux_update", return_value=package), \
         patch("settings_webview.shutil.which", return_value="/usr/bin/tool"), \
         patch("settings_webview.subprocess.run", return_value=type("Result", (), {"returncode": 0})()) as run:
        api._download_update()
    assert run.call_args.args[0][1:5] == ["/usr/bin/tool", "install", "-y", "--reinstall"]
    assert api.update_state["done"] is True
    assert "через меню трея" in api.update_state["message"]
    assert not package_dir.exists()
print("Ubuntu updater: exact .deb asset selection, checksum and URL validation: OK")
