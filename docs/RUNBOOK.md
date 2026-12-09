# DriveSync runbook

## Architecture in one paragraph

The **app window** (PySide6) edits `~/.config/drivesync/config.toml` and reads
`~/.local/share/drivesync/state.db`. The **agent** (`drivesync agent`, run by the systemd
user unit `drivesync-agent.service`) owns all syncing: it schedules each folder, runs
rclone, records results in `state.db`, and sends desktop notifications. They talk over a
Unix socket at `$XDG_RUNTIME_DIR/drivesync.sock` (JSON lines; commands `ping`, `status`,
`run_now`, `scan`, `cancel`, `pause`, `resume`, `reload`).

```mermaid
flowchart LR
  GUI[App window] -- config.toml --> CFG[(Config)]
  GUI -- socket --> AG[Agent]
  AG --> RC[rclone] --> GD[(Google Drive)]
  AG --> DB[(state.db)] --> GUI
```

## Everyday checks

| Question | Command |
|---|---|
| Is the agent running? | `systemctl --user status drivesync-agent` |
| What is it doing? | `drivesync ctl status` |
| Agent log | `journalctl --user -u drivesync-agent -f` or `~/.local/share/drivesync/agent.log` |
| Start / stop | `systemctl --user start|stop drivesync-agent` |
| Reinstall the service (e.g. AppImage moved) | `drivesync install-service` |

## Common problems

**"Background sync is not running" banner** — click *Start background sync*, or run
`drivesync install-service`. If you moved the AppImage, reinstall the service so it points
at the new path.

**Google rate limits (403 / "rate limit exceeded")** — add your own client ID
(README → *Recommended*), then Settings → Reconnect. Syncs retry on the next interval.

**"Safety stop" on a two-way folder** — rclone found that most or all files changed at
once (e.g. a drive was remounted or a folder emptied) and refused to mirror it. Check the
folder. If the change is genuine, select the folder and click **Force next run**.

**Two-way sync needs a rebuild** — if bisync's listings are damaged, the agent runs one
`--resync` automatically (it merges both sides and deletes nothing). To force a rebuild
yourself, edit the folder and change its mode or path and change it back, or delete
`~/.local/share/drivesync/bisync/<folder-id>/`.

**Sign-in expired / revoked** — Settings → Reconnect.

**Restore an older version of a file** — on Google Drive, open
`<your Drive folder>.versions/<date>/` and download the copy you need.

## Backups of DriveSync itself

Only `~/.config/drivesync/` matters (settings + sign-in token). `state.db` is history and
can be deleted safely; it is rebuilt on the next scan.

## Releasing a new version

1. On a `release/x.y.z` branch, bump the version in **both** `pyproject.toml` and
   `src/drivesync/__init__.py`, and add the entry to `CHANGELOG.md`.
2. `make check` must be green. Open a PR to `main` and merge it.
3. Tag and push:
   ```bash
   git checkout main && git pull
   git tag -a vX.Y.Z -m "DriveSync vX.Y.Z"
   git push origin vX.Y.Z
   ```
4. The **Release** workflow refuses tags that don't match the package version, runs the
   tests, builds the AppImage with a checksum-verified rclone, smoke-tests it, and
   publishes it with `SHA256SUMS`. Installed copies see the update in
   Settings → *Check now* (or automatically at start-up).

## Uninstall

```bash
drivesync uninstall-service
rm -rf ~/.config/drivesync ~/.local/share/drivesync   # settings, token, history
rm ~/Applications/DriveSync.AppImage
rm ~/.local/share/applications/drivesync.desktop \
   ~/.local/share/icons/hicolor/scalable/apps/drivesync.svg   # menu entry + icon
```
Your files on this computer and on Google Drive are not touched.
