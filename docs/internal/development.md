# Development

## Prerequisites

- macOS with Git
- [uv](https://docs.astral.sh/uv/) (installs Python 3.13 for you)
- Docker Desktop, for integration tests
- GitHub CLI (`gh`), for PRs

## Python server

```bash
cd server
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

Coverage is off by default so partial runs work. To run with the same coverage gates as CI:

```bash
uv run pytest --cov=bridge_mail_mcp --cov-branch --cov-report=term-missing
uv run coverage report --include='*/settings.py,*/policy.py' --fail-under=100
```

Integration tests run against GreenMail, a fake mail server, in Docker:

```bash
docker compose -f server/tests/docker-compose.yml up -d
cd server && uv run pytest -m integration
docker compose -f server/tests/docker-compose.yml down
```

Install the pre-commit hooks once per clone. They run ruff and a secret scan before each commit:

```bash
uv tool install pre-commit && pre-commit install
```

To run the server against a test data folder instead of your real one, set `BRIDGE_MAIL_MCP_HOME`:

```bash
BRIDGE_MAIL_MCP_HOME=/tmp/bmm-dev uv run bridge-mail-mcp check
```

## Continuous integration

Every PR and every push to `main` runs these. Where noted, they also run on a schedule.

| Workflow | Jobs | What it checks |
|---|---|---|
| `python` | `lint`, `test`, `integration`, `coverage`, `audit` | ruff, ruff format, mypy strict; unit tests on macOS with the 100% gate on the permission code; integration tests against GreenMail in a Linux service container; the 90% overall gate on both runs combined; known vulnerabilities and an allowlist of licenses for runtime dependencies (macOS resolution). Also runs weekly |
| `docs` | `markdown-lint`, `style`, `links`, `changelog` | Markdown lint; no em or en dashes; local links and anchors (external links weekly); `CHANGELOG.md` updated unless the PR is labeled `no-changelog` |
| `codeql` | `analyze` | CodeQL security queries for Python and GitHub Actions |
| `secrets` | `gitleaks` | Secret scan of the commits in each PR or push; the full history weekly and on manual runs. Accepted false positives: an inline `gitleaks:allow` comment, or a fingerprint with a reason in `.gitleaksignore` for findings already in history |

These workflows are not filtered by path, because they are required checks on `main` and a required check that doesn't run blocks the PR. Actions are pinned by commit SHA; Dependabot proposes updates weekly.

The `integration` and `coverage` jobs were added in M1 step 6. The owner adds them to the required checks on `main`.

## Rules for working on this repo

- Never point the server at a real mailbox with any profile other than `read_only`. Use GreenMail for anything that writes.
- The repo is public. Fixtures are synthetic. Never commit real mail, real addresses, or anything from a real mailbox.
- Back up any MCP client config before changing it, and keep every other server entry.

## Branches and pull requests

`main` is protected: every change goes through a PR, and the owner merges.

1. Branch from `main`: `git checkout -b <area>/<short-description>`.
2. Commit in small working steps. Subject in the imperative ("Add settings loader"), body says why.
3. Update tests, user docs, internal docs, and `CHANGELOG.md` in the same PR.
4. Open the PR with `gh pr create`. Fill in the template.
5. Run `/code-review` on the PR. Fix or answer every finding.
6. If the PR touches a sensitive path, run the security review in [security-review.md](security-review.md).
7. The owner reviews and merges.

## Swift app

Added in milestone 2.

## Releasing

See [releasing.md](releasing.md).
