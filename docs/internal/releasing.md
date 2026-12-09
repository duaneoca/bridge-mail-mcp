# Releasing

Each milestone ends with a release. M1 is `0.1.0`, M2 `0.2.0`, M3 `0.3.0`, M4 `0.4.0`, and M5 `1.0.0`. Patch releases (`0.1.1`) fix bugs between milestones.

## Before you start

- Every done criterion for the milestone in `SPEC.md` section 13 is met.
- CI is green on `main`.
- No open PRs that should be in this release.
- The Xcode and XcodeGen pins in `.github/workflows/swift.yml` are current. Dependabot doesn't update them; see [development.md](development.md#updating-xcode-or-xcodegen-in-ci).
- Private vulnerability reporting is on (repo Settings > Code security), because SECURITY.md relies on it.

## Steps

1. **Run the manual checklist** in [testing.md](testing.md) for the parts that exist in this release. Note anything that failed and fix it before continuing.

2. **Prepare the release PR** on a branch named `release/vX.Y.Z`:
   - In `CHANGELOG.md`, rename `## [Unreleased]` to `## [X.Y.Z] - YYYY-MM-DD` and add a new empty `## [Unreleased]` above it.
   - Set `version = "X.Y.Z"` in `server/pyproject.toml` and run `uv lock`.
   - From 0.2.0: set `MARKETING_VERSION` to `"X.Y.Z"` in `app/project.yml`, and add 1 to `CURRENT_PROJECT_VERSION`.
   - Open the PR. The owner reviews and merges.

3. **Tag the merged commit** on `main`:

   ```bash
   git checkout main && git pull
   git tag -a vX.Y.Z -m "bridge-mail-mcp X.Y.Z"
   git push origin vX.Y.Z
   ```

   Use `git tag -s` instead of `-a` once the owner has set up commit signing.

4. **Create the GitHub release** from the tag, using that version's changelog section as the notes:

   ```bash
   gh release create vX.Y.Z --title "bridge-mail-mcp X.Y.Z" --notes-file <(awk '/^## \[X.Y.Z\]/{f=1;next} /^## \[/{f=0} f' CHANGELOG.md)
   ```

   From M4, attach the signed and notarized DMG built by `scripts/`.

5. **Check the release.** On a clean checkout of the tag, follow `docs/install.md` from the start and confirm the assistant lists folders.

## If something goes wrong

- A bad release is never deleted or retagged. Fix it in a patch release and note the problem in the changelog.
- If a release has a security problem, mark the GitHub release as a pre-release with a warning at the top of its notes, and publish the fix as soon as possible.
