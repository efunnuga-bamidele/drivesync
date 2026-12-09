# ADR 0002 — Background agent plus app window

- **Status:** accepted (2026-12-09)

## Context
Backups must keep running when the window is closed and after a reboot, and a crash in the
UI must never interrupt a sync.

## Decision
Split into two processes:
- **agent** (`drivesync agent`), run by a systemd *user* unit with linger enabled; it owns
  scheduling, rclone runs, `state.db` writes and notifications;
- **window** (PySide6), which edits `config.toml`, reads `state.db` (SQLite WAL) and sends
  commands over a 0600 Unix socket using one JSON object per line.
If systemd is unavailable, the window starts the agent as a detached process instead.
Run-time flags the agent decides (e.g. "bisync listings are ready") live in `state.db`,
never in `config.toml`, so the window and agent never race on the settings file.

## Consequences
- Simple, testable boundaries: the agent is pure Python with an injectable clock.
- Two processes to explain to users; the window shows a banner whenever the agent is down.
