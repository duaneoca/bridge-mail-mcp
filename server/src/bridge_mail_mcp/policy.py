"""The rules: which tools a profile allows, and what a tool may touch.

Pure functions, no I/O. The guard and the tools call these; nothing else
decides permissions.
"""

import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from bridge_mail_mcp.settings import Settings

READ_ONLY_TOOLS: Final = frozenset(
    {"get_permissions", "list_folders", "list_recent", "search", "read_message", "read_thread"}
)
WRITE_TOOLS: Final = frozenset({"create_draft", "move_message", "set_flags"})
SHIPPED_TOOLS: Final = READ_ONLY_TOOLS | WRITE_TOOLS
UNSHIPPED_TOOLS: Final = frozenset({"download_attachment"})
CUSTOM_TOGGLES: Final = WRITE_TOOLS | UNSHIPPED_TOOLS
MARKING_READ_TOOLS: Final = frozenset({"read_message", "read_thread"})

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
MARK_AS_READ_NOT_ALLOWED: Final = (
    "Marking as read isn't allowed by the current profile. Read without mark_as_read to peek."
)
MARK_AS_READ_NOT_BOOLEAN: Final = "mark_as_read must be true or false."
TRASH_OR_SPAM: Final = "Moving to Trash or Spam is disabled in bridge-mail-mcp."
FOLDER_BLOCKED: Final = "Moving to this folder is blocked by your settings."
ONLY_SEEN_AND_FLAGGED: Final = "Only \\Seen and \\Flagged can be changed."
NO_FLAGS_GIVEN: Final = "Give at least one flag to add or remove."
LIMIT_NOT_NUMBER: Final = "limit must be a whole number."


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


def allowed_tools(settings: Settings) -> frozenset[str]:
    """Tools the settings allow. Empty when paused. Never includes unshipped tools."""
    if settings.kill_switch:
        return frozenset()
    if settings.profile == "organize":
        return SHIPPED_TOOLS
    if settings.profile == "custom":
        return READ_ONLY_TOOLS | (settings.enabled_tools & WRITE_TOOLS)
    return READ_ONLY_TOOLS


def required_permissions(tool: str, args: Mapping[str, Any]) -> frozenset[str]:
    """Permissions a call needs, from the tool and its arguments.

    Raises TypeError if `mark_as_read` is present and not a real boolean.
    """
    needed = {tool}
    if tool in MARKING_READ_TOOLS and "mark_as_read" in args:
        mark = args["mark_as_read"]
        if not isinstance(mark, bool):
            raise TypeError(MARK_AS_READ_NOT_BOOLEAN)
        if mark:
            needed.add("set_flags")
    return frozenset(needed)


def check_call(settings: Settings, tool: str, args: Mapping[str, Any]) -> Refusal | None:
    """Decide whether a call may run. Called by the guard before every handler."""
    if settings.kill_switch:
        return Refusal("paused", PAUSED)
    if tool not in SHIPPED_TOOLS:
        return Refusal("unknown_tool", f"There is no tool named {tool!r}.")
    try:
        needed = required_permissions(tool, args)
    except TypeError:
        return Refusal("bad_argument", MARK_AS_READ_NOT_BOOLEAN)
    missing = needed - allowed_tools(settings)
    if not missing:
        return None
    if tool in missing:
        return Refusal("not_allowed", not_allowed_message(settings.profile))
    return Refusal("mark_as_read_not_allowed", MARK_AS_READ_NOT_ALLOWED)


def normalize_folder_name(name: str) -> str:
    """Fold case and Unicode compatibility forms, trim spaces and trailing separators."""
    folded = unicodedata.normalize("NFKC", name).casefold().strip()
    return folded.rstrip("/.").strip()


def _last_segment(normalized: str) -> str:
    return normalized.replace(".", "/").rsplit("/", 1)[-1].strip()


def check_move_destination(
    destination: str, special_use: Iterable[str], blocked_folders: Sequence[str]
) -> Refusal | None:
    """Refuse moves into Trash, Spam, or a user-blocked folder (hard rule 3)."""
    if any(flag.casefold() in ALWAYS_BLOCKED_SPECIAL_USE for flag in special_use):
        return Refusal("trash_or_spam", TRASH_OR_SPAM)
    normalized = normalize_folder_name(destination)
    if normalized in ALWAYS_BLOCKED_NAMES or _last_segment(normalized) in ALWAYS_BLOCKED_NAMES:
        return Refusal("trash_or_spam", TRASH_OR_SPAM)
    if normalized in {normalize_folder_name(folder) for folder in blocked_folders}:
        return Refusal("folder_blocked", FOLDER_BLOCKED)
    return None


def is_always_blocked_name(folder: str) -> bool:
    """True for names that are always blocked and can't be unblocked."""
    normalized = normalize_folder_name(folder)
    return normalized in ALWAYS_BLOCKED_NAMES or _last_segment(normalized) in ALWAYS_BLOCKED_NAMES


def normalize_flags(flags: Iterable[Any]) -> tuple[str, ...] | Refusal:
    """Map requested flags to their canonical form, or refuse anything else.

    Only \\Seen and \\Flagged are accepted, case-insensitively (IMAP flags are).
    \\Deleted, \\Draft, and custom keywords are always refused (hard rule 1).
    """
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
