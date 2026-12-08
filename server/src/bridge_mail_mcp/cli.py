"""Command line entry point.

Commands follow the table in docs/internal/SPEC.md section 3. Commands that
change settings hold the settings lock, validate the result, and write
atomically. They refuse to edit an invalid settings file, except `pause`,
which backs the invalid file up and then replaces it with a paused one.
"""

import argparse
import json
import os
import shutil
import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from bridge_mail_mcp import __version__, keychain, paths, policy, setup_flow
from bridge_mail_mcp.settings import (
    LoadedSettings,
    Settings,
    SettingsError,
    load,
    save,
    settings_lock,
    to_document,
)

EXIT_OK = 0
EXIT_REFUSED = 1

PROFILES = ("read_only", "organize", "custom")


class CommandError(Exception):
    """A command was refused. The message is shown to the user."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bridge-mail-mcp",
        description=(
            "MCP server for Proton Mail through Proton Mail Bridge. "
            "The assistant can read, search, draft, and organize mail. It can't send or delete."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="command")

    settings = commands.add_parser("settings", help="show or change settings")
    actions = settings.add_subparsers(dest="action", metavar="action", required=True)
    actions.add_parser("show", help="show the settings the server is using")
    profile = actions.add_parser("profile", help="set the profile")
    profile.add_argument("name", choices=PROFILES)
    tool = actions.add_parser("tool", help="switch a tool on or off for the custom profile")
    tool.add_argument("name")
    tool.add_argument("state", choices=("on", "off"))
    block = actions.add_parser("block-folder", help="stop the assistant moving mail into a folder")
    block.add_argument("folder")
    unblock = actions.add_parser("unblock-folder", help="allow moves into a folder again")
    unblock.add_argument("folder")
    subjects = actions.add_parser("subjects", help="record subjects in the activity log")
    subjects.add_argument("state", choices=("on", "off"))

    setup = commands.add_parser("setup", help="connect to Bridge: account, password, certificate")
    setup.add_argument(
        "--repin", action="store_true", help="only trust Bridge's new certificate after it changed"
    )
    commands.add_parser("serve", help="run the MCP server over stdio (what MCP apps start)")
    commands.add_parser("check", help="check every part of the setup")
    commands.add_parser("client-config", help="print the settings an MCP app needs")

    commands.add_parser("pause", help="make every tool refuse (kill switch on)")
    commands.add_parser("resume", help="turn the kill switch off")
    return parser


def _load_for_edit(path: Path) -> Settings:
    loaded = load(path)
    if loaded.missing:
        # Only setup and pause create the file, so no edit can turn a locked
        # server into a working one by accident.
        raise CommandError(
            f"There's no settings file yet, so nothing was changed. "
            f"Run bridge-mail-mcp setup first. File: {path}"
        )
    if loaded.problem is not None:
        raise CommandError(
            f"Settings file is invalid, so it wasn't changed.\n{loaded.problem}\n"
            f"Fix the file by hand, or run bridge-mail-mcp pause to replace it with a "
            f"clean, paused one. File: {path}"
        )
    return loaded.settings


def _write_problem(path: Path, exc: OSError) -> CommandError:
    return CommandError(
        f"Couldn't write the settings file ({exc.strerror or exc}). Nothing was changed. "
        f"File: {path}"
    )


def _save(path: Path, settings: Settings) -> None:
    try:
        save(path, settings)
    except SettingsError as exc:
        raise CommandError(str(exc)) from exc
    except OSError as exc:
        raise _write_problem(path, exc) from exc


def _edit(path: Path, change: Callable[[Settings], Settings]) -> Settings:
    with settings_lock(path):
        updated = change(_load_for_edit(path))
        _save(path, updated)
    return updated


def _show(loaded: LoadedSettings, path: Path, out: TextIO) -> None:
    print(f"Settings file: {path}", file=out)
    if loaded.missing:
        print("No settings file yet, so every tool refuses. Run: bridge-mail-mcp setup", file=out)
        return
    if loaded.problem is not None:
        print(
            f"Settings file is invalid, so every tool refuses until it's fixed.\n{loaded.problem}",
            file=out,
        )
        print(
            "Fix the file, or run bridge-mail-mcp pause to replace it with a clean, paused one.",
            file=out,
        )
        return
    print("Settings are valid.", file=out)
    allowed = sorted(policy.allowed_tools(loaded.settings))
    if loaded.settings.kill_switch:
        print("Paused: every tool refuses.", file=out)
    else:
        print(f"Allowed tools: {', '.join(allowed)}", file=out)
    print(json.dumps(to_document(loaded.settings), indent=2), file=out)


def _set_tool(name: str, on: bool) -> Callable[[Settings], Settings]:
    if name in policy.UNSHIPPED_TOOLS and on:
        raise CommandError("This tool isn't available yet.")
    if name not in policy.CUSTOM_TOGGLES:
        switchable = ", ".join(sorted(policy.WRITE_TOOLS))
        raise CommandError(f"Unknown tool: {name}. Tools you can switch: {switchable}.")

    def change(settings: Settings) -> Settings:
        enabled = set(settings.enabled_tools)
        if on:
            enabled.add(name)
        else:
            enabled.discard(name)
        return replace(settings, enabled_tools=frozenset(enabled))

    return change


def _block(folder: str) -> Callable[[Settings], Settings]:
    def change(settings: Settings) -> Settings:
        wanted = policy.normalize_folder_name(folder)
        existing = {policy.normalize_folder_name(name) for name in settings.blocked_folders}
        if wanted in existing:
            return settings
        return replace(settings, blocked_folders=(*settings.blocked_folders, folder))

    return change


def _unblock(folder: str) -> Callable[[Settings], Settings]:
    if policy.is_always_blocked_name(folder):
        raise CommandError("Trash and Spam are always blocked and can't be unblocked.")

    def change(settings: Settings) -> Settings:
        wanted = policy.normalize_folder_name(folder)
        kept = tuple(
            name
            for name in settings.blocked_folders
            if policy.normalize_folder_name(name) != wanted
        )
        return replace(settings, blocked_folders=kept)

    return change


def _back_up(path: Path) -> Path:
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


def _pause(path: Path, out: TextIO) -> None:
    """Turn the kill switch on. Works even when the settings file is invalid.

    An invalid file is copied to a backup first, then replaced atomically, so
    there is never a moment with no settings file.
    """
    with settings_lock(path):
        loaded = load(path)
        if loaded.problem is not None and not loaded.missing:
            try:
                backup = _back_up(path)
            except OSError as exc:
                raise CommandError(
                    f"The settings file is invalid and couldn't be backed up "
                    f"({exc.strerror or exc}), so it wasn't changed. Every tool refuses "
                    f"while the file is invalid. File: {path}"
                ) from exc
            print(f"The settings file was invalid. A copy was saved as {backup}", file=out)
            account = loaded.settings.account
            if account is not None:
                print(
                    f"Kept the account section from it ({account.bridge_user}, "
                    f"port {account.imap_port}). Check it's right.",
                    file=out,
                )
            print(
                "Everything else was reset to the defaults: read-only profile, no tool "
                "switches, no blocked folders, subjects off. To restore them, copy them "
                "from the saved copy or set them again with bridge-mail-mcp settings.",
                file=out,
            )
        _save(path, replace(loaded.settings, kill_switch=True, locked=None))
    print("Paused. Every tool now refuses. To undo: bridge-mail-mcp resume", file=out)


def _console(out: TextIO) -> setup_flow.Console:
    return setup_flow.Console(ask=input, say=lambda text: print(text, file=out, flush=True))


def _run_setup(args: argparse.Namespace, out: TextIO) -> int:
    if not sys.stdin.isatty():
        raise CommandError("Setup asks questions, so run it in Terminal.")
    settings_file, pin_file = setup_flow.data_paths()
    flow = setup_flow.repin if args.repin else setup_flow.setup
    return EXIT_OK if flow(_console(out), settings_file, pin_file) else EXIT_REFUSED


def _run(args: argparse.Namespace, out: TextIO) -> int:  # noqa: PLR0911 - one branch per command
    path = paths.settings_path()
    if args.command == "serve":
        from bridge_mail_mcp import server  # noqa: PLC0415 - only `serve` needs the MCP SDK

        return server.main()
    if args.command == "setup":
        return _run_setup(args, out)
    if args.command == "check":
        ok = setup_flow.check(_console(out), path, paths.bridge_cert_path())
        return EXIT_OK if ok else EXIT_REFUSED
    if args.command == "client-config":
        setup_flow.client_config(_console(out))
        return EXIT_OK
    if args.command == "pause":
        _pause(path, out)
        return EXIT_OK
    if args.command == "resume":
        _edit(path, lambda s: replace(s, kill_switch=False))
        print("Resumed. Tools work again under the current profile.", file=out)
        return EXIT_OK

    action = args.action
    if action == "show":
        _show(load(path), path, out)
        return EXIT_OK
    if action == "profile":
        _edit(path, lambda s: replace(s, profile=args.name))
        print(f"Profile set to {args.name}.", file=out)
    elif action == "tool":
        _edit(path, _set_tool(args.name, args.state == "on"))
        print(f"{args.name} switched {args.state} (used by the custom profile).", file=out)
    elif action == "block-folder":
        _edit(path, _block(args.folder))
        print(f"Moves into {args.folder!r} are now blocked.", file=out)
    elif action == "unblock-folder":
        _edit(path, _unblock(args.folder))
        print(f"Moves into {args.folder!r} are no longer blocked by your settings.", file=out)
    else:  # subjects
        _edit(path, lambda s: replace(s, include_subjects=args.state == "on"))
        print(f"Subjects in the activity log: {args.state}.", file=out)
    return EXIT_OK


def main(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    stream = out if out is not None else sys.stdout
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help(stream)
        return EXIT_OK
    try:
        return _run(args, stream)
    except (CommandError, setup_flow.SetupError, keychain.KeychainError) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_REFUSED
    except KeyboardInterrupt:
        print("\nStopped. Anything already saved was kept.", file=sys.stderr)
        return EXIT_REFUSED
    except OSError as exc:
        print(
            f"Couldn't change the settings file ({exc.strerror or exc}). "
            f"Check that you can write to {paths.data_dir()}",
            file=sys.stderr,
        )
        return EXIT_REFUSED
