"""Explicit, user-initiated release checks for M4Speech."""
from __future__ import annotations

import json
import re
from urllib.request import Request, urlopen

CURRENT_VERSION = "1.3.12"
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
    return {
        "current": CURRENT_VERSION,
        "latest": latest,
        "url": url,
        "available": _version_key(latest) > _version_key(CURRENT_VERSION),
    }
