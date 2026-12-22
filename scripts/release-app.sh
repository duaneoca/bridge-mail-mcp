#!/bin/bash
# Build, sign, and notarize the menu bar app as a disk image for a GitHub
# release. The app carries the server runtime (scripts/build-runtime.sh) and
# runs on Apple silicon only (decisions 0023 and 0028).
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
#   BRIDGE_MAIL_MCP_NO_NOTARIZE=1    a local check build: everything but notarization and
#                                    stapling, even on a release tag. The output is named
#                                    -unnotarized and Gatekeeper refuses it on other Macs
#
# Output, in app/build/release/:
#   BridgeMailMCP-<version>.dmg                 the stapled disk image holding the stapled app
#   BridgeMailMCP-<version>.dmg.sha256          its SHA-256
#   BridgeMailMCP-<version>.build-info.txt      commit, tools, and signer, for the release notes
# (with -trial or -unnotarized before .dmg for a trial or check build)

set -euo pipefail

team_id="${BRIDGE_MAIL_MCP_TEAM_ID:-}"
profile="${BRIDGE_MAIL_MCP_NOTARY_PROFILE:-bridge-mail-mcp-notary}"
trial="${BRIDGE_MAIL_MCP_TRIAL:-}"
no_notarize="${BRIDGE_MAIL_MCP_NO_NOTARIZE:-}"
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
[ "$(uname -m)" = "arm64" ] || fail "build on a Mac with Apple silicon; the app and its runtime are arm64 only."
xcrun --find notarytool >/dev/null 2>&1 || fail "notarytool isn't available. Select Xcode with: sudo xcode-select -s /Applications/Xcode.app"

identities="$(security find-identity -v -p codesigning)"
# The certificate's SHA-1, so codesign uses exactly this one even if the
# keychain holds several Developer ID certificates.
# awk reads all its input: head would close the pipe early, and under
# pipefail that fails the script.
signing_hash="$(awk -v id="\"$identity: " -v team="($team_id)\"" 'index($0, id) && index($0, team) && !found { print $2; found = 1 }' <<<"$identities")"
[ -n "$signing_hash" ] || fail "no valid \"$identity\" certificate for team $team_id in the keychain. See docs/internal/releasing.md."

commit="$(git -C "$repo_root" rev-parse HEAD)"
version="$(git -C "$repo_root" show HEAD:app/project.yml | sed -n 's/^ *MARKETING_VERSION: *"\([0-9][0-9.]*\)".*/\1/p')"
[ -n "$version" ] || fail "couldn't read MARKETING_VERSION from app/project.yml at HEAD."

# A release zip must come from exactly the tagged source. Several tags can
# point at one commit, so look for this version's tag among them.
# A check build is named -unnotarized even on a release tag, so it can never
# pass for the release.
suffix=""
if [ "$no_notarize" = "1" ]; then
    tag="none (check build)"
    suffix="-unnotarized"
    echo "release-app: check build: the output is named $suffix." >&2
elif git -C "$repo_root" tag --points-at HEAD | grep -qx "v$version"; then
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
xcode_version="$(xcodebuild -version | sed -n 1p)"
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
    CODE_SIGN_IDENTITY="$signing_hash" \
    DEVELOPMENT_TEAM="$team_id" \
    ARCHS=arm64 \
    ONLY_ACTIVE_ARCH=NO \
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
app_archs="$(lipo -archs "$app/Contents/MacOS/BridgeMailMCP")"
[ "$app_archs" = "arm64" ] || fail "the app is built for \"$app_archs\", not just arm64."

# The server runtime goes in the app's resources, signed file by file with the
# same certificate. The app copies it out to Application Support (decision
# 0023), so nothing runs from inside the app.
"$src/scripts/build-runtime.sh" --source "$src" --sign "$signing_hash" --out "$app/Contents/Resources/runtime" \
    || fail "building the server runtime failed."
runtime_version="$(plutil -extract version raw -o - "$app/Contents/Resources/runtime/runtime.json")"
[ "$runtime_version" = "$version" ] \
    || fail "the server is version $runtime_version but the app is $version. Set both to the same version (docs/internal/releasing.md)."
# Adding files changes what the app's signature covers, so sign the app again.
# Not --deep: that would sign the runtime's files again in a different way.
codesign --force --options runtime --timestamp --sign "$signing_hash" "$app" \
    || fail "signing the app again after adding the runtime failed."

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

notarize() {
    # notarytool can exit 0 for a rejected ("Invalid") submission, so read the status.
    local result status
    result="$(xcrun notarytool submit "$1" --keychain-profile "$profile" --wait --timeout 30m --output-format json)" \
        || fail "the notarization upload failed. Check the profile with: xcrun notarytool history --keychain-profile $profile"
    status="$(plutil -extract status raw -o - - <<<"$result" 2>/dev/null || true)"
    submission="$(plutil -extract id raw -o - - <<<"$result" 2>/dev/null || true)"
    if [ "$status" != "Accepted" ]; then
        fail "Apple didn't accept $2 (status: ${status:-unknown}). See why with: xcrun notarytool log ${submission:-<submission id>} --keychain-profile $profile"
    fi
    echo "Notarized $2 (submission $submission)"
}

name="BridgeMailMCP-$version$suffix"
dmg="$work/$name.dmg"
if [ "$no_notarize" = "1" ]; then
    submissions="none (check build, not notarized)"
    echo "release-app: check build: skipping notarization. Gatekeeper will refuse this app on other Macs." >&2
else
    # Twice: the app first, so its ticket is stapled to it and it opens offline
    # once copied to Applications; then the disk image that holds it.
    submit_zip="$work/notarize-upload.zip"
    ditto -c -k --keepParent "$app" "$submit_zip"
    echo "Sending the app to Apple for notarization (this usually takes a few minutes)"
    notarize "$submit_zip" "the app"
    app_submission="$submission"
    xcrun stapler staple "$app"
    xcrun stapler validate "$app"
    assessment="$(spctl --assess --type execute --verbose=2 "$app" 2>&1 || true)"
    echo "$assessment"
    grep -q "source=Notarized Developer ID" <<<"$assessment" || fail "Gatekeeper doesn't accept the stapled app."
fi

# The disk image: the app and a link to Applications, so the user drags one
# onto the other. HFS+ with ULMO (LZMA) compression is about 24 MB here,
# against about 39 MB with APFS and 54 MB with the usual UDZO. Every Mac that
# runs the app (macOS 15 or later) opens it.
staging="$work/dmg"
mkdir -p "$staging"
ditto "$app" "$staging/BridgeMailMCP.app"
ln -s /Applications "$staging/Applications"
hdiutil create -quiet -volname "bridge-mail-mcp $version" -srcfolder "$staging" -fs HFS+ -format ULMO -ov "$dmg" \
    || fail "making the disk image failed."
codesign --force --timestamp --sign "$signing_hash" "$dmg" || fail "signing the disk image failed."
codesign --verify --strict "$dmg" || fail "the disk image's signature doesn't verify."

if [ "$no_notarize" != "1" ]; then
    echo "Sending the disk image to Apple for notarization"
    notarize "$dmg" "the disk image"
    submissions="app $app_submission, disk image $submission"
    xcrun stapler staple "$dmg"
    xcrun stapler validate "$dmg"
    assessment="$(spctl --assess --type open --context context:primary-signature --verbose=2 "$dmg" 2>&1 || true)"
    echo "$assessment"
    grep -q "source=Notarized Developer ID" <<<"$assessment" || fail "Gatekeeper doesn't accept the stapled disk image."
fi

# Only a finished image gets the release name in app/build/release.
mv "$dmg" "$out_dir/$name.dmg"
(cd "$out_dir" && shasum -a 256 "$name.dmg" >"$name.dmg.sha256")
python_version="$(plutil -extract python raw -o - "$app/Contents/Resources/runtime/runtime.json")"
uv_version="$(plutil -extract uv raw -o - "$app/Contents/Resources/runtime/runtime.json")"
cat >"$out_dir/$name.build-info.txt" <<EOF
BridgeMailMCP $version$suffix
Commit: $commit
Tag: $tag
Signed by: $signer
Notarization submissions: $submissions
Built with: $xcode_version, XcodeGen $xcodegen_version
Server runtime: Python $python_version, uv $uv_version, Apple silicon only
SHA-256: $(cut -d' ' -f1 "$out_dir/$name.dmg.sha256")
EOF

echo
echo "Done. For the release notes:"
cat "$out_dir/$name.build-info.txt"
