#!/bin/bash
# Check a server runtime made by scripts/build-runtime.sh, the way the app
# will use it: copied into a versions folder under a fresh home, reached
# through a current link, and run with an empty environment, so no uv,
# Python, or setting from this Mac can help it.
#
# Usage:
#   scripts/test-runtime.sh RUNTIME_DIR
#
# It checks:
#   - every file matches runtime.json, and no file is missing or extra
#   - every program file is arm64 and its signature verifies
#   - the server reports the version in runtime.json
#   - the server answers an MCP handshake and lists its tools
#   - an app command answers in JSON
#   - nothing was written into the runtime while it ran

set -euo pipefail
PATH=/usr/bin:/bin:/usr/sbin:/sbin

fail() {
    echo "test-runtime: $*" >&2
    exit 1
}

[ $# -eq 1 ] || fail "usage: scripts/test-runtime.sh RUNTIME_DIR"
source_runtime="$(cd "$1" && pwd -P)" || fail "$1 isn't a folder."
[ -f "$source_runtime/runtime.json" ] || fail "$source_runtime has no runtime.json."

work="$(mktemp -d "${TMPDIR:-/tmp}/bridge-mail-mcp-test-runtime.XXXXXX")"
trap 'rm -rf "$work"' EXIT
work="$(cd "$work" && pwd -P)"
home="$work/home"
support="$home/Library/Application Support/BridgeMailMCP"
mkdir -p "$support/runtime/versions"

# Read runtime.json with the system's plutil, not the runtime's own Python.
version="$(plutil -extract version raw -o - "$source_runtime/runtime.json")"
build="$(plutil -extract build raw -o - "$source_runtime/runtime.json")"
folder="$support/runtime/versions/$version-$build"
ditto "$source_runtime" "$folder"
ln -s "versions/$version-$build" "$support/runtime/current"
runtime="$support/runtime/current"
py="$runtime/bin/python3"

run() {
    (cd / && env -i HOME="$home" PATH=/usr/bin:/bin "$py" -I "$@")
}

echo "Files match runtime.json"
run - "$runtime" <<'EOF' || fail "the files don't match runtime.json."
import hashlib, json, os, sys
root = sys.argv[1]
with open(os.path.join(root, "runtime.json")) as f:
    expected = json.load(f)["files"]
found = {}
for folder, dirs, names in os.walk(root):
    for name in [d for d in dirs if os.path.islink(os.path.join(folder, d))]:
        dirs.remove(name)
        names.append(name)
    for name in names:
        path = os.path.join(folder, name)
        rel = os.path.relpath(path, root)
        if rel == "runtime.json":
            continue
        if os.path.islink(path):
            found[rel] = "link:" + os.readlink(path)
        else:
            with open(path, "rb") as f:
                found[rel] = hashlib.sha256(f.read()).hexdigest()
problems = sorted(set(expected) ^ set(found)) + sorted(
    rel for rel in set(expected) & set(found) if expected[rel] != found[rel]
)
for rel in problems[:20]:
    print("  " + rel, file=sys.stderr)
sys.exit(1 if problems else 0)
EOF

echo "Program files are arm64 and signed"
count=0
find "$folder" -type f -print0 >"$work/files"
while IFS= read -r -d '' f; do
    kind="$(file -b "$f")"
    case "$kind" in
        Mach-O*)
            [ "$(lipo -archs "$f")" = "arm64" ] || fail "${f#"$folder"/} isn't arm64 only."
            codesign --verify --strict "$f" || fail "${f#"$folder"/} has a signature that doesn't verify."
            count=$((count + 1))
            ;;
    esac
done <"$work/files"
[ "$count" -gt 0 ] || fail "found no program files."

# Everything below runs the server. Note each file's time first, to check
# afterwards that nothing in the runtime changed.
before="$(find "$folder" -print0 | xargs -0 stat -f '%m %N' | sort)"

echo "The server reports version $version"
reported="$(run -m bridge_mail_mcp --version)" || fail "the server didn't start."
[ "$reported" = "bridge-mail-mcp $version" ] || fail "the server reported \"$reported\"."

echo "The server answers an MCP handshake"
# Like an MCP app: start the server, send a request, and wait for its answer
# before sending the next, with the server's input kept open throughout.
run - "$py" "$work/serve.log" <<'EOF' || { tail -20 "$work/serve.log" >&2; fail "the handshake didn't get the expected answers."; }
import json, subprocess, sys, threading

python, log = sys.argv[1:]
with open(log, "wb") as errors:
    server = subprocess.Popen(
        [python, "-I", "-m", "bridge_mail_mcp", "serve"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
    )
    timer = threading.Timer(60, server.kill)
    timer.start()

    def send(message):
        server.stdin.write(json.dumps(message).encode() + b"\n")
        server.stdin.flush()

    def answer(request_id):
        for line in server.stdout:
            message = json.loads(line)
            if message.get("id") == request_id:
                return message
        raise SystemExit(f"the server stopped before answering request {request_id}")

    send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "test-runtime", "version": "1"}}})
    assert answer(1)["result"]["serverInfo"]["name"], "no server name"
    send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = {tool["name"] for tool in answer(2)["result"]["tools"]}
    assert "get_permissions" in tools, tools
    server.stdin.close()
    server.wait()
    timer.cancel()
EOF

echo "An app command answers in JSON"
answer="$(run -m bridge_mail_mcp app check </dev/null)" || true
run -c 'import json, sys; json.loads(sys.argv[1])["ok"]' "$answer" || fail "app check didn't answer in JSON: $answer"

after="$(find "$folder" -print0 | xargs -0 stat -f '%m %N' | sort)"
if [ "$before" != "$after" ]; then
    diff <(echo "$before") <(echo "$after") >&2 || true
    fail "running the server changed files in the runtime."
fi

echo "The runtime for bridge-mail-mcp $version (build $build) works from a copy."
