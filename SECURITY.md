# Security policy

bridge-mail-mcp gives an AI assistant access to your email, so security reports are taken seriously.

## Reporting a vulnerability

Please report security problems privately. Do not open a public issue.

1. Go to the repository's **Security** tab.
2. Click **Report a vulnerability**.
3. Describe the problem, how to reproduce it, and what an attacker could do with it.

You should get a first reply within 7 days.

## What counts

Examples of what we want to hear about:

- Any way for the assistant to delete mail, send mail, move mail to Trash or Spam, or change its own permissions through this server
- Any way for email content to change how the server behaves
- The Bridge password appearing anywhere outside the macOS Keychain
- The server connecting to Bridge without checking the pinned certificate
- Settings problems that grant more access than the settings file allows

## Known limits

These are documented design limits, not vulnerabilities:

- An AI that also has a terminal, file access, or screen control on the same Mac account can get around this server. See the README.
- Any program running as you can read the Bridge password from the Keychain without a prompt.
- Mail the assistant reads is sent to your AI provider.

## Supported versions

Until 1.0.0, only the latest release gets security fixes.
