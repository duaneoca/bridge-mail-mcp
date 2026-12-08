import runpy

import pytest

from bridge_mail_mcp import __version__
from bridge_mail_mcp.cli import main


def test_version_flag_prints_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_no_arguments_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "can't send or delete" in capsys.readouterr().out


def test_module_entry_point_runs_main(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.argv", ["bridge-mail-mcp"])
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("bridge_mail_mcp", run_name="__main__")
    assert exc.value.code == 0
