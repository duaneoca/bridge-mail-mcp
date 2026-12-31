"""The rules: which tools a profile allows, and what a tool may touch.

Pure functions, no I/O. The guard and the tools call these; nothing else
decides permissions.
"""

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from bridge_mail_mcp.context import CallContext
from bridge_mail_mcp.settings import Read, Settings

READ_ONLY_TOOLS: Final = frozenset(
    {"get_permissions", "list_folders", "list_recent", "search", "read_message", "read_thread"}
)
WRITE_TOOLS: Final = frozenset({"create_draft", "move_message", "set_flags"})
SHIPPED_TOOLS: Final = READ_ONLY_TOOLS | WRITE_TOOLS
UNSHIPPED_TOOLS: Final = frozenset({"download_attachment"})
CUSTOM_TOGGLES: Final = WRITE_TOOLS | UNSHIPPED_TOOLS
MARKING_READ_TOOLS: Final = frozenset({"read_message", "read_thread"})

# Token scopes for remote calls (decision 0018). Scopes only narrow.
SCOPE_READ: Final = "mail:read"
SCOPE_ORGANIZE: Final = "mail:organize"
SCOPES: Final = (SCOPE_READ, SCOPE_ORGANIZE)

DEFAULT_LIMIT: Final = 25
MAX_LIMIT: Final = 200
MAX_REFS: Final = 100

ALLOWED_FLAGS: Final = ("\\Seen", "\\Flagged")
ALWAYS_BLOCKED_SPECIAL_USE: Final = frozenset({"\\trash", "\\junk"})
ALWAYS_BLOCKED_NAMES: Final = frozenset(
    {
        "trash",
        "spam",
        "junk",
        "bin",
        "deleted",
        "deleted items",
        "deleted messages",
        "junk email",
        "junk e-mail",
    }
)

PAUSED: Final = "bridge-mail-mcp is paused by the user."
APP_NOT_RUNNING: Final = (
    "The bridge-mail-mcp app isn't open, so every tool refuses. Ask the user to open it."
)
NOT_SET_UP: Final = (
    "bridge-mail-mcp isn't set up yet, so every tool refuses. "
    "The user can set it up on the Setup tab in the bridge-mail-mcp app."
)
SETTINGS_INVALID: Final = (
    "bridge-mail-mcp's settings file has a problem, so every tool refuses until it's fixed. "
    "The user can see why on the Permissions tab in the bridge-mail-mcp app."
)
MARK_AS_READ_NOT_ALLOWED: Final = (
    "Marking as read isn't allowed by the current profile. Read without mark_as_read to peek."
)
MARK_AS_READ_NOT_ALLOWED_REMOTELY: Final = (
    "Marking as read isn't allowed for remote callers. Read without mark_as_read to peek."
)
NO_READ_SCOPE: Final = (
    "The remote caller's sign-in token doesn't grant mail:read, so it can't use any tool. "
    "The user can grant mail:read at their identity provider."
)
SUBJECT_NOT_ALLOWED: Final = (
    "This remote caller isn't on bridge-mail-mcp's allowed list anymore, so every call refuses."
)
REMOTE_OFF: Final = (
    "Remote access to bridge-mail-mcp is turned off, so every remote call refuses. "
    "The user can turn it on on their Mac."
)
MARK_AS_READ_NOT_BOOLEAN: Final = "mark_as_read must be true or false."
TRASH_OR_SPAM: Final = "Moving to Trash or Spam is disabled in bridge-mail-mcp."
FOLDER_BLOCKED: Final = "Moving to this folder is blocked by your settings."
ONLY_SEEN_AND_FLAGGED: Final = "Only \\Seen and \\Flagged can be changed."
NO_FLAGS_GIVEN: Final = "Give at least one flag to add or remove."
LIMIT_NOT_NUMBER: Final = "limit must be a whole number."
ARGUMENTS_NOT_OBJECT: Final = "Tool arguments must be an object of named values."
FOLDER_NAME_CONTROL: Final = "Folder names can't contain control characters."

_CONTROL_CHARACTER: Final = re.compile(r"[\x00-\x1f\x7f]")
_SEGMENT_SEPARATOR: Final = re.compile(r"[/.]")


@dataclass(frozen=True)
class Refusal:
    """Why a call was refused. `message` is shown to the assistant and the user."""

    code: str
    message: str


def not_allowed_message(profile: str) -> str:
    return (
        f"This tool is not allowed by the current profile ({profile}). "
        "The user can change the profile in bridge-mail-mcp settings."
    )


def not_allowed_remotely_message(ceiling: str) -> str:
    return (
        "This tool isn't allowed for remote callers. Remote callers can do at most what "
        f"{ceiling} allows, and only what their sign-in token permits."
    )


def _local_tools(settings: Settings) -> frozenset[str]:
    if settings.locked is not None or settings.kill_switch or settings.app_closed:
        return frozenset()
    if settings.profile == "organize":
        return SHIPPED_TOOLS
    if settings.profile == "custom":
        return READ_ONLY_TOOLS | (settings.enabled_tools & WRITE_TOOLS)
    return READ_ONLY_TOOLS


def subject_allowed(settings: Settings, context: CallContext) -> bool:
    """Whether a remote caller is still on the allowed list, read again every call,
    so removing a subject takes effect at once, even for a signed-in caller."""
    remote = settings.remote
    return remote is not None and context.caller in remote.allowed_subjects


def remote_enabled(settings: Settings) -> bool:
    """Whether remote calls may run at all: switched on and completely set up."""
    remote = settings.remote
    return remote is not None and remote.enabled and not remote.missing_for_start


def _remote_limit(settings: Settings, context: CallContext) -> frozenset[str]:
    """What the remote ceiling, the subject list, and the token's scopes allow together."""
    scopes = context.scopes or frozenset()
    remote = settings.remote
    if remote is None or not remote_enabled(settings) or SCOPE_READ not in scopes:
        return frozenset()
    if not subject_allowed(settings, context):
        return frozenset()
    ceiling = SHIPPED_TOOLS if remote.max_profile == "organize" else READ_ONLY_TOOLS
    granted = SHIPPED_TOOLS if SCOPE_ORGANIZE in scopes else READ_ONLY_TOOLS
    return ceiling & granted


def allowed_tools(settings: Settings, context: CallContext) -> frozenset[str]:
    """Tools this caller may use now. Empty when locked, paused, or the app is closed.
    Never unshipped tools.

    A remote caller gets what the local settings, `remote.max_profile`, and
    its token's scopes all allow (decision 0018), and nothing when remote
    access is off or not completely set up.
    """
    local = _local_tools(settings)
    if not context.remote:
        return local
    return local & _remote_limit(settings, context)


def _misspelled_mark_as_read(args: Mapping[str, Any]) -> str | None:
    for key in args:
        squashed = str(key).casefold().replace("_", "").replace("-", "")
        if squashed == "markasread" and key != "mark_as_read":
            return str(key)
    return None


def required_permissions(tool: str, args: Mapping[str, Any]) -> frozenset[str]:
    """Permissions a call needs, from the tool and its arguments.

    Contract with the guard: `args` is the exact mapping the handler receives,
    handlers accept no aliases for `mark_as_read`, and its default is false.
    The guard also refuses argument names a tool doesn't declare.

    Raises TypeError if `mark_as_read` is present and not a real boolean, or
    if a near spelling such as `markAsRead` is present.
    """
    needed = {tool}
    if tool in MARKING_READ_TOOLS and _misspelled_mark_as_read(args) is not None:
        raise TypeError(MARK_AS_READ_NOT_BOOLEAN)
    if tool in MARKING_READ_TOOLS and "mark_as_read" in args:
        mark = args["mark_as_read"]
        if not isinstance(mark, bool):
            raise TypeError(MARK_AS_READ_NOT_BOOLEAN)
        if mark:
            needed.add("set_flags")
    return frozenset(needed)


def _needed_or_refusal(tool: str, args: Any) -> frozenset[str] | Refusal:
    if not isinstance(args, Mapping):
        return Refusal("bad_argument", ARGUMENTS_NOT_OBJECT)
    misspelled = _misspelled_mark_as_read(args) if tool in MARKING_READ_TOOLS else None
    if misspelled is not None:
        return Refusal("bad_argument", f"Unknown argument {misspelled!r}. Use mark_as_read.")
    try:
        return required_permissions(tool, args)
    except TypeError:
        return Refusal("bad_argument", MARK_AS_READ_NOT_BOOLEAN)


def _stopped(settings: Settings) -> Refusal | None:
    if settings.locked == "missing":
        return Refusal("not_set_up", NOT_SET_UP)
    if settings.locked is not None:
        return Refusal("settings_invalid", SETTINGS_INVALID)
    if settings.kill_switch:
        return Refusal("paused", PAUSED)
    if settings.app_closed:
        return Refusal("app_not_running", APP_NOT_RUNNING)
    return None


def check_call(  # noqa: PLR0911 - one refusal per reason
    settings: Settings, tool: str, args: Mapping[str, Any], context: CallContext
) -> Refusal | None:
    """Decide whether a call may run. Called by the guard before every handler,
    and by tools again just before a change.

    Locked settings (missing or bad file) refuse first, then the kill switch,
    then the menu bar app not running, then, for remote calls, remote access
    being off.
    """
    stopped = _stopped(settings)
    if stopped is not None:
        return stopped
    if context.remote and not remote_enabled(settings):
        return Refusal("remote_off", REMOTE_OFF)
    if context.remote and SCOPE_READ not in (context.scopes or frozenset()):
        return Refusal("no_read_scope", NO_READ_SCOPE)
    if context.remote and not subject_allowed(settings, context):
        return Refusal("subject_not_allowed", SUBJECT_NOT_ALLOWED)
    if tool not in SHIPPED_TOOLS:
        return Refusal("unknown_tool", f"There is no tool named {tool!r}.")
    needed = _needed_or_refusal(tool, args)
    if isinstance(needed, Refusal):
        return needed
    missing = needed - allowed_tools(settings, context)
    if not missing:
        return None
    # Name the limit that refused: the local profile, or the remote one on top.
    locally_missing = needed - _local_tools(settings)
    ceiling = settings.remote.max_profile if settings.remote is not None else "read_only"
    if tool in missing:
        if tool in locally_missing:
            return Refusal("not_allowed", not_allowed_message(settings.profile))
        return Refusal("remote_not_allowed", not_allowed_remotely_message(ceiling))
    if locally_missing:
        return Refusal("mark_as_read_not_allowed", MARK_AS_READ_NOT_ALLOWED)
    return Refusal("remote_not_allowed", MARK_AS_READ_NOT_ALLOWED_REMOTELY)


def has_control_character(text: str) -> bool:
    return _CONTROL_CHARACTER.search(text) is not None


def normalize_folder_name(name: str) -> str:
    """Fold case and Unicode compatibility forms, trim spaces and trailing separators."""
    folded = unicodedata.normalize("NFKC", name).casefold().strip()
    return folded.rstrip("/.").strip()


def _segments(normalized: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in _SEGMENT_SEPARATOR.split(normalized))


def _require_collection(value: object, name: str) -> None:
    # A bare string would be checked one character at a time and match nothing.
    if isinstance(value, (str, bytes)):
        raise TypeError(f"{name} must be a collection of strings, not a single string")


def check_move_destination(
    destination: str, special_use: Iterable[str], blocked_folders: Sequence[str]
) -> Refusal | None:
    """Refuse moves into Trash, Spam, or a user-blocked folder (hard rule 3).

    Contract with the IMAP layer:
    - `destination` is the decoded Unicode name of a folder that exists in the
      server's LIST response, not the raw text the assistant sent.
    - `special_use` holds that same LIST entry's attributes, decoded to str.
    - The name sent on the wire is the re-encoding of that exact LIST entry.

    A folder is refused if any part of its path is an always-blocked name
    (so `Trash/Old` is refused), or if it is a blocked folder or inside one.
    Raises TypeError if `special_use` or `blocked_folders` is a single string
    or holds anything but strings.
    """
    _require_collection(special_use, "special_use")
    _require_collection(blocked_folders, "blocked_folders")
    flags = list(special_use)
    if not all(isinstance(flag, str) for flag in flags):
        raise TypeError("special_use must hold decoded strings")
    if any(flag.strip().casefold() in ALWAYS_BLOCKED_SPECIAL_USE for flag in flags):
        return Refusal("trash_or_spam", TRASH_OR_SPAM)
    if _CONTROL_CHARACTER.search(destination):
        return Refusal("bad_folder", FOLDER_NAME_CONTROL)
    if is_always_blocked_name(destination):
        return Refusal("trash_or_spam", TRASH_OR_SPAM)
    target = _segments(normalize_folder_name(destination))
    for folder in blocked_folders:
        blocked = _segments(normalize_folder_name(folder))
        if target[: len(blocked)] == blocked:
            return Refusal("folder_blocked", FOLDER_BLOCKED)
    return None


# Folders that show mail from every other folder, so hiding a folder means
# hiding these too. Matched by IMAP attribute (lower case, as `imap.Folder`
# keeps flags) and by name, for servers without the attributes.
_ALL_MAIL_FLAG: Final = "\\all"
_STARRED_FLAG: Final = "\\flagged"
ALL_MAIL_NAMES: Final = frozenset({"all mail", "archive/all mail"})
STARRED_NAMES: Final = frozenset({"starred"})
# Bridge lists every label under this top-level folder.
LABELS_ROOT: Final = "labels"


def _is_all_mail(normalized: str, flags: frozenset[str]) -> bool:
    return _ALL_MAIL_FLAG in flags or normalized in ALL_MAIL_NAMES


def is_inbox(name: str) -> bool:
    """INBOX in any case, as IMAP says. ASCII only, so a dotless i never counts."""
    return name.isascii() and name.upper() == "INBOX"


def can_read(read: Read | None, name: str, flags: Iterable[str]) -> bool:
    """Whether the assistant may open or count this folder (decision 0029).

    The one rule behind every folder the server opens, counts, lists, or moves
    mail into or out of. `name` and `flags` come from the folder's own LIST
    entry, never the text the assistant sent; `flags` are lower case, as
    `imap.Folder` keeps them.

    - No read section, or mode `all`: every folder.
    - `all_except`: every folder but the hidden ones and the folders inside
      them, compared as `normalize_folder_name` folds them, so different
      spellings of a hidden name are hidden too. All Mail, Starred, and every
      label are hidden as well, because they also show mail from the hidden
      folders.
    - `only`: exactly the folders listed, compared as text (INBOX in any
      case, as IMAP says), so folders inside them, new folders, and renamed
      ones stay private. All Mail is never readable.
    """
    if read is None or read.mode == "all":
        return True
    lowered = frozenset(flag.casefold() for flag in flags)
    normalized = normalize_folder_name(name)
    if _is_all_mail(normalized, lowered):
        return False
    if read.mode == "only":
        return any(
            name == chosen or (is_inbox(name) and is_inbox(chosen))
            for chosen in read.readable_folders
        )
    return not _hidden_by_all_except(read, normalized, lowered)


def _hidden_by_all_except(read: Read, normalized: str, flags: frozenset[str]) -> bool:
    if _STARRED_FLAG in flags or normalized in STARRED_NAMES:
        return True
    parts = _segments(normalized)
    if parts[0] == LABELS_ROOT:
        return True
    for hidden in read.hidden_folders:
        hidden_parts = _segments(normalize_folder_name(hidden))
        if parts[: len(hidden_parts)] == hidden_parts:
            return True
    return False


def private_folders(read: Read | None) -> bool:
    """Whether some folders are kept from the assistant."""
    return read is not None and read.mode != "all"


def is_always_blocked_name(folder: str) -> bool:
    """True if any part of the folder's path is a name that is always blocked."""
    normalized = normalize_folder_name(folder)
    if normalized in ALWAYS_BLOCKED_NAMES:
        return True
    return any(part in ALWAYS_BLOCKED_NAMES for part in _segments(normalized))


def normalize_flags(flags: Iterable[Any]) -> tuple[str, ...] | Refusal:
    """Map requested flags to their canonical form, or refuse anything else.

    Only \\Seen and \\Flagged are accepted, case-insensitively (IMAP flags are).
    \\Deleted, \\Draft, and custom keywords are always refused (hard rule 1).
    The IMAP layer must send the returned tuple, never the caller's input.
    """
    if isinstance(flags, (str, bytes)):
        return Refusal("flag_not_allowed", ONLY_SEEN_AND_FLAGGED)
    canonical = {flag.casefold(): flag for flag in ALLOWED_FLAGS}
    result: list[str] = []
    for flag in flags:
        if not isinstance(flag, str) or flag.casefold() not in canonical:
            return Refusal("flag_not_allowed", ONLY_SEEN_AND_FLAGGED)
        mapped = canonical[flag.casefold()]
        if mapped not in result:
            result.append(mapped)
    return tuple(result)


def check_flag_change(
    add: Iterable[Any], remove: Iterable[Any]
) -> tuple[tuple[str, ...], tuple[str, ...]] | Refusal:
    """Validate a set_flags request. Returns (add, remove) in canonical form."""
    to_add = normalize_flags(add)
    if isinstance(to_add, Refusal):
        return to_add
    to_remove = normalize_flags(remove)
    if isinstance(to_remove, Refusal):
        return to_remove
    if not to_add and not to_remove:
        return Refusal("no_flags", NO_FLAGS_GIVEN)
    return to_add, to_remove


def clamp_limit(value: Any, default: int = DEFAULT_LIMIT) -> int | Refusal:
    """Fit a requested limit into 1 to 200. Out of range is adjusted, wrong type is refused."""
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        return Refusal("bad_argument", LIMIT_NOT_NUMBER)
    return max(1, min(MAX_LIMIT, value))
