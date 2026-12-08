"""Command line entry point.

Commands are added milestone by milestone, following the command table in
docs/internal/SPEC.md section 3.
"""

import argparse
from collections.abc import Sequence

from bridge_mail_mcp import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bridge-mail-mcp",
        description=(
            "MCP server for Proton Mail through Proton Mail Bridge. "
            "The assistant can read, search, draft, and organize mail. It can't send or delete."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help()
    return 0
