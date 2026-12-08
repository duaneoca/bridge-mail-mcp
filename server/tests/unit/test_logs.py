import logging
import sys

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
