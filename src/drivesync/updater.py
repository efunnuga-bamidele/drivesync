"""Update check and self-update for the AppImage build, via GitHub Releases.

The new AppImage is only installed after its SHA-256 matches the release's
``SHA256SUMS`` file; the old file is replaced atomically.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from drivesync import REPO, __version__

API = f"https://api.github.com/repos/{REPO}/releases/latest"
APPIMAGE_RE = re.compile(r"^DriveSync-.*-x86_64\.AppImage$")
TIMEOUT = 20


class UpdateError(RuntimeError):
    pass


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    page_url: str
    appimage_url: str | None
    appimage_name: str | None
    sums_url: str | None


def parse_semver(text: str) -> tuple[int, int, int]:
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", text.strip())
    if not m:
        raise ValueError(f"not a version: {text!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def is_newer(candidate: str, current: str = __version__) -> bool:
    try:
        return parse_semver(candidate) > parse_semver(current)
    except ValueError:
        return False


def parse_release(data: dict[str, object]) -> Release:
    assets = data.get("assets") or []
    appimage = sums = None
    for a in assets if isinstance(assets, list) else []:
        name = str(a.get("name", ""))
        if APPIMAGE_RE.match(name):
            appimage = a
        elif name == "SHA256SUMS":
            sums = a
    return Release(
        version=str(data.get("tag_name", "")).lstrip("v"),
        notes=str(data.get("body") or ""),
        page_url=str(data.get("html_url") or f"https://github.com/{REPO}/releases"),
        appimage_url=str(appimage["browser_download_url"]) if appimage else None,
        appimage_name=str(appimage["name"]) if appimage else None,
        sums_url=str(sums["browser_download_url"]) if sums else None,
    )


def _get(url: str) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"DriveSync/{__version__}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return bytes(resp.read())


def check_latest() -> Release | None:
    """Returns the latest release if it is newer than this build, else None."""
    try:
        data = json.loads(_get(API))
    except Exception as exc:
        raise UpdateError(f"Could not check for updates: {exc}") from exc
    release = parse_release(data)
    return release if is_newer(release.version) else None


def expected_hash(sums_text: str, filename: str) -> str:
    for line in sums_text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == filename:
            return parts[0].lower()
    raise UpdateError(f"{filename} is not listed in SHA256SUMS")


def running_appimage() -> Path | None:
    value = os.environ.get("APPIMAGE")
    return Path(value) if value else None


def install_update(
    release: Release,
    progress: Callable[[int, int], None] | None = None,
    target: Path | None = None,
    fetch: Callable[[str], bytes] = _get,
    stream: Callable[[str], Any] | None = None,
) -> Path:
    target = target or running_appimage()
    if target is None:
        raise UpdateError("Self-update only works for the AppImage. Use your package manager.")
    if not (release.appimage_url and release.sums_url and release.appimage_name):
        raise UpdateError("This release has no AppImage or checksum file.")
    want = expected_hash(fetch(release.sums_url).decode(), release.appimage_name)

    tmp = target.with_name(target.name + ".download")
    digest = hashlib.sha256()
    opener = stream or (
        lambda url: urllib.request.urlopen(
            urllib.request.Request(url, headers={"User-Agent": f"DriveSync/{__version__}"}),
            timeout=TIMEOUT,
        )
    )
    try:
        with opener(release.appimage_url) as resp, tmp.open("wb") as out:
            total = int(resp.headers.get("Content-Length", 0) or 0)
            done = 0
            while chunk := resp.read(1 << 16):
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
            out.flush()
            os.fsync(out.fileno())  # never swap in a file that a power cut could truncate
        if digest.hexdigest() != want:
            raise UpdateError("Downloaded file failed the checksum check; nothing was changed.")
        os.chmod(tmp, 0o755)
        os.replace(tmp, target)
        dir_fd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if tmp.exists():
            tmp.unlink()
    return target
