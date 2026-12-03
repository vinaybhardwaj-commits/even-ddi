#!/usr/bin/env bash
# ddi-staging.sh start|stop|status [--port N] [--table DIR|FILE.ddipack] [--keys FILE] [--log FILE] [--rate R[:BURST]] [--expect-content-sha256 HEX] [--expect-file-sha256 HEX] [--no-pin-i-know] [--wait S] [--read-timeout S]
# Runs `python3 -m api.serve` under nohup as a USER process on 127.0.0.1 only (never systemd, never public).
# pid + log under ${DDI_STAGING_HOME:-$HOME/ddi-staging}/. First free port >= 18100 unless --port given.
set -u
HOME_DIR="${DDI_STAGING_HOME:-$HOME/ddi-staging}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PIDF="$HOME_DIR/ddi-api.pid"; LOGF="$HOME_DIR/ddi-api.log"; PORTF="$HOME_DIR/ddi-api.port"
usage() { echo "usage: $0 start|stop|status [--port N] [--table DIR|FILE.ddipack] [--keys FILE] [--log FILE] [--rate R[:BURST]] [--expect-content-sha256 HEX] [--expect-file-sha256 HEX] [--no-pin-i-know] [--wait S] [--read-timeout S]" >&2; exit 2; }
cmd="${1:-}"; [ -n "$cmd" ] || usage; shift
PORT=""; TABLE=""; KEYS=""; RLOG=""; RATE=""; PIN=""; FPIN=""; NOPIN=""; WAIT=60; RTO=""
while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="${2:-}"; shift 2 || usage ;;
    --table) TABLE="${2:-}"; shift 2 || usage ;;
    --keys) KEYS="${2:-}"; shift 2 || usage ;;
    --log) RLOG="${2:-}"; shift 2 || usage ;;
    --rate) RATE="${2:-}"; shift 2 || usage ;;
    --expect-content-sha256) PIN="${2:-}"; shift 2 || usage ;;
    --expect-file-sha256) FPIN="${2:-}"; shift 2 || usage ;;
    --no-pin-i-know) NOPIN=1; shift ;;
    --wait) WAIT="${2:-}"; shift 2 || usage ;;
    --read-timeout) RTO="${2:-}"; shift 2 || usage ;;
    *) usage ;;
  esac
done
case "$WAIT" in ''|*[!0-9]*) echo "bad --wait" >&2; exit 2;; esac
if [ -n "$PORT" ]; then case "$PORT" in ''|*[!0-9]*) echo "bad --port" >&2; exit 2;; esac; fi
alive() { [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null; }
port_free() { python3 - "$1" <<'PY'
import socket, sys
s = socket.socket()
try:
    s.bind(("127.0.0.1", int(sys.argv[1])))
except OSError:
    sys.exit(1)
PY
}
case "$cmd" in
  start)
    if alive; then echo "already running pid $(cat "$PIDF") port $(cat "$PORTF" 2>/dev/null)"; exit 0; fi
    if [ -z "$TABLE" ]; then
      if [ -n "${DDI_TABLE_DIR:-}" ]; then TABLE="$DDI_TABLE_DIR"
      elif [ -f "$REPO/data/tables/STAGING" ]; then TABLE="$REPO/data/tables/$(tr -d '[:space:]' < "$REPO/data/tables/STAGING")"
      elif [ -f "$REPO/data/tables/CURRENT" ]; then TABLE="$REPO/data/tables/$(tr -d '[:space:]' < "$REPO/data/tables/CURRENT")"
      else echo "no --table and no STAGING/CURRENT" >&2; exit 2; fi
    fi
    if [ -d "$TABLE" ]; then [ -f "$TABLE/RELEASE.json" ] || { echo "table has no RELEASE.json: $TABLE" >&2; exit 2; }
    else [ -f "$TABLE" ] || { echo "no such table or pack: $TABLE" >&2; exit 2; }; fi
    [ -n "$KEYS" ] || KEYS="$HOME_DIR/keys.json"
    [ -f "$KEYS" ] || { echo "no keys file: $KEYS (create one: python3 -m api.keys add --client NAME --keys $KEYS)" >&2; exit 2; }
    [ -n "$RLOG" ] || RLOG="$HOME_DIR/requests.log"
    [ -n "$RATE" ] || RATE="50:100"
    EXTRA=(); [ -z "$PIN" ] || EXTRA+=(--expect-content-sha256 "$PIN")
    [ -z "$FPIN" ] || EXTRA+=(--expect-file-sha256 "$FPIN")
    [ -z "$NOPIN" ] || EXTRA+=(--no-pin-i-know)
    [ -z "$RTO" ] || EXTRA+=(--read-timeout "$RTO")
    if [ -z "$PIN$FPIN$NOPIN" ] && [ -z "${DDI_TABLE_CONTENT_SHA256:-}${DDI_TABLE_FILE_SHA256:-}" ]; then
      echo "refusing to start without a table pin: give --expect-content-sha256 HEX (or --no-pin-i-know, staging only)" >&2; exit 2; fi
    if [ -z "$PORT" ]; then
      PORT=18100; while ! port_free "$PORT"; do PORT=$((PORT+1)); [ "$PORT" -lt 18400 ] || { echo "no free port" >&2; exit 1; }; done
    else port_free "$PORT" || { echo "port $PORT busy" >&2; exit 1; }; fi
    mkdir -p "$HOME_DIR"
    ( cd "$REPO" || exit 1
      setsid nohup python3 -m api.serve --table "$TABLE" --keys "$KEYS" --log "$RLOG" --rate "$RATE" "${EXTRA[@]}" --host 127.0.0.1 --port "$PORT" >>"$LOGF" 2>&1 </dev/null &
      echo $! >"$PIDF" )
    echo "$PORT" >"$PORTF"
    for _ in $(seq 1 $((WAIT*5))); do
      if python3 - "$PORT" <<'PY' 2>/dev/null
import sys, urllib.request
urllib.request.urlopen("http://127.0.0.1:%s/v1/health" % sys.argv[1], timeout=1).read()
PY
      then echo "started pid $(cat "$PIDF") port $PORT table $TABLE keys $KEYS requests-log $RLOG log $LOGF"; exit 0; fi
      alive || break
      sleep 0.2
    done
    # not healthy in time (or died): KILL what we started before forgetting its pid
    if alive; then kill "$(cat "$PIDF")" 2>/dev/null
      for _ in $(seq 1 25); do alive || break; sleep 0.2; done
      alive && kill -9 "$(cat "$PIDF")" 2>/dev/null; fi
    echo "failed to start within ${WAIT}s; see $LOGF" >&2; rm -f "$PIDF" "$PORTF"; exit 1 ;;
  stop)
    if alive; then kill "$(cat "$PIDF")"; for _ in $(seq 1 25); do alive || break; sleep 0.2; done
      alive && kill -9 "$(cat "$PIDF")"; echo "stopped"; else echo "not running"; fi
    rm -f "$PIDF" "$PORTF" ;;
  status)
    if alive; then echo "running pid $(cat "$PIDF") port $(cat "$PORTF" 2>/dev/null)"
      python3 - "$(cat "$PORTF")" <<'PY' 2>/dev/null || echo "health: unreachable"
import sys, urllib.request
print("health:", urllib.request.urlopen("http://127.0.0.1:%s/v1/health" % sys.argv[1], timeout=2).read().decode())
PY
    else echo "not running"; exit 3; fi ;;
  *) usage ;;
esac
