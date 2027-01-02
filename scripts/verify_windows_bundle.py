#!/usr/bin/env python3
"""Verify a real x64 PyInstaller one-file Windows bundle and its payload."""
from __future__ import annotations

import argparse
import struct
from pathlib import Path

VOICES = (
    "ru_RU-irina-medium.onnx",
    "ru_RU-irina-medium.onnx.json",
    "ru_RU-denis-medium.onnx",
    "ru_RU-denis-medium.onnx.json",
    "ru_RU-dmitri-medium.onnx",
    "ru_RU-dmitri-medium.onnx.json",
    "ru_RU-ruslan-medium.onnx",
    "ru_RU-ruslan-medium.onnx.json",
)


def pe_machine(path: Path) -> int:
    with path.open("rb") as source:
        header = source.read(0x40)
        if len(header) < 0x40 or header[:2] != b"MZ":
            raise ValueError(f"not a PE executable: {path}")
        offset = struct.unpack_from("<I", header, 0x3C)[0]
        source.seek(offset)
        pe = source.read(6)
    if pe[:4] != b"PE\0\0":
        raise ValueError(f"invalid PE signature: {path}")
    return struct.unpack_from("<H", pe, 4)[0]


def normalized_entries(path: Path) -> set[str]:
    try:
        from PyInstaller.archive.readers import CArchiveReader
    except ImportError as error:
        raise RuntimeError("PyInstaller's CArchiveReader is unavailable") from error
    archive = CArchiveReader(str(path))
    toc = archive.toc
    names = toc.keys() if isinstance(toc, dict) else (row[0] for row in toc)
    return {str(name).replace("\\", "/").lstrip("./").casefold() for name in names}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    args = parser.parse_args()
    executable = args.executable.resolve()
    if not executable.is_file() or executable.is_symlink() or executable.stat().st_size == 0:
        raise SystemExit(f"missing or empty executable: {executable}")
    if pe_machine(executable) != 0x8664:
        raise SystemExit("M4Speech portable executable must be native AMD64/x64")
    names = normalized_entries(executable)
    missing = []
    for filename in VOICES:
        target = f"models/{filename}".casefold()
        if target not in names and not any(name.endswith("/" + target) for name in names):
            missing.append(target)
    for required in (
        "frontend/index.html",
        "resources/m4-speech.png",
        "resources/speech-preparing.svg",
        "resources/speech-playing.svg",
        "resources/speech-cancelled.svg",
        "resources/sounds/speech-start.wav",
        "resources/sounds/speech-cancel.wav",
    ):
        target = required.casefold()
        if target not in names and not any(name.endswith("/" + target) for name in names):
            missing.append(target)
    if not any("onnxruntime" in name and name.endswith(".dll") for name in names):
        missing.append("ONNX Runtime native DLL")
    if not any("onnxruntime" in name and name.endswith(".pyd") for name in names):
        missing.append("ONNX Runtime native extension")
    if not any(name.startswith("av/") and name.endswith(".pyd") for name in names):
        missing.append("PyAV native extension")
    if not any("pygame" in name and name.endswith(".pyd") for name in names):
        missing.append("pygame native extension")
    if not any("pywintypes" in name and name.endswith(".dll") for name in names):
        missing.append("pywin32 pywintypes DLL")
    if not any("pythoncom" in name and name.endswith(".dll") for name in names):
        missing.append("pywin32 pythoncom DLL")
    if missing:
        raise SystemExit("Windows bundle is incomplete; missing: " + ", ".join(missing))
    print(f"Windows bundle verified: AMD64 PE, {len(names)} PyInstaller archive entries, all four Piper voices, UI/audio resources, ONNX Runtime/PyAV/pygame native modules and pywin32 DLLs ({executable.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
