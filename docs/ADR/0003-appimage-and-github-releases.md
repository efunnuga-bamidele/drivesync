# ADR 0003 — Ship as an AppImage via GitHub Releases, with self-update

- **Status:** accepted (2026-12-09)

## Context
The target is the Aevora/Linux desktop. Users should not need Python, pip or rclone.

## Decision
- Freeze with PyInstaller (one-dir) and package as `DriveSync-<semver>-x86_64.AppImage`,
  built on Ubuntu 22.04 for wide glibc compatibility, with rclone bundled.
- A `v*.*.*` tag triggers the Release workflow: version/tag check → tests → build →
  smoke test → GitHub Release with `SHA256SUMS`.
- The app checks `releases/latest`, downloads the new AppImage, verifies its SHA-256
  against `SHA256SUMS`, and atomically replaces itself; then restarts the agent unit.
- Containers/Docker are not used: this is a desktop app.

## Consequences
- One file to download; updates are safe (verify-then-replace).
- AppImage size (~80 MB) is dominated by Qt.
