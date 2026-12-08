"""Who is calling, and how. Every tool call carries one of these.

Tools and enforcement never depend on the transport; the activity log records
it so the user can see which calls came from where.
"""

from dataclasses import dataclass
from typing import Literal

Transport = Literal["stdio", "http"]


@dataclass(frozen=True)
class CallContext:
    transport: Transport
    # "local" for stdio. From M3, the token subject for HTTP.
    caller: str


LOCAL_STDIO = CallContext(transport="stdio", caller="local")
