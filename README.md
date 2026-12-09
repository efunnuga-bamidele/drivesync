# DriveSync

Back up and sync folders on your Linux desktop with **Google Drive** — with a proper app
window, a tray icon, and syncing that keeps going in the background.

Google has no official Drive app for Linux. DriveSync gives you one, built on the
battle-tested [rclone](https://rclone.org) engine.

## What it does

- **Choose your folders** and, for each, where it goes on Drive, how often it syncs
  (every few minutes up to once a week), and which files to skip.
- **Only new or changed files are uploaded.** Files whose size and modified time (or
  checksum, if you choose) already match Drive are never copied again.
- **Two modes per folder**
  - *One-way backup* — laptop → Drive. Optionally keep files on Drive even after you
    delete them locally.
  - *Two-way sync* — laptop ↔ Drive, changes flow both ways; conflicts keep both copies.
- **Old versions (optional)** — when a file is changed or deleted, the previous copy is
  kept in `<Drive folder>.versions/<date>/` and cleaned up after the days you set.
- **See every file's status** — synced ✅, waiting ⏳, only on Drive ☁, conflict ⚠, error ❌.
- **Activity history** with what each run uploaded, updated and deleted.
- **Desktop notifications** when a sync fails; upload **speed limit** (also by time of day).
- **Keeps running** after you close the window and after a restart (systemd user service).
- **Self-updating AppImage** — new versions from GitHub Releases, SHA-256 verified.

## Install

1. Download `DriveSync-<version>-x86_64.AppImage` from
   [Releases](https://github.com/efunnuga-bamidele/drivesync/releases).
2. Check it (optional): `sha256sum -c SHA256SUMS`
3. Make it executable and run it:
   ```bash
   chmod +x DriveSync-*-x86_64.AppImage
   mv DriveSync-*-x86_64.AppImage ~/Applications/DriveSync.AppImage
   ~/Applications/DriveSync.AppImage
   ```

rclone is included in the AppImage — nothing else to install.

## First run (3 steps)

1. **Settings → Connect Google account.** Your browser opens; sign in and click *Allow*.
2. **Folders → Add folder.** Pick a folder (e.g. `~/Documents`); the Drive folder is
   suggested as `Backups/Documents`. Choose the mode and how often. Each folder needs its
   own Drive folder — DriveSync refuses targets that overlap, so one folder's sync or
   clean-up can never touch another's files.
3. Leave **"Keep syncing in the background, also after restart"** ticked (it is by
   default). Done — you can close the window.

### Recommended: your own Google client ID (free, 5 minutes)

rclone's shared Google key is rate-limited for everyone. For large folders, create your
own client ID following [rclone's guide](https://rclone.org/drive/#making-your-own-client-id),
paste the ID and secret in **Settings → Google account**, then click **Reconnect**.

## Command line

```bash
drivesync                    # open the app (default)
drivesync ctl status         # what the background agent is doing
drivesync ctl run_now        # sync all folders now  (--folder <id> for one)
drivesync ctl pause --minutes 60 | resume | reload
drivesync install-service    # (re)install the background agent
drivesync uninstall-service
```

## Where things are kept

| What | Where |
|---|---|
| Settings (`config.toml`, mode 0600) | `~/.config/drivesync/` |
| Google sign-in token (`rclone.conf`, 0600) | `~/.config/drivesync/` |
| History and file status (`state.db`), logs | `~/.local/share/drivesync/` |
| Background service | `~/.config/systemd/user/drivesync-agent.service` |
| Applications-menu entry and icon (added on first launch) | `~/.local/share/applications/drivesync.desktop` |

## Development

```bash
git clone https://github.com/efunnuga-bamidele/drivesync && cd drivesync
python3 -m venv .venv && . .venv/bin/activate
make install          # app + dev tools
make check            # lint, type-check, tests (tests need rclone: see .env.example)
make run              # open the app
make appimage         # build dist/DriveSync-<version>-x86_64.AppImage
```

Tests run real rclone against a local folder standing in for Google Drive, so no Google
account is needed. See [docs/RUNBOOK.md](docs/RUNBOOK.md) for operations and releases, and
[docs/ADR](docs/ADR) for the design decisions.

## Licence

MIT. rclone is MIT-licensed and bundled unmodified.
