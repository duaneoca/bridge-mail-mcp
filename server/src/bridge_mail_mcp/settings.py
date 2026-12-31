"""Load, validate, and save settings.json.

Fail closed (hard rule 5): if the file is missing, unreadable, or invalid,
the settings come back locked and every tool refuses. Nothing from a bad
file is trusted to grant access. The `account` block is kept when that block
on its own is valid, only so `pause` can write a clean file that keeps the
connection details. It grants nothing, because a locked server runs no tool.

Every writer validates before saving, holds the settings lock while it reads
and writes, and writes atomically.
"""

import json
import os
import re
import tempfile
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from importlib import resources
from pathlib import Path
from typing import Any, Final, Literal, cast

from jsonschema import Draft202012Validator, validators

from bridge_mail_mcp import fixes, paths

Profile = Literal["read_only", "organize", "custom"]
RemoteProfile = Literal["read_only", "organize"]
ImapSecurity = Literal["starttls", "ssl"]
ReadMode = Literal["all", "all_except", "only"]
LockReason = Literal["missing", "invalid"]

SCHEMA_VERSION: Final = 1
# Files with a remote section are version 2, so an older server or app, which
# doesn't know remote access, refuses them instead of misreading them.
REMOTE_SCHEMA_VERSION: Final = 2
# Files with a read section are version 3, so a server or app from before
# 0.4.0 refuses them, which is safer than ignoring which folders are private
# (decision 0029).
READ_SCHEMA_VERSION: Final = 3
DEFAULT_REMOTE_PORT: Final = 8765
MAX_SETTINGS_BYTES: Final = 64 * 1024
DEFAULT_KEYCHAIN_SERVICE: Final = "bridge_mail_mcp"
DEFAULT_DOWNLOAD_DIR: Final = "~/Downloads/BridgeMailMCP"
MAX_NESTING: Final = 8
# JSON has no comments, so every saved file starts with this note instead.
# It is ignored on load; a hand-edited note is harmless.
ABOUT: Final = (
    "Settings for bridge-mail-mcp. Every setting is explained at "
    "https://github.com/duaneoca/bridge-mail-mcp/blob/main/docs/configuration.md "
    "Edit with care: if this file has any mistake, every tool refuses until it is fixed. "
    "To change settings safely, use: bridge-mail-mcp settings"
)
LOCK_FILE_NAME: Final = ".settings.lock"
_MAX_PROBLEM_CHARS: Final = 200
# Tools the schema reserves but that haven't shipped. Their switches are
# ignored on load, so a hand-edited `true` can't arm a tool in a later release.
RESERVED_TOOLS: Final = frozenset({"download_attachment"})
_KEYCHAIN_SERVICE: Final = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_CONTROL_CHARACTER: Final = re.compile(r"[\x00-\x1f\x7f]")
# remote.public_url and remote.issuer are compared exactly, as text, with the
# token's audience and issuer and the Host header, so the rule only accepts
# one spelling of each address. See is_https_url. The Swift app checks the
# same rule code point by code point.
_URL_HOST_CHARACTERS: Final = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-")
_URL_PATH_CHARACTERS: Final = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._~!$&'()*+,;=:@%/-"
)
_HEX_DIGITS: Final = frozenset("0123456789abcdefABCDEF")
_MAX_URL_PORT: Final = 65535
_DEFAULT_HTTPS_PORT: Final = 443
_MAX_LABEL: Final = 63
_MAX_PORT_DIGITS: Final = 5
# JSON can spell half of a UTF-16 pair as an escape such as \ud800. Python
# keeps it as a lone surrogate, which isn't a real character: it can't be
# encoded as UTF-8, and the Swift app can't hold it. Treated like bytes that
# aren't UTF-8, so the file is invalid.
_SURROGATE: Final = re.compile("[\ud800-\udfff]")
LONE_SURROGATE_PROBLEM: Final = (
    "the settings file has a \\u escape for half of a character pair "
    "(\\ud800 to \\udfff on its own), which isn't text"
)


@dataclass(frozen=True)
class Account:
    bridge_user: str
    imap_host: str
    imap_port: int
    imap_security: ImapSecurity
    keychain_service: str = DEFAULT_KEYCHAIN_SERVICE


@dataclass(frozen=True)
class Remote:
    """Remote access settings. See docs/configuration.md#remote."""

    enabled: bool = False
    public_url: str | None = None
    issuer: str | None = None
    allowed_subjects: tuple[str, ...] = ()
    max_profile: RemoteProfile = "read_only"
    port: int = DEFAULT_REMOTE_PORT

    @property
    def missing_for_start(self) -> tuple[str, ...]:
        """What must be set before remote access can be switched on. Empty when ready."""
        missing = []
        if self.public_url is None:
            missing.append("remote.public_url")
        if self.issuer is None:
            missing.append("remote.issuer")
        if not self.allowed_subjects:
            missing.append("remote.allowed_subjects")
        return tuple(missing)


@dataclass(frozen=True)
class Read:
    """Which folders the assistant can read. See docs/configuration.md#read.

    Each mode keeps its own list, so switching modes never turns the private
    list of one into the allowed list of the other. The rule itself is
    `policy.can_read`.
    """

    mode: ReadMode = "all"
    hidden_folders: tuple[str, ...] = ()
    readable_folders: tuple[str, ...] = ()


# What a damaged settings file is given when its read section can't be told:
# no folder is readable until the user chooses. Resetting it to every folder
# would reveal private mail (hard rule 5).
NOTHING_READABLE: Final = Read(mode="only")


@dataclass(frozen=True)
class Settings:
    kill_switch: bool = False
    profile: Profile = "read_only"
    enabled_tools: frozenset[str] = frozenset()
    account: Account | None = None
    blocked_folders: tuple[str, ...] = ()
    include_subjects: bool = False
    download_dir: str = DEFAULT_DOWNLOAD_DIR
    # None when the file has no remote section: remote access is off.
    remote: Remote | None = None
    # None when the file has no read section: every folder is readable.
    read: Read | None = None
    # Set only by load() when the file is missing or bad. Never read from or
    # written to the file. A locked server refuses every tool.
    locked: LockReason | None = None
    # Set only by the guard, when the menu bar app isn't running (decision
    # 0032). Never read from or written to the file. Every tool refuses.
    app_closed: bool = False


DEFAULT_SETTINGS: Final = Settings()


@dataclass(frozen=True)
class LoadedSettings:
    """The settings the server should act on, and why, if they aren't the file's."""

    settings: Settings
    problem: str | None = None
    missing: bool = False

    def __post_init__(self) -> None:
        # Fail closed by construction: a problem always comes with a lock, and
        # a lock always comes with a problem.
        if (self.problem is None) != (self.settings.locked is None):
            raise ValueError("LoadedSettings must be locked exactly when there is a problem")

    @property
    def valid(self) -> bool:
        return self.problem is None


class SettingsError(Exception):
    """A settings file couldn't be saved. The message is shown to the user."""


def _load_schema() -> dict[str, Any]:
    text = resources.files("bridge_mail_mcp").joinpath("settings.schema.json").read_text("utf-8")
    return cast(dict[str, Any], json.loads(text))


def _is_strict_integer(_checker: Any, instance: Any) -> bool:
    # JSON Schema counts 1143.0 as an integer. Settings never hold fractions,
    # so a number written with a decimal point or exponent is the wrong type.
    return isinstance(instance, int) and not isinstance(instance, bool)


_StrictValidator: Final = validators.extend(  # type: ignore[no-untyped-call]
    Draft202012Validator,
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine("integer", _is_strict_integer),
)
SCHEMA: Final = _load_schema()
_VALIDATOR: Final = _StrictValidator(SCHEMA)
_ACCOUNT_VALIDATOR: Final = _StrictValidator({"$defs": SCHEMA["$defs"], "$ref": "#/$defs/account"})
_READ_VALIDATOR: Final = _StrictValidator({"$defs": SCHEMA["$defs"], "$ref": "#/$defs/read"})


class _DuplicateKeyError(ValueError):
    def __init__(self, key: str) -> None:
        super().__init__(f"the setting {_shorten(key)!r} appears more than once")
        self.key = key


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKeyError(key)
        result[key] = value
    return result


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not allowed")


def _duplicate_location(text: str, key: str) -> str:
    """Where a duplicated setting name is written, as precisely as the text allows.

    With exactly two places it names the second. With more (the same name can
    be used in different sections) it lists them all, so it never points at
    the wrong one. If the name was written with escapes, it says nothing.
    """
    pattern = re.compile(re.escape(json.dumps(key)) + r"\s*:")
    lines = [text.count("\n", 0, match.start()) + 1 for match in pattern.finditer(text)]
    if len(lines) < 2:  # noqa: PLR2004 - a duplicate means at least two
        return ""
    if len(lines) == 2:  # noqa: PLR2004
        return f" (again on line {lines[1]})"
    shown = ", ".join(str(line) for line in lines[:MAX_PROBLEMS_SHOWN])
    more = ", and more" if len(lines) > MAX_PROBLEMS_SHOWN else ""
    return f" (it's written on lines {shown}{more})"


def parse_json(text: str) -> Any:
    """Parse JSON strictly: no duplicate keys, no NaN or Infinity.

    Raises ValueError with a message that says where the problem is.
    """
    try:
        return json.loads(
            text, object_pairs_hook=_reject_duplicate_keys, parse_constant=_reject_constant
        )
    except json.JSONDecodeError as exc:
        raise ValueError(f"line {exc.lineno}, column {exc.colno}: {exc.msg}") from exc
    except _DuplicateKeyError as exc:
        raise ValueError(f"{exc}{_duplicate_location(text, exc.key)}") from exc
    except ValueError as exc:
        if "integer string conversion" in str(exc):
            raise ValueError("a number in the file is far too long") from exc
        raise


def nesting_depth(document: Any) -> int:
    """How deeply objects and arrays nest. Iterative, so it can't overflow the stack."""
    deepest = 0
    pending: list[tuple[Any, int]] = [(document, 0)]
    while pending:
        value, depth = pending.pop()
        if isinstance(value, Mapping):
            children: Any = value.values()
        elif isinstance(value, list):
            children = value
        else:
            continue
        deepest = max(deepest, depth + 1)
        pending.extend((child, depth + 1) for child in children)
    return deepest


def _shorten(message: str) -> str:
    if len(message) > _MAX_PROBLEM_CHARS:
        return message[:_MAX_PROBLEM_CHARS] + "..."
    return message


def _is_url_host(host: str) -> bool:
    """A lower-case DNS name: two or more labels, never an IP address."""
    labels = host.split(".")
    if len(labels) < 2:  # noqa: PLR2004 - a name with at least one dot
        return False
    for label in labels:
        if not 1 <= len(label) <= _MAX_LABEL or not set(label) <= _URL_HOST_CHARACTERS:
            return False
        if label[0] == "-" or label[-1] == "-":
            return False
    # Every top-level domain starts with a letter. This refuses 127.0.0.1,
    # 2130706433, and 0x7f.1, which resolvers read as addresses.
    return labels[-1][0].isalpha()


def _is_url_port(port: str) -> bool:
    """1 to 65535 without leading zeros, and never 443, which is the default."""
    if not 1 <= len(port) <= _MAX_PORT_DIGITS or not port.isascii() or not port.isdigit():
        return False
    if port[0] == "0":
        return False
    return 1 <= int(port) <= _MAX_URL_PORT and int(port) != _DEFAULT_HTTPS_PORT


def _is_url_path(path: str) -> bool:
    """A path in one spelling only: no dot segments, no //, only valid escapes."""
    if not set(path) <= _URL_PATH_CHARACTERS or "//" in path:
        return False
    for index, char in enumerate(path):
        if char == "%":
            escape = path[index + 1 : index + 3]
            if len(escape) != 2 or not set(escape) <= _HEX_DIGITS:  # noqa: PLR2004
                return False
            if escape.lower() == "2e":  # an escaped dot could make a dot segment
                return False
    return all(segment not in (".", "..") for segment in path.split("/"))


def is_https_url(text: str) -> bool:
    """Whether `text` meets the rule for remote.public_url and remote.issuer.

    `https://`, a lower-case host name (not an IP address), an optional port
    other than 443, and an optional path. No user name, query, or fragment,
    and nothing outside ASCII. See shared/settings-vectors/README.md.
    """
    scheme = "https://"
    if not text.startswith(scheme):
        return False
    rest = text[len(scheme) :]
    authority, slash, path = rest.partition("/")
    host, colon, port = authority.partition(":")
    if not _is_url_host(host) or (colon and not _is_url_port(port)):
        return False
    return not slash or _is_url_path(slash + path)


_URL_PROBLEM: Final = (
    "should be an https:// address with a lower-case host name, no user name, ? or #, "
    "and only letters, digits, and URL punctuation. See docs/configuration.md"
)
_INCOMPLETE_PROBLEM: Final = (
    "can't be true until remote.public_url, remote.issuer, and remote.allowed_subjects are set"
)


def _remote_text_problems(remote: Mapping[str, Any]) -> list[str]:
    """Checks the schema's regex dialect can't express exactly, in the file's order."""
    problems = [
        f"remote.{name}: {_URL_PROBLEM}"
        for name in ("public_url", "issuer")
        if name in remote and not is_https_url(remote[name])
    ]
    problems.extend(
        f"remote.allowed_subjects.{index}: contains a control character or line break"
        for index, subject in enumerate(remote.get("allowed_subjects", []))
        if _CONTROL_CHARACTER.search(subject)
    )
    incomplete = (
        "public_url" not in remote or "issuer" not in remote or not remote.get("allowed_subjects")
    )
    if remote.get("enabled") is True and incomplete:
        problems.append(f"remote.enabled: {_INCOMPLETE_PROBLEM}")
    return problems


def _account_text_problem(account: Mapping[str, Any]) -> str | None:
    """Checks the schema's regex dialect can't express exactly."""
    if _CONTROL_CHARACTER.search(account["bridge_user"]):
        return "account.bridge_user: contains a control character or line break"
    if not _KEYCHAIN_SERVICE.fullmatch(account["keychain_service"]):
        return "account.keychain_service: use 1 to 64 letters, digits, dots, dashes, or underscores"
    return None


_PLAIN_TYPES: Final = {
    "boolean": "true or false, without quotes",
    "integer": "a whole number, without quotes or a decimal point",
    "string": "text in double quotes",
    "object": "a section in { }",
    "array": "a list in [ ]",
}
MAX_PROBLEMS_SHOWN: Final = 5
MAX_MESSAGE_CHARS: Final = 1500


def _show_value(value: Any) -> str:
    # ASCII escapes, so no control, bidi, or unpaired surrogate character from
    # the file reaches a terminal or log as itself.
    return _shorten(json.dumps(value))


def safe_message(text: str) -> str:
    """Escape anything unprintable (except line breaks) and cap the length.

    Problem messages can echo text from the settings file. This keeps them
    encodable, keeps terminal control and bidi characters out, and keeps a
    hostile file from producing a huge log line.
    """
    escaped = "".join(
        char
        if char == "\n" or char.isprintable()
        else char.encode("unicode_escape").decode("ascii")
        for char in text
    )
    if len(escaped) > MAX_MESSAGE_CHARS:
        return escaped[:MAX_MESSAGE_CHARS] + "..."
    return escaped


def _plain_error(error: Any) -> str:  # noqa: PLR0911 - one wording per rule
    """Say what a schema error means in words someone editing the file will follow."""
    rule, expected, value = error.validator, error.validator_value, error.instance
    if rule == "additionalProperties":
        known = error.schema.get("properties", {})
        extras = sorted(key for key in value if key not in known)
        names = ", ".join(repr(_shorten(key)) for key in extras[:MAX_PROBLEMS_SHOWN])
        if len(extras) > MAX_PROBLEMS_SHOWN:
            names += f", and {len(extras) - MAX_PROBLEMS_SHOWN} more"
        noun = "setting" if len(extras) == 1 else "settings"
        return f"unknown {noun} {names}. Check the spelling against docs/configuration.md"
    if rule == "required":
        missing = [repr(key) for key in expected if key not in value]
        noun = "setting" if len(missing) == 1 else "settings"
        return f"missing the required {noun} {', '.join(missing)}"
    if rule == "type":
        return f"should be {_PLAIN_TYPES.get(expected, expected)}, but is {_show_value(value)}"
    if rule == "enum":
        choices = ", ".join(json.dumps(choice) for choice in expected)
        return f"should be one of {choices}, but is {_show_value(value)}"
    if rule in ("minimum", "maximum"):
        low, high = error.schema.get("minimum"), error.schema.get("maximum")
        return f"should be from {low} to {high}, but is {_show_value(value)}"
    if rule in ("minLength", "maxLength"):
        return f"should be 1 to {_max_length(error)} characters long"
    if rule == "maxItems":
        return f"has more than {expected} entries"
    if rule == "uniqueItems":
        return "lists the same entry more than once"
    if rule == "pattern":
        # The value isn't echoed: someone who misreads this field might have
        # pasted a password into it, and these messages go to the log.
        return (
            "has characters that aren't allowed. Use letters, digits, dots, dashes, or underscores"
        )
    return _shorten(error.message)


def _max_length(error: Any) -> Any:
    return error.schema.get("maxLength", "the allowed number of")


def _path_order(error: Any) -> list[tuple[int, int, str]]:
    # List positions sort as numbers, so item 2 comes before item 10.
    return [(1, part, "") if isinstance(part, int) else (0, 0, str(part)) for part in error.path]


def _where(error: Any) -> str:
    return ".".join(str(part) for part in error.absolute_path)


def has_lone_surrogate(document: Any) -> bool:
    """Whether any name or text in the document holds half of a UTF-16 pair.

    Iterative, like nesting_depth, so a deep document can't overflow the stack.
    """
    pending: list[Any] = [document]
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            if _SURROGATE.search(value):
                return True
        elif isinstance(value, Mapping):
            pending.extend(value.keys())
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return False


def validation_problems(document: Any) -> list[str]:
    """Every reason the document is invalid, in plain language. Empty if valid."""
    if nesting_depth(document) > MAX_NESTING:
        return ["the settings file is nested too deeply"]
    if has_lone_surrogate(document):
        return [LONE_SURROGATE_PROBLEM]
    errors = sorted(_VALIDATOR.iter_errors(document), key=_path_order)
    problems: list[str] = []
    seen: set[str] = set()
    for error in errors:
        where = _where(error)
        text = _plain_error(error)
        problem = f"{where}: {text}" if where else text
        if problem not in seen:  # one "required" error arrives per missing key
            seen.add(problem)
            problems.append(problem)
    if not isinstance(document, Mapping):
        return problems
    sections_with_errors = {e.absolute_path[0] for e in errors if e.absolute_path}
    if "account" in document and "account" not in sections_with_errors:
        text_problem = _account_text_problem(document["account"])
        if text_problem is not None:
            problems.append(text_problem)
    if "remote" in document and "remote" not in sections_with_errors:
        problems.extend(_remote_text_problems(document["remote"]))
    if "schema_version" not in sections_with_errors:
        version = document.get("schema_version")
        if "read" in document:
            if version != READ_SCHEMA_VERSION or isinstance(version, bool):
                problems.append("schema_version: should be 3, because the file has a read section")
        elif "remote" in document and (
            version != REMOTE_SCHEMA_VERSION or isinstance(version, bool)
        ):
            problems.append("schema_version: should be 2, because the file has a remote section")
    return problems


def validation_problem(document: Any) -> str | None:
    """Every reason the document is invalid as one message, or None if it is valid."""
    problems = validation_problems(document)
    if not problems:
        return None
    if len(problems) == 1:
        return safe_message(problems[0])
    shown = problems[:MAX_PROBLEMS_SHOWN]
    lines = [f"{len(problems)} problems:", *(f"- {problem}" for problem in shown)]
    if len(problems) > len(shown):
        lines.append(f"- and {len(problems) - len(shown)} more")
    return safe_message("\n".join(lines))


def _account_problem(raw: Any) -> bool:
    if nesting_depth(raw) > MAX_NESTING:
        return True
    # A locked file's account is kept only so pause can save it again. One
    # holding a lone surrogate anywhere couldn't be saved, so it isn't kept,
    # whatever the schema allows in each field.
    if has_lone_surrogate(raw):
        return True
    if any(True for _ in _ACCOUNT_VALIDATOR.iter_errors(raw)):
        return True
    return _account_text_problem(raw) is not None


def _account_from(document: Any) -> Account | None:
    if not isinstance(document, Mapping):
        return None
    raw = document.get("account")
    if raw is None or _account_problem(raw):
        return None
    return Account(
        bridge_user=raw["bridge_user"],
        imap_host=raw["imap_host"],
        imap_port=raw["imap_port"],
        imap_security=raw["imap_security"],
        keychain_service=raw["keychain_service"],
    )


def _read_section_problem(raw: Any) -> bool:
    if nesting_depth(raw) > MAX_NESTING or has_lone_surrogate(raw):
        return True
    return any(True for _ in _READ_VALIDATOR.iter_errors(raw))


def _read_from(raw: Mapping[str, Any] | None) -> Read | None:
    if raw is None:
        return None
    return Read(
        mode=raw["mode"],
        hidden_folders=tuple(raw.get("hidden_folders", [])),
        readable_folders=tuple(raw.get("readable_folders", [])),
    )


def _read_kept(document: Any) -> Read | None:
    """The read section to keep from a file that is otherwise invalid.

    A read section that is valid on its own is kept. A file without one said
    every folder is readable only when nothing hints that it had one: its
    `schema_version` is 1 or 2, and every top-level name is one the format
    knows, so a misspelled `"Read"` isn't taken for no section. Otherwise
    (a broken section, a file that couldn't be read as an object, or any
    such hint) what it said can't be told, so no folder is readable
    (decision 0029).
    """
    if not isinstance(document, Mapping):
        return NOTHING_READABLE
    if "read" not in document:
        version = document.get("schema_version")
        plain_version = type(version) is int and version in (1, REMOTE_SCHEMA_VERSION)
        known = all(name in SCHEMA["properties"] for name in document)
        return None if plain_version and known else NOTHING_READABLE
    raw = document["read"]
    if _read_section_problem(raw):
        return NOTHING_READABLE
    return _read_from(raw)


def _read_document(read: Read) -> dict[str, Any]:
    return {
        "mode": read.mode,
        "hidden_folders": list(read.hidden_folders),
        "readable_folders": list(read.readable_folders),
    }


def schema_version(settings: Settings) -> int:
    """The version a file with these settings is saved as: the lowest that holds them."""
    if settings.read is not None:
        return READ_SCHEMA_VERSION
    if settings.remote is not None:
        return REMOTE_SCHEMA_VERSION
    return SCHEMA_VERSION


def _remote_from(raw: Mapping[str, Any] | None) -> Remote | None:
    if raw is None:
        return None
    return Remote(
        enabled=raw.get("enabled", False),
        public_url=raw.get("public_url"),
        issuer=raw.get("issuer"),
        allowed_subjects=tuple(raw.get("allowed_subjects", [])),
        max_profile=raw.get("max_profile", "read_only"),
        port=raw.get("port", DEFAULT_REMOTE_PORT),
    )


def _remote_document(remote: Remote) -> dict[str, Any]:
    document: dict[str, Any] = {"enabled": remote.enabled}
    if remote.public_url is not None:
        document["public_url"] = remote.public_url
    if remote.issuer is not None:
        document["issuer"] = remote.issuer
    document["allowed_subjects"] = list(remote.allowed_subjects)
    document["max_profile"] = remote.max_profile
    document["port"] = remote.port
    return document


def from_document(document: Mapping[str, Any]) -> Settings:
    """Build Settings from a document that has already passed validation."""
    tools = document.get("tools", {})
    return Settings(
        kill_switch=document["kill_switch"],
        profile=document["profile"],
        enabled_tools=frozenset(
            name for name, on in tools.items() if on and name not in RESERVED_TOOLS
        ),
        account=_account_from(document),
        blocked_folders=tuple(document.get("move", {}).get("blocked_folders", [])),
        include_subjects=document.get("activity", {}).get("include_subjects", False),
        download_dir=document.get("attachments", {}).get("download_dir", DEFAULT_DOWNLOAD_DIR),
        remote=_remote_from(document.get("remote")),
        read=_read_from(document.get("read")),
    )


def to_document(settings: Settings) -> dict[str, Any]:
    """Turn Settings into the JSON document written to disk."""
    document: dict[str, Any] = {
        "_about": ABOUT,
        "schema_version": schema_version(settings),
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
    if settings.remote is not None:
        document["remote"] = _remote_document(settings.remote)
    if settings.read is not None:
        document["read"] = _read_document(settings.read)
    return document


def _fail_closed(problem: str, document: Any = None) -> LoadedSettings:
    try:
        account = _account_from(document)
    except Exception:  # noqa: BLE001 - an account we can't check is no account
        account = None
    try:
        read = _read_kept(document)
    except Exception:  # noqa: BLE001 - a section we can't check can't be told
        read = NOTHING_READABLE
    # A locked server refuses every tool, so these grant nothing. They are kept
    # so that `pause` can save a clean file without losing the connection
    # details or revealing private folders.
    fallback = replace(DEFAULT_SETTINGS, account=account, read=read, locked="invalid")
    return LoadedSettings(settings=fallback, problem=safe_message(problem))


def _read(path: Path) -> bytes | LoadedSettings:
    """The file's bytes, or the locked result if it can't be read."""
    try:
        with path.open("rb") as handle:
            return handle.read(MAX_SETTINGS_BYTES + 1)
    except FileNotFoundError:
        return LoadedSettings(
            settings=replace(DEFAULT_SETTINGS, locked="missing"),
            problem="the settings file doesn't exist yet. " + fixes.SETUP,
            missing=True,
        )
    except OSError as exc:
        return _fail_closed(f"the settings file can't be read ({exc.strerror or 'unknown error'})")


def _parse(raw: bytes) -> LoadedSettings:
    """Turn the file's bytes into settings. Never raises; any problem locks."""
    if len(raw) > MAX_SETTINGS_BYTES:
        return _fail_closed(f"the settings file is larger than {MAX_SETTINGS_BYTES} bytes")
    try:
        document = parse_json(raw.decode("utf-8"))
    except UnicodeDecodeError:
        return _fail_closed("the settings file isn't UTF-8 text")
    except RecursionError:
        return _fail_closed("the settings file is nested too deeply")
    except ValueError as exc:
        return _fail_closed(f"the settings file isn't valid JSON: {exc}")
    try:
        problem = validation_problem(document)
        if problem is None:
            return LoadedSettings(settings=from_document(document))
    except Exception as exc:  # noqa: BLE001 - fail closed on anything unexpected
        problem = f"the settings file couldn't be checked ({type(exc).__name__})"
    return _fail_closed(problem, document)


def load(path: Path) -> LoadedSettings:
    """Read settings from `path`. Never raises; any problem locks."""
    raw = _read(path)
    if isinstance(raw, LoadedSettings):
        return raw
    return _parse(raw)


SETTINGS_LOCK_SECONDS: Final = 5.0
SETTINGS_BUSY: Final = (
    "Another program is changing the settings and didn't finish within 5 seconds, "
    "so nothing was changed. Quit the menu bar app and try again; if it keeps happening, "
    "restart the Mac."
)


@contextmanager
def settings_lock(path: Path) -> Iterator[None]:
    """Hold the writers' lock for `path` so read-modify-write edits don't interleave.

    Every settings writer (the CLI now, the menu bar app later) takes this
    exclusive lock around its load and save. The server only reads, and needs
    no lock because saves replace the file atomically.
    """
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path.with_name(LOCK_FILE_NAME), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        # Never forever: a stuck writer mustn't stop `pause` or `remote stop`.
        if not paths.lock_exclusive(fd, SETTINGS_LOCK_SECONDS):
            raise SettingsError(SETTINGS_BUSY)
        yield
    finally:
        os.close(fd)


def save(path: Path, settings: Settings) -> None:
    """Validate and write settings atomically, readable only by the user."""
    document = to_document(settings)
    problem = validation_problem(document)
    if problem is not None:
        raise SettingsError(f"Not saved, because the result would be invalid.\n{problem}")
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

    `current()` is called at the start of every tool call (hard rule 4). It
    reads the file (64 KB at most) every time and re-parses only when the
    bytes differ, so no timestamp quirk can leave stale settings in force.
    """

    path: Path
    _loaded: LoadedSettings | None = field(default=None, init=False)
    _raw: bytes | None = field(default=None, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def current(self) -> LoadedSettings:
        with self._lock:
            raw = _read(self.path)
            if isinstance(raw, LoadedSettings):
                self._loaded = None
                self._raw = None
                return raw
            if self._loaded is None or raw != self._raw:
                self._loaded = _parse(raw)
                self._raw = raw
            return self._loaded
