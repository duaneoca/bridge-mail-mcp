import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from bridge_mail_mcp import logs, paths


@pytest.mark.usefixtures("data_home")
def test_setup_logging_writes_private_file_and_not_stdout(
    capsys: pytest.CaptureFixture[str],
) -> None:
    logger = logs.setup_logging()
    try:
        logging.getLogger("bridge_mail_mcp.activity").warning("a warning")
        logging.getLogger("bridge_mail_mcp.activity").info("some info")
        for handler in logger.handlers:
            handler.flush()
        log_file = paths.log_dir() / logs.LOG_FILE_NAME
        text = log_file.read_text(encoding="utf-8")
        assert "a warning" in text
        assert "some info" in text
        assert log_file.stat().st_mode & 0o777 == 0o600
        assert paths.log_dir().stat().st_mode & 0o777 == 0o700
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "a warning" in captured.err
        assert "some info" not in captured.err
    finally:
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()


@pytest.mark.usefixtures("data_home")
def test_setup_logging_twice_does_not_duplicate_handlers() -> None:
    logs.setup_logging()
    logger = logs.setup_logging()
    try:
        real = [h for h in logger.handlers if not isinstance(h, logging.NullHandler)]
        assert len(real) == 2
        assert all(
            getattr(handler, "stream", None) is not sys.stdout for handler in logger.handlers
        )
    finally:
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()


@pytest.mark.usefixtures("data_home")
def test_rotated_files_stay_private(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(logs, "MAX_LOG_BYTES", 200)
    logger = logs.setup_logging()
    try:
        for n in range(50):
            logger.info("line %s %s", n, "x" * 40)
        files = sorted(paths.log_dir().glob("server.log*"))
        assert len(files) > 1
        assert all(f.stat().st_mode & 0o777 == 0o600 for f in files)
    finally:
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()


def close_all(logger: logging.Logger) -> None:
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    logs.keep_quiet()


@pytest.mark.usefixtures("data_home")
def test_file_only_detail_stays_out_of_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    logger = logs.setup_logging()
    try:
        child = logging.getLogger("bridge_mail_mcp.activity")
        child.warning("detail quoting the settings file", extra=logs.FILE_ONLY)
        child.warning("fixed line for the client", extra=logs.STDERR_ONLY)
        for handler in logger.handlers:
            handler.flush()
        text = (paths.log_dir() / logs.LOG_FILE_NAME).read_text(encoding="utf-8")
        err = capsys.readouterr().err
        assert "detail quoting" in text
        assert "detail quoting" not in err
        assert "fixed line" in err
        assert "fixed line" not in text
    finally:
        close_all(logger)


@pytest.mark.usefixtures("data_home")
def test_loose_rotated_files_are_tightened_at_start() -> None:
    folder = paths.log_dir()
    folder.mkdir(parents=True)
    old = folder / "server.log.2"
    old.write_text("old\n", encoding="utf-8")
    old.chmod(0o644)
    logger = logs.setup_logging()
    try:
        assert old.stat().st_mode & 0o777 == 0o600
    finally:
        close_all(logger)


@pytest.mark.usefixtures("data_home")
def test_symlinked_log_falls_back_to_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    folder = paths.log_dir()
    folder.mkdir(parents=True)
    target = folder.parent / "elsewhere.txt"
    target.write_text("", encoding="utf-8")
    (folder / logs.LOG_FILE_NAME).symlink_to(target)
    logger = logs.setup_logging()
    try:
        logger.warning("still heard")
        logger.warning("detail", extra=logs.FILE_ONLY)
        err = capsys.readouterr().err
        assert "server.log can't be used" in err
        assert "isn't a regular file" in err
        assert "still heard" in err
        assert "detail" not in err
        assert target.read_text(encoding="utf-8") == ""
    finally:
        close_all(logger)


@pytest.mark.usefixtures("data_home")
def test_symlinked_log_folder_falls_back_to_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    home = paths.ensure_data_dir()
    (home / "real-logs").mkdir()
    paths.log_dir().symlink_to(home / "real-logs")
    logger = logs.setup_logging()
    try:
        assert "isn't a regular folder" in capsys.readouterr().err
        assert list((home / "real-logs").iterdir()) == []
    finally:
        close_all(logger)


def test_two_processes_share_one_rotating_log(tmp_path: Path) -> None:
    """Two handlers on one file stand in for two server processes."""
    path = tmp_path / logs.LOG_FILE_NAME
    first = logs._SharedRotatingFileHandler(path, max_bytes=300, backups=200)
    second = logs._SharedRotatingFileHandler(path, max_bytes=300, backups=200)
    try:
        for n in range(200):
            handler = first if n % 2 else second
            handler.handle(logging.makeLogRecord({"msg": f"line {n:04d}", "levelno": 20}))
    finally:
        first.close()
        second.close()
    lines = [
        line
        for item in tmp_path.glob("server.log*")
        for line in item.read_text(encoding="utf-8").splitlines()
    ]
    assert sorted(lines) == [f"line {n:04d}" for n in range(200)]
    assert all(item.stat().st_size <= 300 for item in tmp_path.glob("server.log*"))
    assert all(item.stat().st_mode & 0o777 == 0o600 for item in tmp_path.glob("server.log*"))


def test_log_removed_by_someone_else_is_recreated(tmp_path: Path) -> None:
    path = tmp_path / logs.LOG_FILE_NAME
    handler = logs._SharedRotatingFileHandler(path, max_bytes=10_000, backups=1)
    try:
        handler.handle(logging.makeLogRecord({"msg": "before", "levelno": 20}))
        path.unlink()
        handler.handle(logging.makeLogRecord({"msg": "after", "levelno": 20}))
    finally:
        handler.close()
    assert path.read_text(encoding="utf-8") == "after\n"
    assert path.stat().st_mode & 0o777 == 0o600


def test_a_failed_write_reports_a_fixed_line_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    handler = logs._SharedRotatingFileHandler(tmp_path / "server.log", 10_000, 1)
    broken = True

    def lock(fd: int, timeout: float) -> bool:
        if broken:
            raise OSError("no locks today")
        return True

    monkeypatch.setattr(paths, "lock_exclusive", lock)
    try:
        for _ in range(3):
            handler.handle(logging.makeLogRecord({"msg": "secret detail", "levelno": 30}))
        err = capsys.readouterr().err
        assert err == "bridge-mail-mcp couldn't write to server.log; some lines are lost\n"
        broken = False
        handler.handle(logging.makeLogRecord({"msg": "fine again", "levelno": 30}))
        broken = True
        handler.handle(logging.makeLogRecord({"msg": "secret detail", "levelno": 30}))
        assert capsys.readouterr().err.count("couldn't write") == 1
    finally:
        handler.close()
    assert "fine again" in (tmp_path / "server.log").read_text(encoding="utf-8")


def test_stderr_failing_too_is_swallowed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    handler = logs._SharedRotatingFileHandler(tmp_path / "server.log", 10_000, 1)

    class Closed:
        def write(self, _text: str) -> int:
            raise ValueError("closed")

    monkeypatch.setattr(sys, "stderr", Closed())
    try:
        handler.handleError(logging.makeLogRecord({"msg": "x"}))
    finally:
        handler.close()


def test_held_lock_still_writes_without_rotating(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(logs, "LOG_LOCK_SECONDS", 0.05)
    handler = logs._SharedRotatingFileHandler(tmp_path / "server.log", 20, 5)
    holder = paths.open_lock_file(tmp_path / logs.LOCK_FILE_NAME)
    try:
        assert paths.lock_exclusive(holder, 1)
        for n in range(3):
            handler.handle(logging.makeLogRecord({"msg": f"line {n} is long", "levelno": 20}))
    finally:
        os.close(holder)
        handler.close()
    assert (tmp_path / "server.log").read_text(encoding="utf-8").count("line") == 3
    assert not (tmp_path / "server.log.1").exists()


def test_another_process_appending_is_seen_before_rotating(tmp_path: Path) -> None:
    path = tmp_path / logs.LOG_FILE_NAME
    first = logs._SharedRotatingFileHandler(path, max_bytes=300, backups=50)
    second = logs._SharedRotatingFileHandler(path, max_bytes=300, backups=50)
    try:
        first.handle(logging.makeLogRecord({"msg": "a", "levelno": 20}))
        for _ in range(12):
            second.handle(logging.makeLogRecord({"msg": "b" * 20, "levelno": 20}))
        first.handle(logging.makeLogRecord({"msg": "c" * 200, "levelno": 20}))
    finally:
        first.close()
        second.close()
    assert all(item.stat().st_size <= 300 for item in tmp_path.glob("server.log*"))


WRITER = """
import logging, sys
from pathlib import Path
from bridge_mail_mcp import logs
handler = logs._SharedRotatingFileHandler(Path(sys.argv[1]), max_bytes=2000, backups=500)
for n in range(150):
    text = f"{sys.argv[2]}-{n:03d} " + "x" * (n % 37)
    handler.handle(logging.makeLogRecord({"msg": text, "levelno": 20}))
handler.close()
"""


def test_processes_writing_at_once_lose_nothing(tmp_path: Path) -> None:
    path = tmp_path / logs.LOG_FILE_NAME
    writers = [
        subprocess.Popen([sys.executable, "-c", WRITER, str(path), name])  # noqa: S603
        for name in ("p1", "p2", "p3", "p4")
    ]
    assert [writer.wait(timeout=60) for writer in writers] == [0, 0, 0, 0]
    lines = [
        line.split(" ")[0]
        for item in tmp_path.glob("server.log*")
        for line in item.read_text(encoding="utf-8").splitlines()
    ]
    expected = [f"{name}-{n:03d}" for name in ("p1", "p2", "p3", "p4") for n in range(150)]
    assert sorted(lines) == sorted(expected)
    assert all(item.stat().st_size <= 2000 for item in tmp_path.glob("server.log*"))


def test_writing_after_close_reopens(tmp_path: Path) -> None:
    path = tmp_path / logs.LOG_FILE_NAME
    handler = logs._SharedRotatingFileHandler(path, max_bytes=10_000, backups=1)
    handler.close()
    try:
        handler.handle(logging.makeLogRecord({"msg": "late", "levelno": 20}))
    finally:
        handler.close()
    assert path.read_text(encoding="utf-8") == "late\n"


def test_failed_reopen_is_retried_on_the_next_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / logs.LOG_FILE_NAME
    handler = logs._SharedRotatingFileHandler(path, max_bytes=10_000, backups=1)
    real_open = paths.open_private_append
    failures = iter([OSError("too many open files")])

    def flaky_open(target: Path) -> int:
        failure = next(failures, None)
        if failure is not None:
            raise failure
        return real_open(target)

    try:
        handler.handle(logging.makeLogRecord({"msg": "first", "levelno": 20}))
        path.unlink()  # rotated away by another process
        monkeypatch.setattr(paths, "open_private_append", flaky_open)
        monkeypatch.setattr(handler, "handleError", lambda _record: None)
        handler.handle(logging.makeLogRecord({"msg": "lost", "levelno": 20}))
        handler.handle(logging.makeLogRecord({"msg": "back", "levelno": 20}))
    finally:
        handler.close()
    assert path.read_text(encoding="utf-8") == "back\n"


def test_nothing_reaches_stderr_before_setup() -> None:
    script = (
        "import logging\n"
        "import bridge_mail_mcp.activity\n"
        "from bridge_mail_mcp import logs\n"
        "log = logging.getLogger('bridge_mail_mcp.activity')\n"
        "log.error('detail before setup', extra=logs.FILE_ONLY)\n"
        "log.error('plain before setup')\n"
    )
    result = subprocess.run(  # noqa: S603 - fixed arguments
        [sys.executable, "-c", script], capture_output=True, text=True, check=True, timeout=30
    )
    assert result.stderr == ""
    assert result.stdout == ""


@pytest.mark.usefixtures("data_home")
def test_keep_quiet_adds_one_null_handler() -> None:
    logger = logging.getLogger(logs.LOGGER_NAME)
    close_all(logger)
    logs.keep_quiet()
    assert sum(isinstance(h, logging.NullHandler) for h in logger.handlers) == 1


# Repeated lines


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_flood_of_one_line_is_written_once_then_counted(
    caplog: pytest.LogCaptureFixture,
) -> None:
    clock = Clock()
    repeats = logs.Repeats(clock=clock)
    log = logging.getLogger("bridge_mail_mcp.test")
    with caplog.at_level(logging.INFO, "bridge_mail_mcp.test"):
        for _ in range(10_000):
            repeats.info(log, "Refused a remote request: malformed")
        repeats.info(log, "Refused a request for another host name")
        repeats.flush()  # the minute isn't up: nothing yet
        assert caplog.messages == [
            "Refused a remote request: malformed",
            "Refused a request for another host name",
        ]
        clock.now += logs.REPEAT_SECONDS
        repeats.flush()
        repeats.flush()
    assert caplog.messages[2:] == [
        "Refused a remote request: malformed (9999 more times in the minute after)"
    ]


def test_a_line_after_its_minute_carries_the_count_first(
    caplog: pytest.LogCaptureFixture,
) -> None:
    clock = Clock()
    repeats = logs.Repeats(clock=clock)
    log = logging.getLogger("bridge_mail_mcp.test")
    with caplog.at_level(logging.INFO, "bridge_mail_mcp.test"):
        repeats.info(log, "x")
        repeats.info(log, "x")
        clock.now += logs.REPEAT_SECONDS + 1
        repeats.info(log, "x")
        clock.now += logs.REPEAT_SECONDS + 1
        repeats.flush()
        repeats.info(log, "x")
    assert caplog.messages == ["x", "x (1 more times in the minute after)", "x", "x"]


def test_the_last_counts_are_written_when_the_server_stops(
    caplog: pytest.LogCaptureFixture,
) -> None:
    repeats = logs.Repeats(clock=Clock())
    log = logging.getLogger("bridge_mail_mcp.test")
    with caplog.at_level(logging.INFO, "bridge_mail_mcp.test"):
        repeats.info(log, "x", logging.ERROR)
        repeats.info(log, "x", logging.ERROR)
        repeats.flush(final=True)
    assert caplog.messages == ["x", "x (1 more times in the minute after)"]
    assert {record.levelno for record in caplog.records} == {logging.ERROR}
