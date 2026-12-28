#!/bin/bash
# Run the checks that need a Mac on one commit, and record the result on
# GitHub as the "mac (local)" check, which main's branch protection requires
# (decision 0031). GitHub's macOS runners are often unavailable, so these
# checks run on the owner's Mac instead of in CI.
#
# It checks out the commit into a temporary folder with `git worktree`, so
# uncommitted edits, a Local.xcconfig, and other ignored files in your
# checkout can't change the result. Then it runs, in order:
#   - the app: XcodeGen, swift-format, the tests with warnings as errors, the
#     server reading the settings the app wrote, and a Release build with its
#     signature checks (hardened runtime, no entitlements)
#   - the server: unit tests with the 100% gate on the permission code,
#     integration tests against GreenMail in Docker, and the 90% gate on both
#   - the runtime the app carries: built ad hoc and tested from a copy
#
# It never launches the app: a Release build always uses your real data
# folder and would register the remote server again. The manual `swift`
# workflow on GitHub launches it on a clean runner; run it before a release.
#
# It runs the commit's code on this Mac, so it refuses pull requests from
# forks. Read such a change first; see docs/internal/development.md.
#
# Usage, from inside the repository:
#   scripts/check-mac.sh                  check HEAD
#   scripts/check-mac.sh <commit>         check a commit or branch
#   scripts/check-mac.sh --pr <number>    check a pull request's head
#   --no-post                             run the checks without posting a result
#
# Needs: Xcode, XcodeGen, uv, Docker running, and gh signed in with the
# repo scope. The commit must already be pushed, unless --no-post is given.

set -euo pipefail

context="mac (local)"

fail() {
    echo "check-mac: $*" >&2
    exit 2
}

post=1
pr=""
ref=""
while [ $# -gt 0 ]; do
    case "$1" in
        --no-post) post="" ;;
        --pr)
            [ $# -ge 2 ] || fail "--pr needs a pull request number."
            pr="$2"
            shift
            ;;
        -h | --help)
            sed -n '2,/^$/p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        -*) fail "unknown option $1. See --help." ;;
        *)
            [ -z "$ref" ] || fail "give one commit at most."
            ref="$1"
            ;;
    esac
    shift
done
[ -z "$pr" ] || [ -z "$ref" ] || fail "give a commit or --pr, not both."

repo_root="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)" || fail "run this from inside the repository."
[ "$(uname -m)" = "arm64" ] || fail "run on a Mac with Apple silicon; the app and its runtime are arm64 only."
command -v xcodegen >/dev/null || fail "xcodegen isn't installed. Run: brew install xcodegen"
command -v uv >/dev/null || fail "uv isn't installed. See docs/internal/development.md."
command -v docker >/dev/null || fail "Docker isn't installed. The integration tests need it for GreenMail."
docker info >/dev/null 2>&1 || fail "Docker isn't running. Start Docker Desktop and try again."
if [ -n "$post" ] || [ -n "$pr" ]; then
    command -v gh >/dev/null || fail "gh isn't installed. Run: brew install gh"
    repo="$(gh repo view --json nameWithOwner --jq .nameWithOwner)" || fail "gh couldn't find this repository on GitHub. Run: gh auth login"
fi

if [ -n "$pr" ]; then
    case "$pr" in *[!0-9]* | "") fail "--pr needs a pull request number." ;; esac
    info="$(gh pr view "$pr" -R "$repo" --json headRefOid,isCrossRepository,author --jq '[.headRefOid, .isCrossRepository, .author.login] | @tsv')" ||
        fail "couldn't read pull request $pr."
    IFS=$'\t' read -r commit cross author <<<"$info"
    [ "$cross" = "false" ] ||
        fail "pull request $pr comes from a fork, and this would run its code on this Mac. See docs/internal/development.md."
    # A dependency update installs and runs new packages on this Mac. Read its
    # lock file diff first, and wait for the Linux audit to pass on it.
    case "$author" in
        app/dependabot | dependabot*)
            audit="$(gh api "repos/$repo/commits/$commit/check-runs?check_name=audit" --jq '[.check_runs[] | select(.conclusion == "success")] | length')" || audit=0
            [ "$audit" -gt 0 ] 2>/dev/null ||
                fail "pull request $pr is a dependency update, and the audit check hasn't passed on it yet. Wait for it, and read the lock file diff, then try again."
            ;;
    esac
    git -C "$repo_root" fetch --quiet origin "refs/pull/$pr/head" || fail "couldn't fetch pull request $pr."
    [ "$(git -C "$repo_root" rev-parse FETCH_HEAD)" = "$commit" ] ||
        fail "pull request $pr changed while it was fetched. Try again."
else
    commit="$(git -C "$repo_root" rev-parse --verify --quiet "${ref:-HEAD}^{commit}")" || fail "no commit named ${ref:-HEAD}."
fi

if [ -n "$post" ]; then
    gh api "repos/$repo/commits/$commit" --silent >/dev/null 2>&1 ||
        fail "commit $commit isn't on GitHub yet. Push it first, or use --no-post."
fi
if [ -z "$ref" ] && [ -z "$pr" ] && [ -n "$(git -C "$repo_root" status --porcelain)" ]; then
    echo "check-mac: note: uncommitted changes are not checked; this checks commit $commit only." >&2
fi
# This script judges the commit, so it should be main's copy, not the commit's own.
if ! git -C "$repo_root" diff --quiet origin/main -- scripts/check-mac.sh 2>/dev/null ||
    ! git -C "$repo_root" diff --quiet -- scripts/check-mac.sh 2>/dev/null; then
    echo "check-mac: warning: this copy of check-mac.sh differs from origin/main's. Run it from an up-to-date main checkout." >&2
    script_note=" Script differs from main."
fi
if ! git -C "$repo_root" merge-base --is-ancestor origin/main "$commit" 2>/dev/null; then
    echo "check-mac: warning: $commit doesn't include the latest origin/main (run git fetch first). Merging main in may change the result." >&2
fi

xcode_version="$(xcodebuild -version | sed -n 1p)"
xcodegen_version="$(xcodegen --version | sed 's/^Version: *//')"
ci_xcodegen="$(git -C "$repo_root" show "$commit:.github/workflows/swift.yml" | sed -n 's/^ *XCODEGEN_VERSION: *"\(.*\)".*/\1/p')"
[ "$xcodegen_version" = "$ci_xcodegen" ] || echo "check-mac: warning: XcodeGen $xcodegen_version here, $ci_xcodegen pinned in swift.yml." >&2
macos_version="$(sw_vers -productVersion)"
script_note="${script_note:-}"

# GitHub keeps 140 characters of a status description.
set_status() {
    [ -n "$post" ] || return 0
    gh api --method POST "repos/$repo/statuses/$commit" \
        -f state="$1" -f context="$context" -f description="${2:0:140}" --silent ||
        echo "check-mac: warning: couldn't post the \"$context\" result to GitHub." >&2
}

work="$(mktemp -d "${TMPDIR:-/tmp}/bridge-mail-mcp-check.XXXXXX")"
src="$work/src"
compose_project="bridge-mail-mcp-check-$$"
step="starting"
compose_up=""
cleanup() {
    status=$?
    if [ -n "$compose_up" ]; then
        docker compose -p "$compose_project" -f "$src/server/tests/docker-compose.yml" down --volumes >/dev/null 2>&1 || true
    fi
    git -C "$repo_root" worktree remove --force "$src" >/dev/null 2>&1 || true
    rm -rf "$work"
    if [ "$status" -eq 130 ]; then
        set_status error "Stopped before it finished, during: $step."
        echo "check-mac: stopped during: $step" >&2
    elif [ "$status" -ne 0 ]; then
        set_status failure "Failed: $step. Run scripts/check-mac.sh to see why."
        echo "check-mac: FAILED at: $step" >&2
    fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP

begin() {
    step="$1"
    echo
    echo "==> $step"
}

echo "Checking $commit on macOS $macos_version, $xcode_version"
set_status pending "Running on the owner's Mac."
git -C "$repo_root" worktree add --quiet --detach "$src" "$commit"

# The same steps as the app job in .github/workflows/swift.yml, without the launch.
strict=(SWIFT_TREAT_WARNINGS_AS_ERRORS=YES GCC_TREAT_WARNINGS_AS_ERRORS=YES)
swift_written="$work/swift-written"
cd "$src/app"

begin "app: no local signing override is committed"
if git ls-files --error-unmatch Config/Local.xcconfig >/dev/null 2>&1; then
    echo "app/Config/Local.xcconfig is committed. It is for local use only; remove it."
    exit 1
fi

begin "app: generate the project"
xcodegen generate --quiet

begin "app: swift-format"
xcrun swift-format lint --strict --recursive Sources Tests

begin "app: tests"
# xcodebuild hands TEST_RUNNER_ variables to the tests without the prefix.
TEST_RUNNER_BRIDGE_MAIL_MCP_SWIFT_OUTPUT="$swift_written" \
    xcodebuild -quiet -scheme BridgeMailMCP -destination 'platform=macOS' \
    -derivedDataPath "$work/test-build" test "${strict[@]}"

begin "server: install"
cd "$src/server"
# The tests set their own data folder; this keeps any that don't away from the real one.
export BRIDGE_MAIL_MCP_HOME="$work/home"
mkdir -m 700 "$BRIDGE_MAIL_MCP_HOME"
uv sync --locked --quiet

begin "server: reads the settings the app wrote"
BRIDGE_MAIL_MCP_SWIFT_OUTPUT="$swift_written" uv run pytest -q tests/unit/test_swift_written_settings.py

begin "app: Release build"
cd "$src/app"
xcodebuild -quiet -scheme BridgeMailMCP -configuration Release -derivedDataPath "$work/release-build" build "${strict[@]}"

begin "app: Release signature"
app="$work/release-build/Build/Products/Release/BridgeMailMCP.app"
codesign --verify --strict "$app"
signature="$(codesign -d --verbose=4 "$app" 2>&1)"
grep -qE '^CodeDirectory .*flags=.*\bruntime\b' <<<"$signature" ||
    {
        echo "The Release build doesn't have the hardened runtime."
        exit 1
    }
entitlements="$(codesign -d --entitlements - --xml "$app" 2>/dev/null || true)"
if [ -n "$entitlements" ]; then
    echo "The app has entitlements; none are expected:"
    echo "$entitlements"
    exit 1
fi

# The same gates as the test, integration, and coverage jobs in .github/workflows/python.yml.
cd "$src/server"

begin "server: unit tests"
COVERAGE_FILE=.coverage.unit uv run pytest -q --cov=bridge_mail_mcp --cov-branch --cov-report= --cov-fail-under=0

begin "server: 100% branch coverage on the permission code"
uv run coverage report --data-file=.coverage.unit \
    --include='*/settings.py,*/policy.py,*/activity.py,*/tls.py,*/keychain.py,*/setup_flow.py,*/app_commands.py,*/server.py' --fail-under=100

begin "server: GreenMail"
greenmail_ready() {
    curl -fsS http://127.0.0.1:8080/api/service/readiness >/dev/null 2>&1
}
# A GreenMail already running, such as one started for development with
# docker compose, is used as it is and left running.
greenmail_running="$(docker ps --filter publish=3993 --format '{{.Image}}')"
if greenmail_ready && [[ "$greenmail_running" == greenmail/standalone* ]]; then
    echo "Using the GreenMail already running on ports 3993 and 8080 ($greenmail_running)."
else
    compose_up=1
    docker compose -p "$compose_project" -f tests/docker-compose.yml up -d --quiet-pull ||
        {
            echo "GreenMail didn't start. If something else is using ports 3993 or 8080, stop it first."
            exit 1
        }
    ready=""
    for _ in $(seq 1 60); do
        if greenmail_ready; then
            ready=1
            break
        fi
        sleep 2
    done
    [ -n "$ready" ] || {
        echo "GreenMail didn't become ready within 2 minutes."
        exit 1
    }
fi

begin "server: integration tests"
COVERAGE_FILE=.coverage.integration uv run pytest -q -m integration --cov=bridge_mail_mcp --cov-branch --cov-report= --cov-fail-under=0

begin "server: 90% overall, unit and integration together"
uv run coverage combine --keep .coverage.unit .coverage.integration
uv run coverage report --fail-under=90 | tail -n 1

# The same steps as .github/workflows/runtime.yml.
cd "$src"

begin "runtime: build"
scripts/build-runtime.sh --adhoc --out "$work/runtime"

begin "runtime: works from a copy"
scripts/test-runtime.sh "$work/runtime"

step="done"
set_status success "Passed on macOS $macos_version, $xcode_version: app, server, runtime.$script_note"
echo
echo "check-mac: all checks passed for $commit."
