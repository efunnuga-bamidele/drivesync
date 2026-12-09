# Project state

**Version:** 0.1.0 (unreleased) · **Branch:** `feat/drivesync-v0.1` · **Updated:** 2026-12-09

## Done
- Sync engine on rclone: one-way backup (copy/sync + versions), two-way (bisync), checks,
  version clean-up; only new/changed files are transferred.
- Background agent: per-folder schedules, run now, pause/resume, cancel, reload,
  notifications, systemd user service, JSON-line socket API, `drivesync ctl` CLI.
- App window: Folders, Files (per-file status tree), Activity, Settings; tray icon;
  Google sign-in via rclone OAuth; storage quota; update check + verified self-update.
- AppImage build script (bundled, checksum-verified rclone); CI and Release workflows.
- Tests: unit + integration (real rclone vs local folder) + offscreen GUI smoke tests.

## Next
- First tagged release (v0.1.0) once tested on the Aevora laptop with a real Google account.
- Ideas: pause on battery / metered network, restore-a-version dialog, per-folder speed limit.

## Known limits
- Google Docs/Sheets/Slides are skipped by default (not normal files).
- File status for very large folders refreshes on the scan schedule, not live.
