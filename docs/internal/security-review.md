# Security review

Every PR gets a general code review. PRs that touch a sensitive path also get a security review by a different model from the one that wrote the code, plus a line-by-line read by the owner.

## Sensitive paths

A PR touching any of these needs the security review:

- `server/src/bridge_mail_mcp/imap.py`
- `server/src/bridge_mail_mcp/tls.py`
- `server/src/bridge_mail_mcp/keychain.py`
- `server/src/bridge_mail_mcp/settings.py`
- `server/src/bridge_mail_mcp/policy.py`
- `server/src/bridge_mail_mcp/cli.py` (it writes settings)
- `server/src/bridge_mail_mcp/setup_flow.py` (it stores the password and pins the certificate)
- `server/src/bridge_mail_mcp/app_commands.py` (it stores the password and pins the certificate for the app)
- `server/src/bridge_mail_mcp/server.py` (the guard and tool registration)
- `server/src/bridge_mail_mcp/activity.py` and `shared/activity.sql`
- `server/src/bridge_mail_mcp/logs.py`
- `server/src/bridge_mail_mcp/paths.py` (private file creation: symlink, owner, and mode checks)
- `server/src/bridge_mail_mcp/tools.py` when it changes what a tool can reach, its argument checks, or the untrusted-content block
- `server/src/bridge_mail_mcp/mime.py` (it parses hostile input)
- `server/src/bridge_mail_mcp/drafts.py` (it builds message headers from assistant text and quotes email text)
- `shared/settings.schema.json`
- `server/tests/security/` (weakening a security test is a security change)
- From M3: everything under `server/src/bridge_mail_mcp/http/` and `server/src/bridge_mail_mcp/auth/`, and `server/src/bridge_mail_mcp/service.py` (it writes a LaunchAgent and runs launchctl)
- From M2: any Swift code that parses or writes `settings.json`, reads `activity.db`, writes the Keychain, or edits MCP client configs, and `shared/settings-vectors/` (weakening a vector is a security change)
- From M3: `app/Sources/BridgeMailCore/Remote/` and `UserHome.swift` (they run launchctl and pick the paths it gets), and `AppModel.swift` (the switch's order of steps)
- From M4: `app/Sources/BridgeMailCore/Runtime/` (it installs the code every server runs) and `app/Sources/BridgeMailCore/Setup/` (it passes the Bridge password to the server and trusts the certificate)
- `app/project.yml` and `app/Config/` (code signing, hardened runtime, entitlements, and the build settings every user's build gets)
- `scripts/` (release signing and notarization decide what users run)
- `.github/workflows/` and dependency changes in `server/pyproject.toml` or `server/uv.lock`, including Dependabot PRs

## Reviewer

- **Model:** Fable 5.2 (`claude-fable-5-2`). The code is written by Opus 5.5; using a different model avoids shared blind spots.
- **Run as:** a separate agent that has not seen the author's reasoning.
- **Given:** the PR diff, the hard rules from CLAUDE.md, SPEC section 6, and the checklist below. Not given: the author's explanation of why the code is safe.
- **Output:** findings posted as a PR comment, each with file, line, the rule at risk, and a concrete failure scenario. The author fixes each finding or answers it in the PR before the owner reviews.

## Checklist

The reviewer answers each question for the diff.

1. **Delete.** Can any path set `\Deleted`, call EXPUNGE, or remove a message by other means (for example COPY then delete)?
2. **Send.** Can any path send mail, open SMTP, or put mail somewhere Proton will send it?
3. **Trash and Spam.** Can a move reach Trash or Spam by name, special-use attribute, case change, path trick, or Unicode lookalike?
4. **Enforcement.** Does every tool go through the guard? Is any check done only at tool-list time? Do arguments that need extra permission (like `mark_as_read`) go through `required_permissions` before the handler runs?
5. **Fail closed.** Does any error, missing field, or unexpected type in settings let any tool run? A missing or bad file must refuse every tool.
6. **Secrets.** Can the Bridge password reach a log, an exception message, a tool result, argv, an environment variable, or a file?
7. **TLS.** Is the pin checked before LOGIN on every connection? Is there any path that connects without the check?
8. **Untrusted input.** Can text from an email (headers, body, filenames, folder names) change server behavior, escape the untrusted block, or inject into IMAP commands or file paths?
9. **Resource limits.** Can a hostile message or request cause unbounded memory, CPU, or time use?
10. **Logging.** Does anything new write bodies, attachments, or (when disabled) subjects to `activity.db` or `server.log`?
11. **Dependencies and CI.** Does a new dependency or workflow change add network access, secrets exposure, or unpinned code?
12. **Remote (M3).** Is every request authenticated before MCP handling? Are issuer, audience, expiry, signature, and subject all checked? Can `remote.max_profile` be exceeded?
13. **Private folders (M4).** Can any path open, count, list, search, or write to a folder without `policy.can_read` on its LIST entry? Does a private folder ever answer differently from a missing one, or appear by name in a result or the activity log? Can a damaged or repaired settings file, or a settings writer, make a private folder readable?

## PR description requirements

A PR touching a sensitive path states:

- Which hard rules the change could affect
- Which tests prove they still hold
- The security review findings and how each was handled

## Before M3 ships

The remote access and authentication code gets an independent review, by a person outside the project if possible, before `v0.3.0`.

### Step 10 review, December 2026

An agent on Fable 5.2 reviewed the whole remote surface. It was given the source of `auth/`, `http/`, `service.py`, the remote parts of `cli.py`, `server.py`, `activity.py` and `settings.py`, the app's remote code, the hard rules, and the checklist above. It found no broken hard rule. Its findings were fixed in four PRs, and each PR then had its own Fable 5.2 review of its diff, posted in the PR:

- [#36](https://github.com/duaneoca/bridge-mail-mcp/pull/36): token checks and the web server. It covers token lifetime and `iat`, scope claims, non-finite claim values, sessions and streams ended when a subject is removed or a token expires, idle connections, and repeated refusal lines in the log.
- [#37](https://github.com/duaneoca/bridge-mail-mcp/pull/37): a per-caller rate limit for remote calls, and an activity log prune order that keeps real calls over flood rows.
- [#38](https://github.com/duaneoca/bridge-mail-mcp/pull/38): the remote commands and the service file. It covers `sudo` for every command, the settings lock timeout, unregister and failed starts, the plist read as untrusted input, `python -I`, and warnings about the install folder and the data folder.
- [#39](https://github.com/duaneoca/bridge-mail-mcp/pull/39): the app's Remote tab. It covers a stop button whenever a server still runs, an honest stop time, and the data folder warning.

Deferred:

- An optional list of allowed client IDs (the token's `azp` or `client_id`), so a token the provider issues to another application of the same user is refused. Today the audience and the allowed subjects decide, so another application of the same user that asks the provider for this API's audience gets a token the server accepts. Worth adding if a provider makes that easy to do by mistake.
- A review by a person outside the project. The owner decides whether to arrange one before `v0.3.0`.
