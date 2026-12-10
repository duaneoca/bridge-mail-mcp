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
        # Fail closed by construction: a remote call always carries scopes,
        # so it can't be mistaken for a local one.
        if (self.transport == "http") != (self.scopes is not None):
            raise ValueError("HTTP calls carry scopes, and only HTTP calls do")

    @property
    def remote(self) -> bool:
        return self.transport == "http"


LOCAL_STDIO = CallContext(transport="stdio", caller="local")
