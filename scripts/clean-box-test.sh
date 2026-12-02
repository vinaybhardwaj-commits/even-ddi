#!/usr/bin/env bash
# Clean-box test: clone the repo into a fresh temp dir, copy ONLY a table pack + sidecar next to it, start the service
# through scripts/run.sh under `env -i ... python3 -I` on an ephemeral port, call it, SWAP the table (no code change),
# ROLL BACK, and prove the service touched nothing of the machine it was built on.
#   scripts/clean-box-test.sh --table1 A.ddipack --table2 B.ddipack --pairs FILE.tsv [--repo PATH|URL] [--tests]
#                             [--docker [--docker-base IMAGE]] [--systemd-verify]
# table1/table2 each need their .sha256 sidecar. --pairs is a TSV with a header and columns item_a, item_b (extra columns ignored).
# --repo defaults to the repo this script is in. The temp dir is left in place (path printed); delete it yourself.
# Needs: bash, git, python3 >= 3.10. --docker needs a working `docker` (no sudo); --systemd-verify needs systemd-analyze.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO="$HERE"; T1=""; T2=""; PAIRS=""; RUN_TESTS=0; DOCKER=0; DBASE=""; SDV=0
while [ $# -gt 0 ]; do
  case "$1" in
    --repo) REPO="$2"; shift 2 ;; --table1) T1="$2"; shift 2 ;; --table2) T2="$2"; shift 2 ;;
    --pairs) PAIRS="$2"; shift 2 ;; --tests) RUN_TESTS=1; shift ;; --docker) DOCKER=1; shift ;;
    --docker-base) DBASE="$2"; shift 2 ;; --systemd-verify) SDV=1; shift ;;
    *) echo "unknown arg $1" >&2; exit 2 ;;
  esac
done
[ -f "$T1" ] && [ -f "$T1.sha256" ] && [ -f "$T2" ] && [ -f "$T2.sha256" ] && [ -f "$PAIRS" ] || { echo "need --table1/--table2 (each with .sha256) and --pairs" >&2; exit 2; }
BOXENV=(env -i "HOME=__TMP__" "PATH=/usr/bin:/bin")
FAILS=0; ok() { echo "PASS  $*"; }; bad() { echo "FAIL  $*"; FAILS=$((FAILS+1)); }
TMP="$(mktemp -d)"; BOXENV[1]="HOME=$TMP"; echo "== box: $TMP"
SERVER_PID=""; stop_server() { [ -n "$SERVER_PID" ] && kill "$SERVER_PID" 2>/dev/null && { for _ in $(seq 1 50); do kill -0 "$SERVER_PID" 2>/dev/null || break; sleep 0.1; done; }; SERVER_PID=""; }
trap stop_server EXIT

echo "== 1. clone the repo into the box"
git clone --quiet "$REPO" "$TMP/ddi-checker" || { echo "clone failed"; exit 1; }
CL="$TMP/ddi-checker"; HEAD_BEFORE="$(git -C "$CL" rev-parse HEAD)"
echo "clone HEAD $HEAD_BEFORE, tracked files: $(git -C "$CL" ls-files | wc -l)"
[ ! -e "$CL/data" ] && ok "no data/ in the clone (no symlink, no folder)" || bad "data/ present in the clone"
mkdir "$TMP/tables" "$TMP/state"; chmod 700 "$TMP/state"
cp "$T1" "$T1.sha256" "$TMP/tables/"; B1="$TMP/tables/$(basename "$T1")"
cp "$T2" "$T2.sha256" "$TMP/tables/"; B2="$TMP/tables/$(basename "$T2")"
echo "box tables: $(ls "$TMP/tables" | tr '\n' ' ')"

echo "== 2. throwaway key (written to a 0600 file, never printed)"
"${BOXENV[@]}" python3 -I -c '
import sys, os
sys.path.insert(0, sys.argv[1])
from api.keys import add_key
kid, key = add_key(sys.argv[2], "clean-box-test")
fd = os.open(sys.argv[3], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
os.write(fd, key.encode()); os.close(fd)
print("key_id", kid)' "$CL" "$TMP/keys.json" "$TMP/client.key" || exit 1
chmod 600 "$TMP/keys.json"

cat >"$TMP/client.py" <<'PY'
import json, sys, urllib.request, urllib.error
port, keyfile, mode = sys.argv[1], sys.argv[2], sys.argv[3]
base = "http://127.0.0.1:%s" % port
def call(path, body=None, key=True):
    h = {"Content-Type": "application/json"}
    if key:
        h["Authorization"] = "Bearer " + open(keyfile).read().strip()
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), headers=h)
    try:
        r = urllib.request.urlopen(req, timeout=30); return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")
if mode == "health":
    s, d = call("/v1/health", key=False); print(json.dumps({k: d.get(k) for k in ("status", "table_id", "table_version", "refuted", "pairs", "signed", "engine_version")}, sort_keys=True)); sys.exit(0 if s == 200 else 1)
if mode == "version":
    s, d = call("/v1/version", key=False); print(json.dumps({k: d.get(k) for k in ("service_version", "api_version", "engine_version", "resolver_version", "table_version", "content_sha256", "pack_format")}, sort_keys=True)); sys.exit(0 if s == 200 else 1)
if mode == "check":
    tsv, n = sys.argv[4], int(sys.argv[5])
    rows = [l.rstrip("\n").split("\t") for l in open(tsv, encoding="utf-8")]
    h = rows[0]; ia, ib = h.index("item_a"), h.index("item_b"); rows = rows[1:1 + n]
    tot = {"pairs": 0, "alerts": 0, "unresolved": 0, "http_ok": 0}; grades = {}; ids = set(); tv = set(); ev = set()
    for r in rows:
        s, d = call("/v1/check", {"items": [{"line_id": "a", "text": r[ia]}, {"line_id": "b", "text": r[ib]}], "client_ref": "clean-box"})
        tot["pairs"] += 1; tot["http_ok"] += (s == 200)
        tot["alerts"] += len(d.get("alerts", [])); tot["unresolved"] += len(d.get("unresolved", []))
        for a in d.get("alerts", []):
            grades[a["grade"]] = grades.get(a["grade"], 0) + 1
        tv.add(d.get("table_version")); ev.add(d.get("engine_version"))
    print(json.dumps({"tot": tot, "alerts_by_grade": grades, "table_version": sorted(tv), "engine_version": sorted(ev)}, sort_keys=True))
    sys.exit(0 if tot["http_ok"] == tot["pairs"] else 1)
PY

PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')"
start_box() {  # $1 = pack ; logs append to $TMP/server.log
  "${BOXENV[@]}" "$CL/scripts/run.sh" --table "$1" --keys "$TMP/keys.json" --port "$PORT" --log "$TMP/requests.log" >>"$TMP/server.log" 2>&1 &
  SERVER_PID=$!
  for _ in $(seq 1 300); do
    python3 "$TMP/client.py" "$PORT" "$TMP/client.key" health >/dev/null 2>&1 && return 0
    kill -0 "$SERVER_PID" 2>/dev/null || return 1
    sleep 0.2
  done; return 1
}
tv() { python3 "$TMP/client.py" "$PORT" "$TMP/client.key" version | python3 -c 'import json,sys; print(json.load(sys.stdin)["table_version"])'; }

echo "== 3. start with table 1 through scripts/run.sh (env -i, python3 -I), port $PORT"
if start_box "$B1"; then ok "service up on 127.0.0.1:$PORT"; else bad "service did not start"; tail -5 "$TMP/server.log"; exit 1; fi
head -1 "$TMP/server.log" | sed -E 's/(content_sha256=)([0-9a-f]{12})[0-9a-f]+/\1\2.../'
echo "-- GET /v1/health";  python3 "$TMP/client.py" "$PORT" "$TMP/client.key" health || bad health
echo "-- GET /v1/version"; python3 "$TMP/client.py" "$PORT" "$TMP/client.key" version || bad version
echo "-- POST /v1/check, first 10 pairs of $(basename "$PAIRS")"
python3 "$TMP/client.py" "$PORT" "$TMP/client.key" check "$PAIRS" 10 || bad check
TV1="$(tv)"; echo "table_version 1 = $TV1"

echo "== 4. TABLE SWAP (stop, start with table 2, same code)"
stop_server
start_box "$B2" && ok "restarted on table 2" || { bad "table 2 did not start"; tail -3 "$TMP/server.log"; }
TV2="$(tv)"; echo "table_version 2 = $TV2"
[ -n "$TV2" ] && [ "$TV1" != "$TV2" ] && ok "table_version changed: $TV1 -> $TV2" || bad "table_version did not change"
python3 "$TMP/client.py" "$PORT" "$TMP/client.key" check "$PAIRS" 10 || bad "check after swap"
[ "$(git -C "$CL" rev-parse HEAD)" = "$HEAD_BEFORE" ] && [ -z "$(git -C "$CL" status --porcelain)" ] && ok "code unchanged by the swap (HEAD $HEAD_BEFORE, clean tree)" || bad "code changed"

echo "== 5. ROLLBACK to table 1"
stop_server
start_box "$B1" && ok "restarted on table 1" || bad "rollback start failed"
TV3="$(tv)"; echo "table_version 3 = $TV3"
[ "$TV3" = "$TV1" ] && ok "rolled back: $TV3" || bad "rollback did not restore $TV1"
python3 "$TMP/client.py" "$PORT" "$TMP/client.key" check "$PAIRS" 10 || bad "check after rollback"
stop_server

echo "== 6. refusal checks (run.sh must refuse, exit 2, to start)"
cp "$B1" "$TMP/tables/bad.ddipack"; cp "$B1.sha256" "$TMP/tables/bad.ddipack.sha256"
printf 'x' >>"$TMP/tables/bad.ddipack"
"${BOXENV[@]}" "$CL/scripts/run.sh" --table "$TMP/tables/bad.ddipack" --keys "$TMP/keys.json" --port "$PORT" 2>"$TMP/refuse1.txt"; rc=$?
[ $rc -eq 2 ] && ok "file bytes changed: refused (exit 2): $(head -c 150 "$TMP/refuse1.txt" | sed -E 's/[0-9a-f]{64}/<sha>/g')" || bad "tampered pack was not refused (rc=$rc)"
cp "$B1" "$TMP/tables/ok2.ddipack"; printf 'file_sha256 %s\ncontent_sha256 %064d\n' "$(sed -n 's/^file_sha256 //p' "$B1.sha256")" 0 >"$TMP/tables/ok2.ddipack.sha256"
"${BOXENV[@]}" "$CL/scripts/run.sh" --table "$TMP/tables/ok2.ddipack" --keys "$TMP/keys.json" --port "$PORT" 2>"$TMP/refuse2.txt"; rc=$?
[ $rc -eq 2 ] && ok "sidecar content_sha256 wrong: refused (exit 2): $(head -c 150 "$TMP/refuse2.txt" | sed -E 's/[0-9a-f]{64}/<sha>/g')" || bad "wrong content sha was not refused (rc=$rc)"
"${BOXENV[@]}" "$CL/scripts/run.sh" --table "$B1" --keys "$TMP/keys.json" --host 0.0.0.0 --port "$PORT" 2>"$TMP/refuse3.txt"; rc=$?
[ $rc -eq 2 ] && ok "--host 0.0.0.0 without DDI_IN_CONTAINER=1: refused (exit 2): $(head -c 120 "$TMP/refuse3.txt")" || bad "0.0.0.0 not refused (rc=$rc)"

echo "== 7. no trace of the build machine"
BUILD_HOME="$HOME"
n1=$(grep -c "$BUILD_HOME" "$TMP/server.log" "$TMP/requests.log" 2>/dev/null | awk -F: '{s+=$2} END{print s+0}')
[ "$n1" -eq 0 ] && ok "grep '$BUILD_HOME' in server.log + requests.log: 0 hits ($(wc -l <"$TMP/server.log") + $(wc -l <"$TMP/requests.log") lines)" || bad "$n1 hits of $BUILD_HOME in the logs"
n2=$( (cd "$CL" && git grep -nI -e "$BUILD_HOME" -- resolver engine api ddipack scripts deploy README.md pyproject.toml) 2>/dev/null | wc -l)
[ "$n2" -eq 0 ] && ok "git grep '$BUILD_HOME' in the shipped code/deploy files: 0 hits" || bad "$n2 hits of $BUILD_HOME in shipped code"

if [ $RUN_TESTS -eq 1 ]; then
  echo "== 8. repo unit tests inside the box (env -i, no data/)"
  ( cd "$CL" && "${BOXENV[@]}" python3 -I -m unittest discover -s tests -t . >"$TMP/unittest.txt" 2>&1; echo "unittest exit code $?" >>"$TMP/unittest.txt" )
  grep -E "^(Ran|OK|FAILED|FAIL:|ERROR:|unittest exit code)" "$TMP/unittest.txt" | head -20   # full output: $TMP/unittest.txt
fi

if [ $SDV -eq 1 ]; then
  echo "== 9. systemd unit: systemd-analyze verify on a temp copy with the box paths (nothing installed)"
  if command -v systemd-analyze >/dev/null 2>&1; then
    sed -e "s#/opt/ddi-checker#$CL#g" -e "s#/srv/ddi/table.ddipack#$B1#g" -e "s#/etc/ddi-checker/keys.json#$TMP/keys.json#g" "$CL/deploy/ddi-checker.service" >"$TMP/ddi-checker.service"
    systemd-analyze verify "$TMP/ddi-checker.service" 2>&1 | head -10; echo "(verify rc ${PIPESTATUS[0]})"
  else echo "systemd-analyze not available: skipped"; fi
fi

if [ $DOCKER -eq 1 ]; then
  echo "== 10. docker"
  if docker info >/dev/null 2>&1; then
    BA=(); [ -z "$DBASE" ] || BA=(--build-arg "BASE=$DBASE")
    IMG="ddi-checker:clean-box-$$"
    docker build -q -f "$CL/deploy/Dockerfile" "${BA[@]}" --build-arg "DDI_VERSION=$HEAD_BEFORE" -t "$IMG" "$CL" >"$TMP/docker-build.txt" 2>&1 && ok "docker build ($IMG${DBASE:+ on base $DBASE})" || { bad "docker build failed"; tail -5 "$TMP/docker-build.txt"; }
    if docker image inspect "$IMG" >/dev/null 2>&1; then
      DP="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')"
      CID="$(docker run -d --rm --user "$(id -u):$(id -g)" -p "127.0.0.1:$DP:18100" \
        -v "$B1:/srv/ddi/table.ddipack:ro" -v "$B1.sha256:/srv/ddi/table.ddipack.sha256:ro" -v "$TMP/keys.json:/srv/ddi/keys.json:ro" "$IMG")"
      up=0; for _ in $(seq 1 300); do python3 "$TMP/client.py" "$DP" "$TMP/client.key" health >/dev/null 2>&1 && { up=1; break; }; sleep 0.2; done
      if [ $up -eq 1 ]; then ok "container serving on 127.0.0.1:$DP (binds 0.0.0.0 inside)"
        python3 "$TMP/client.py" "$DP" "$TMP/client.key" health; python3 "$TMP/client.py" "$DP" "$TMP/client.key" version
        python3 "$TMP/client.py" "$DP" "$TMP/client.key" check "$PAIRS" 10 || bad "container check"
      else bad "container did not come up"; docker logs "$CID" 2>&1 | tail -5; fi
      docker stop "$CID" >/dev/null 2>&1
    fi
  else echo "docker not usable without sudo: skipped"; fi
fi
echo "== done: $FAILS failure(s); box left at $TMP"
[ $FAILS -eq 0 ]
