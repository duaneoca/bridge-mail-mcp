"""bridge-mail-mcp: an MCP server for Proton Mail through Proton Mail Bridge.

The assistant can read, search, draft, and organize mail. It can't send or delete.
"""

import logging
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("bridge-mail-mcp")
except PackageNotFoundError:  # pragma: no cover - only when running from an uninstalled tree
    __version__ = "0.0.0"

# Until logs.setup_logging() runs, records go nowhere rather than to stderr,
# which in stdio mode is the MCP client's log. Kept here, without importing
# the logs module, so it holds whichever module is imported first.
_logger = logging.getLogger("bridge_mail_mcp")
_logger.propagate = False
_logger.addHandler(logging.NullHandler())

__all__ = ["__version__"]
