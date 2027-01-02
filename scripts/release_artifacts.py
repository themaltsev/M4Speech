#!/usr/bin/env python3
"""Create and verify platform and cross-platform release checksums/artifacts."""
from __future__ import annotations

import argparse
import ast
import hashlib
import os
import re
import struct
import subprocess
import tempfile
from pathlib import Path

VERSION_RE = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def write_atomic(path: Path, text: str) -> None:
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_manifest(root: Path, manifest: Path) -> set[str]:
    seen: set[str] = set()
    for number, line in enumerate(manifest.read_text(encoding="utf-8").splitlines(), 1):
        match = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9_.-]+)", line)
        if not match:
            raise ValueError(f"{manifest}:{number}: invalid SHA256 line")
        checksum, name = match.groups()
        if name in seen:
            raise ValueError(f"{manifest}: duplicate entry {name}")
        target = root / name
        if not target.is_file() or target.is_symlink():
            raise ValueError(f"missing regular artifact: {target}")
        if digest(target) != checksum:
            raise ValueError(f"SHA256 mismatch: {target}")
        seen.add(name)
    return seen


def make_manifest(root: Path, manifest: Path, names: list[str]) -> None:
    if not names or len(set(names)) != len(names):
        raise ValueError("a non-empty, unique artifact list is required")
    rows = []
    for name in sorted(names):
        if Path(name).name != name or name.startswith("."):
            raise ValueError(f"artifact must be a plain filename: {name}")
        path = root / name
        if not path.is_file() or path.is_symlink() or path.stat().st_size == 0:
            raise ValueError(f"missing, empty, or non-regular artifact: {path}")
        rows.append(f"{digest(path)}  {name}\n")
    write_atomic(manifest, "".join(rows))
    read_manifest(root, manifest)
    print(f"Verified {len(rows)} artifact(s): {manifest}")


def read_current_version(path: Path) -> str:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    values = [
        node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "CURRENT_VERSION" for target in node.targets)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    ]
    if len(values) != 1:
        raise ValueError(f"{path}: CURRENT_VERSION assignment is missing or ambiguous")
    return values[0]


def verify_pe(path: Path, role: str) -> int:
    with path.open("rb") as source:
        head = source.read(0x40)
        if len(head) < 0x40 or head[:2] != b"MZ":
            raise ValueError(f"not a PE file: {path}")
        offset = struct.unpack_from("<I", head, 0x3C)[0]
        source.seek(offset)
        pe = source.read(6)
    if pe[:4] != b"PE\0\0":
        raise ValueError(f"invalid PE signature: {path}")
    machine = struct.unpack_from("<H", pe, 4)[0]
    allowed = {0x8664} if role == "app" else {0x14C, 0x8664}
    if machine not in allowed:
        raise ValueError(f"unexpected {role} PE architecture 0x{machine:04x}: {path}")
    print(f"PE verified: {path.name}, machine=0x{machine:04x}, bytes={path.stat().st_size}")
    return machine


def run_capture(*command: str) -> str:
    result = subprocess.run(command, check=True, text=True, capture_output=True)
    return result.stdout


def verify_deb(path: Path, version: str) -> None:
    package_version = run_capture("dpkg-deb", "-f", str(path), "Version").strip()
    architecture = run_capture("dpkg-deb", "-f", str(path), "Architecture").strip()
    package = run_capture("dpkg-deb", "-f", str(path), "Package").strip()
    if (package, package_version, architecture) != ("m4speech", version, "all"):
        raise ValueError(f"unexpected Debian metadata: {package} {package_version} {architecture}")
    contents = run_capture("dpkg-deb", "--contents", str(path))
    required = (
        "/usr/lib/m4speech/VERSION",
        "/usr/lib/m4speech/source/updates.py",
        "/usr/lib/m4speech/launch",
        "/usr/share/applications/selected-text-speech.desktop",
    )
    for item in required:
        if item not in contents:
            raise ValueError(f"DEB is missing required path {item}")
    if re.search(r"(^|/)(?:\.env|config\.local\.env|\.wine[^/]*|dist|build)(?:/|\s|$)|\.(?:pem|key)(?:\s|$)", contents, re.I):
        raise ValueError("DEB contains a local config, build directory, Wine prefix, or key")
    with tempfile.TemporaryDirectory(prefix="m4speech-deb-check-") as temporary:
        run_capture("dpkg-deb", "--extract", str(path), temporary)
        root = Path(temporary)
        marker = (root / "usr/lib/m4speech/VERSION").read_text(encoding="utf-8").strip()
        embedded = read_current_version(root / "usr/lib/m4speech/source/updates.py")
        if marker != version or embedded != version:
            raise ValueError(f"DEB version mismatch: VERSION={marker}, updates.py={embedded}, expected={version}")
    print(f"DEB metadata and payload verified: {path.name}")


def verify_dmg(path: Path) -> None:
    if path.stat().st_size < 512:
        raise ValueError(f"DMG is too small: {path}")
    with path.open("rb") as source:
        source.seek(-512, os.SEEK_END)
        footer = source.read(512)
    if len(footer) != 512 or b"koly" not in footer:
        raise ValueError(f"not a genuine Apple UDIF/DMG image: {path}")
    print(f"Apple UDIF footer verified: {path.name}, bytes={path.stat().st_size}")


def expected_release_files(version: str) -> set[str]:
    if not VERSION_RE.fullmatch(version):
        raise ValueError("version must be X.Y.Z")
    return {
        "M4SPEECH.exe",
        "M4SPEECH-Setup.exe",
        f"M4Speech_{version}_all.deb",
        f"M4Speech-{version}-macOS.dmg",
    }


def verify_payloads(root: Path, version: str) -> set[str]:
    expected = expected_release_files(version)
    actual_files = {
        path.name
        for path in root.iterdir()
        if path.is_file() and path.name != "SHA256SUMS" and not path.name.endswith(".SHA256SUMS")
    }
    if actual_files != expected:
        raise ValueError(f"release artifact set mismatch: expected {sorted(expected)}, found {sorted(actual_files)}")
    for name in expected:
        path = root / name
        if path.is_symlink() or path.stat().st_size == 0:
            raise ValueError(f"missing, empty, or non-regular release artifact: {path}")
    verify_pe(root / "M4SPEECH.exe", "app")
    verify_pe(root / "M4SPEECH-Setup.exe", "installer")
    verify_deb(root / f"M4Speech_{version}_all.deb", version)
    verify_dmg(root / f"M4Speech-{version}-macOS.dmg")
    return expected


def verify_final(root: Path, version: str) -> None:
    expected = verify_payloads(root, version)
    checksums = read_manifest(root, root / "SHA256SUMS")
    if checksums != expected:
        raise ValueError("final SHA256SUMS does not cover exactly the four release assets")
    print("Final four artifacts and SHA256SUMS verified")


def release(root: Path, version: str) -> None:
    expected = expected_release_files(version)
    manifests = {
        "windows.SHA256SUMS": {"M4SPEECH.exe", "M4SPEECH-Setup.exe"},
        "linux.SHA256SUMS": {f"M4Speech_{version}_all.deb"},
        "macos.SHA256SUMS": {f"M4Speech-{version}-macOS.dmg"},
    }
    for manifest_name, wanted in manifests.items():
        actual = read_manifest(root, root / manifest_name)
        if actual != wanted:
            raise ValueError(f"{manifest_name}: unexpected entries: {sorted(actual)}")
    verify_payloads(root, version)
    sums = root / "SHA256SUMS"
    make_manifest(root, sums, sorted(expected))
    verify_final(root, version)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    manifest_parser = subparsers.add_parser("manifest", help="create and verify a platform manifest")
    manifest_parser.add_argument("--root", type=Path, required=True)
    manifest_parser.add_argument("--manifest", required=True)
    manifest_parser.add_argument("--files", nargs="+", required=True)
    release_parser = subparsers.add_parser("release", help="verify all platform outputs and write SHA256SUMS")
    release_parser.add_argument("--root", type=Path, required=True)
    release_parser.add_argument("--version", required=True)
    final_parser = subparsers.add_parser("verify-final", help="verify the downloaded final artifact and SHA256SUMS")
    final_parser.add_argument("--root", type=Path, required=True)
    final_parser.add_argument("--version", required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    if not root.is_dir():
        parser.error(f"not a directory: {root}")
    if args.command == "manifest":
        manifest = Path(args.manifest)
        if manifest.name != args.manifest:
            parser.error("--manifest must be a plain filename inside --root")
        make_manifest(root, root / manifest, args.files)
    elif args.command == "release":
        release(root, args.version)
    else:
        verify_final(root, args.version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
