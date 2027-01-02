"""Version/checksum/PE helpers reject mismatched build outputs safely."""
from __future__ import annotations

import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import release_artifacts


with tempfile.TemporaryDirectory(prefix="m4speech-build-tools-") as temporary:
    root = Path(temporary)
    source = root / "updates.py"
    source.write_text("# UTF-8 before the assignment: сборка\nCURRENT_VERSION = \"1.2.3\"\n", encoding="utf-8")
    before = source.read_bytes()
    result = __import__("subprocess").run(
        [sys.executable, str(ROOT / "scripts/set_version.py"), str(source), "2.0.5"],
        check=True, capture_output=True, text=True,
    )
    assert "1.2.3 -> 2.0.5" in result.stdout
    assert release_artifacts.read_current_version(source) == "2.0.5"
    changed = source.read_bytes()
    assert changed != before
    __import__("subprocess").run(
        [sys.executable, str(ROOT / "scripts/set_version.py"), "--check", str(source), "2.0.5"],
        check=True, capture_output=True, text=True,
    )
    assert source.read_bytes() == changed

    (root / "one.bin").write_bytes(b"first artifact")
    (root / "two.bin").write_bytes(b"second artifact")
    manifest = root / "windows.SHA256SUMS"
    release_artifacts.make_manifest(root, manifest, ["one.bin", "two.bin"])
    assert release_artifacts.read_manifest(root, manifest) == {"one.bin", "two.bin"}
    (root / "one.bin").write_bytes(b"tampered")
    try:
        release_artifacts.read_manifest(root, manifest)
    except ValueError as error:
        assert "SHA256 mismatch" in str(error)
    else:
        raise AssertionError("checksum verifier accepted a modified artifact")

    def write_pe(path: Path, machine: int) -> None:
        data = bytearray(0x86)
        data[:2] = b"MZ"
        struct.pack_into("<I", data, 0x3C, 0x80)
        data[0x80:0x84] = b"PE\0\0"
        struct.pack_into("<H", data, 0x84, machine)
        path.write_bytes(data)

    app = root / "app.exe"
    setup = root / "setup.exe"
    write_pe(app, 0x8664)
    write_pe(setup, 0x14C)
    assert release_artifacts.verify_pe(app, "app") == 0x8664
    assert release_artifacts.verify_pe(setup, "installer") == 0x14C
    try:
        release_artifacts.verify_pe(setup, "app")
    except ValueError as error:
        assert "unexpected app PE architecture" in str(error)
    else:
        raise AssertionError("PE verifier accepted an x86 app executable")

print("Release helpers: staged version update, no-write verification, checksum tamper detection and PE architecture checks: OK")
