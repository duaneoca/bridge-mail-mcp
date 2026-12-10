"""Who is calling, and how. Every tool call carries one of these.

Tools never depend on the transport. The policy uses the context to apply
the remote ceiling and the token's scopes to remote calls, and the activity
log records it so the user can see which calls came from where.
"""

from dataclasses import dataclass
from typing import Literal

Transport = Literal["stdio", "http"]


@dataclass(frozen=True)
class CallContext:
    transport: Transport
    # "local" for stdio. The token's subject for HTTP.
    caller: str
    # The scopes the caller's token grants. None for stdio, which has no
    # token; always a set (possibly empty) for HTTP.
    scopes: frozenset[str] | None = None

    def __post_init__(self) -> None:
        # Fail closed by construction: Literal is only checked by mypy, so
        # the transport and the scopes' type are checked here, and a remote
        # call always carries scopes, so it can't be mistaken for a local one.
        if self.transport not in ("stdio", "http"):
            raise ValueError(f"Unknown transport {self.transport!r}")
        if (self.transport == "http") != (self.scopes is not None):
            raise ValueError("HTTP calls carry scopes, and only HTTP calls do")
        # A str would make `"mail:read" in scopes` a substring test, and a
        # mutable set could change between the first check and the re-check.
        if self.scopes is not None and (
            type(self.scopes) is not frozenset
            or not all(isinstance(scope, str) for scope in self.scopes)
        ):
            raise ValueError("Scopes must be a frozenset of strings")
        # Every call names who made it, so the activity log can show it.
        if not isinstance(self.caller, str) or not self.caller:
            raise ValueError("Every call names its caller")

    @property
    def remote(self) -> bool:
        # Anything that isn't the local caller is remote: fail closed.
        return self.transport != "stdio" or self.scopes is not None


LOCAL_STDIO = CallContext(transport="stdio", caller="local")
