#!/usr/bin/env bash
# The one command:  scripts/run.sh --table FILE.ddipack --keys FILE [--port N] [--host H] [--log FILE] [--rate R[:BURST]]
#                                  [--expect-content-sha256 HEX] [--v4-data FILE.ddipack] [--v4-expect-content-sha256 HEX]
# --v4-data (or env DDI_V4_PACK): the V4 data pack with its FILE.sha256; pinned like the table (--v4-expect-content-sha256
# or env DDI_V4_CONTENT_SHA256; without it the sidecar's content_sha256 is used). Without a pack no V4 layer is checked.
# Verifies the table's sha256 sidecar (FILE.sha256: "file_sha256 <hex>" + "content_sha256 <hex>"), REFUSES TO START
# on any mismatch, then runs the API in the foreground (systemd / docker supervise it).
# Needs only: bash, python3 >= 3.10 (stdlib). Reads no path outside this repo, the table file and the keys file.
# --host: 127.0.0.1 (default) or localhost; 0.0.0.0 ONLY when DDI_IN_CONTAINER=1 (the container image sets it).
# Pin: --expect-content-sha256 HEX (or env DDI_TABLE_CONTENT_SHA256) is the externally published identity of the
# table; without it the sidecar's content_sha256 is used (protects against corruption, not against a rewritten pair).
set -u
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${DDI_PYTHON:-python3}"
usage() { echo "usage: $0 --table FILE.ddipack --keys FILE [--port N] [--host H] [--log FILE] [--rate R[:BURST]] [--expect-content-sha256 HEX] [--v4-data FILE.ddipack] [--v4-expect-content-sha256 HEX]" >&2; exit 2; }
TABLE=""; KEYS=""; PORT="18100"; HOST="127.0.0.1"; RLOG=""; RATE="50:100"; PIN="${DDI_TABLE_CONTENT_SHA256:-}"
V4="${DDI_V4_PACK:-}"; V4PIN="${DDI_V4_CONTENT_SHA256:-}"
while [ $# -gt 0 ]; do
  case "$1" in
    --table) TABLE="${2:-}"; shift 2 || usage ;;
    --keys) KEYS="${2:-}"; shift 2 || usage ;;
    --port) PORT="${2:-}"; shift 2 || usage ;;
    --host) HOST="${2:-}"; shift 2 || usage ;;
    --log) RLOG="${2:-}"; shift 2 || usage ;;
    --rate) RATE="${2:-}"; shift 2 || usage ;;
    --expect-content-sha256) PIN="${2:-}"; shift 2 || usage ;;
    --v4-data) V4="${2:-}"; shift 2 || usage ;;
    --v4-expect-content-sha256) V4PIN="${2:-}"; shift 2 || usage ;;
    *) usage ;;
  esac
done
[ -n "$TABLE" ] && [ -n "$KEYS" ] || usage
case "$PORT" in ''|*[!0-9]*) echo "bad --port" >&2; exit 2;; esac
command -v "$PY" >/dev/null 2>&1 || { echo "refusing to start: $PY not found" >&2; exit 2; }
"$PY" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || { echo "refusing to start: python >= 3.10 required" >&2; exit 2; }
[ -f "$TABLE" ] || { echo "refusing to start: no such table file: $TABLE" >&2; exit 2; }
[ -f "$TABLE.sha256" ] || { echo "refusing to start: no sha256 sidecar: $TABLE.sha256" >&2; exit 2; }
[ -f "$KEYS" ] || { echo "refusing to start: no keys file: $KEYS (create: python3 -m api.keys add --client NAME --keys FILE)" >&2; exit 2; }
if [ -z "$RLOG" ]; then
  STATE="${DDI_STATE_DIR:-${HOME:-/tmp}/.ddi-checker}"; mkdir -p "$STATE" || { echo "refusing to start: cannot create $STATE" >&2; exit 2; }
  RLOG="$STATE/requests.log"
fi
# sidecar check: file bytes, then pin
SIDE="$("$PY" -I - "$TABLE" <<'PY'
import hashlib, os, sys
p = sys.argv[1]
want = {}
for line in open(p + ".sha256", encoding="utf-8").read().splitlines():
    k, _, v = line.strip().partition(" ")
    want[k] = v.strip().lower()
if set(want) != {"file_sha256", "content_sha256"} or any(len(v) != 64 for v in want.values()):
    sys.stderr.write("refusing to start: sidecar %s.sha256 must hold exactly file_sha256 and content_sha256 (64 hex each)\n" % os.path.basename(p)); sys.exit(2)
h = hashlib.sha256()
with open(p, "rb") as f:
    for b in iter(lambda: f.read(1 << 20), b""):
        h.update(b)
if h.hexdigest() != want["file_sha256"]:
    sys.stderr.write("refusing to start: table file sha256 %s does not match its sidecar %s\n" % (h.hexdigest(), want["file_sha256"])); sys.exit(2)
print(want["content_sha256"], want["file_sha256"])
PY
)" || exit 2
SIDE_CONTENT="${SIDE%% *}"; SIDE_FILE="${SIDE##* }"
[ -n "$PIN" ] || PIN="$SIDE_CONTENT"
V4ARGS=()
if [ -n "$V4" ]; then
  [ -f "$V4" ] || { echo "refusing to start: no such V4 data pack: $V4" >&2; exit 2; }
  [ -f "$V4.sha256" ] || { echo "refusing to start: no sha256 sidecar: $V4.sha256" >&2; exit 2; }
  [ -n "$V4PIN" ] || V4PIN="$(awk '$1=="content_sha256"{print $2}' "$V4.sha256")"
  [ -n "$V4PIN" ] || { echo "refusing to start: no content_sha256 in $V4.sha256" >&2; exit 2; }
  V4ARGS=(--v4-data "$V4" --v4-expect-content-sha256 "$V4PIN")
elif [ -n "$V4PIN" ]; then
  V4ARGS=(--v4-expect-content-sha256 "$V4PIN")   # a pin without a pack: the server refuses
fi
# python -I ignores PYTHONPATH and the current directory, so the repo is put on sys.path explicitly.
exec "$PY" -I -c '
import runpy, sys
sys.path.insert(0, sys.argv[1])
sys.argv = ["api.serve"] + sys.argv[2:]
runpy.run_module("api.serve", run_name="__main__", alter_sys=True)
' "$REPO" --table "$TABLE" --keys "$KEYS" --log "$RLOG" --rate "$RATE" --expect-content-sha256 "$PIN" --expect-file-sha256 "$SIDE_FILE" --host "$HOST" --port "$PORT" ${V4ARGS[@]+"${V4ARGS[@]}"}
