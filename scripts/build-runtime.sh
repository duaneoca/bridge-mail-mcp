#!/bin/bash
# Build the server runtime the app carries: Python, the server's packages,
# and the server itself, in one folder that runs from wherever it is copied.
# See docs/internal/decisions/0023-app-carries-the-server.md.
#
# Every part is pinned and checked:
#   - uv is downloaded at a pinned version and checked against its SHA-256.
#   - Python is an exact version, which uv checks against its own checksums.
#   - The server's packages come from server/uv.lock with their hashes
#     required, as ready-made wheels only. Nothing is built from source.
#   - The server is built from its source with the build backend also taken
#     from uv.lock, hashes required.
# uv runs with an empty environment, so no user setting, mirror, or index can
# change what it downloads.
#
# Usage:
#   scripts/build-runtime.sh --out DIR --sign "Developer ID Application: Name (TEAMID)"
#   scripts/build-runtime.sh --out DIR --adhoc
#
#   --out DIR      where to put the runtime; must not exist yet
#   --sign NAME    sign every program file with this identity, the hardened
#                  runtime, and a secure timestamp (for releases)
#   --adhoc        sign without an identity or the hardened runtime (for CI and
#                  local tests; macOS refuses an ad-hoc signed Python with the
#                  hardened runtime, because it can't load its own library)
#   --source DIR   the repository checkout to build from (default: this one)
#
# Apple silicon only: Python and every package are arm64, and the script
# fails if any program file is not.

set -euo pipefail
# The system's tools, not Homebrew's GNU versions, which behave differently.
PATH=/usr/bin:/bin:/usr/sbin:/sbin
# No file in the runtime may be writable by anyone but its owner.
umask 022

# Pinned. To update uv, change both lines, taking the checksum from GitHub's
# own record of the release:
#   gh release view <version> -R astral-sh/uv --json assets \
#     --jq '.assets[] | select(.name == "uv-aarch64-apple-darwin.tar.gz") | .digest'
UV_VERSION="0.14.0"
UV_SHA256="9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1"
# Pinned. Must satisfy requires-python in server/pyproject.toml.
PYTHON_VERSION="3.13.11"
python_minor="${PYTHON_VERSION%.*}"
# The oldest macOS the app supports. Every program file must run on it.
MIN_MACOS="15.0"

fail() {
    echo "build-runtime: $*" >&2
    exit 1
}
[ "$python_minor" = "3.13" ] || fail "this script expects Python 3.13; update the paths in it for $python_minor."

out=""
identity=""
adhoc=""
source_dir=""
while [ $# -gt 0 ]; do
    case "$1" in
        --out) out="${2:-}"; shift 2 ;;
        --sign) identity="${2:-}"; shift 2 ;;
        --adhoc) adhoc=1; shift ;;
        --source) source_dir="${2:-}"; shift 2 ;;
        *) fail "unknown argument: $1" ;;
    esac
done
[ -n "$out" ] || fail "say where to put the runtime with --out DIR."
{ [ ! -e "$out" ] && [ ! -L "$out" ]; } || fail "$out already exists. Remove it or choose another folder."
if [ -n "$identity" ] && [ -n "$adhoc" ]; then
    fail "use --sign or --adhoc, not both."
fi
[ -n "$identity" ] || [ -n "$adhoc" ] || fail "use --sign \"Developer ID Application: ...\" for a release, or --adhoc for a test."
[ "$(uname -m)" = "arm64" ] || fail "build on a Mac with Apple silicon."

if [ -z "$source_dir" ]; then
    source_dir="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)" || fail "run this from inside the repository, or pass --source."
fi
server="$source_dir/server"
[ -f "$server/uv.lock" ] || fail "$server/uv.lock not found."
build="$(sed -n 's/^ *CURRENT_PROJECT_VERSION: *"\([0-9][0-9]*\)".*/\1/p' "$source_dir/app/project.yml")"
[ -n "$build" ] || fail "couldn't read CURRENT_PROJECT_VERSION from app/project.yml."

work="$(mktemp -d "${TMPDIR:-/tmp}/bridge-mail-mcp-runtime.XXXXXX")"
trap 'rm -rf "$work"' EXIT
# Resolve symlinks such as /tmp -> /private/tmp, so the check for leftover
# build paths below finds them in either form.
work="$(cd "$work" && pwd -P)"
mkdir -p "$work/home" "$work/tmp"

echo "Downloading uv $UV_VERSION"
curl -q -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 -o "$work/uv.tar.gz" \
    "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-aarch64-apple-darwin.tar.gz"
echo "$UV_SHA256  $work/uv.tar.gz" | shasum -a 256 -c - >/dev/null || fail "the uv download doesn't match its pinned checksum."
tar -xzf "$work/uv.tar.gz" -C "$work"
uv_bin="$work/uv-aarch64-apple-darwin/uv"
[ -x "$uv_bin" ] || fail "the uv download has no uv program."

# An empty environment: no user or project uv.toml, mirror, index, or proxy
# setting can reach uv. UV_NO_CONFIG stops uv reading config files.
uv() {
    env -i \
        HOME="$work/home" \
        TMPDIR="$work/tmp" \
        PATH=/usr/bin:/bin \
        UV_NO_CONFIG=1 \
        UV_CACHE_DIR="$work/cache" \
        UV_PYTHON_INSTALL_DIR="$work/python" \
        UV_PYTHON_DOWNLOADS=manual \
        "$uv_bin" "$@"
}

echo "Installing Python $PYTHON_VERSION"
uv python install "$PYTHON_VERSION" --no-bin --quiet
installed="$work/python/cpython-$PYTHON_VERSION-macos-aarch64-none"
[ -x "$installed/bin/python3" ] || fail "uv didn't install Python $PYTHON_VERSION where expected."
runtime="$work/runtime"
ditto "$installed" "$runtime"
py="$runtime/bin/python3"

echo "Building the server"
uv export --project "$server" --locked --no-dev --no-emit-project --format requirements-txt --quiet \
    >"$work/requirements.txt"
uv export --project "$server" --locked --only-group build --no-emit-project --format requirements-txt --quiet \
    >"$work/build-constraints.txt"
uv build --project "$server" --python "$installed/bin/python3" --wheel --no-cache \
    --build-constraints "$work/build-constraints.txt" --require-hashes \
    --out-dir "$work/dist" --quiet "$server"
wheels=("$work"/dist/bridge_mail_mcp-*.whl)
[ "${#wheels[@]}" -eq 1 ] && [ -f "${wheels[0]}" ] || fail "expected one server wheel, found ${#wheels[@]}."

echo "Installing the server's packages"
uv pip install --python "$py" --break-system-packages --no-cache --quiet \
    --require-hashes --only-binary :all: --no-deps -r "$work/requirements.txt"
uv pip install --python "$py" --break-system-packages --no-cache --quiet --no-deps --offline "${wheels[0]}"
uv pip check --python "$py" --quiet || fail "the installed packages' requirements don't match."

echo "Removing what the server doesn't use"
lib="$runtime/lib/python3.13"
# Tools, headers, Tcl/Tk, pip, and the test modules.
rm -rf \
    "$runtime/include" "$runtime/share" "$runtime/lib/pkgconfig" \
    "$runtime"/lib/tcl* "$runtime"/lib/tk* "$runtime"/lib/itcl* "$runtime"/lib/thread* \
    "$runtime"/lib/libtcl* \
    "$lib/idlelib" "$lib/tkinter" "$lib/turtledemo" "$lib/turtle.py" "$lib/ensurepip" \
    "$lib"/config-3.13-* \
    "$lib"/lib-dynload/_tkinter.* "$lib"/lib-dynload/_ctypes_test.* "$lib"/lib-dynload/_test*.* \
    "$lib"/lib-dynload/xx*.* \
    "$lib"/site-packages/pip "$lib"/site-packages/pip-*.dist-info
# Only Python stays in bin. The rest are the packages' command scripts and
# Python's own tools, and the scripts' first lines name this build folder.
# Everything runs the server as python3 -I -m bridge_mail_mcp.
find "$runtime/bin" -mindepth 1 \( -name python -o -name python3 -o -name python3.13 \) -prune -o -print0 \
    | xargs -0 rm -rf
[ "$(ls "$runtime/bin" | tr '\n' ' ')" = "python python3 python3.13 " ] || fail "bin should hold only python, python3 and python3.13."
# uv records where each package came from, and for the server that is this
# build folder.
find "$lib/site-packages" -name direct_url.json -delete
# uv gives Python's library its install folder as its name and writes that
# folder into sysconfig. Put back the names Python was built with, so the
# runtime doesn't name the build folder. Python finds its library through
# @rpath either way.
install_name_tool -id @rpath/libpython3.13.dylib "$runtime/lib/libpython3.13.dylib" 2>/dev/null
for f in "$lib"/_sysconfigdata_*.py; do
    sed -i '' "s|$installed|/install|g" "$f"
done
# Python runs .pth files in site-packages at every start, even with -I, and
# reads these other files too. None of the packages ships one.
unexpected="$(find "$runtime" \( -name '*.pth' -o -name 'sitecustomize.py' -o -name 'usercustomize.py' -o -name 'pyvenv.cfg' \))"
[ -z "$unexpected" ] || { echo "$unexpected" >&2; fail "the files above would run code when Python starts."; }
# Compiled now, so the server never writes into its own folder. checked-hash
# compares the source's hash, not its time, so a copy that changes file times
# still uses them. -s leaves the build folder out of the path each file
# records; Python puts the real path in when it loads the file.
find "$runtime" -name __pycache__ -type d -prune -exec rm -rf {} +
env -i PATH=/usr/bin:/bin "$py" -I -B -m compileall -q -f -j 0 --invalidation-mode checked-hash -s "$runtime" "$lib" >/dev/null \
    || fail "compiling the Python files failed."

# Nothing may name the build folder. A file that does would leak this Mac's
# paths into the release or point at a folder that is gone.
# A release also checks for the home folder. Not on CI, where the packages'
# own build records name the runners' home, /Users/runner.
paths=("$work" "$source_dir")
[ -z "$identity" ] || paths+=("$HOME")
for path in "${paths[@]}"; do
    status=0
    leaks="$(grep -rlF -- "$path" "$runtime")" || status=$?
    case "$status" in
        0) echo "$leaks" >&2; fail "the files above contain $path." ;;
        1) ;;
        *) fail "couldn't search the runtime for $path." ;;
    esac
done
chmod -R go-w "$runtime"
risky="$(find "$runtime" ! -type l \( -perm -020 -o -perm -002 -o -perm -4000 -o -perm -2000 \))"
[ -z "$risky" ] || { echo "$risky" >&2; fail "the files above are writable by others, or setuid or setgid."; }
outside="$(find "$runtime" -type l -print0 | xargs -0 -n1 readlink | grep -E '^/|(^|/)\.\.(/|$)' || true)"
[ -z "$outside" ] || { echo "$outside" >&2; fail "the links above point outside the runtime."; }

echo "Signing"
machos=()
find "$runtime" -type f -print0 >"$work/files"
while IFS= read -r -d '' f; do
    kind="$(file -b "$f")"
    case "$kind" in
        Mach-O*) machos+=("$f") ;;
    esac
done <"$work/files"
[ "${#machos[@]}" -gt 0 ] || fail "found no program files to sign."
for f in "${machos[@]}"; do
    archs="$(lipo -archs "$f")"
    [ "$archs" = "arm64" ] || fail "${f#"$runtime"/} is for \"$archs\", not just arm64."
    minos="$(vtool -show-build "$f" | awk '$1 == "minos" { print $2; exit }')"
    [ -n "$minos" ] || fail "couldn't read the oldest macOS ${f#"$runtime"/} runs on."
    newest="$(printf '%s\n%s\n' "$minos" "$MIN_MACOS" | sort -t. -k1,1n -k2,2n | tail -1)"
    [ "$newest" = "$MIN_MACOS" ] || [ "$minos" = "$MIN_MACOS" ] \
        || fail "${f#"$runtime"/} needs macOS $minos, but the app supports macOS $MIN_MACOS."
done
sign() {
    local output details
    # The files come from uv already signed ad hoc, so a codesign that fails
    # would leave a signature that still verifies. Check its exit status, and
    # for a release, that the new signature has the team, the hardened
    # runtime, and a timestamp.
    if [ -n "$identity" ]; then
        output="$(codesign --force --options runtime --timestamp --sign "$identity" "$1" 2>&1)" \
            || { echo "$output" >&2; fail "${1#"$runtime"/} didn't sign."; }
    else
        output="$(codesign --force --sign - "$1" 2>&1)" \
            || { echo "$output" >&2; fail "${1#"$runtime"/} didn't sign."; }
    fi
    codesign --verify --strict "$1" || fail "${1#"$runtime"/} has a signature that doesn't verify."
    if [ -n "$identity" ]; then
        details="$(codesign -dvv "$1" 2>&1)" || fail "codesign couldn't read ${1#"$runtime"/}'s signature."
        grep -q "^TeamIdentifier=[A-Z0-9]\{10\}$" <<<"$details" || fail "${1#"$runtime"/} isn't signed with a team."
        grep -q "flags=.*runtime" <<<"$details" || fail "${1#"$runtime"/} doesn't have the hardened runtime."
        grep -q "^Timestamp=" <<<"$details" || fail "${1#"$runtime"/}'s signature has no secure timestamp."
    fi
}
# Libraries first, the Python program last.
for f in "${machos[@]}"; do
    [ "$f" = "$runtime/bin/python3.13" ] || sign "$f"
done
sign "$runtime/bin/python3.13"

echo "Checking that it runs from a copy"
check="$work/check/runtime"
mkdir -p "$(dirname "$check")"
ditto "$runtime" "$check"
version="$(cd / && env -i HOME="$work/home" PATH=/usr/bin:/bin "$check/bin/python3" -I -m bridge_mail_mcp --version)" \
    || fail "the server doesn't start from a copy of the runtime."
version="${version#bridge-mail-mcp }"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || fail "the server reported an odd version: $version"
(cd / && env -i HOME="$work/home" PATH=/usr/bin:/bin "$check/bin/python3" -I -c \
    'import ssl, sqlite3, cryptography.x509, pydantic_core, rpds, _cffi_backend, bridge_mail_mcp.server') \
    || fail "the copied runtime can't load the server's modules."

# Written last, after signing: it is data, not code. The app reads it to name
# the installed folder <version>-<build> and to check a copy is complete.
env -i PATH=/usr/bin:/bin "$py" -I -B - "$runtime" "$version" "$build" "$PYTHON_VERSION" "$UV_VERSION" <<'EOF'
import hashlib, json, os, sys
root, version, build, python, uv = sys.argv[1:]
files = {}
for folder, dirs, names in os.walk(root):
    dirs.sort()
    # os.walk lists a link to a folder with the folders and doesn't follow
    # it, so record it here.
    for name in [d for d in dirs if os.path.islink(os.path.join(folder, d))]:
        dirs.remove(name)
        names.append(name)
    for name in sorted(names):
        path = os.path.join(folder, name)
        rel = os.path.relpath(path, root)
        if os.path.islink(path):
            files[rel] = "link:" + os.readlink(path)
        else:
            with open(path, "rb") as f:
                files[rel] = hashlib.sha256(f.read()).hexdigest()
info = {"version": version, "build": build, "python": python, "uv": uv, "files": files}
with open(os.path.join(root, "runtime.json"), "w") as f:
    json.dump(info, f, indent=1, sort_keys=True)
    f.write("\n")
EOF

mkdir -p "$(dirname "$out")"
ditto "$runtime" "$out"
size="$(du -sh "$out" | cut -f1)"
echo "Runtime for bridge-mail-mcp $version (build $build), Python $PYTHON_VERSION, $size, in $out"
