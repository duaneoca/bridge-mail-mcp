#!/bin/bash
# Build, sign, notarize, and zip the menu bar app for a GitHub release.
#
# Run on the owner's Mac from a clean checkout of the release tag. It needs:
#   - A "Developer ID Application" certificate for your team in the login keychain
#   - A notarytool credentials profile in the keychain, created once with
#     `xcrun notarytool store-credentials` (see docs/internal/releasing.md)
#
# This script holds no secrets. It names the notary profile; the keychain
# holds the credentials.
#
# Usage:
#   BRIDGE_MAIL_MCP_TEAM_ID=ABCDE12345 scripts/release-app.sh
#
# Optional:
#   BRIDGE_MAIL_MCP_NOTARY_PROFILE   keychain profile name (default: bridge-mail-mcp-notary)
#   BRIDGE_MAIL_MCP_TRIAL=1          a trial run: allows an untagged or uncommitted checkout,
#                                    and names the output -trial so it can't pass for a release
#
# Output, in app/build/release/:
#   BridgeMailMCP-<version>.zip         the stapled app, zipped with ditto
#   BridgeMailMCP-<version>.zip.sha256  its SHA-256, for the release notes
# (BridgeMailMCP-<version>-trial.zip for a trial run)

set -euo pipefail

team_id="${BRIDGE_MAIL_MCP_TEAM_ID:-}"
profile="${BRIDGE_MAIL_MCP_NOTARY_PROFILE:-bridge-mail-mcp-notary}"
trial="${BRIDGE_MAIL_MCP_TRIAL:-}"

fail() {
    echo "release-app: $*" >&2
    exit 1
}

repo_root="$(cd "$(dirname "$0")/.." && pwd)"
app_dir="$repo_root/app"
out_dir="$app_dir/build/release"
derived="$app_dir/build/release-derived"

# Checks before building, so a mistake costs seconds, not a notarization round.
[ -n "$team_id" ] || fail "set BRIDGE_MAIL_MCP_TEAM_ID to your 10-character Apple team ID."
case "$team_id" in
    [A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9]) ;;
    *) fail "BRIDGE_MAIL_MCP_TEAM_ID should be 10 capital letters and digits." ;;
esac
command -v xcodegen >/dev/null || fail "xcodegen isn't installed. Run: brew install xcodegen"
xcrun --find notarytool >/dev/null 2>&1 || fail "notarytool isn't available. Select Xcode with: sudo xcode-select -s /Applications/Xcode.app"

if [ "$trial" != "1" ] && [ -n "$(git -C "$repo_root" status --porcelain)" ]; then
    fail "the checkout has uncommitted changes. Release builds come from a clean checkout of the tag. For a trial run, set BRIDGE_MAIL_MCP_TRIAL=1."
fi

identity="Developer ID Application"
identities="$(security find-identity -v -p codesigning)"
if ! grep -F "$identity" <<<"$identities" | grep -F "($team_id)" >/dev/null; then
    fail "no valid \"$identity\" certificate for team $team_id in the keychain. See docs/internal/releasing.md."
fi

version="$(sed -n 's/^ *MARKETING_VERSION: *"\([0-9.]*\)".*/\1/p' "$app_dir/project.yml")"
[ -n "$version" ] || fail "couldn't read MARKETING_VERSION from app/project.yml."

# A release zip must come from exactly the tagged source. Several tags can
# point at one commit, so look for this version's tag among them.
if ! git -C "$repo_root" tag --points-at HEAD | grep -qx "v$version"; then
    if [ "$trial" != "1" ]; then
        fail "HEAD isn't tagged v$version. Check out the release tag, or set BRIDGE_MAIL_MCP_TRIAL=1 for a trial run."
    fi
    echo "release-app: trial run: HEAD isn't tagged v$version, so the output is named -trial." >&2
fi
suffix=""
[ "$trial" = "1" ] && suffix="-trial"

echo "Building BridgeMailMCP $version for team $team_id"
rm -rf "$out_dir" "$derived"
mkdir -p "$out_dir"

(cd "$app_dir" && xcodegen generate --quiet)

# Command-line settings override Config/Signing.xcconfig and any Local.xcconfig.
xcodebuild \
    -project "$app_dir/BridgeMailMCP.xcodeproj" \
    -scheme BridgeMailMCP \
    -configuration Release \
    -destination 'generic/platform=macOS' \
    -derivedDataPath "$derived" \
    CODE_SIGN_STYLE=Manual \
    CODE_SIGN_IDENTITY="$identity" \
    DEVELOPMENT_TEAM="$team_id" \
    PROVISIONING_PROFILE_SPECIFIER= \
    OTHER_CODE_SIGN_FLAGS="--timestamp" \
    clean build \
    | grep -E '^(\*\*|error|warning: .*signing)' || true

app="$derived/Build/Products/Release/BridgeMailMCP.app"
[ -d "$app" ] || fail "the build didn't produce BridgeMailMCP.app. Run the xcodebuild command above without the grep to see why."

# Check the signature before sending anything to Apple.
codesign --verify --strict --deep "$app" || fail "the signature doesn't verify."
# Here-strings, not echo | grep -q: under pipefail, grep -q stopping early can
# give echo a SIGPIPE and fail a check that matched.
details="$(codesign -dvvv "$app" 2>&1)"
grep -qF "Authority=$identity" <<<"$details" || fail "the app isn't signed with $identity."
grep -qF "TeamIdentifier=$team_id" <<<"$details" || fail "the app isn't signed for team $team_id."
grep -q "flags=.*runtime" <<<"$details" || fail "the app doesn't have the hardened runtime."
grep -q "^Timestamp=" <<<"$details" || fail "the signature has no secure timestamp."
entitlements="$(codesign -d --entitlements - --xml "$app" 2>/dev/null || true)"
if grep -q "<key>" <<<"$entitlements"; then
    fail "the Release build has entitlements, which it never should. See docs/internal/development.md#signing."
fi

zip="$out_dir/BridgeMailMCP-$version$suffix.zip"
submit_zip="$out_dir/notarize-upload.zip"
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
rm -f "$submit_zip"

xcrun stapler staple "$app"
xcrun stapler validate "$app"
assessment="$(spctl --assess --type execute --verbose=2 "$app" 2>&1 || true)"
echo "$assessment"
grep -q "source=Notarized Developer ID" <<<"$assessment" || fail "Gatekeeper doesn't accept the stapled app."

ditto -c -k --keepParent "$app" "$zip"
(cd "$out_dir" && shasum -a 256 "$(basename "$zip")" > "$(basename "$zip").sha256")

echo
echo "Done:"
echo "  $zip"
echo "  $(cat "$zip.sha256")"
