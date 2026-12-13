from __future__ import annotations

import hashlib
import os
import sys
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen

FILES = {
    "ru_RU-irina-medium.onnx": "8ff38212d23da300bbe3705c645e6e5b9475f0bfde01558eb17813e22acaaaaa",
    "ru_RU-irina-medium.onnx.json": "c2ec28bb38e2b59e93b959b3e40348c1afebbd272f30fed5d41205d08e98a9d7",
    "ru_RU-denis-medium.onnx": "879bc365cb14d1380e3f5ed6044162ccf54c99f6161871569b7f830aec3ce841",
    "ru_RU-denis-medium.onnx.json": "5891b94580ae739a8cdc5d17591db6800333f85164d13599aca893883d99b9eb",
    "ru_RU-dmitri-medium.onnx": "9ed9941bac7373f2ec1be36627e0e71a349a59ca5522d4363fd50701db05193a",
    "ru_RU-dmitri-medium.onnx.json": "c3741c9c1558fc38e902fd80d39155c32a7d019d7d17e3a43eac66b7bd3fbe09",
    "ru_RU-ruslan-medium.onnx": "72a5f88e0b20928064eb45d88e1daa21f8af62d18613580d32cbb4aed48dcf7f",
    "ru_RU-ruslan-medium.onnx.json": "706a4fb17bc304abd07809b552deae615e64dcbffbfbd09854ba37ca59e88117",
}
PIPER_VOICES_REVISION = "b9110752e0ab85cfcf6fc4606b9a08df4c5c1c25"


def digest(path: Path) -> str:
    checksum = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def fetch(name: str, expected: str, directory: Path) -> None:
    destination = directory / name
    if destination.is_file() and digest(destination) == expected:
        print(f"OK {destination}")
        return
    voice = name.removeprefix("ru_RU-").removesuffix("-medium.onnx.json").removesuffix("-medium.onnx")
    request = Request(
        f"https://huggingface.co/rhasspy/piper-voices/resolve/{PIPER_VOICES_REVISION}/ru/ru_RU/{voice}/medium/{name}",
        headers={"User-Agent": "selected-text-speech-installer"})
    fd, temporary_name = tempfile.mkstemp(prefix=f".{name}.", dir=directory)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as output, urlopen(request, timeout=120) as response:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
        actual = digest(temporary)
        if actual != expected:
            raise RuntimeError(f"SHA-256 mismatch for {name}: {actual}")
        temporary.replace(destination)
        print(f"Installed {destination}")
    finally:
        temporary.unlink(missing_ok=True)


def files_for(mode: str | None) -> dict[str, str]:
    if mode in {"--all", "--windows"}:
        return FILES
    if mode is None:
        return {name: checksum for name, checksum in FILES.items() if "irina" in name}
    raise ValueError(f"Unsupported voice selection mode: {mode}")


def main() -> int:
    if len(sys.argv) not in {2, 3} or (len(sys.argv) == 3 and sys.argv[1] not in {"--all", "--windows"}):
        print("Usage: download_voice.py [--all|--windows] DESTINATION_DIR", file=sys.stderr)
        return 2
    mode = sys.argv[1] if len(sys.argv) == 3 else None
    destination = Path(sys.argv[-1]).expanduser().resolve()
    destination.mkdir(parents=True, exist_ok=True)
    for name, expected in files_for(mode).items():
        fetch(name, expected, destination)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
