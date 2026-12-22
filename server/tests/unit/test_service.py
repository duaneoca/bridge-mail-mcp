"""The launchd agent and the `remote` commands, with a fake launchctl."""

import io
import os
import plistlib
import socket
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from bridge_mail_mcp import cli, paths, service
from bridge_mail_mcp.settings import DEFAULT_SETTINGS, Remote, load, save

REMOTE = Remote(
    public_url="https://mail.example.com/mcp",
    issuer="https://idp.example.com/",
    allowed_subjects=("auth0|1",),
)


class FakeLaunchctl:
    """launchctl's answers for one agent: loaded or not, running or not."""

    def __init__(self, *, loaded: bool = False, running: bool = True) -> None:
        self.loaded = loaded
        self.running = running
        self.calls: list[list[str]] = []
        self.fail: str | None = None

    def __call__(self, arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(arguments))
        action = arguments[0]
        if action == self.fail:
            return subprocess.CompletedProcess(arguments, 5, "", "Bootstrap failed: 5: I/O error\n")
        if action == "print":
            if not self.loaded:
                return subprocess.CompletedProcess(arguments, 113, "", "Bad request.\n")
            state = "running" if self.running else "not running"
            pid = "\tpid = 4242\n" if self.running else ""
            out = (
                f"{service.LABEL} = {{\n\tstate = {state}\n{pid}\tlast exit code = 0\n"
                "\tendpoints = {\n\t\tstate = active\n\t}\n}\n"
            )
            return subprocess.CompletedProcess(arguments, 0, out, "")
        if action == "bootstrap":
            self.loaded = True
        elif action == "bootout":
            if not self.loaded:
                return subprocess.CompletedProcess(arguments, 3, "", "No such process\n")
            self.loaded = False
        return subprocess.CompletedProcess(arguments, 0, "", "")

    def actions(self) -> list[str]:
        return [call[0] for call in self.calls]


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(tmp_path / "data"))
    (tmp_path / "user").mkdir()
    paths.ensure_data_dir()
    return tmp_path


def write(settings_remote: Remote | None = REMOTE) -> None:
    save(paths.settings_path(), replace(DEFAULT_SETTINGS, remote=settings_remote))


def command(action: str, fake: FakeLaunchctl) -> str:
    out = io.StringIO()
    assert cli._run_service(paths.settings_path(), action, out, fake) == cli.EXIT_OK
    return out.getvalue()


# The plist.


def test_register_writes_a_fixed_plist_running_this_python(home: Path) -> None:
    path = service.register()
    assert path == home / "user" / "Library" / "LaunchAgents" / f"{service.LABEL}.plist"
    assert path.stat().st_mode & 0o777 == 0o600
    document = plistlib.loads(path.read_bytes())
    assert document["Label"] == service.LABEL
    assert document["ProgramArguments"] == [sys.executable, *service.SERVE_ARGUMENTS]
    assert os.path.isabs(document["ProgramArguments"][0])
    assert document["KeepAlive"] == {"SuccessfulExit": False}
    assert document["ThrottleInterval"] == service.THROTTLE_SECONDS
    assert document["StandardOutPath"] == os.devnull
    assert document["StandardErrorPath"] == str(paths.log_dir() / service.STDERR_FILE_NAME)
    assert document["EnvironmentVariables"] == {paths.HOME_ENV_VAR: str(paths.data_dir())}


def test_the_stderr_file_is_private_before_launchd_opens_it(home: Path) -> None:
    service.register()
    assert service.stderr_path().stat().st_mode & 0o777 == 0o600


def test_register_replaces_an_earlier_plist_and_a_symlink(home: Path) -> None:
    path = service.plist_path()
    path.parent.mkdir(parents=True)
    elsewhere = home / "elsewhere.plist"
    elsewhere.write_text("keep me")
    path.symlink_to(elsewhere)
    service.register()
    assert not path.is_symlink()
    assert elsewhere.read_text() == "keep me"
    assert not list(path.parent.glob(".*.tmp"))


def test_no_environment_is_set_without_the_data_folder_override(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(paths.HOME_ENV_VAR)
    assert "EnvironmentVariables" not in service.plist_document()


@pytest.mark.parametrize("python", ["", "python3", "/usr/bin/py\nthon"])
def test_register_refuses_a_python_path_it_cant_use(
    home: Path, monkeypatch: pytest.MonkeyPatch, python: str
) -> None:
    monkeypatch.setattr(sys, "executable", python)
    with pytest.raises(service.ServiceError, match="absolute path"):
        service.register()
    assert not service.plist_path().exists()


def test_registered_program_reads_back_or_is_none(home: Path) -> None:
    assert service.registered_program() is None
    service.register()
    assert service.registered_program() == service.program()
    service.plist_path().write_bytes(b"not a plist")
    assert service.registered_program() is None
    service.plist_path().write_bytes(plistlib.dumps({"ProgramArguments": [1, 2]}))
    assert service.registered_program() is None
    service.plist_path().write_bytes(plistlib.dumps({"ProgramArguments": []}))
    assert service.registered_program() is None


# launchctl.


def test_launchctl_is_run_by_fixed_path_without_a_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[object] = []

    def fake_run(arguments: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        seen.append((arguments, options.get("shell", False)))
        return subprocess.CompletedProcess(arguments, 0, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    service.run_launchctl(["print", service.target()])
    assert seen == [(["/bin/launchctl", "print", f"gui/{os.getuid()}/{service.LABEL}"], False)]


def test_launchctl_that_cant_run_is_a_service_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object, **_options: object) -> None:
        raise subprocess.TimeoutExpired("launchctl", 15)

    monkeypatch.setattr(subprocess, "run", broken)
    with pytest.raises(service.ServiceError, match="TimeoutExpired"):
        service.run_launchctl(["print", service.target()])


def test_loaded_reads_state_pid_and_last_exit() -> None:
    assert service.loaded(FakeLaunchctl()) is None
    state = service.loaded(FakeLaunchctl(loaded=True))
    assert state == service.Loaded(running=True, pid=4242, last_exit="0")
    stopped = service.loaded(FakeLaunchctl(loaded=True, running=False))
    assert stopped == service.Loaded(running=False, pid=None, last_exit="0")


def test_an_unexpected_print_failure_is_reported() -> None:
    fake = FakeLaunchctl(loaded=True)
    fake.fail = "print"
    with pytest.raises(service.ServiceError, match="launchctl print failed: Bootstrap failed"):
        service.loaded(fake)


def test_load_bootstraps_or_leaves_a_running_server(home: Path) -> None:
    service.register()
    fake = FakeLaunchctl()
    assert service.load(fake)
    assert fake.calls[-1] == ["bootstrap", service.domain(), str(service.plist_path())]
    assert not service.load(fake)
    assert fake.actions()[-1] == "print"


def test_load_reloads_an_agent_that_isnt_running(home: Path) -> None:
    """kickstart would wait out launchd's restart throttle."""
    service.register()
    fake = FakeLaunchctl(loaded=True, running=False)
    assert service.load(fake)
    assert fake.actions() == ["print", "print", "bootout", "print", "bootstrap"]
    assert "kickstart" not in fake.actions()


def test_unload_waits_until_launchd_lets_go() -> None:
    class Slow(FakeLaunchctl):
        polls = 0

        def __call__(self, arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
            if arguments[0] == "bootout":
                self.calls.append(list(arguments))
                return subprocess.CompletedProcess(arguments, 0, "", "")
            if arguments[0] == "print" and "bootout" in self.actions():
                self.polls += 1
                self.loaded = self.polls < 3
            return super().__call__(arguments)

    slept: list[float] = []
    fake = Slow(loaded=True)
    assert service.unload(fake, slept.append)
    assert len(slept) == 2


def test_unload_gives_up_after_a_while() -> None:
    class Stuck(FakeLaunchctl):
        def __call__(self, arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
            if arguments[0] == "bootout":
                self.calls.append(list(arguments))
                return subprocess.CompletedProcess(arguments, 0, "", "")
            return super().__call__(arguments)

    with pytest.raises(service.ServiceError, match="didn't stop within 10 seconds"):
        service.unload(Stuck(loaded=True), lambda _s: None)


def test_load_refuses_without_a_plist(home: Path) -> None:
    with pytest.raises(service.ServiceError, match="remote register"):
        service.load(FakeLaunchctl())


@pytest.mark.parametrize("failing", ["bootstrap", "bootout"])
def test_launchctl_failures_are_reported(home: Path, failing: str) -> None:
    service.register()
    fake = FakeLaunchctl(loaded=failing != "bootstrap", running=False)
    fake.fail = failing
    with pytest.raises(service.ServiceError, match=f"launchctl {failing} failed"):
        service.load(fake)


def test_a_failure_with_no_words_gives_the_status() -> None:
    result = subprocess.CompletedProcess(["x"], 9, "", "")
    assert service._failed("bootout", result) == "launchctl bootout failed: exit status 9"


def test_unregister_unloads_and_removes(home: Path) -> None:
    service.register()
    fake = FakeLaunchctl(loaded=True)
    assert service.unregister(fake)
    assert not service.plist_path().exists()
    assert fake.actions() == ["print", "bootout", "print"]
    assert not service.unregister(FakeLaunchctl())


def test_listening_checks_127_0_0_1() -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        assert service.listening(port)
    assert not service.listening(port)


# The commands.


def test_start_turns_remote_on_then_loads(home: Path) -> None:
    write()
    service.register()
    fake = FakeLaunchctl()
    said = command("start", fake)
    assert "Remote access is on" in said
    assert load(paths.settings_path()).settings.remote.enabled  # type: ignore[union-attr]
    assert fake.actions() == ["print", "bootstrap"]


def test_start_refuses_until_remote_is_set_up(home: Path) -> None:
    write(Remote(public_url="https://mail.example.com/mcp"))
    service.register()
    fake = FakeLaunchctl()
    with pytest.raises(cli.CommandError, match=r"remote\.issuer"):
        command("start", fake)
    assert fake.calls == []


def test_start_without_a_registration_says_to_register(home: Path) -> None:
    write()
    with pytest.raises(cli.CommandError, match="Run: bridge-mail-mcp remote register"):
        command("start", FakeLaunchctl())


def test_stop_turns_remote_off_then_unloads(home: Path) -> None:
    write(replace(REMOTE, enabled=True))
    service.register()
    fake = FakeLaunchctl(loaded=True)
    assert "The remote server is stopped" in command("stop", fake)
    assert not load(paths.settings_path()).settings.remote.enabled  # type: ignore[union-attr]
    assert "wasn't running" in command("stop", fake)


def test_register_and_unregister_commands(home: Path) -> None:
    write()
    said = command("register", FakeLaunchctl())
    assert "Registered" in said
    assert "remote start" in said
    assert "restart it" in command("register", FakeLaunchctl(loaded=True))
    assert "Stopped and removed" in command("unregister", FakeLaunchctl(loaded=True))
    assert "nothing to remove" in command("unregister", FakeLaunchctl())


def test_status_reports_each_state(home: Path) -> None:
    write(Remote(public_url="https://mail.example.com/mcp"))
    said = command("status", FakeLaunchctl())
    assert "Remote access: off" in said
    assert "Not set yet: remote.issuer, remote.allowed_subjects" in said
    assert "Service: not registered" in said

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        free = sock.getsockname()[1]
    write(replace(REMOTE, enabled=True, port=free))
    service.register()
    said = command("status", FakeLaunchctl())
    assert "Remote access: on" in said
    assert "Server: stopped" in said

    said = command("status", FakeLaunchctl(loaded=True))
    assert "Server: running (process 4242)" in said
    assert f"Not listening on 127.0.0.1:{free} yet" in said

    said = command("status", FakeLaunchctl(loaded=True, running=False))
    assert "Server: not running (last exit status 0)" in said
    assert "server.log says why" in said


def test_status_says_when_listening(home: Path) -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        write(replace(REMOTE, enabled=True, port=port))
        service.register()
        assert f"Listening on 127.0.0.1:{port}" in command("status", FakeLaunchctl(loaded=True))


def test_status_notices_a_registered_program_that_is_gone(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write()
    service.register()  # while it's still there
    monkeypatch.setattr(sys, "executable", str(home / "gone" / "python"))
    service.plist_path().write_bytes(plistlib.dumps({"ProgramArguments": service.program()}))
    assert "The registered program is gone" in command("status", FakeLaunchctl())


def test_status_with_broken_settings(home: Path) -> None:
    paths.settings_path().write_text("{")
    said = command("status", FakeLaunchctl())
    assert "The settings file is invalid" in said


def test_a_launchctl_failure_is_a_refused_command(home: Path) -> None:
    write()
    service.register()
    fake = FakeLaunchctl()
    fake.fail = "bootstrap"
    with pytest.raises(cli.CommandError, match="launchctl bootstrap failed"):
        command("start", fake)


def test_main_runs_the_remote_commands(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeLaunchctl()
    monkeypatch.setattr(service, "run_launchctl", fake)
    out = io.StringIO()
    assert cli.main(["remote", "status"], out) == cli.EXIT_OK
    assert "Service: not registered" in out.getvalue()
    assert cli.main(["remote", "start"], io.StringIO()) == cli.EXIT_REFUSED


def test_service_flag_needs_http(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["serve", "--service"]) == cli.EXIT_REFUSED
    assert "--service only goes with --http" in capsys.readouterr().err


def test_serve_passes_the_service_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    from bridge_mail_mcp.http import serve  # noqa: PLC0415

    seen: list[bool] = []

    def fake_main(*, service: bool) -> int:
        seen.append(service)
        return 0

    monkeypatch.setattr(serve, "main", fake_main)
    assert cli.main(["serve", "--http", "--service"]) == 0
    assert cli.main(["serve", "--http"]) == 0
    assert seen == [True, False]


def test_under_launchd_a_start_refusal_exits_0(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bridge_mail_mcp.http import serve  # noqa: PLC0415

    monkeypatch.setenv(paths.HOME_ENV_VAR, str(tmp_path / "home"))
    monkeypatch.setattr("bridge_mail_mcp.logs.setup_logging", lambda: None)
    assert serve.main(service=True) == 0
    assert serve.main() == 2


def test_stop_clears_the_setting_before_bootout(home: Path) -> None:
    write(replace(REMOTE, enabled=True))
    service.register()
    seen: list[bool] = []
    fake = FakeLaunchctl(loaded=True)

    def launchctl(arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if arguments[0] == "bootout":
            remote = load(paths.settings_path()).settings.remote
            seen.append(bool(remote and remote.enabled))
        return fake(arguments)

    out = io.StringIO()
    cli._run_service(paths.settings_path(), "stop", out, launchctl)
    assert seen == [False]
    assert out.getvalue().index("Remote access is off.") < out.getvalue().index("stopped")


def test_stop_stops_the_server_even_with_broken_settings(home: Path) -> None:
    service.register()
    paths.settings_path().write_text("{")
    fake = FakeLaunchctl(loaded=True)
    out = io.StringIO()
    with pytest.raises(cli.CommandError, match="wasn't turned off in the settings"):
        cli._run_service(paths.settings_path(), "stop", out, fake)
    assert not fake.loaded
    assert "The remote server is stopped." in out.getvalue()


def test_a_failed_start_says_remote_access_is_on(home: Path) -> None:
    write()
    service.register()
    fake = FakeLaunchctl()
    fake.fail = "bootstrap"
    with pytest.raises(cli.CommandError, match="Remote access was left off"):
        command("start", fake)
    assert not load(paths.settings_path()).settings.remote.enabled  # type: ignore[union-attr]


def test_register_that_cant_write_names_the_folder(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(*_args: object, **_kwargs: object) -> int:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(os, "open", denied)
    with pytest.raises(service.ServiceError, match="LaunchAgents"):
        service.register()


def test_a_failed_bootout_is_a_refused_stop(home: Path) -> None:
    write(replace(REMOTE, enabled=True))
    service.register()
    fake = FakeLaunchctl(loaded=True)
    fake.fail = "bootout"
    with pytest.raises(cli.CommandError, match="launchctl bootout failed"):
        command("stop", fake)


def test_a_failed_start_keeps_remote_on_if_it_was_on(home: Path) -> None:
    write(replace(REMOTE, enabled=True))
    service.register()
    fake = FakeLaunchctl()
    fake.fail = "bootstrap"
    with pytest.raises(cli.CommandError, match="was already on and stays on"):
        command("start", fake)


def test_start_before_register_changes_nothing(home: Path) -> None:
    write()
    with pytest.raises(cli.CommandError, match="remote register"):
        command("start", FakeLaunchctl())
    assert not load(paths.settings_path()).settings.remote.enabled  # type: ignore[union-attr]


def test_a_failed_start_that_cant_switch_back_says_so(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write()
    service.register()
    fake = FakeLaunchctl()
    fake.fail = "bootstrap"
    real_edit = cli._edit
    calls = 0

    def edit_once(path: Path, change: object) -> object:
        nonlocal calls
        calls += 1
        if calls > 1:
            raise cli.CommandError("locked")
        return real_edit(path, change)  # type: ignore[arg-type]

    monkeypatch.setattr(cli, "_edit", edit_once)
    with pytest.raises(cli.CommandError, match="Remote access is on, but the remote server didn't"):
        command("start", fake)


def test_stop_turns_remote_off_even_if_launchctl_fails(home: Path) -> None:
    write(replace(REMOTE, enabled=True))
    service.register()
    fake = FakeLaunchctl(loaded=True)
    fake.fail = "bootout"
    with pytest.raises(cli.CommandError, match="may still be running"):
        command("stop", fake)
    assert not load(paths.settings_path()).settings.remote.enabled  # type: ignore[union-attr]


def test_remote_commands_refuse_sudo(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    fake = FakeLaunchctl()
    with pytest.raises(cli.CommandError, match="without sudo"):
        command("register", fake)
    assert not service.plist_path().exists()
    assert fake.calls == []


def test_a_relative_data_folder_is_refused(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(paths.HOME_ENV_VAR, "rel/data")
    with pytest.raises(service.ServiceError, match="absolute path"):
        service.plist_document()


def test_register_names_the_data_folder_and_status_notices_another(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write()
    assert f"It uses the data folder {paths.data_dir()}" in command("register", FakeLaunchctl())
    other = home / "other"
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(other))
    paths.ensure_data_dir()
    assert "Commands run here don't change its settings" in command("status", FakeLaunchctl())


def test_status_notices_a_service_on_the_default_folder(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write()
    monkeypatch.delenv(paths.HOME_ENV_VAR)
    service.register()
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(home / "data"))
    assert "uses the default data folder" in command("status", FakeLaunchctl())


def test_registered_data_dir_of_a_broken_plist_is_none(home: Path) -> None:
    service.plist_path().parent.mkdir(parents=True)
    service.plist_path().write_bytes(b"junk")
    assert service.registered_data_dir() is None


def test_status_says_another_program_has_the_port(home: Path) -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        write(replace(REMOTE, enabled=True, port=port))
        service.register()
        said = command("status", FakeLaunchctl(loaded=True, running=False))
    assert "Another program is using" in said
    assert "Listening on" not in said


def test_status_explains_a_stopped_server_while_remote_is_off(home: Path) -> None:
    write()
    service.register()
    said = command("status", FakeLaunchctl(loaded=True, running=False))
    assert "doesn't start while remote access is off" in said


def test_unregister_that_cant_remove_names_the_folder(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service.register()

    def denied(_self: Path, missing_ok: bool = False) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "unlink", denied)
    with pytest.raises(service.ServiceError, match="couldn't be removed"):
        service.unregister(FakeLaunchctl())


def test_under_launchd_it_doesnt_start_while_remote_is_off(
    home: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from bridge_mail_mcp.http import serve  # noqa: PLC0415

    monkeypatch.setattr("bridge_mail_mcp.logs.setup_logging", lambda: None)
    caplog.set_level("INFO", logger="bridge_mail_mcp")  # alone, nothing else set it up
    write()
    monkeypatch.setattr(serve, "bind", _no_bind)
    assert serve.main(service=True) == 0
    assert "Remote access is off, so the remote server didn't start" in caplog.text


def _no_bind(_port: int) -> None:
    raise AssertionError("it must not bind")


def test_an_unusable_data_folder_is_a_start_refusal(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bridge_mail_mcp.http import serve  # noqa: PLC0415

    monkeypatch.setattr("bridge_mail_mcp.logs.setup_logging", lambda: None)

    def unsafe() -> Path:
        raise OSError("symlink")

    monkeypatch.setattr(paths, "ensure_data_dir", unsafe)
    assert serve.main(service=True) == 0
    assert serve.main() == 2


def test_start_when_already_running_says_so(home: Path) -> None:
    write()
    service.register()
    assert "was already running" in command("start", FakeLaunchctl(loaded=True))


# From the security review before 0.3.0.


def test_the_server_runs_isolated_from_python_variables_and_the_working_folder() -> None:
    assert service.SERVE_ARGUMENTS[0] == "-I"


@pytest.mark.parametrize(
    "content",
    [
        b"<?xml version='1.0'?><plist><dict><key>a</key>",  # malformed XML
        b"<plist>" + b"<array>" * 5000 + b"</array>" * 5000 + b"</plist>",  # deep nesting
        b"x" * (service.MAX_PLIST_BYTES + 1),
        b"\x00\x01binary junk",
    ],
)
def test_a_planted_plist_is_unreadable_not_a_crash(home: Path, content: bytes) -> None:
    service.plist_path().parent.mkdir(parents=True)
    service.plist_path().write_bytes(content)
    assert service.registered_program() is None
    assert service.registered_data_dir() is None


def test_status_shows_plist_text_escaped(home: Path) -> None:
    write()
    service.plist_path().parent.mkdir(parents=True)
    # XML plists can't hold control characters, but binary ones can.
    service.plist_path().write_bytes(
        plistlib.dumps(
            {
                "ProgramArguments": ["/gone/\x1b[31mpython"],
                "EnvironmentVariables": {paths.HOME_ENV_VAR: "/else\x1b]0;x\x07where"},
            },
            fmt=plistlib.FMT_BINARY,
        )
    )
    assert service.registered_program() == ["/gone/\x1b[31mpython"]
    text = command("status", FakeLaunchctl())
    assert "\x1b" not in text
    assert "\x07" not in text


def test_unload_tries_bootout_when_launchctl_cant_say(home: Path) -> None:
    fake = FakeLaunchctl(loaded=True)
    answers = iter([subprocess.CompletedProcess(["print"], 64, "", "Unexpected\n")])

    def flaky(arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if arguments[0] == "print":
            answer = next(answers, None)
            if answer is not None:
                fake.calls.append(list(arguments))
                return answer
        return fake(arguments)

    assert service.unload(flaky, sleep=lambda _s: None)
    assert "bootout" in fake.actions()


def test_status_reports_a_listener_the_service_didnt_start(home: Path) -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        write(replace(REMOTE, port=listener.getsockname()[1]))
        service.register()
        text = command("status", FakeLaunchctl(loaded=False))
    assert "Server: stopped" in text
    assert "something is listening" in text


def test_unregister_turns_remote_access_off_first(home: Path) -> None:
    write(replace(REMOTE, enabled=True))
    service.register()
    fake = FakeLaunchctl(loaded=True)
    text = command("unregister", fake)
    assert "Remote access is off." in text
    remote = load(paths.settings_path()).settings.remote
    assert remote is not None
    assert not remote.enabled
    assert not service.plist_path().exists()


def test_unregister_leaves_unusable_or_off_settings_alone(home: Path) -> None:
    paths.settings_path().write_text("{ not json")
    service.register()
    text = command("unregister", FakeLaunchctl(loaded=False))
    assert "Remote access is off." not in text
    assert paths.settings_path().read_text() == "{ not json"


def test_a_failed_start_unloads_whatever_launchd_loaded(home: Path) -> None:
    write()
    service.register()
    fake = FakeLaunchctl(loaded=False)
    original = fake.__call__

    def loads_then_fails(arguments: Sequence[str]) -> subprocess.CompletedProcess[str]:
        result = original(arguments)
        if arguments[0] == "bootstrap":  # it loaded, but launchctl said it failed
            return subprocess.CompletedProcess(arguments, 5, "", "timed out\n")
        return result

    with pytest.raises(cli.CommandError, match="left off"):
        cli._run_service(paths.settings_path(), "start", io.StringIO(), loads_then_fails)
    assert not fake.loaded
    assert fake.actions()[-2:] == ["bootout", "print"]


def test_start_and_stop_warn_about_another_data_folder(home: Path) -> None:
    write()
    service.register()  # with BRIDGE_MAIL_MCP_HOME set
    os.environ.pop(paths.HOME_ENV_VAR)
    try:
        out = io.StringIO()
        with pytest.raises(cli.CommandError) as stop:
            cli._run_service(paths.settings_path(), "stop", out, FakeLaunchctl(loaded=True))
        with pytest.raises(cli.CommandError, match="Nothing was changed"):
            cli._run_service(paths.settings_path(), "start", io.StringIO(), FakeLaunchctl())
    finally:
        os.environ[paths.HOME_ENV_VAR] = str(home / "data")
    # Stopped now, but never told "off" about settings it didn't change.
    assert "The service uses the data folder" in str(stop.value)
    assert "starts again at the next login" in str(stop.value)
    assert "Remote access is off." not in out.getvalue()
    assert "The remote server is stopped." in out.getvalue()


def test_register_explains_a_custom_data_folder(home: Path) -> None:
    text = command("register", FakeLaunchctl())
    assert "won't control this server" in text


@pytest.mark.parametrize("mode", [0o775, 0o757])
def test_a_folder_others_can_change_is_found(tmp_path: Path, mode: int) -> None:
    shared = tmp_path / "shared"
    inner = shared / "venv" / "bin"
    inner.mkdir(parents=True)
    shared.chmod(mode)
    try:
        assert service.writable_by_others(inner) == shared
    finally:
        shared.chmod(0o755)


def test_a_sticky_shared_folder_is_fine(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    (shared / "mine").mkdir(parents=True)
    shared.chmod(0o1777)
    try:
        assert service.writable_by_others(shared / "mine") != shared
    finally:
        shared.chmod(0o755)


def test_register_warns_when_others_can_change_the_install(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "writable_by_others", lambda path: path)
    assert "other users of this Mac can change" in command("register", FakeLaunchctl())


def test_every_command_refuses_to_run_as_root(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write()
    before = paths.settings_path().read_bytes()
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    for argv in (["pause"], ["resume"], ["settings", "profile", "organize"], ["remote", "stop"]):
        assert cli.main(argv) == cli.EXIT_REFUSED
        assert "Don't run bridge-mail-mcp with sudo" in capsys.readouterr().err
    assert paths.settings_path().read_bytes() == before


def test_register_refuses_a_python_that_cant_import_it_in_isolation(home: Path) -> None:
    seen: list[list[str]] = []

    def fails(arguments: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        seen.append(arguments)
        return subprocess.CompletedProcess(arguments, 1, b"", b"No module named bridge_mail_mcp")

    with pytest.raises(service.ServiceError, match="PYTHONPATH"):
        service.register(fails)
    assert seen == [[sys.executable, "-I", "-B", "-c", "import bridge_mail_mcp"]]
    assert not service.plist_path().exists()


def test_the_real_python_imports_it_in_isolation(home: Path) -> None:
    service.check_program()  # this test run's own venv


def test_unregister_removes_the_plist_even_if_unloading_fails(home: Path) -> None:
    write()
    service.register()
    fake = FakeLaunchctl(loaded=True)
    fake.fail = "bootout"
    with pytest.raises(cli.CommandError, match="bootout failed"):
        command("unregister", fake)
    assert not service.plist_path().exists()


def test_a_folder_owned_by_another_user_is_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "getuid", lambda: 12345)  # tmp_path is then someone else's
    assert service.writable_by_others(tmp_path) is not None


def test_a_settings_lock_timeout_is_a_plain_refusal(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import fcntl  # noqa: PLC0415

    from bridge_mail_mcp import settings  # noqa: PLC0415

    write()
    monkeypatch.setattr(settings, "SETTINGS_LOCK_SECONDS", 0.1)
    lock = paths.settings_path().with_name(settings.LOCK_FILE_NAME)
    held = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert cli.main(["pause"]) == cli.EXIT_REFUSED
    finally:
        os.close(held)
    assert "didn't finish within 5 seconds" in capsys.readouterr().err
    assert not load(paths.settings_path()).settings.kill_switch
