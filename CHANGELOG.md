# Changelog

All notable changes to this project are recorded here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [semantic versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Project specification, contributor brief, and decision records.
- User-facing drafts of the install guide, configuration reference, tools reference, and troubleshooting guide for milestone 1.
- Release process, testing strategy, and security review process.
- MIT license, security policy, and pull request template.
- Python package skeleton with the `bridge-mail-mcp` command (`--version` only so far).
- Continuous integration: lint, type checks, tests with coverage gates, dependency vulnerability and license checks, docs checks, CodeQL, and secret scanning.
- Settings file loading that fails closed: a missing, unreadable, or invalid file means read-only, keeping only a kill switch and valid account details.
- `settings` commands (`show`, `profile`, `tool`, `block-folder`, `unblock-folder`, `subjects`) and `pause` and `resume`. `pause` works even when the settings file is broken.
- Permission rules for every tool, including `mark_as_read`, Trash and Spam blocking by role and by name, and the `\Seen` and `\Flagged` flag limit.
- `mark_as_read` option for `read_message` and `read_thread`. Reading still peeks by default; marking read needs the same permission as `set_flags`.
