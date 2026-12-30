"""Where the user fixes a problem, for messages that end with what to do.

From M4 the menu bar app is how most people set up and change
bridge-mail-mcp, so a message names the app's tab first and the command as
the alternative for Terminal users. The same message can reach the
assistant (a tool's refusal), the app (`app check`), or Terminal (`check`).
"""

from typing import Final

SETUP: Final = "Use the Setup tab in the bridge-mail-mcp app, or run: bridge-mail-mcp setup"
REPIN: Final = (
    "Trust it again on the Setup tab in the bridge-mail-mcp app, "
    "or run: bridge-mail-mcp setup --repin"
)
SHOW: Final = (
    "The Permissions tab in the bridge-mail-mcp app shows why, "
    "as does: bridge-mail-mcp settings show"
)
RESUME: Final = "turn Pause off in the bridge-mail-mcp app, or run: bridge-mail-mcp resume"
