# 0002: Python 3.13 and the MIT license

Status: accepted, 2026-12-07

## Decision

The server requires Python 3.13. The project is licensed under MIT.

## Why

- Python 3.13: users never install Python themselves. uv installs the pinned version (M1) or the app's bundled runtime does (M4), so the newer version costs users nothing.
- MIT matches [miketigerblue/proton-bridge-mcp](https://github.com/miketigerblue/proton-bridge-mcp), which informs parts of this project, so any copied code needs no license mixing.

## Consequences

- Dependencies must support Python 3.13.
- Copied code keeps its original license notice, as CLAUDE.md requires.
