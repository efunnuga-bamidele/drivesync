"""Application settings: one ``config.toml`` holding general options and the folder list."""

from __future__ import annotations

import os
import tomllib
import uuid
from dataclasses import asdict, dataclass, field, fields
from enum import StrEnum
from pathlib import Path
from typing import Any

import tomli_w


class Mode(StrEnum):
    TWO_WAY = "two_way"
    BACKUP = "backup"


class Compare(StrEnum):
    SIZE_MODTIME = "size_modtime"
    CHECKSUM = "checksum"


DEFAULT_EXCLUDES: tuple[str, ...] = (
    "*.tmp",
    "*.part",
    "~$*",
    ".~lock.*#",
    ".Trash-*/**",
    "__pycache__/**",
    "node_modules/**",
)

# Decided by the agent at run time (stored in state.db), never written to config.toml.
RUNTIME_ONLY_FIELDS = frozenset({"needs_resync"})

MIN_INTERVAL_MINUTES = 1
MAX_INTERVAL_MINUTES = 7 * 24 * 60


def _xdg(var: str, default: str) -> Path:
    value = os.environ.get(var)
    return Path(value) if value else Path.home() / default


def config_dir() -> Path:
    override = os.environ.get("DRIVESYNC_CONFIG_DIR")
    return Path(override) if override else _xdg("XDG_CONFIG_HOME", ".config") / "drivesync"


def data_dir() -> Path:
    override = os.environ.get("DRIVESYNC_DATA_DIR")
    return Path(override) if override else _xdg("XDG_DATA_HOME", ".local/share") / "drivesync"


def runtime_dir() -> Path:
    override = os.environ.get("DRIVESYNC_RUNTIME_DIR")
    if override:
        return Path(override)
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    return Path(xdg) if xdg else data_dir()


def config_path() -> Path:
    return config_dir() / "config.toml"


def rclone_config_path() -> Path:
    return config_dir() / "rclone.conf"


def socket_path() -> Path:
    return runtime_dir() / "drivesync.sock"


def db_path() -> Path:
    return data_dir() / "state.db"


@dataclass
class FolderConfig:
    local_path: str
    remote_path: str
    mode: Mode = Mode.BACKUP
    interval_minutes: int = 15
    compare: Compare = Compare.SIZE_MODTIME
    mirror_deletions: bool = False
    versions: bool = True
    version_retention_days: int = 30
    excludes: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDES))
    enabled: bool = True
    needs_resync: bool = True
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    def __post_init__(self) -> None:
        # Qt widgets and TOML hand back plain strings; keep enum identity checks valid.
        self.mode = Mode(self.mode)
        self.compare = Compare(self.compare)

    @property
    def name(self) -> str:
        return Path(self.local_path).name or self.local_path

    def validate(self) -> list[str]:
        errors: list[str] = []
        local = Path(self.local_path).expanduser()
        if not self.local_path.strip():
            errors.append("Choose a folder on this computer.")
        elif not local.is_absolute():
            errors.append("The local folder must be a full path.")
        elif not local.is_dir():
            errors.append(f"The folder {local} does not exist.")
        remote = self.remote_path.strip().strip("/")
        if not remote:
            errors.append("Enter a Google Drive folder, e.g. Backups/Documents.")
        elif ".." in Path(remote).parts:
            errors.append("The Drive folder may not contain '..'.")
        if not MIN_INTERVAL_MINUTES <= self.interval_minutes <= MAX_INTERVAL_MINUTES:
            errors.append(f"Frequency must be between {MIN_INTERVAL_MINUTES} minute and 7 days.")
        if self.version_retention_days < 1:
            errors.append("Keep old versions for at least 1 day.")
        return errors


@dataclass
class GeneralConfig:
    remote_name: str = "gdrive"
    client_id: str = ""
    client_secret: str = ""
    bwlimit: str = ""
    notify_on_failure: bool = True
    notify_on_success: bool = False
    start_on_login: bool = True
    check_updates: bool = True
    max_parallel: int = 2
    scan_interval_minutes: int = 360
    skip_gdocs: bool = True

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.max_parallel < 1:
            errors.append("Run at least one sync at a time.")
        if self.scan_interval_minutes < 5:
            errors.append("File status scans must be at least 5 minutes apart.")
        if any(c.isspace() for c in self.remote_name):
            errors.append("The rclone remote name may not contain spaces.")
        return errors


@dataclass
class AppConfig:
    general: GeneralConfig = field(default_factory=GeneralConfig)
    folders: list[FolderConfig] = field(default_factory=list)

    def folder(self, folder_id: str) -> FolderConfig:
        for f in self.folders:
            if f.id == folder_id:
                return f
        raise KeyError(folder_id)

    def validate(self) -> list[str]:
        errors = self.general.validate()
        seen_local: set[str] = set()
        seen_remote: set[str] = set()
        for f in self.folders:
            errors.extend(f"{f.name}: {e}" for e in f.validate())
            local = str(Path(f.local_path).expanduser().resolve())
            remote = f.remote_path.strip().strip("/")
            if local in seen_local:
                errors.append(f"{f.name}: this folder is already in the list.")
            if remote in seen_remote:
                errors.append(f"{f.name}: another folder already uses Drive folder {remote}.")
            seen_local.add(local)
            seen_remote.add(remote)
        return errors

    # ---- persistence -------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "general": asdict(self.general),
            "folders": [
                {
                    k: (str(v) if isinstance(v, StrEnum) else v)
                    for k, v in asdict(f).items()
                    if k not in RUNTIME_ONLY_FIELDS
                }
                for f in self.folders
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppConfig:
        general_keys = {f.name for f in fields(GeneralConfig)}
        folder_keys = {f.name for f in fields(FolderConfig)} - RUNTIME_ONLY_FIELDS
        general = GeneralConfig(
            **{k: v for k, v in data.get("general", {}).items() if k in general_keys}
        )
        folders: list[FolderConfig] = []
        for raw in data.get("folders", []):
            clean = {k: v for k, v in raw.items() if k in folder_keys}
            if "mode" in clean:
                clean["mode"] = Mode(clean["mode"])
            if "compare" in clean:
                clean["compare"] = Compare(clean["compare"])
            folders.append(FolderConfig(**clean))
        return cls(general=general, folders=folders)

    @classmethod
    def load(cls, path: Path | None = None) -> AppConfig:
        path = path or config_path()
        if not path.exists():
            return cls()
        with path.open("rb") as fh:
            return cls.from_dict(tomllib.load(fh))

    def save(self, path: Path | None = None) -> None:
        path = path or config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".toml.tmp")
        tmp.write_bytes(tomli_w.dumps(self.to_dict()).encode())
        os.chmod(tmp, 0o600)  # may hold the Google client secret
        os.replace(tmp, path)
