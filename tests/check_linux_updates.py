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
current_parts = [int(part) for part in updates.CURRENT_VERSION.split(".")]
current_parts[-1] += 1
latest_version = ".".join(str(part) for part in current_parts)
latest_tag = f"v{latest_version}"
asset_name = f"M4Speech_{latest_version}_all.deb"
asset_url = f"https://github.com/themaltsev/M4Speech/releases/download/{latest_tag}/{asset_name}"
metadata = {
    "tag_name": latest_tag,
    "html_url": f"https://github.com/themaltsev/M4Speech/releases/tag/{latest_tag}",
    "assets": [
        {"name": "M4SPEECH.exe", "browser_download_url": "https://github.com/example.exe",
         "size": 500, "digest": digest},
        {"name": asset_name, "browser_download_url": asset_url,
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
        assert package.name == asset_name
        assert package.read_bytes() == digest_bytes
    finally:
        import shutil
        shutil.rmtree(package.parent)

bad_release = dict(release, linux_asset_url=f"https://evil.example/{asset_name}")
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
    package = package_dir / asset_name
    package.write_bytes(digest_bytes)
    api.update_state = {"release": release}
    with patch("settings_webview.download_linux_update", return_value=package), \
         patch("settings_webview.shutil.which", return_value="/usr/bin/tool"), \
         patch("settings_webview.ROOT", Path(root)), \
         patch("settings_webview.Path.is_file", return_value=True), \
         patch("settings_webview.subprocess.run", return_value=type("Result", (), {"returncode": 0})()) as run:
        api._download_update()
    assert run.call_args_list[0].args[0][1:5] == ["/usr/bin/tool", "install", "-y", "--reinstall"]
    assert Path(run.call_args_list[1].args[0][0]) == Path("/usr/lib/m4speech/setup-user")
    assert run.call_args_list[1].args[0][1:] == ["--no-launch"]
    assert api.update_state["done"] is True
    assert "Перезапускаю" in api.update_state["message"]
    assert not package_dir.exists()
print("Ubuntu updater: exact .deb asset selection, checksum and URL validation: OK")

# Restart only after a successful install, with no arbitrary parent signal.
with patch("linux_update_restart.request_restart") as restart:
    assert api.restart_after_update() is True
    assert api.restart_after_update() is True
    restart.assert_called_once()
failed = SettingsApi()
failed.system = "Linux"
failed.update_state = {"done": True, "error": "cancelled"}
with patch("linux_update_restart.request_restart") as restart:
    try:
        failed.restart_after_update()
    except RuntimeError:
        pass
    else:
        raise AssertionError("Restart accepted after failed update")
    restart.assert_not_called()

if __import__("sys").platform.startswith("linux"):
    import os, time, fcntl
    from linux_update_restart import tray_matches, consume_reopen, record_update, _wait_for_restarted_tray
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        proc = root / "proc"
        entry = proc / "12345"
        entry.mkdir(parents=True)
        (entry / "cmdline").write_bytes(b"python\0-m\0selected_text_speech.tray\0")
        (entry / "environ").write_bytes(b"PYTHONPATH=" + os.fsencode(root / "linux-gnome/src") + b"\0")
        assert tray_matches(12345, root, proc)
        (entry / "cmdline").write_bytes(b"bash\0")
        assert not tray_matches(12345, root, proc)
        runtime = root / ".runtime"
        runtime.mkdir()
        marker = runtime / "reopen-after-update.json"
        marker.write_text(json.dumps({"at":time.monotonic(),"settings_pid":os.getpid()}))
        with (runtime / "settings-gui.lock").open("a+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            assert not consume_reopen(root)
            assert marker.exists()
        assert consume_reopen(root)
        assert not marker.exists()

    with tempfile.TemporaryDirectory() as work, patch("linux_update_restart.tray_matches", return_value=True):
        user_root = Path(work) / "m4speech"
        source_root = user_root / "source"
        runtime = source_root / ".runtime"
        runtime.mkdir(parents=True)
        (user_root / "VERSION").write_text("1.3.102")
        pid = os.getpid()
        requested = time.monotonic() - 1
        (runtime / "tray-health.json").write_text(json.dumps({
            "pid":pid,"version":"1.3.102","at":time.monotonic(),"renderer":"gnome-native"
        }))
        _wait_for_restarted_tray(source_root, requested, "1.3.102", pid, timeout=.1)
        record_update(source_root, "success", "")
        success = json.loads((runtime / "update-diagnostics.json").read_text())
        assert success["last_success_at"] and success["version"] == "1.3.102"
        record_update(source_root, "error", "synthetic failure")
        failure = json.loads((runtime / "update-diagnostics.json").read_text())
        assert failure["last_success_at"] == success["last_success_at"]
        assert failure["error"] == "synthetic failure"
print("Ubuntu updater: verified restart target, successful-only handoff and settings lock: OK")

if __import__("sys").platform.startswith("linux"):
    import os
    required = {"Пакет / системная версия", "Пользовательская копия", "Запущенный процесс",
                "GNOME Shell", "Графический сеанс", "Версия расширения", "Состояние расширения",
                "Активный рендерер", "Фактический FPS", "Герцовка дисплея",
                "Статус обновления", "Последнее успешное обновление", "Ошибка обновления"}
    with tempfile.TemporaryDirectory() as work, patch.dict(os.environ, {
        "XDG_RUNTIME_DIR": str(Path(work) / "runtime"),
        "XDG_DATA_HOME": str(Path(work) / "data"),
    }):
        diagnostics = SettingsApi().get_linux_diagnostics()
        assert required.issubset(diagnostics)
    print("Ubuntu diagnostics: package/session/extension/renderer/FPS/update fields: OK")
