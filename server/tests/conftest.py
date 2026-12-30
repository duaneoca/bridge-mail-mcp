from collections.abc import Iterator
from pathlib import Path

import pytest

from bridge_mail_mcp import activity, logs, paths, tls
from tests.fakebridge import BridgeCertificate, make_certificate


@pytest.fixture(autouse=True)
def fresh_repeats(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts with no lines held back by logs.repeats."""
    monkeypatch.setattr(logs, "repeats", logs.Repeats())


@pytest.fixture(autouse=True)
def no_real_pin_check(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Outside integration tests, a heartbeat's certificate check never connects.

    The owner's Mac runs Bridge on the usual port, so a heartbeat left with
    the real checker could reach it. Tests that want a check pass their own
    `pin_checker`; any other check fails the test.
    """
    if request.node.get_closest_marker("integration"):
        yield
        return
    attempts: list[tuple[str, int, tls.Security]] = []

    def refuse(host: str, port: int, security: tls.Security, _pinned: bytes) -> None:
        attempts.append((host, port, security))

    monkeypatch.setattr(activity, "DEFAULT_PIN_CHECKER", refuse)
    yield
    assert not attempts, f"a heartbeat tried the real certificate check: {attempts}"


@pytest.fixture(autouse=True)
def app_open(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests run as though the menu bar app is open (decision 0032).

    Tests of the app check pass their own `app_running` to the guard, call
    `paths.app_lock_held` directly, or are marked `real_app_check`.
    """
    if request.node.get_closest_marker("real_app_check"):
        return
    monkeypatch.setattr(paths, "app_is_running", lambda: True)


@pytest.fixture
def data_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the data folder at a temporary directory for the test."""
    home = tmp_path / "BridgeMailMCP"
    monkeypatch.setenv(paths.HOME_ENV_VAR, str(home))
    return home


@pytest.fixture(scope="session")
def bridge_cert(tmp_path_factory: pytest.TempPathFactory) -> BridgeCertificate:
    """A throwaway self-signed certificate for the fake Bridge."""
    return make_certificate(tmp_path_factory.mktemp("certs"), "bridge")


@pytest.fixture(scope="session")
def other_cert(tmp_path_factory: pytest.TempPathFactory) -> BridgeCertificate:
    """A second certificate, standing in for Bridge after it changed its certificate."""
    return make_certificate(tmp_path_factory.mktemp("certs-other"), "other")
