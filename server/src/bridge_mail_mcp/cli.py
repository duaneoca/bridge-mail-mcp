"""Command line entry point.

Commands follow the table in docs/internal/SPEC.md section 3. Commands that
change settings hold the settings lock, validate the result, and write
atomically. They refuse to edit an invalid settings file, except `pause`,
which backs the invalid file up and then replaces it with a paused one.
"""

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, TextIO

from bridge_mail_mcp import (
    __version__,
    app_commands,
    keychain,
    paths,
    policy,
    repair,
    service,
    setup_flow,
)
from bridge_mail_mcp.context import LOCAL_STDIO
from bridge_mail_mcp.settings import (
    LoadedSettings,
    Remote,
    Settings,
    SettingsError,
    is_https_url,
    load,
    safe_message,
    save,
    settings_lock,
    to_document,
)

EXIT_OK = 0
EXIT_REFUSED = 1

PROFILES = ("read_only", "organize", "custom")
REMOTE_PROFILES = ("read_only", "organize")
_REMOTE_HELP = "docs/remote.md"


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
    _add_remote_settings(actions)

    setup = commands.add_parser("setup", help="connect to Bridge: account, password, certificate")
    setup.add_argument(
        "--repin", action="store_true", help="only trust Bridge's new certificate after it changed"
    )
    serve = commands.add_parser("serve", help="run the MCP server over stdio (what MCP apps start)")
    serve.add_argument(
        "--http",
        action="store_true",
        help="run the remote server on 127.0.0.1 instead (see docs/remote.md)",
    )
    serve.add_argument(
        "--service",
        action="store_true",
        help="with --http: exit 0 if it can't start, so launchd doesn't retry (what launchd runs)",
    )
    remote = commands.add_parser("remote", help="the remote server's macOS service")
    service_actions = remote.add_subparsers(dest="service_action", metavar="action", required=True)
    service_actions.add_parser("register", help="register the remote server with macOS")
    service_actions.add_parser("unregister", help="stop the remote server and remove it")
    service_actions.add_parser("start", help="turn remote access on and start the server")
    service_actions.add_parser("stop", help="turn remote access off and stop the server")
    service_actions.add_parser("status", help="show whether the remote server is running")
    commands.add_parser("check", help="check every part of the setup")
    _add_app_commands(commands)
    commands.add_parser("client-config", help="print the settings an MCP app needs")

    commands.add_parser("pause", help="make every tool refuse (kill switch on)")
    commands.add_parser("resume", help="turn the kill switch off")
    return parser


def _add_app_commands(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    app = commands.add_parser("app", help="commands the menu bar app runs; they answer in JSON")
    actions = app.add_subparsers(dest="app_action", metavar="action", required=True)
    actions.add_parser("check", help="check every part of the setup")
    certificate = actions.add_parser("certificate", help="describe the certificate Bridge presents")
    certificate.add_argument(
        "--compare",
        action="store_true",
        help="also compare it with the certificate exported from Bridge, read from standard input",
    )
    trust = actions.add_parser(
        "trust", help="trust Bridge's certificate if it has this fingerprint"
    )
    trust.add_argument("--fingerprint", required=True)
    actions.add_parser("store-password", help="store the Bridge password read from standard input")
    actions.add_parser("folders", help="list every folder Bridge has, for the folder picker")
    actions.add_parser("repair", help="pause, replacing an invalid settings file with a paused one")


def _add_remote_settings(actions: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    remote = actions.add_parser("remote", help="remote access settings (see docs/remote.md)")
    changes = remote.add_subparsers(dest="remote_action", metavar="setting", required=True)
    changes.add_parser("on", help="let the remote server answer tool calls")
    changes.add_parser("off", help="make every remote call refuse")
    url = changes.add_parser("url", help="the public https:// address your tunnel gives")
    url.add_argument("value")
    issuer = changes.add_parser("issuer", help="your identity provider's issuer address")
    issuer.add_argument("value")
    port = changes.add_parser("port", help="the port on 127.0.0.1 the remote server uses")
    port.add_argument("value", type=int)
    ceiling = changes.add_parser("max-profile", help="the most a remote caller may do")
    ceiling.add_argument("value", choices=REMOTE_PROFILES)
    allow = changes.add_parser("allow-subject", help="let a token subject in")
    allow.add_argument("value")
    disallow = changes.add_parser("disallow-subject", help="stop letting a token subject in")
    disallow.add_argument("value")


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
    allowed = sorted(policy.allowed_tools(loaded.settings, LOCAL_STDIO))
    if loaded.settings.kill_switch:
        print("Paused: every tool refuses.", file=out)
    else:
        print(f"Allowed tools: {', '.join(allowed)}", file=out)
    print(f"Folders the assistant can read: {_readable_summary(loaded.settings)}", file=out)
    remote = loaded.settings.remote
    if remote is None or not remote.enabled:
        print("Remote access: off.", file=out)
    else:
        print(
            f"Remote access: on. Remote callers can do at most what {remote.max_profile} "
            f"allows, and never more than the profile above.",
            file=out,
        )
    print(json.dumps(to_document(loaded.settings), indent=2), file=out)


def _readable_summary(settings: Settings) -> str:
    read = settings.read
    if read is None or read.mode == "all":
        return "all."
    if read.mode == "all_except":
        count = len(read.hidden_folders)
        return (
            f"all but {count} chosen {'folder' if count == 1 else 'folders'}, "
            "and never All Mail, Starred, or a label."
        )
    if not read.readable_folders:
        return "none."
    count = len(read.readable_folders)
    return f"only {count} chosen {'folder' if count == 1 else 'folders'}."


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


def _remote_of(settings: Settings) -> Remote:
    return settings.remote if settings.remote is not None else Remote()


def _change_remote(**fields: object) -> Callable[[Settings], Settings]:
    def change(settings: Settings) -> Settings:
        return replace(settings, remote=replace(_remote_of(settings), **fields))  # type: ignore[arg-type]

    return change


def remote_switch(on: bool) -> Callable[[Settings], Settings]:
    """Turn remote access on or off. On refuses until the setup is complete."""

    def change(settings: Settings) -> Settings:
        remote = settings.remote
        if not on:
            if remote is None:
                return settings
            return replace(settings, remote=replace(remote, enabled=False))
        current = _remote_of(settings)
        missing = current.missing_for_start
        if missing:
            raise CommandError(
                f"Remote access wasn't turned on, because {', '.join(missing)} "
                f"isn't set yet. See {_REMOTE_HELP} for each step."
            )
        return replace(settings, remote=replace(current, enabled=True))

    return change


def _url_change(name: str, value: str) -> Callable[[Settings], Settings]:
    if not is_https_url(value):
        raise CommandError(
            f"That isn't a usable address, so nothing was changed. The {name} must start "
            "with https://, and can't contain a user name, ?, #, spaces, or letters "
            "outside A to Z."
        )
    return _change_remote(**{name: value})


def _port_change(value: int) -> Callable[[Settings], Settings]:
    if not 1024 <= value <= 65535:  # noqa: PLR2004 - the schema's range
        raise CommandError("The port must be from 1024 to 65535, so nothing was changed.")
    return _change_remote(port=value)


def _allow_subject(subject: str) -> Callable[[Settings], Settings]:
    if subject != subject.strip():
        raise CommandError(
            "That subject starts or ends with a space, so it could never match a token, "
            "and nothing was changed. Copy it again without the spaces."
        )

    def change(settings: Settings) -> Settings:
        remote = _remote_of(settings)
        if subject in remote.allowed_subjects:
            return settings
        return replace(
            settings, remote=replace(remote, allowed_subjects=(*remote.allowed_subjects, subject))
        )

    return change


def _disallow_subject(subject: str) -> Callable[[Settings], Settings]:
    def change(settings: Settings) -> Settings:
        if settings.remote is None:
            return settings
        kept = tuple(name for name in settings.remote.allowed_subjects if name != subject)
        if settings.remote.enabled and not kept and settings.remote.allowed_subjects:
            raise CommandError(
                "That's the last allowed subject, and remote access is on, so nothing was "
                "changed. Turn remote access off first: bridge-mail-mcp settings remote off"
            )
        return replace(settings, remote=replace(settings.remote, allowed_subjects=kept))

    return change


def _run_remote_settings(path: Path, args: argparse.Namespace, out: TextIO) -> None:
    action = args.remote_action
    value: Any = getattr(args, "value", None)
    if action in ("on", "off"):
        updated = _edit(path, remote_switch(action == "on"))
        if action == "on":
            ceiling = _remote_of(updated).max_profile
            print(
                f"Remote access is on. Remote callers can do at most what {ceiling} allows, "
                f"and never more than your profile ({updated.profile}).",
                file=out,
            )
            if updated.kill_switch:
                print(
                    "bridge-mail-mcp is paused, so every call refuses until you resume.", file=out
                )
        else:
            print("Remote access is off. Every remote call now refuses.", file=out)
        return
    changes: dict[str, Callable[[], Callable[[Settings], Settings]]] = {
        "url": lambda: _url_change("public_url", value),
        "issuer": lambda: _url_change("issuer", value),
        "port": lambda: _port_change(value),
        "max-profile": lambda: _change_remote(max_profile=value),
        "allow-subject": lambda: _allow_subject(value),
        "disallow-subject": lambda: _disallow_subject(value),
    }
    _edit(path, changes[action]())
    messages = {
        "url": "Remote address set.",
        "issuer": "Identity provider issuer set.",
        "port": f"Remote port set to {value}. Point your tunnel at 127.0.0.1:{value}.",
        "max-profile": f"Remote callers can now do at most what {value} allows.",
        "allow-subject": "Subject allowed.",
        "disallow-subject": "Subject no longer allowed.",
    }
    print(messages[action], file=out)


def _pause(path: Path, out: TextIO) -> None:
    """Turn the kill switch on. Works even when the settings file is invalid."""
    try:
        paused = repair.pause(path)
    except repair.BackupError as exc:
        raise CommandError(
            f"The settings file is invalid and couldn't be backed up ({exc.why}), so it "
            f"wasn't changed. Every tool refuses while the file is invalid. File: {path}"
        ) from exc
    except SettingsError as exc:
        raise CommandError(str(exc)) from exc
    except OSError as exc:
        raise _write_problem(path, exc) from exc
    if paused.backup is not None:
        print(f"The settings file was invalid. A copy was saved as {paused.backup}", file=out)
        account = paused.kept_account
        if account is not None:
            print(
                f"Kept the account section from it ({account.bridge_user}, "
                f"port {account.imap_port}). Check it's right.",
                file=out,
            )
        if paused.nothing_readable:
            print(
                "Which folders the assistant can read couldn't be told from it, so no "
                "folder is readable now. Choose them on the Permissions tab in the "
                "bridge-mail-mcp app.",
                file=out,
            )
        print(
            "Everything else was reset to the defaults: read-only profile, no tool "
            "switches, no blocked folders, subjects off, remote access off. To restore "
            "them, copy them from the saved copy or set them again with "
            "bridge-mail-mcp settings.",
            file=out,
        )
    print("Paused. Every tool now refuses. To undo: bridge-mail-mcp resume", file=out)


def _console(out: TextIO) -> setup_flow.Console:
    return setup_flow.Console(ask=input, say=lambda text: print(text, file=out, flush=True))


def _run_service(path: Path, action: str, out: TextIO, run: service.Runner | None = None) -> int:
    """`bridge-mail-mcp remote ...`: the launchd agent, as decision 0019 describes."""
    launchctl = run or service.run_launchctl
    try:
        service.refuse_root()
        if action == "register":
            plist = service.register()
            print(f"Registered the remote server with macOS: {plist}", file=out)
            print(f"It runs: {one_line(' '.join(service.program()))}", file=out)
            if service.registered_data_dir() is not None:
                print(
                    f"It uses the data folder {one_line(str(paths.data_dir()))}, because "
                    f"{paths.HOME_ENV_VAR} is set. The menu bar app always uses the default "
                    "folder, so its Remote access switch won't control this server. "
                    f"To use the default, run this again without {paths.HOME_ENV_VAR}.",
                    file=out,
                )
            warning = service.install_warning()
            if warning is not None:
                print(warning, file=out)
            if service.loaded(launchctl) is not None:
                print(
                    "The remote server is loaded; restart it to use this registration: "
                    "bridge-mail-mcp remote stop, then bridge-mail-mcp remote start",
                    file=out,
                )
            else:
                print("Start it with: bridge-mail-mcp remote start", file=out)
        elif action == "unregister":
            _unregister(path, out, launchctl)
        elif action == "start":
            mismatch = _data_folder_mismatch()
            if mismatch is not None:
                # Turning it on here wouldn't turn the service's own setting on.
                raise CommandError(f"{mismatch}\nNothing was changed.")
            _start(path, out, launchctl)
        elif action == "stop":
            _stop(path, out, launchctl)
        else:
            return _service_status(path, out, launchctl)
    except service.ServiceError as exc:
        raise CommandError(str(exc)) from exc
    return EXIT_OK


def _start(path: Path, out: TextIO, launchctl: service.Runner) -> None:
    """Turn remote access on and load the agent; if loading fails, put the switch back."""
    if not service.plist_path().exists():
        raise service.ServiceError(
            "The remote server isn't registered with macOS yet. "
            "Run: bridge-mail-mcp remote register"
        )
    was_on = _remote_of(_load_for_edit(path)).enabled
    _edit(path, remote_switch(on=True))
    try:
        started = service.load(launchctl)
    except service.ServiceError as exc:
        if was_on:
            note = "Remote access was already on and stays on, but the server isn't running."
        else:
            try:
                _edit(path, remote_switch(on=False))
                note = "Remote access was left off."
            except (CommandError, SettingsError, OSError):
                note = "Remote access is on, but the remote server didn't start."
            # launchctl may have loaded it after all, for example if it timed out.
            try:
                service.unload(launchctl)
            except service.ServiceError as unload_problem:
                note += f" Stopping it failed too ({unload_problem}); it may be running."
        raise CommandError(
            f"{exc}\n{note} Fix the problem above, then run bridge-mail-mcp remote start again."
        ) from exc
    if started:
        print("Remote access is on, and the remote server is starting.", file=out)
    else:
        print("Remote access is on. The remote server was already running.", file=out)
    print("Check it with: bridge-mail-mcp remote status", file=out)


def _stop(path: Path, out: TextIO, launchctl: service.Runner) -> None:
    """Turn remote access off, then stop the server: each is tried even if the other fails.

    The setting goes first: it is what refuses remote calls, at once and at the
    next login, even if this command is interrupted while launchctl waits.
    """
    mismatch = _data_folder_mismatch()
    if mismatch is None:
        problems = _switch_off(path, out)
    else:
        # The setting here isn't the service's; stop it now, and say it may
        # come back at the next login.
        problems = [
            f"{mismatch}\nRemote access wasn't turned off in the service's own settings, "
            "so the remote server starts again at the next login."
        ]
    try:
        stopped = service.unload(launchctl)
        print(
            "The remote server is stopped." if stopped else "The remote server wasn't running.",
            file=out,
        )
    except service.ServiceError as exc:
        problems.append(f"{exc}\nThe remote server may still be running.")
    if problems:
        raise CommandError("\n".join(problems))


def _switch_off(path: Path, out: TextIO, *, only_if_on: bool = False) -> list[str]:
    """Turn remote access off in the settings. Returns any problem.

    With `only_if_on`, a file that is missing, invalid, or already off is left
    alone: none of those lets remote calls through.
    """
    if only_if_on:
        current = load(path)
        if current.problem is not None:
            return []
        if not _remote_of(current.settings).enabled:
            # Checked again under the lock by the edit, in case the app just
            # turned it on; it's a no-op when it's still off.
            try:
                _edit(path, remote_switch(on=False))
            except (CommandError, SettingsError, OSError) as exc:
                return [f"{exc}\nRemote access wasn't turned off in the settings."]
            return []
    try:
        _edit(path, remote_switch(on=False))
        print("Remote access is off.", file=out)
    except (CommandError, SettingsError, OSError) as exc:
        return [f"{exc}\nRemote access wasn't turned off in the settings."]
    return []


def _unregister(path: Path, out: TextIO, launchctl: service.Runner) -> None:
    """Turn remote access off, then unload and remove the agent.

    Off first, as for stop: a later `register` would otherwise bring remote
    access back at the next login without `remote start`.
    """
    problems = _switch_off(path, out, only_if_on=True)
    try:
        if service.unregister(launchctl):
            print("Stopped and removed the remote server's registration.", file=out)
        else:
            print("The remote server wasn't registered, so there was nothing to remove.", file=out)
    except service.ServiceError as exc:
        problems.append(str(exc))
    if problems:
        raise CommandError("\n".join(problems))


def _service_status(path: Path, out: TextIO, launchctl: service.Runner) -> int:
    loaded = load(path)
    remote = loaded.settings.remote
    if loaded.settings.locked is not None:
        print(
            f"The settings file is {loaded.settings.locked}. Run: bridge-mail-mcp settings show",
            file=out,
        )
    elif remote is None or not remote.enabled:
        print("Remote access: off", file=out)
    else:
        print("Remote access: on", file=out)
    if remote is not None:
        print(f"Public address: {remote.public_url or 'not set'}", file=out)
        missing = remote.missing_for_start
        if missing:
            print(f"Not set yet: {', '.join(missing)}", file=out)
    arguments = service.registered_program()
    if arguments is None:
        print("Service: not registered. Run: bridge-mail-mcp remote register", file=out)
        return EXIT_OK
    print(f"Service: registered ({service.plist_path()})", file=out)
    _report_data_folder(out)
    warning = service.install_warning()
    if warning is not None:
        print(warning, file=out)
    _report_server(remote, out, launchctl)
    return EXIT_OK


def _data_folder_mismatch() -> str | None:
    """Why commands run here don't control the registered service, if they don't."""
    if service.registered_program() is None:
        return None  # nothing registered, or unreadable: nothing to mismatch
    registered_home = service.registered_data_dir()
    if registered_home is not None and registered_home != str(paths.data_dir()):
        return (
            f"The service uses the data folder {one_line(registered_home)}, "
            f"not {one_line(str(paths.data_dir()))}. "
            "Commands run here don't change its settings. "
            "Run bridge-mail-mcp remote register again from here to use this one."
        )
    if registered_home is None and os.environ.get(paths.HOME_ENV_VAR):
        return (
            f"The service uses the default data folder, not {one_line(str(paths.data_dir()))}. "
            "Commands run here don't change its settings."
        )
    return None


def _report_data_folder(out: TextIO) -> None:
    mismatch = _data_folder_mismatch()
    if mismatch is not None:
        print(mismatch, file=out)


def one_line(text: str) -> str:
    """A single value from outside (a file, launchctl), safe to print on one line."""
    return safe_message(text).replace("\n", "\\n")


def _report_server(remote: Remote | None, out: TextIO, launchctl: service.Runner) -> None:
    arguments = service.registered_program() or [""]
    if not Path(arguments[0]).exists():
        print(
            f"The registered program is gone ({one_line(arguments[0])}). "
            "Run bridge-mail-mcp remote register again from where it's installed now.",
            file=out,
        )
    state = service.loaded(launchctl)
    port = (remote or Remote()).port
    if state is None:
        print("Server: stopped", file=out)
        if service.listening(port):
            print(
                f"But something is listening on {service.LISTEN_HOST}:{port}: another program, "
                "or a remote server started some other way. Check it with: "
                f"lsof -nP -iTCP:{port} -sTCP:LISTEN",
                file=out,
            )
        return
    if state.running:
        print(f"Server: running (process {state.pid})", file=out)
    else:
        print(f"Server: not running (last exit status {state.last_exit or 'unknown'})", file=out)
        if remote is not None and not remote.enabled:
            print(
                "It doesn't start while remote access is off: bridge-mail-mcp remote start",
                file=out,
            )
        else:
            print(f"If it couldn't start, {_server_log()} says why.", file=out)
    listening = service.listening(port)
    if listening and state.running:
        print(f"Listening on {service.LISTEN_HOST}:{port}", file=out)
    elif listening:
        print(
            f"Another program is using {service.LISTEN_HOST}:{port}, "
            "so the remote server can't use it.",
            file=out,
        )
    elif state.running:
        print(
            f"Not listening on {service.LISTEN_HOST}:{port} yet. Look in {_server_log()}", file=out
        )


def _server_log() -> Path:
    return paths.log_dir() / "server.log"


def _run_setup(args: argparse.Namespace, out: TextIO) -> int:
    if not sys.stdin.isatty():
        raise CommandError("Setup asks questions, so run it in Terminal.")
    settings_file, pin_file = setup_flow.data_paths()
    flow = setup_flow.repin if args.repin else setup_flow.setup
    return EXIT_OK if flow(_console(out), settings_file, pin_file) else EXIT_REFUSED


def _run(args: argparse.Namespace, out: TextIO) -> int:  # noqa: PLR0911, PLR0912 - one branch per command
    path = paths.settings_path()
    if args.command == "serve":
        if args.http:
            from bridge_mail_mcp.http import serve  # noqa: PLC0415 - only `serve` needs the SDK

            return serve.main(service=args.service)
        if args.service:
            raise CommandError("--service only goes with --http.")
        from bridge_mail_mcp import server  # noqa: PLC0415 - only `serve` needs the MCP SDK

        return server.main()
    if args.command == "setup":
        return _run_setup(args, out)
    if args.command == "remote":
        return _run_service(path, args.service_action, out)
    if args.command == "app":
        return app_commands.run(args.app_action, args, out, sys.stdin.buffer)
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
    elif action == "remote":
        _run_remote_settings(path, args, out)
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
        service.refuse_root()
    except service.ServiceError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_REFUSED
    try:
        return _run(args, stream)
    except (CommandError, SettingsError, setup_flow.SetupError, keychain.KeychainError) as exc:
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
