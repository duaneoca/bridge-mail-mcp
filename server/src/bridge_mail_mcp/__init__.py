"""bridge-mail-mcp: an MCP server for Proton Mail through Proton Mail Bridge.

The assistant can read, search, draft, and organize mail. It can't send or delete.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("bridge-mail-mcp")
except PackageNotFoundError:  # pragma: no cover - only when running from an uninstalled tree
    __version__ = "0.0.0"

__all__ = ["__version__"]
