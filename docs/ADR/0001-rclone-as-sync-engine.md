# ADR 0001 — rclone is the sync engine

- **Status:** accepted (2026-12-09)

## Context
DriveSync must upload only new or changed files, support two-way sync, keep old versions,
limit bandwidth and cope with Google Drive's API quirks (rate limits, Google Docs, duplicate
names). Writing a Drive client from scratch would take months to reach that level.

## Decision
Use rclone (MIT) as a subprocess and drive it with its JSON log output:
- one-way backup → `rclone copy` (or `sync` when deletions are mirrored) with `--backup-dir`
  for versions;
- two-way → `rclone bisync` with `--resilient --recover --conflict-resolve newer` and
  `--backup-dir2` for versions; the first run uses `--resync`, which never deletes;
- file status → `rclone check --combined -`; version clean-up → `delete --min-age` + `rmdirs`.
The AppImage bundles a pinned, checksum-verified rclone (minimum supported: 1.66).

## Consequences
- Change detection, retries and Drive specifics are rclone's well-tested code.
- We depend on rclone's log message wording; it is covered by parser unit tests and by
  integration tests that run the real binary.
