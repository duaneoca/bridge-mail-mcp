"""The remote server: Streamable HTTP on 127.0.0.1, behind the token checks.

`app` holds the web side (the Host check, the two routes, the limits, and the
token middleware in front of the MCP endpoint). `serve` runs it under uvicorn
on a socket this package binds itself, so the address can only ever be
127.0.0.1. Tools and the guard are the same ones the stdio server uses.
"""
