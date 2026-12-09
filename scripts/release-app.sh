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
#   BRIDGE_MAIL_MCP_ALLOW_DIRTY=1    build from a checkout with uncommitted changes (never for a release)
#
# Output, in app/build/release/:
#   BridgeMailMCP-<version>.zip         the stapled app, zipped with ditto
#   BridgeMailMCP-<version>.zip.sha256  its SHA-256, for the release notes

set -euo pipefail

team_id="${BRIDGE_MAIL_MCP_TEAM_ID:-}"
profile="${BRIDGE_MAIL_MCP_NOTARY_PROFILE:-bridge-mail-mcp-notary}"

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

if [ "${BRIDGE_MAIL_MCP_ALLOW_DIRTY:-}" != "1" ] && [ -n "$(git -C "$repo_root" status --porcelain)" ]; then
    fail "the checkout has uncommitted changes. Release builds come from a clean checkout of the tag."
fi

identity="Developer ID Application"
if ! security find-identity -v -p codesigning | grep -F "$identity" | grep -qF "($team_id)"; then
    fail "no valid \"$identity\" certificate for team $team_id in the keychain. See docs/internal/releasing.md."
fi

version="$(sed -n 's/^ *MARKETING_VERSION: *"\([0-9.]*\)".*/\1/p' "$app_dir/project.yml")"
[ -n "$version" ] || fail "couldn't read MARKETING_VERSION from app/project.yml."

tag="$(git -C "$repo_root" describe --tags --exact-match 2>/dev/null || true)"
if [ "$tag" != "v$version" ]; then
    echo "release-app: warning: HEAD is not tagged v$version (tag: ${tag:-none}). Fine for a trial run, not for a release." >&2
fi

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
details="$(codesign -dvvv "$app" 2>&1)"
echo "$details" | grep -qF "Authority=$identity" || fail "the app isn't signed with $identity."
echo "$details" | grep -qF "TeamIdentifier=$team_id" || fail "the app isn't signed for team $team_id."
echo "$details" | grep -q "flags=.*runtime" || fail "the app doesn't have the hardened runtime."
echo "$details" | grep -q "^Timestamp=" || fail "the signature has no secure timestamp."
entitlements="$(codesign -d --entitlements - --xml "$app" 2>/dev/null || true)"
if echo "$entitlements" | grep -q "<key>"; then
    fail "the Release build has entitlements, which it never should. See docs/internal/development.md#signing."
fi

zip="$out_dir/BridgeMailMCP-$version.zip"
submit_zip="$out_dir/notarize-upload.zip"
ditto -c -k --keepParent "$app" "$submit_zip"

echo "Sending to Apple for notarization (this usually takes a few minutes)"
if ! xcrun notarytool submit "$submit_zip" --keychain-profile "$profile" --wait --timeout 30m; then
    fail "notarization didn't succeed. See the log with: xcrun notarytool log <submission id> --keychain-profile $profile"
fi
rm -f "$submit_zip"

xcrun stapler staple "$app"
xcrun stapler validate "$app"
spctl --assess --type execute --verbose=2 "$app" 2>&1 | tee /dev/stderr | grep -q "source=Notarized Developer ID" \
    || fail "Gatekeeper doesn't accept the stapled app."

ditto -c -k --keepParent "$app" "$zip"
(cd "$out_dir" && shasum -a 256 "$(basename "$zip")" > "$(basename "$zip").sha256")

echo
echo "Done:"
echo "  $zip"
echo "  $(cat "$zip.sha256")"
