"""Explicit, user-initiated release checks for M4Speech."""
from __future__ import annotations

import json
import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse
from urllib.request import Request, urlopen

CURRENT_VERSION = "1.3.104"
RELEASES_API = "https://api.github.com/repos/themaltsev/M4Speech/releases/latest"
RELEASES_PAGE = "https://github.com/themaltsev/M4Speech/releases/latest"


def _version_key(value: str) -> tuple[int, ...]:
    value = value.strip().lstrip("vV")
    match = re.match(r"^(\d+(?:\.\d+)*)(?:[-+].*)?$", value)
    if not match:
        raise ValueError(f"Некорректный номер версии: {value}")
    parts = tuple(int(part) for part in match.group(1).split("."))
    return parts + (0,) * max(0, 3 - len(parts))


def check_latest_release() -> dict[str, object]:
    """Fetch release metadata only when the user explicitly requests a check."""
    request = Request(
        RELEASES_API,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "M4Speech-update-check"},
    )
    with urlopen(request, timeout=8) as response:
        data = json.load(response)
    latest = str(data.get("tag_name", "")).strip()
    url = str(data.get("html_url", RELEASES_PAGE)).strip() or RELEASES_PAGE
    if not latest:
        raise RuntimeError("GitHub не вернул номер последнего релиза")
    windows_asset = next(
        (asset for asset in data.get("assets", [])
         if isinstance(asset, dict) and asset.get("name") == "M4SPEECH.exe"),
        {},
    )
    package_version = latest.lstrip("vV")
    linux_asset_name = f"M4Speech_{package_version}_all.deb"
    linux_asset = next(
        (asset for asset in data.get("assets", [])
         if isinstance(asset, dict) and asset.get("name") == linux_asset_name),
        {},
    )
    return {
        "current": CURRENT_VERSION,
        "latest": latest,
        "url": url,
        "available": _version_key(latest) > _version_key(CURRENT_VERSION),
        "windows_asset_url": str(windows_asset.get("browser_download_url", "")),
        "windows_asset_size": int(windows_asset.get("size", 0) or 0),
        "windows_asset_digest": str(windows_asset.get("digest", "")),
        "linux_asset_url": str(linux_asset.get("browser_download_url", "")),
        "linux_asset_size": int(linux_asset.get("size", 0) or 0),
        "linux_asset_digest": str(linux_asset.get("digest", "")),
    }


def download_windows_update(
    release: dict[str, object],
    progress: Callable[[int], None] | None = None,
) -> Path:
    """Download and SHA-256 verify the exact portable Windows release asset."""
    asset_url = str(release.get("windows_asset_url", ""))
    parsed = urlparse(asset_url)
    if (parsed.scheme != "https" or parsed.hostname != "github.com"
            or not parsed.path.startswith("/themaltsev/M4Speech/releases/download/")):
        raise RuntimeError("В релизе не найден доверенный Windows-установщик.")
    size = int(release.get("windows_asset_size", 0) or 0)
    digest = str(release.get("windows_asset_digest", ""))
    if size <= 0 or size > 1_500_000_000:
        raise RuntimeError("GitHub вернул некорректный размер обновления.")
    if not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
        raise RuntimeError("GitHub не предоставил SHA-256 для проверки обновления.")

    work_dir = Path(tempfile.mkdtemp(prefix="m4speech-update-"))
    destination = work_dir / "M4SPEECH.exe"
    partial = work_dir / "M4SPEECH.exe.part"
    request = Request(
        asset_url,
        headers={"Accept": "application/octet-stream", "User-Agent": "M4Speech-self-updater"},
    )
    hasher = hashlib.sha256()
    received = 0
    last_progress = -1
    try:
        with urlopen(request, timeout=30) as response, partial.open("wb") as output:
            final_url = urlparse(response.geturl())
            if final_url.scheme != "https" or not (
                final_url.hostname == "github.com"
                or (final_url.hostname or "").endswith(".githubusercontent.com")
            ):
                raise RuntimeError("Загрузка была перенаправлена на неизвестный сервер.")
            response_length = response.headers.get("Content-Length")
            if response_length and int(response_length) != size:
                raise RuntimeError("Размер файла обновления не совпадает с данными релиза.")
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                hasher.update(chunk)
                received += len(chunk)
                percent = min(99, received * 100 // size)
                if progress and percent != last_progress:
                    last_progress = percent
                    progress(percent)
            output.flush()
            os.fsync(output.fileno())
        if received != size:
            raise RuntimeError("Загружен неполный файл обновления.")
        expected_digest = digest.split(":", 1)[1].lower()
        if hasher.hexdigest().lower() != expected_digest:
            raise RuntimeError("Проверка целостности обновления не пройдена.")
        partial.replace(destination)
        if progress:
            progress(100)
        return destination
    except Exception:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise


def download_linux_update(
    release: dict[str, object],
    progress: Callable[[int], None] | None = None,
) -> Path:
    """Download and SHA-256 verify the exact Ubuntu .deb asset."""
    asset_url = str(release.get("linux_asset_url", ""))
    tag = str(release.get("latest", "")).strip()
    version = tag.lstrip("vV")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise RuntimeError("GitHub вернул некорректный номер версии для Ubuntu.")
    expected_name = f"M4Speech_{version}_all.deb"
    parsed = urlparse(asset_url)
    expected_path = f"/themaltsev/M4Speech/releases/download/{tag}/{expected_name}"
    if parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.path != expected_path:
        raise RuntimeError("В релизе не найден доверенный пакет Ubuntu.")
    size = int(release.get("linux_asset_size", 0) or 0)
    digest = str(release.get("linux_asset_digest", ""))
    if size <= 0 or size > 1_500_000_000:
        raise RuntimeError("GitHub вернул некорректный размер пакета Ubuntu.")
    if not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
        raise RuntimeError("GitHub не предоставил SHA-256 для проверки пакета Ubuntu.")

    work_dir = Path(tempfile.mkdtemp(prefix="m4speech-update-"))
    destination = work_dir / expected_name
    partial = work_dir / f"{expected_name}.part"
    request = Request(
        asset_url,
        headers={"Accept": "application/octet-stream", "User-Agent": "M4Speech-self-updater"},
    )
    hasher = hashlib.sha256()
    received = 0
    last_progress = -1
    try:
        with urlopen(request, timeout=30) as response, partial.open("wb") as output:
            final_url = urlparse(response.geturl())
            if final_url.scheme != "https" or not (
                final_url.hostname == "github.com"
                or (final_url.hostname or "").endswith(".githubusercontent.com")
            ):
                raise RuntimeError("Загрузка была перенаправлена на неизвестный сервер.")
            response_length = response.headers.get("Content-Length")
            if response_length and int(response_length) != size:
                raise RuntimeError("Размер пакета Ubuntu не совпадает с данными релиза.")
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                hasher.update(chunk)
                received += len(chunk)
                percent = min(99, received * 100 // size)
                if progress and percent != last_progress:
                    last_progress = percent
                    progress(percent)
            output.flush()
            os.fsync(output.fileno())
        if received != size:
            raise RuntimeError("Загружен неполный пакет Ubuntu.")
        expected_digest = digest.split(":", 1)[1].lower()
        if hasher.hexdigest().lower() != expected_digest:
            raise RuntimeError("Проверка целостности пакета Ubuntu не пройдена.")
        partial.replace(destination)
        if progress:
            progress(100)
        return destination
    except Exception:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise
