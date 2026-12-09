#!/bin/bash
# Build, sign, notarize, and zip the menu bar app for a GitHub release.
#
# Run on the owner's Mac with the release tag checked out. It needs:
#   - A "Developer ID Application" certificate for your team in the login keychain
#   - A notarytool credentials profile in the keychain, created once with
#     `xcrun notarytool store-credentials` (see docs/internal/releasing.md)
#
# This script holds no secrets. It names the notary profile; the keychain
# holds the credentials.
#
# It builds from a fresh, detached checkout of HEAD in a temporary folder, so
# nothing that isn't committed (a Local.xcconfig, ignored files, uncommitted
# edits) can reach the signed app.
#
# Usage:
#   BRIDGE_MAIL_MCP_TEAM_ID=ABCDE12345 scripts/release-app.sh
#
# Optional:
#   BRIDGE_MAIL_MCP_NOTARY_PROFILE   keychain profile name (default: bridge-mail-mcp-notary)
#   BRIDGE_MAIL_MCP_TRIAL=1          a trial run from an untagged commit; the output is
#                                    named -trial so it can't pass for a release
#
# Output, in app/build/release/:
#   BridgeMailMCP-<version>.zip                 the stapled app, zipped with ditto
#   BridgeMailMCP-<version>.zip.sha256          its SHA-256
#   BridgeMailMCP-<version>.build-info.txt      commit, tools, and signer, for the release notes
# (with -trial before .zip for a trial run)

set -euo pipefail

team_id="${BRIDGE_MAIL_MCP_TEAM_ID:-}"
profile="${BRIDGE_MAIL_MCP_NOTARY_PROFILE:-bridge-mail-mcp-notary}"
trial="${BRIDGE_MAIL_MCP_TRIAL:-}"
identity="Developer ID Application"

fail() {
    echo "release-app: $*" >&2
    exit 1
}

repo_root="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)" || fail "run this from inside the repository."
out_dir="$repo_root/app/build/release"
# Clear old output first, so a refused run can't leave an earlier zip behind.
rm -rf "$out_dir"

# Checks before building, so a mistake costs seconds, not a notarization round.
[ -n "$team_id" ] || fail "set BRIDGE_MAIL_MCP_TEAM_ID to your 10-character Apple team ID."
case "$team_id" in
    [A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9]) ;;
    *) fail "BRIDGE_MAIL_MCP_TEAM_ID should be 10 capital letters and digits." ;;
esac
command -v xcodegen >/dev/null || fail "xcodegen isn't installed. Run: brew install xcodegen"
xcrun --find notarytool >/dev/null 2>&1 || fail "notarytool isn't available. Select Xcode with: sudo xcode-select -s /Applications/Xcode.app"

identities="$(security find-identity -v -p codesigning)"
if ! grep -F "$identity" <<<"$identities" | grep -F "($team_id)" >/dev/null; then
    fail "no valid \"$identity\" certificate for team $team_id in the keychain. See docs/internal/releasing.md."
fi

commit="$(git -C "$repo_root" rev-parse HEAD)"
version="$(git -C "$repo_root" show HEAD:app/project.yml | sed -n 's/^ *MARKETING_VERSION: *"\([0-9][0-9.]*\)".*/\1/p')"
[ -n "$version" ] || fail "couldn't read MARKETING_VERSION from app/project.yml at HEAD."

# A release zip must come from exactly the tagged source. Several tags can
# point at one commit, so look for this version's tag among them.
suffix=""
if git -C "$repo_root" tag --points-at HEAD | grep -qx "v$version"; then
    tag="v$version"
elif [ "$trial" = "1" ]; then
    tag="none (trial)"
    suffix="-trial"
    echo "release-app: trial run: HEAD isn't tagged v$version, so the output is named -trial." >&2
else
    fail "HEAD isn't tagged v$version. Check out the release tag, or set BRIDGE_MAIL_MCP_TRIAL=1 for a trial run."
fi
if [ -n "$(git -C "$repo_root" status --porcelain)" ]; then
    echo "release-app: note: uncommitted changes are not included; the build uses commit $commit only." >&2
fi

# Toolchain: say which versions built this, and warn when they differ from CI's pins.
xcode_version="$(xcodebuild -version | head -1)"
xcodegen_version="$(xcodegen --version | sed 's/^Version: *//')"
ci_xcodegen="$(sed -n 's/^ *XCODEGEN_VERSION: *"\(.*\)".*/\1/p' "$repo_root/.github/workflows/swift.yml")"
ci_xcode="$(sed -n 's|^ *XCODE_APP: */Applications/Xcode_\(.*\)\.app.*|\1|p' "$repo_root/.github/workflows/swift.yml")"
[ "$xcodegen_version" = "$ci_xcodegen" ] || echo "release-app: warning: XcodeGen $xcodegen_version here, $ci_xcodegen in CI." >&2
[ "$xcode_version" = "Xcode $ci_xcode" ] || echo "release-app: warning: $xcode_version here, Xcode $ci_xcode in CI." >&2

work="$(mktemp -d "${TMPDIR:-/tmp}/bridge-mail-mcp-release.XXXXXX")"
src="$work/src"
cleanup() {
    git -C "$repo_root" worktree remove --force "$src" >/dev/null 2>&1 || true
    rm -rf "$work"
}
trap cleanup EXIT
git -C "$repo_root" worktree add --quiet --detach "$src" "$commit"

echo "Building BridgeMailMCP $version from $commit for team $team_id"
mkdir -p "$out_dir"
(cd "$src/app" && xcodegen generate --quiet)

# Command-line settings override Config/Signing.xcconfig. No Local.xcconfig
# exists in the fresh checkout. Entitlements are forced off here too, so the
# Release build can't pick up get-task-allow whatever project.yml says.
log="$work/xcodebuild.log"
if ! xcodebuild \
    -project "$src/app/BridgeMailMCP.xcodeproj" \
    -scheme BridgeMailMCP \
    -configuration Release \
    -destination 'generic/platform=macOS' \
    -derivedDataPath "$work/derived" \
    CODE_SIGN_STYLE=Manual \
    CODE_SIGN_IDENTITY="$identity" \
    DEVELOPMENT_TEAM="$team_id" \
    PROVISIONING_PROFILE_SPECIFIER= \
    CODE_SIGN_INJECT_BASE_ENTITLEMENTS=NO \
    CODE_SIGN_ENTITLEMENTS= \
    OTHER_CODE_SIGN_FLAGS="--timestamp" \
    build >"$log" 2>&1; then
    tail -40 "$log" >&2
    fail "the build failed. The last lines of xcodebuild's output are above."
fi

app="$work/derived/Build/Products/Release/BridgeMailMCP.app"
[ -d "$app" ] || fail "the build didn't produce BridgeMailMCP.app."

# Check the signature before sending anything to Apple. Here-strings, not
# echo | grep -q: under pipefail, grep -q stopping early can fail a match.
codesign --verify --strict --deep "$app" || fail "the signature doesn't verify."
details="$(codesign -dvvv "$app" 2>&1)" || fail "codesign couldn't read the signature."
grep -qF "Authority=$identity" <<<"$details" || fail "the app isn't signed with $identity."
grep -qF "TeamIdentifier=$team_id" <<<"$details" || fail "the app isn't signed for team $team_id."
grep -q "flags=.*runtime" <<<"$details" || fail "the app doesn't have the hardened runtime."
grep -q "^Timestamp=" <<<"$details" || fail "the signature has no secure timestamp."
entitlements="$(codesign -d --entitlements - --xml "$app" 2>/dev/null)" || fail "codesign couldn't read the entitlements."
if grep -q "<key>" <<<"$entitlements"; then
    fail "the Release build has entitlements, which it never should. See docs/internal/development.md#signing."
fi
signer="$(grep -m1 "^Authority=$identity" <<<"$details" | sed 's/^Authority=//')"

submit_zip="$work/notarize-upload.zip"
ditto -c -k --keepParent "$app" "$submit_zip"

echo "Sending to Apple for notarization (this usually takes a few minutes)"
# notarytool can exit 0 for a rejected ("Invalid") submission, so read the status.
result="$(xcrun notarytool submit "$submit_zip" --keychain-profile "$profile" --wait --timeout 30m --output-format json)" \
    || fail "the notarization upload failed. Check the profile with: xcrun notarytool history --keychain-profile $profile"
status="$(plutil -extract status raw -o - - <<<"$result" 2>/dev/null || true)"
submission="$(plutil -extract id raw -o - - <<<"$result" 2>/dev/null || true)"
if [ "$status" != "Accepted" ]; then
    fail "Apple didn't accept the app (status: ${status:-unknown}). See why with: xcrun notarytool log ${submission:-<submission id>} --keychain-profile $profile"
fi
echo "Notarized (submission $submission)"

xcrun stapler staple "$app"
xcrun stapler validate "$app"
assessment="$(spctl --assess --type execute --verbose=2 "$app" 2>&1 || true)"
echo "$assessment"
grep -q "source=Notarized Developer ID" <<<"$assessment" || fail "Gatekeeper doesn't accept the stapled app."

name="BridgeMailMCP-$version$suffix"
ditto -c -k --keepParent "$app" "$out_dir/$name.zip"
(cd "$out_dir" && shasum -a 256 "$name.zip" >"$name.zip.sha256")
cat >"$out_dir/$name.build-info.txt" <<EOF
BridgeMailMCP $version$suffix
Commit: $commit
Tag: $tag
Signed by: $signer
Notarization submission: $submission
Built with: $xcode_version, XcodeGen $xcodegen_version
SHA-256: $(cut -d' ' -f1 "$out_dir/$name.zip.sha256")
EOF

echo
echo "Done. For the release notes:"
cat "$out_dir/$name.build-info.txt"
