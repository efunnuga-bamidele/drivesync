from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pytest

from drivesync import updater


def release(**kw: object) -> updater.Release:
    base: dict[str, object] = {
        "version": "0.2.0",
        "notes": "",
        "page_url": "https://example/rel",
        "appimage_url": "https://example/DriveSync-0.2.0-x86_64.AppImage",
        "appimage_name": "DriveSync-0.2.0-x86_64.AppImage",
        "sums_url": "https://example/SHA256SUMS",
    }
    base.update(kw)
    return updater.Release(**base)  # type: ignore[arg-type]


class FakeResp(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}


def test_semver_compare() -> None:
    assert updater.is_newer("0.2.0", "0.1.9")
    assert updater.is_newer("v1.0.0", "0.9.9")
    assert not updater.is_newer("0.1.0", "0.1.0")
    assert not updater.is_newer("garbage", "0.1.0")


def test_parse_release_picks_assets() -> None:
    rel = updater.parse_release(
        {
            "tag_name": "v0.3.1",
            "html_url": "https://github.com/x/y/releases/tag/v0.3.1",
            "assets": [
                {"name": "SHA256SUMS", "browser_download_url": "https://dl/sums"},
                {
                    "name": "DriveSync-0.3.1-x86_64.AppImage",
                    "browser_download_url": "https://dl/app",
                },
                {"name": "source.zip", "browser_download_url": "https://dl/src"},
            ],
        }
    )
    assert rel.version == "0.3.1"
    assert rel.appimage_url == "https://dl/app" and rel.sums_url == "https://dl/sums"


def test_install_verifies_checksum_and_replaces(tmp_path: Path) -> None:
    target = tmp_path / "DriveSync.AppImage"
    target.write_bytes(b"old build")
    payload = b"new build" * 1000
    sums = f"{hashlib.sha256(payload).hexdigest()}  DriveSync-0.2.0-x86_64.AppImage\n".encode()
    seen: list[int] = []
    updater.install_update(
        release(),
        progress=lambda d, _t: seen.append(d),
        target=target,
        fetch=lambda _u: sums,
        stream=lambda _u: FakeResp(payload),
    )
    assert target.read_bytes() == payload
    assert target.stat().st_mode & 0o111
    assert seen and seen[-1] == len(payload)


def test_bad_checksum_leaves_old_file(tmp_path: Path) -> None:
    target = tmp_path / "DriveSync.AppImage"
    target.write_bytes(b"old build")
    sums = b"0" * 64 + b"  DriveSync-0.2.0-x86_64.AppImage\n"
    with pytest.raises(updater.UpdateError, match="checksum"):
        updater.install_update(
            release(), target=target, fetch=lambda _u: sums, stream=lambda _u: FakeResp(b"tampered")
        )
    assert target.read_bytes() == b"old build"
    assert not (tmp_path / "DriveSync.AppImage.download").exists()


def test_not_an_appimage_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APPIMAGE", raising=False)
    with pytest.raises(updater.UpdateError, match="AppImage"):
        updater.install_update(release())
