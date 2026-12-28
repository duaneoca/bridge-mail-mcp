# 0031: The checks that need a Mac run on the owner's Mac

Status: accepted, 2026-12-27.

## Context

The app build, the server's unit tests, and the runtime build need macOS. On GitHub they ran on GitHub-hosted macOS runners. Over one week in December 2026, about one macOS job in five never got a runner and was cancelled after 15 to 30 minutes, and many others waited 5 to 10 minutes to start. When a job did start, it finished in 1 to 3 minutes. Pull requests sat for hours, and some needed several reruns, before the owner could merge them. Skipping macOS jobs when nothing they check changed (PRs 57 and 66) helped, but any PR that needed one could still stall.

## Decision

`scripts/check-mac.sh` runs the checks that need a Mac, on the owner's Mac, and records the result on GitHub as a commit status named `mac (local)`. Branch protection on `main` requires `mac (local)` in place of the `app` and `test` checks.

- **What it runs.** The same steps as the macOS jobs: the app's XcodeGen project, swift-format, the tests with warnings as errors, the server reading the settings the app wrote, the Release build and its signature checks; the server's unit tests with the 100% gate on the permission code, the integration tests against GreenMail in Docker, and the 90% gate on both; and the runtime build and its test from a copy. It runs every check on every run, rather than skipping by changed files, so there is no list of files to keep correct.
- **From `main`'s copy of the script.** It is run from a checkout of `main`, given a PR number or commit, so a PR can't weaken the checks that judge it. A PR that changes the script is also run with its own version, and the change is reviewed like any change to a required check.
- **On `main` after each merge.** Branch protection doesn't require PRs to be up to date with `main`, so two PRs that each pass can still break `main` together. Before work starts on the next PR, the script runs on the new head of `main` and posts its result there.
- **On exactly one commit.** It checks out the commit into a temporary folder with `git worktree`, as `release-app.sh` does, so uncommitted edits and ignored files can't change the result. The status is posted on that commit, so a new push needs a new run.
- **Who runs it.** The PR's author runs it on the PR's head before asking for review, and again after each push. The owner can run it on any PR. It runs a PR's code on the owner's Mac, so it refuses PRs from forks. Dependabot PRs come from this repository; whoever reviews one reads the lock file diff and runs the script on it, which waits until the Linux `audit` check has passed. The new packages still run on the owner's Mac, as they would at the owner's next `uv sync` after the merge.
- **What stays on GitHub.** Every Linux job runs on every PR as before: lint, mypy, the integration tests, the dependency audit, the docs checks, CodeQL, and gitleaks. The macOS jobs (`swift`'s `app`, `python`'s `test` and `coverage`, and `runtime`) run only when started by hand.
- **The app launch.** The local script doesn't launch the app. A Release build always uses the real data folder (`SettingsStore`), and from M4 the app registers the remote server again when it opens, so launching it would change the owner's own setup. The manual `swift` workflow still launches it on a clean runner. The release steps run the manual macOS workflows once on `main`, where waiting for a runner holds up nothing.

## Consequences

- Merges no longer wait for GitHub's macOS runners.
- A passing `mac (local)` means the owner's Mac passed, with the owner's Xcode, rather than the pinned one in `swift.yml`. The script warns when XcodeGen differs from the pin and names the macOS and Xcode versions in the status. A clean machine is checked only by the manual workflows, before each release.
- The server's tests run on the owner's Mac. The script points `BRIDGE_MAIL_MCP_HOME` at a temporary folder, so a test that forgets its own folder can't change the real settings or activity log. The Swift tests rely on their own temporary folders, as they always have in development.
- The result depends on trust in whoever ran the script. That suits a project with one maintainer. With outside contributors, the owner reads a fork's change, then pushes the same commit to a branch here and runs the script on it, which posts the status on the same commit.
- The weekly `runtime` run is gone, so a pinned download that disappears is found by the next PR or release rather than within a week.
- A self-hosted runner was rejected: the repository is public, and a PR's workflow could run on the Mac that holds the owner's mailbox and Keychain. Paid macOS runners were set aside for now; the owner would consider one billed per use if this stops working.
- M5's plan to build the disk image in CI (decision 0028) would meet the same runners. Revisit it then.
