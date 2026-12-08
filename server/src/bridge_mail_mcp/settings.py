"""Load, validate, and save settings.json.

Fail closed (hard rule 5): anything wrong with the file means read-only.
Two things are kept from an invalid file, because keeping them can only make
the server more restrictive or more useful without granting anything:

- `kill_switch: true`, if the file parses as a JSON object containing it.
- The `account` block, if that block on its own is valid. Account details are
  connection settings, not permissions.

Every writer validates before saving and writes atomically.
"""

import json
import os
import tempfile
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from importlib import resources
from pathlib import Path
from typing import Any, Final, Literal, cast

from jsonschema import Draft202012Validator

Profile = Literal["read_only", "organize", "custom"]
ImapSecurity = Literal["starttls", "ssl"]

SCHEMA_VERSION: Final = 1
MAX_SETTINGS_BYTES: Final = 64 * 1024
DEFAULT_KEYCHAIN_SERVICE: Final = "bridge_mail_mcp"
DEFAULT_DOWNLOAD_DIR: Final = "~/Downloads/BridgeMailMCP"
_MAX_PROBLEM_CHARS: Final = 200


@dataclass(frozen=True)
class Account:
    bridge_user: str
    imap_host: str
    imap_port: int
    imap_security: ImapSecurity
    keychain_service: str = DEFAULT_KEYCHAIN_SERVICE


@dataclass(frozen=True)
class Settings:
    kill_switch: bool = False
    profile: Profile = "read_only"
    enabled_tools: frozenset[str] = frozenset()
    account: Account | None = None
    blocked_folders: tuple[str, ...] = ()
    include_subjects: bool = False
    download_dir: str = DEFAULT_DOWNLOAD_DIR


DEFAULT_SETTINGS: Final = Settings()


@dataclass(frozen=True)
class LoadedSettings:
    """The settings the server should act on, and why, if they aren't the file's."""

    settings: Settings
    problem: str | None = None
    missing: bool = False

    @property
    def valid(self) -> bool:
        return self.problem is None


class SettingsError(Exception):
    """A settings file couldn't be saved. The message is shown to the user."""


def _load_schema() -> dict[str, Any]:
    text = resources.files("bridge_mail_mcp").joinpath("settings.schema.json").read_text("utf-8")
    return cast(dict[str, Any], json.loads(text))


SCHEMA: Final = _load_schema()
_VALIDATOR: Final = Draft202012Validator(SCHEMA)
_ACCOUNT_VALIDATOR: Final = Draft202012Validator(
    {"$defs": SCHEMA["$defs"], "$ref": "#/$defs/account"}
)


class _DuplicateKeyError(ValueError):
    pass


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKeyError(f"the setting {key!r} appears more than once")
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not allowed")


def parse_json(text: str) -> Any:
    """Parse JSON strictly: no duplicate keys, no NaN or Infinity."""
    return json.loads(
        text, object_pairs_hook=_reject_duplicate_keys, parse_constant=_reject_constant
    )


def validation_problem(document: Any) -> str | None:
    """Return a plain-language reason the document is invalid, or None if it is valid."""
    errors = sorted(_VALIDATOR.iter_errors(document), key=lambda e: list(e.absolute_path))
    if not errors:
        return None
    first = errors[0]
    where = ".".join(str(part) for part in first.absolute_path) or "the top level"
    message = first.message
    if len(message) > _MAX_PROBLEM_CHARS:
        message = message[:_MAX_PROBLEM_CHARS] + "..."
    return f"problem at {where}: {message}"


def _account_from(document: Any) -> Account | None:
    if not isinstance(document, Mapping):
        return None
    raw = document.get("account")
    if raw is None or any(True for _ in _ACCOUNT_VALIDATOR.iter_errors(raw)):
        return None
    return Account(
        bridge_user=raw["bridge_user"],
        imap_host=raw["imap_host"],
        imap_port=raw["imap_port"],
        imap_security=raw["imap_security"],
        keychain_service=raw["keychain_service"],
    )


def from_document(document: Mapping[str, Any]) -> Settings:
    """Build Settings from a document that has already passed validation."""
    tools = document.get("tools", {})
    return Settings(
        kill_switch=document["kill_switch"],
        profile=document["profile"],
        enabled_tools=frozenset(name for name, on in tools.items() if on),
        account=_account_from(document),
        blocked_folders=tuple(document.get("move", {}).get("blocked_folders", [])),
        include_subjects=document.get("activity", {}).get("include_subjects", False),
        download_dir=document.get("attachments", {}).get("download_dir", DEFAULT_DOWNLOAD_DIR),
    )


def to_document(settings: Settings) -> dict[str, Any]:
    """Turn Settings into the JSON document written to disk."""
    document: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "kill_switch": settings.kill_switch,
        "profile": settings.profile,
        "tools": {name: True for name in sorted(settings.enabled_tools)},
    }
    if settings.account is not None:
        document["account"] = {
            "bridge_user": settings.account.bridge_user,
            "imap_host": settings.account.imap_host,
            "imap_port": settings.account.imap_port,
            "imap_security": settings.account.imap_security,
            "keychain_service": settings.account.keychain_service,
        }
    document["move"] = {"blocked_folders": list(settings.blocked_folders)}
    document["activity"] = {"include_subjects": settings.include_subjects}
    document["attachments"] = {"download_dir": settings.download_dir}
    return document


def _fail_closed(problem: str, document: Any = None) -> LoadedSettings:
    kill_switch = isinstance(document, Mapping) and document.get("kill_switch") is True
    fallback = replace(DEFAULT_SETTINGS, kill_switch=kill_switch, account=_account_from(document))
    return LoadedSettings(settings=fallback, problem=problem)


def load(path: Path) -> LoadedSettings:  # noqa: PLR0911 - one early return per failure mode
    """Read settings from `path`. Never raises; problems resolve to read-only."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_SETTINGS_BYTES + 1)
    except FileNotFoundError:
        return LoadedSettings(
            settings=DEFAULT_SETTINGS,
            problem="the settings file doesn't exist yet. Run: bridge-mail-mcp setup",
            missing=True,
        )
    except OSError as exc:
        return _fail_closed(f"the settings file can't be read ({exc.strerror or 'unknown error'})")
    if len(raw) > MAX_SETTINGS_BYTES:
        return _fail_closed(f"the settings file is larger than {MAX_SETTINGS_BYTES} bytes")
    try:
        document = parse_json(raw.decode("utf-8"))
    except UnicodeDecodeError:
        return _fail_closed("the settings file isn't UTF-8 text")
    except RecursionError:
        return _fail_closed("the settings file is nested too deeply")
    except ValueError as exc:
        return _fail_closed(f"the settings file isn't valid JSON ({exc})")
    problem = validation_problem(document)
    if problem is not None:
        return _fail_closed(problem, document)
    return LoadedSettings(settings=from_document(document))


def save(path: Path, settings: Settings) -> None:
    """Validate and write settings atomically, readable only by the user."""
    document = to_document(settings)
    problem = validation_problem(document)
    if problem is not None:
        raise SettingsError(f"Not saved, because the result would be invalid: {problem}")
    text = json.dumps(document, indent=2) + "\n"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".settings.", suffix=".tmp")
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        temp_path.chmod(0o600)
        temp_path.replace(path)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


@dataclass
class SettingsStore:
    """Settings for a running server, reloaded whenever the file changes.

    `current()` is called at the start of every tool call (hard rule 4).
    """

    path: Path
    _loaded: LoadedSettings | None = field(default=None, init=False)
    _stamp: tuple[int, int, int] | None = field(default=None, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def _file_stamp(self) -> tuple[int, int, int] | None:
        try:
            info = self.path.stat()
        except OSError:
            return None
        return (info.st_mtime_ns, info.st_size, info.st_ino)

    def current(self) -> LoadedSettings:
        with self._lock:
            stamp = self._file_stamp()
            if self._loaded is None or stamp != self._stamp:
                self._loaded = load(self.path)
                self._stamp = stamp
            return self._loaded
