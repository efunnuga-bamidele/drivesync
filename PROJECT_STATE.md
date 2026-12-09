# Project state

**Version:** 0.1.1 (unreleased) · **Branch:** `feat/drivesync-v0.1` · **Updated:** 2026-12-09

## Done
- Sync engine on rclone: one-way backup (copy/sync + versions), two-way (bisync), checks,
  version clean-up; only new/changed files are transferred.
- Background agent: per-folder schedules, run now, pause/resume, cancel, reload,
  notifications, systemd user service, JSON-line socket API, `drivesync ctl` CLI.
- App window: Folders, Files (per-file status tree), Activity, Settings; tray icon;
  Google sign-in via rclone OAuth; storage quota; update check + verified self-update.
- AppImage build script (bundled, checksum-verified rclone); CI and Release workflows.
- Tests: unit + integration (real rclone vs local folder) + offscreen GUI smoke tests.
- Security review fixes: private config/token files from the first byte, single-agent lock,
  overlapping/unsafe Drive targets refused (also for hand-edited configs), systemd-safe
  quoting, fsync before self-update swap, bounded control-socket reads.

## Next
- First tagged release (v0.1.0) once tested on the Aevora laptop with a real Google account.
- Ideas: pause on battery / metered network, restore-a-version dialog, per-folder speed limit.

## Known limits
- While you sign in with your *own* Google client ID, its secret is briefly visible to other
  local users in the process list (rclone takes it as an argument). Single-user laptops are
  unaffected; the secret is not a password and only identifies the app to Google.
- Each folder needs its own separate Drive folder; overlapping targets are refused.
- Google Docs/Sheets/Slides are skipped by default (not normal files).
- File status for very large folders refreshes on the scan schedule, not live.
