import errno
import fcntl
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from bridge_mail_mcp import paths


def test_the_app_lock_is_in_the_data_folder(data_home: Path) -> None:
    assert paths.app_lock_path() == data_home / "app.lock"


def test_no_lock_file_means_no_app(tmp_path: Path) -> None:
    assert not paths.app_lock_held(tmp_path / "app.lock")
    assert not (tmp_path / "app.lock").exists()  # never created


def test_a_lock_file_nobody_holds_means_no_app(tmp_path: Path) -> None:
    lock = tmp_path / "app.lock"
    lock.touch(mode=0o600)
    assert not paths.app_lock_held(lock)


def test_a_held_lock_means_the_app_runs(tmp_path: Path) -> None:
    lock = tmp_path / "app.lock"
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert paths.app_lock_held(lock)
        assert paths.app_lock_held(lock)  # asking doesn't take it
        fcntl.flock(fd, fcntl.LOCK_UN)
        assert not paths.app_lock_held(lock)
    finally:
        os.close(fd)


def test_asking_leaves_the_lock_free_for_the_app(tmp_path: Path) -> None:
    lock = tmp_path / "app.lock"
    lock.touch(mode=0o600)
    assert not paths.app_lock_held(lock)
    fd = os.open(lock, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # raises if the probe kept a lock
    finally:
        os.close(fd)


def test_a_lock_held_by_another_process_means_the_app_runs(tmp_path: Path) -> None:
    lock = tmp_path / "app.lock"
    holder = subprocess.Popen(  # noqa: S603 - fixed arguments
        [
            sys.executable,
            "-c",
            "import fcntl, os, sys; fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600); "
            "fcntl.flock(fd, fcntl.LOCK_EX); print('held', flush=True); sys.stdin.read()",
            str(lock),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline() == "held\n"
        assert paths.app_lock_held(lock)
    finally:
        holder.kill()
        holder.wait()
    assert not paths.app_lock_held(lock)  # the lock goes with the process


@pytest.mark.parametrize("kind", ["symlink", "folder", "fifo"])
def test_anything_but_a_plain_file_means_no_app(tmp_path: Path, kind: str) -> None:
    lock = tmp_path / "app.lock"
    if kind == "symlink":
        target = tmp_path / "real"
        fd = os.open(target, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        lock.symlink_to(target)
    elif kind == "folder":
        lock.mkdir()
    else:
        os.mkfifo(lock)
    assert not paths.app_lock_held(lock)


@pytest.mark.real_app_check
def test_app_is_running_asks_the_data_folders_lock(data_home: Path) -> None:
    data_home.mkdir(mode=0o700)
    assert not paths.app_is_running()
    fd = os.open(data_home / "app.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        assert paths.app_is_running()
    finally:
        os.close(fd)


def test_a_file_that_cant_be_locked_means_no_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = tmp_path / "app.lock"
    lock.touch(mode=0o600)

    def unsupported(_fd: int, _operation: int) -> None:
        raise OSError(errno.EOPNOTSUPP, "not supported")

    monkeypatch.setattr(fcntl, "flock", unsupported)
    assert not paths.app_lock_held(lock)


def test_default_data_dir_is_application_support(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(paths.HOME_ENV_VAR, raising=False)
    assert paths.data_dir() == Path.home() / "Library/Application Support/BridgeMailMCP"


def test_override_moves_every_file(data_home: Path) -> None:
    assert paths.data_dir() == data_home
    assert paths.settings_path() == data_home / "settings.json"
    assert paths.activity_db_path() == data_home / "activity.db"
    assert paths.bridge_cert_path() == data_home / "bridge-cert.pem"
    assert paths.log_dir() == data_home / "logs"


def test_ensure_data_dir_creates_private_folder(data_home: Path) -> None:
    created = paths.ensure_data_dir()
    assert created == data_home
    assert created.is_dir()
    assert created.stat().st_mode & 0o777 == 0o700


# Private files


def mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def test_make_private_file_creates_and_tightens(tmp_path: Path) -> None:
    new = tmp_path / "new.db"
    paths.make_private_file(new)
    assert mode(new) == 0o600
    loose = tmp_path / "loose.db"
    loose.write_text("keep me", encoding="utf-8")
    loose.chmod(0o644)
    paths.make_private_file(loose)
    assert mode(loose) == 0o600
    assert loose.read_text(encoding="utf-8") == "keep me"


@pytest.mark.parametrize("function", [paths.make_private_file, paths.tighten_if_present])
def test_symlinks_are_refused_and_not_followed(tmp_path: Path, function: object) -> None:
    target = tmp_path / "elsewhere"
    target.write_text("", encoding="utf-8")
    target.chmod(0o644)
    link = tmp_path / "activity.db"
    link.symlink_to(target)
    with pytest.raises(paths.UnsafeFileError, match="isn't a regular file"):
        function(link)  # type: ignore[operator]
    assert mode(target) == 0o644


@pytest.mark.parametrize("function", [paths.make_private_file, paths.tighten_if_present])
def test_fifos_and_folders_are_refused(tmp_path: Path, function: object) -> None:
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    folder = tmp_path / "folder"
    folder.mkdir()
    for path in (fifo, folder):
        with pytest.raises(paths.UnsafeFileError, match="isn't a regular file"):
            function(path)  # type: ignore[operator]


@pytest.mark.parametrize("function", [paths.make_private_file, paths.tighten_if_present])
def test_files_of_another_user_are_refused(
    tmp_path: Path, function: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "theirs"
    path.write_text("", encoding="utf-8")
    monkeypatch.setattr(os, "getuid", lambda: os.stat(path).st_uid + 1)
    with pytest.raises(paths.UnsafeFileError, match="another user"):
        function(path)  # type: ignore[operator]


def test_tighten_if_present_ignores_missing_files(tmp_path: Path) -> None:
    paths.tighten_if_present(tmp_path / "missing")
    assert not (tmp_path / "missing").exists()


def test_tighten_if_present_tightens(tmp_path: Path) -> None:
    path = tmp_path / "activity.db-wal"
    path.write_text("", encoding="utf-8")
    path.chmod(0o644)
    paths.tighten_if_present(path)
    assert mode(path) == 0o600


def test_missing_folder_is_an_ordinary_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        paths.make_private_file(tmp_path / "no-folder" / "file")


@pytest.mark.parametrize("function", [paths.make_private_file, paths.tighten_if_present])
def test_hard_links_are_refused(tmp_path: Path, function: object) -> None:
    original = tmp_path / "original"
    original.write_text("", encoding="utf-8")
    os.link(original, tmp_path / "second-name")
    with pytest.raises(paths.UnsafeFileError, match="hard link"):
        function(original)  # type: ignore[operator]


def test_file_removed_between_checks_is_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "racy"
    real_open = os.open
    calls = 0

    def first_says_exists(*args: object, **kwargs: object) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise FileExistsError
        return real_open(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "open", first_says_exists)
    paths.make_private_file(path)
    assert mode(path) == 0o600


def test_tightening_never_opens_the_file(tmp_path: Path) -> None:
    """Closing any descriptor on a file drops the process's SQLite locks on it."""
    holder = tmp_path / "activity.db"
    first = sqlite3.connect(holder, isolation_level=None)
    try:
        first.execute("PRAGMA journal_mode = WAL")
        first.execute("CREATE TABLE t (x)")
        first.execute("BEGIN IMMEDIATE")
        holder.chmod(0o644)
        paths.make_private_file(holder)
        paths.tighten_if_present(holder.with_name("activity.db-shm"))
        paths.tighten_if_present(holder.with_name("activity.db-wal"))
        other = subprocess.run(  # noqa: S603 - fixed arguments
            [
                sys.executable,
                "-c",
                "import sqlite3, sys\n"
                "c = sqlite3.connect(sys.argv[1], timeout=0, isolation_level=None)\n"
                "c.execute('BEGIN IMMEDIATE')",
                str(holder),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        assert other.returncode != 0
        assert "locked" in other.stderr
    finally:
        first.close()


# Private folders


def test_ensure_private_dir_creates_and_tightens(tmp_path: Path) -> None:
    folder = tmp_path / "logs"
    paths.ensure_private_dir(folder)
    assert mode(folder) == 0o700
    folder.chmod(0o755)
    paths.ensure_private_dir(folder)
    assert mode(folder) == 0o700


def test_symlinked_folder_is_refused(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "logs").symlink_to(tmp_path / "real")
    with pytest.raises(paths.UnsafeFileError, match="isn't a regular folder"):
        paths.ensure_private_dir(tmp_path / "logs")


def test_file_in_place_of_folder_is_refused(tmp_path: Path) -> None:
    (tmp_path / "logs").write_text("", encoding="utf-8")
    with pytest.raises(FileExistsError):
        paths.ensure_private_dir(tmp_path / "logs")


# Appending to a log without following links


def test_open_private_append_creates_and_tightens(tmp_path: Path) -> None:
    path = tmp_path / "server.log"
    os.close(paths.open_private_append(path))
    assert mode(path) == 0o600
    path.chmod(0o644)
    fd = paths.open_private_append(path)
    try:
        os.write(fd, b"line\n")
    finally:
        os.close(fd)
    assert mode(path) == 0o600
    assert path.read_bytes() == b"line\n"


def test_open_private_append_refuses_what_isnt_a_plain_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "target"
    target.write_text("", encoding="utf-8")
    (tmp_path / "link").symlink_to(target)
    os.mkfifo(tmp_path / "fifo")
    (tmp_path / "folder").mkdir()
    for name in ("link", "fifo", "folder"):
        with pytest.raises(paths.UnsafeFileError, match="isn't a regular file"):
            paths.open_private_append(tmp_path / name)
    os.link(target, tmp_path / "hard")
    with pytest.raises(paths.UnsafeFileError, match="hard link"):
        paths.open_private_append(target)
    with pytest.raises(FileNotFoundError):
        paths.open_private_append(tmp_path / "missing" / "server.log")


# Locks


def test_lock_exclusive_waits_then_gives_up(tmp_path: Path) -> None:
    holder = paths.open_lock_file(tmp_path / ".lock")
    waiter = paths.open_lock_file(tmp_path / ".lock")
    try:
        assert paths.lock_exclusive(holder, 1)
        assert not paths.lock_exclusive(waiter, 0.1)
        paths.unlock(holder)
        assert paths.lock_exclusive(waiter, 1)
    finally:
        os.close(holder)
        os.close(waiter)
