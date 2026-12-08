import logging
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
        assert len(logger.handlers) == 2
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
def test_symlinked_log_is_refused() -> None:
    folder = paths.log_dir()
    folder.mkdir(parents=True)
    target = folder.parent / "elsewhere.txt"
    target.write_text("", encoding="utf-8")
    (folder / logs.LOG_FILE_NAME).symlink_to(target)
    with pytest.raises(paths.UnsafeFileError):
        logs.setup_logging()
    assert target.read_text(encoding="utf-8") == ""
    close_all(logging.getLogger(logs.LOGGER_NAME))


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


def test_a_failed_write_never_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    handler = logs._SharedRotatingFileHandler(tmp_path / "server.log", 10_000, 1)
    reported: list[logging.LogRecord] = []
    monkeypatch.setattr(handler, "handleError", reported.append)

    def broken_lock(_fd: int, _operation: int) -> None:
        raise OSError("no locks today")

    monkeypatch.setattr("bridge_mail_mcp.logs.fcntl.flock", broken_lock)
    try:
        handler.handle(logging.makeLogRecord({"msg": "lost", "levelno": 20}))
    finally:
        monkeypatch.undo()
        handler.close()
    assert [record.getMessage() for record in reported] == ["lost"]


def test_writing_after_close_reopens(tmp_path: Path) -> None:
    path = tmp_path / logs.LOG_FILE_NAME
    handler = logs._SharedRotatingFileHandler(path, max_bytes=10_000, backups=1)
    handler.close()
    try:
        handler.handle(logging.makeLogRecord({"msg": "late", "levelno": 20}))
    finally:
        handler.close()
    assert path.read_text(encoding="utf-8") == "late\n"
