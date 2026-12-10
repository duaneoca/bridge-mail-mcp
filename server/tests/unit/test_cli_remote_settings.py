"""The `settings remote` commands and how remote settings are saved."""

import io
import json
from dataclasses import replace

import pytest

from bridge_mail_mcp import paths
from bridge_mail_mcp.cli import EXIT_OK, EXIT_REFUSED, main
from bridge_mail_mcp.settings import (
    DEFAULT_SETTINGS,
    REMOTE_SCHEMA_VERSION,
    SCHEMA_VERSION,
    Remote,
    load,
    save,
    to_document,
)

URL = "https://mail.example.com/mcp"
ISSUER = "https://example.us.auth0.com/"


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    code = main(list(argv), out=out)
    return code, out.getvalue()


def remote() -> Remote:
    loaded = load(paths.settings_path())
    assert loaded.problem is None
    assert loaded.settings.remote is not None
    return loaded.settings.remote


def saved_document() -> dict[str, object]:
    document: dict[str, object] = json.loads(paths.settings_path().read_text("utf-8"))
    return document


@pytest.fixture
def settings_file(data_home: object) -> None:
    del data_home
    save(paths.settings_path(), DEFAULT_SETTINGS)


def test_a_file_without_remote_stays_version_1() -> None:
    assert to_document(DEFAULT_SETTINGS)["schema_version"] == SCHEMA_VERSION
    assert "remote" not in to_document(DEFAULT_SETTINGS)


def test_a_file_with_remote_is_version_2_and_round_trips(data_home: object) -> None:
    del data_home
    wanted = replace(
        DEFAULT_SETTINGS,
        remote=Remote(
            enabled=True,
            public_url=URL,
            issuer=ISSUER,
            allowed_subjects=("auth0|1",),
            max_profile="organize",
            port=9000,
        ),
    )
    save(paths.settings_path(), wanted)
    assert saved_document()["schema_version"] == REMOTE_SCHEMA_VERSION
    assert load(paths.settings_path()).settings == wanted


def test_unset_addresses_are_left_out_of_the_file(data_home: object) -> None:
    del data_home
    save(paths.settings_path(), replace(DEFAULT_SETTINGS, remote=Remote()))
    assert saved_document()["remote"] == {
        "enabled": False,
        "allowed_subjects": [],
        "max_profile": "read_only",
        "port": 8765,
    }


def test_missing_for_start_names_every_gap() -> None:
    assert Remote().missing_for_start == (
        "remote.public_url",
        "remote.issuer",
        "remote.allowed_subjects",
    )
    ready = Remote(public_url=URL, issuer=ISSUER, allowed_subjects=("a",))
    assert ready.missing_for_start == ()


@pytest.mark.usefixtures("settings_file")
def test_each_setting_saves_on_its_own() -> None:
    assert run("settings", "remote", "url", URL)[0] == EXIT_OK
    assert remote().public_url == URL
    assert run("settings", "remote", "issuer", ISSUER)[0] == EXIT_OK
    assert remote().issuer == ISSUER
    assert run("settings", "remote", "port", "9000") == (
        EXIT_OK,
        "Remote port set to 9000. Point your tunnel at 127.0.0.1:9000.\n",
    )
    assert remote().port == 9000
    assert run("settings", "remote", "max-profile", "organize")[0] == EXIT_OK
    assert remote().max_profile == "organize"
    assert remote().enabled is False


@pytest.mark.usefixtures("settings_file")
def test_on_refuses_until_setup_is_complete(capsys: pytest.CaptureFixture[str]) -> None:
    code, _ = run("settings", "remote", "on")
    assert code == EXIT_REFUSED
    err = capsys.readouterr().err
    assert "remote.public_url, remote.issuer, remote.allowed_subjects" in err
    assert "docs/remote.md" in err
    assert load(paths.settings_path()).settings.remote is None

    run("settings", "remote", "url", URL)
    run("settings", "remote", "issuer", ISSUER)
    code, _ = run("settings", "remote", "on")
    assert code == EXIT_REFUSED
    assert "remote.allowed_subjects isn't set yet" in capsys.readouterr().err
    assert remote().enabled is False


@pytest.mark.usefixtures("settings_file")
def test_on_and_off() -> None:
    for argv in (("url", URL), ("issuer", ISSUER), ("allow-subject", "auth0|1")):
        run("settings", "remote", *argv)
    code, out = run("settings", "remote", "on")
    assert code == EXIT_OK
    assert "at most what read_only allows, and never more than your profile (read_only)" in out
    assert "paused" not in out
    assert remote().enabled is True
    code, out = run("settings", "show")
    assert "Remote access: on. Remote callers can do at most what read_only allows" in out
    code, out = run("settings", "remote", "off")
    assert code == EXIT_OK
    assert "Every remote call now refuses" in out
    assert remote().enabled is False


@pytest.mark.usefixtures("settings_file")
def test_off_without_a_remote_section_changes_nothing() -> None:
    before = paths.settings_path().read_bytes()
    assert run("settings", "remote", "off")[0] == EXIT_OK
    assert paths.settings_path().read_bytes() == before
    assert "Remote access: off." in run("settings", "show")[1]


@pytest.mark.usefixtures("settings_file")
@pytest.mark.parametrize(
    "address",
    [
        "http://mail.example.com/mcp",
        "https://user@mail.example.com/mcp",
        "https://mail.example.com/mcp?x=1",
        "https://mail.example.com/mcp#x",
        "https://mail.example.com:0/mcp",
        "https://mäil.example.com/",
        "https://mail.example.com/mcp\n",
        "",
        "https://Mail.example.com/mcp",
        "https://127.0.0.1/mcp",
        "https://localhost/mcp",
        "https://mail.example.com:443/mcp",
        "https://mail.example.com/a/../mcp",
    ],
)
@pytest.mark.parametrize("setting", ["url", "issuer"])
def test_bad_addresses_are_refused(
    setting: str, address: str, capsys: pytest.CaptureFixture[str]
) -> None:
    before = paths.settings_path().read_bytes()
    code, _ = run("settings", "remote", setting, address)
    assert code == EXIT_REFUSED
    assert "must start with https://" in capsys.readouterr().err
    assert paths.settings_path().read_bytes() == before


@pytest.mark.usefixtures("settings_file")
@pytest.mark.parametrize("port", ["1023", "65536", "0"])
def test_ports_outside_the_range_are_refused(port: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("settings", "remote", "port", port)[0] == EXIT_REFUSED
    assert "from 1024 to 65535" in capsys.readouterr().err


@pytest.mark.usefixtures("settings_file")
def test_the_ceiling_cannot_be_custom() -> None:
    with pytest.raises(SystemExit):
        run("settings", "remote", "max-profile", "custom")


@pytest.mark.usefixtures("settings_file")
def test_allow_and_disallow_subjects() -> None:
    run("settings", "remote", "allow-subject", "auth0|1")
    run("settings", "remote", "allow-subject", "auth0|2")
    run("settings", "remote", "allow-subject", "auth0|1")
    assert remote().allowed_subjects == ("auth0|1", "auth0|2")
    run("settings", "remote", "disallow-subject", "auth0|1")
    assert remote().allowed_subjects == ("auth0|2",)
    run("settings", "remote", "disallow-subject", "not-there")
    assert remote().allowed_subjects == ("auth0|2",)


@pytest.mark.usefixtures("settings_file")
def test_disallow_without_a_remote_section_changes_nothing() -> None:
    before = paths.settings_path().read_bytes()
    assert run("settings", "remote", "disallow-subject", "x")[0] == EXIT_OK
    assert paths.settings_path().read_bytes() == before


@pytest.mark.usefixtures("settings_file")
@pytest.mark.parametrize("subject", ["a\tb", "", "s" * 256])
def test_bad_subjects_are_refused(subject: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("settings", "remote", "allow-subject", subject)[0] == EXIT_REFUSED
    assert "Not saved, because the result would be invalid" in capsys.readouterr().err


@pytest.mark.usefixtures("settings_file")
def test_twenty_subjects_at_most(capsys: pytest.CaptureFixture[str]) -> None:
    for n in range(20):
        assert run("settings", "remote", "allow-subject", f"s{n}")[0] == EXIT_OK
    assert run("settings", "remote", "allow-subject", "one-more")[0] == EXIT_REFUSED
    assert "more than 20 entries" in capsys.readouterr().err


def test_remote_commands_refuse_without_a_settings_file(
    data_home: object, capsys: pytest.CaptureFixture[str]
) -> None:
    del data_home
    assert run("settings", "remote", "url", URL)[0] == EXIT_REFUSED
    assert "There's no settings file yet" in capsys.readouterr().err
    assert not paths.settings_path().exists()


def test_pause_drops_remote_from_an_invalid_file(data_home: object) -> None:
    del data_home
    path = paths.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "kill_switch": False,
                "profile": "read_only",
                "remote": {"enabled": True, "public_url": "http://bad"},
            }
        ),
        encoding="utf-8",
    )
    assert run("pause")[0] == EXIT_OK
    loaded = load(path)
    assert loaded.problem is None
    assert loaded.settings.remote is None
    assert saved_document()["schema_version"] == SCHEMA_VERSION


def ready() -> None:
    for argv in (("url", URL), ("issuer", ISSUER), ("allow-subject", "auth0|1")):
        assert run("settings", "remote", *argv)[0] == EXIT_OK


@pytest.mark.usefixtures("settings_file")
def test_on_while_paused_says_so() -> None:
    ready()
    assert run("pause")[0] == EXIT_OK
    code, out = run("settings", "remote", "on")
    assert code == EXIT_OK
    assert "paused, so every call refuses until you resume" in out


@pytest.mark.usefixtures("settings_file")
@pytest.mark.parametrize("subject", [" auth0|1", "auth0|1 ", "auth0|1\u00a0"])
def test_subjects_with_edge_spaces_are_refused(
    subject: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("settings", "remote", "allow-subject", subject)[0] == EXIT_REFUSED
    assert "starts or ends with a space" in capsys.readouterr().err


@pytest.mark.usefixtures("settings_file")
def test_the_last_subject_stays_while_remote_is_on(capsys: pytest.CaptureFixture[str]) -> None:
    ready()
    run("settings", "remote", "on")
    assert run("settings", "remote", "disallow-subject", "auth0|1")[0] == EXIT_REFUSED
    assert "Turn remote access off first" in capsys.readouterr().err
    assert remote().allowed_subjects == ("auth0|1",)
    run("settings", "remote", "off")
    assert run("settings", "remote", "disallow-subject", "auth0|1")[0] == EXIT_OK
    assert remote().allowed_subjects == ()


def test_a_file_switched_on_but_incomplete_locks(data_home: object) -> None:
    del data_home
    path = paths.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '{"schema_version": 2, "kill_switch": false, "profile": "read_only", '
        '"remote": {"enabled": true}}',
        encoding="utf-8",
    )
    loaded = load(path)
    assert loaded.settings.locked == "invalid"
    assert loaded.problem is not None
    assert "remote.enabled: can't be true until" in loaded.problem
