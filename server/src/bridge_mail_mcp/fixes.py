"""Where the user fixes a problem, for messages that end with what to do.

From M4 the menu bar app is how most people set up and change
bridge-mail-mcp, so a message names the app's tab first and the command as
the alternative for Terminal users. The same message can reach the
assistant (a tool's refusal), the app (`app check`), or Terminal (`check`).
"""

from typing import Final

SETUP: Final = "Use the Setup tab in the bridge-mail-mcp app, or run: bridge-mail-mcp setup"
# Never a bare "trust it again": a changed or damaged pin can mean another
# program is answering on Bridge's port, so trusting is conditional and only
# after comparing with the certificate Bridge exports (hard rule 8).
REPIN: Final = (
    "Only if Bridge was just updated or reinstalled, the user can compare the new "
    "certificate with the one Bridge exports and trust it on the Setup tab in the "
    "bridge-mail-mcp app, or with: bridge-mail-mcp setup --repin. Otherwise something "
    "else may be answering on Bridge's port: don't trust it"
)
SHOW: Final = (
    "The Permissions tab in the bridge-mail-mcp app shows why, "
    "as does: bridge-mail-mcp settings show"
)
RESUME: Final = "turn Pause off in the bridge-mail-mcp app, or run: bridge-mail-mcp resume"
