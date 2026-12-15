"""GNOME extension install/reload always verifies the state or records fallback."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
from unittest.mock import patch

module_path = Path("packaging/deb/install_gnome_extension.py")
spec = importlib.util.spec_from_file_location("m4speech_gnome_extension", module_path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def result(args, stdout="", code=0, stderr=""):
    return subprocess.CompletedProcess(args, code, stdout, stderr)


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    source = root / "source"
    runtime = root / "runtime"
    data = root / "data"
    extension = source / "linux-gnome/extension/m4speech@themaltsev"
    extension.mkdir(parents=True)
    (extension / "metadata.json").write_text(json.dumps({
        "uuid": module.UUID, "version": 102, "version-name": "1.3.102", "shell-version": ["45", "46"]
    }))
    for name in module.FILES[1:]:
        (extension / name).write_text(f"new:{name}")
    old_target = data / "gnome-shell/extensions" / module.UUID
    old_target.mkdir(parents=True)
    (old_target / "extension.js").write_text("old module")
    info_states = ["Version: 101\nState: ACTIVE\n", "Version: 101\nState: DISABLED\n", "Version: 102\nState: ACTIVE\n"]
    calls = []

    def active_run(args, **_kwargs):
        calls.append(args)
        if args[:2] == ["gnome-shell", "--version"]:
            return result(args, "GNOME Shell 46.0")
        if args[:2] == ["gnome-extensions", "info"]:
            return result(args, info_states.pop(0))
        if args[:2] in (["gnome-extensions", "disable"], ["gnome-extensions", "enable"]):
            return result(args)
        raise AssertionError(args)

    with patch.object(module, "_run", side_effect=active_run):
        status = module.install(source, runtime, data)
    assert status["state"] == "active" and status["reloaded"] is True
    assert status["loaded_extension_version"] == 102
    assert (old_target / "extension.js").read_text() == "new:extension.js"
    assert any(call[:2] == ["gnome-extensions", "disable"] for call in calls)
    assert any(call[:2] == ["gnome-extensions", "enable"] for call in calls)

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    source = root / "source"
    runtime = root / "runtime"
    data = root / "data"
    extension = source / "linux-gnome/extension/m4speech@themaltsev"
    extension.mkdir(parents=True)
    (extension / "metadata.json").write_text(json.dumps({
        "uuid": module.UUID, "version": 102, "shell-version": ["46"]
    }))
    for name in module.FILES[1:]:
        (extension / name).write_text(name)

    def pending_run(args, **_kwargs):
        if args[:2] == ["gnome-shell", "--version"]:
            return result(args, "GNOME Shell 46.0")
        if args[:2] == ["gnome-extensions", "info"]:
            return result(args, "Extension does not exist", code=2)
        if args[:2] == ["gnome-extensions", "enable"]:
            return result(args, code=1, stderr="Extension not discovered until login")
        if args[:2] == ["gsettings", "get"]:
            return result(args, "['unrelated@example.com']\n")
        if args[:2] == ["gsettings", "set"]:
            assert "unrelated@example.com" in args[-1]
            assert module.UUID in args[-1]
            return result(args)
        raise AssertionError(args)

    with patch.object(module, "_run", side_effect=pending_run):
        status = module.install(source, runtime, data)
    assert status["state"] == "relogin-required"
    assert status["reason"] == "extension-enable-unavailable"
    assert json.loads((runtime / "gnome-extension-status.json").read_text())["state"] == "relogin-required"

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    source = root / "source"
    runtime = root / "runtime"
    ext = source / "linux-gnome/extension/m4speech@themaltsev"
    ext.mkdir(parents=True)
    (ext / "metadata.json").write_text(json.dumps({
        "uuid": module.UUID, "shell-version": ["45", "46"]
    }))
    for name in module.FILES[1:]:
        (ext / name).write_text(name)
    with patch.object(module, "_run", return_value=result(["gnome-shell", "--version"], "GNOME Shell 44.9")):
        status = module.install(source, runtime, root / "data")
    assert status["state"] == "fallback" and status["reason"] == "unsupported-gnome-version"
    assert not (root / "data/gnome-shell/extensions" / module.UUID).exists()

print("GNOME extension lifecycle: hot reload, verified activation, deferred activation and compatibility fallback: OK")
