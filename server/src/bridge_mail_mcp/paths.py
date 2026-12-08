"""Where bridge-mail-mcp keeps its files.

Everything lives in one folder, `~/Library/Application Support/BridgeMailMCP/`.
The environment variable BRIDGE_MAIL_MCP_HOME moves it, for tests only.
"""

import os
from pathlib import Path

HOME_ENV_VAR = "BRIDGE_MAIL_MCP_HOME"
_DEFAULT_DATA_DIR = Path("~/Library/Application Support/BridgeMailMCP")


def data_dir() -> Path:
    """Return the data folder. Does not create it."""
    override = os.environ.get(HOME_ENV_VAR)
    if override:
        return Path(override).expanduser()
    return _DEFAULT_DATA_DIR.expanduser()


def ensure_data_dir() -> Path:
    """Create the data folder if needed, readable only by the user, and return it."""
    folder = data_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def settings_path() -> Path:
    return data_dir() / "settings.json"


def activity_db_path() -> Path:
    return data_dir() / "activity.db"


def bridge_cert_path() -> Path:
    return data_dir() / "bridge-cert.pem"


def log_dir() -> Path:
    return data_dir() / "logs"
