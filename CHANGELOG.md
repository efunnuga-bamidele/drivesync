# Changelog

All notable changes are documented here. Versions follow [SemVer](https://semver.org).

## [0.1.1] — unreleased
### Fixed
- Start-up warning "Failed to register with host portal … App info not found for
  'drivesync'": the AppImage now adds DriveSync (with its icon) to your applications
  menu on first launch, and refreshes the entry if the AppImage is moved.

## [0.1.0] — unreleased
### Added
- Folder list with per-folder mode (one-way backup or two-way sync), frequency, change
  detection (size+time or checksum), exclusions, optional old versions with retention.
- Uploads only new or changed files; optional mirroring of deletions for backups.
- Files tab showing every file's sync status; Activity tab with run history.
- Background agent as a systemd user service; tray icon; desktop notifications on failure.
- Google account connection, storage quota, upload speed limit (with schedules).
- AppImage with bundled rclone; update check and SHA-256-verified self-update.
### Security
- Settings and Google token files are private (0600, folder 0700) from the first byte.
- Only one background agent can run per user (lock file), even after a crash.
- Drive targets that overlap another folder (or its `.versions`) or contain `.`/`..` are
  refused by the app and by the agent.
