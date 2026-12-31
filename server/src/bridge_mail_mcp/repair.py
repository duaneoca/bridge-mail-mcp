"""Pausing, and repairing an invalid settings file by pausing.

`bridge-mail-mcp pause` and the app's Repair button (`app repair`) both use
`pause`: it turns the kill switch on, and if the file is invalid it first
copies it to a backup, then replaces it with a valid, paused one. Only the
account section and which folders the assistant can read are kept from an
invalid file; everything else goes back to the defaults, so a repair never
lets the assistant do more than before. When the file's read section can't
be told, no folder is readable until the user chooses (decision 0029).
"""

import os
import shutil
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from bridge_mail_mcp.settings import Account, Settings, load, save, settings_lock


class BackupError(Exception):
    """The invalid file couldn't be backed up, so it wasn't changed."""

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


@dataclass(frozen=True)
class Paused:
    """What `pause` did."""

    # Where the invalid file was copied, or None if it was valid or missing.
    backup: Path | None
    # The account kept from the invalid file, if it had a readable one.
    kept_account: Account | None
    # True when an invalid file was replaced and no folder is readable now,
    # because its read section said so or couldn't be told.
    nothing_readable: bool = False


def nothing_readable(settings: Settings) -> bool:
    """Whether these settings let the assistant read no folder at all."""
    read = settings.read
    return read is not None and read.mode == "only" and not read.readable_folders


def back_up(path: Path) -> Path:
    """Copy the file to a new, never-overwritten, owner-only backup next to it."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    for attempt in range(100):
        suffix = f"-{attempt}" if attempt else ""
        backup = path.with_name(f"{path.name}.invalid-{stamp}{suffix}")
        try:
            fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as target, path.open("rb") as source:
            shutil.copyfileobj(source, target)
        return backup
    raise FileExistsError(f"too many backups named {path.name}.invalid-{stamp}")


def pause(path: Path) -> Paused:
    """Turn the kill switch on. Works even when the settings file is invalid.

    An invalid file is copied to a backup first, then replaced atomically, so
    there is never a moment with no settings file. Raises `BackupError` if the
    backup fails, and what `save` raises if writing fails.
    """
    with settings_lock(path):
        loaded = load(path)
        backup: Path | None = None
        kept: Account | None = None
        if loaded.problem is not None and not loaded.missing:
            try:
                backup = back_up(path)
            except OSError as exc:
                raise BackupError(str(exc.strerror or exc)) from exc
            kept = loaded.settings.account
        paused = replace(loaded.settings, kill_switch=True, locked=None)
        save(path, paused)
    return Paused(
        backup=backup,
        kept_account=kept,
        nothing_readable=backup is not None and nothing_readable(paused),
    )
