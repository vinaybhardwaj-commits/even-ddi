"""python3 -m api.serve --table DIR|FILE.ddipack --keys FILE --log FILE --rate R[:BURST]
       [--expect-content-sha256 HEX] [--v4-data FILE.ddipack --v4-expect-content-sha256 HEX] --host 127.0.0.1 --port N
Environment: DDI_V4_PACK / DDI_V4_CONTENT_SHA256 = --v4-data / --v4-expect-content-sha256.
  [--v5-data FILE.ddipack --v5-expect-content-sha256 HEX]; DDI_V5_PACK / DDI_V5_CONTENT_SHA256;
  [--v6-data FILE.ddipack --v6-expect-content-sha256 HEX]; DDI_V6_PACK / DDI_V6_CONTENT_SHA256.
Environment: DDI_UNRECOGNISED_LOG=FILE turns on the unrecognised-name log (off when unset or empty)."""
import argparse
import atexit
import csv
import errno
import glob
import hashlib
import json
import os
import shutil
import signal
import sys
import tempfile
import threading
import time

from .core import Service
from .keys import DEFAULT_KEYS, KeyStore
from .ratelimit import RateLimiter, parse_rate
from .reqlog import DEFAULT_LOG, RequestLog
from .server import host_allowed, make_server
from .unrecognised import ENV_LOG, UnrecognisedLog
from .versions import module_version


_TEMP_DIRS = []


def _cleanup():
    """Remove the ddi-pack-* temp folders. Idempotent; atexit does not run on SIGTERM, so main() calls it."""
    while _TEMP_DIRS:
        shutil.rmtree(_TEMP_DIRS.pop(), True)


class Terminate(BaseException):
    """Raised by the SIGTERM/SIGINT handler so the normal finally blocks run."""


_SERVER = []   # the running server, once it exists


def _on_signal(signum, frame):
    """SIGTERM/SIGINT. Once the server runs this only sets a flag and asks it to stop from a helper thread: nothing
    is raised into serve_forever, so a connection that was accepted is always answered. Before that (the table is
    still loading) there is nothing to drain and the signal aborts the start."""
    if not _SERVER:
        raise Terminate(signum)
    srv = _SERVER[0]
    srv.begin_drain()
    threading.Thread(target=srv.shutdown, daemon=True).start()


DRAIN_SECONDS = 10.0   # SIGTERM: requests in flight get this long to finish
PID_FILE = "owner.pid"
_PREFIX = "ddi-pack-"


def _proc_start(pid):
    """Process start time (clock ticks since boot, /proc/PID/stat field 22), or None where unavailable."""
    try:
        with open("/proc/%d/stat" % pid, encoding="ascii", errors="replace") as f:
            return f.read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def _write_owner(d):
    st = _proc_start(os.getpid())
    with open(os.path.join(d, PID_FILE), "w", encoding="ascii") as f:
        f.write("%d %s\n" % (os.getpid(), st or "-"))


def _owner_alive(d):
    """True / False from the pid file; None when there is no readable pid file."""
    try:
        with open(os.path.join(d, PID_FILE), encoding="ascii") as f:
            parts = f.read().split()
        pid = int(parts[0])
    except (OSError, ValueError, IndexError):
        return None
    if pid <= 0:
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by someone else
    except OSError:
        return True
    cur = _proc_start(pid)
    return not (len(parts) > 1 and parts[1] != "-" and cur is not None and cur != parts[1])  # pid reused


def reap_stale_temp_dirs(tmp=None):
    """Remove ddi-pack-* folders in the temp dir whose owning process is gone (kill -9 leaves them).
    Never touches a folder whose owner is alive or unknown (no readable owner.pid), nor one of this process. Returns the removed paths."""
    removed = []
    base = tmp or tempfile.gettempdir()
    for d in glob.glob(os.path.join(glob.escape(base), _PREFIX + "*")):
        try:
            if os.path.islink(d) or not os.path.isdir(d) or d in _TEMP_DIRS:
                continue
            if os.stat(d).st_uid != os.getuid():
                continue
            alive = _owner_alive(d)
            if alive is None or alive:
                continue  # no readable owner.pid (older leftover, or being created): manual cleanup only
            shutil.rmtree(d, True)
            removed.append(d)
        except OSError:
            continue
    return removed


def _materialize(pack):
    """Export a .ddipack to a private temp folder (resolver/engine read folders)."""
    d = tempfile.mkdtemp(prefix=_PREFIX)
    os.chmod(d, 0o700)
    _TEMP_DIRS.append(d)
    _write_owner(d)
    atexit.register(_cleanup)
    for name in pack.names():
        cols = pack.columns(name)
        with open(os.path.join(d, name), "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(cols)
            for r in pack.rows(name):
                w.writerow([r[c] for c in cols])
    with open(os.path.join(d, "RELEASE.json"), "w", encoding="utf-8", newline="") as f:
        f.write(pack.release_text)
    return d


class NoPin(Exception):
    pass


def open_table(path, expect_sha=None, expect_file_sha=None, no_pin=False):
    """-> (table_dir, info). Refuses (raises) on any mismatch.
    Pins: expect_sha (content digest; env DDI_TABLE_CONTENT_SHA256) and expect_file_sha (sha256 of the
    .ddipack file bytes; env DDI_TABLE_FILE_SHA256). With NO pin the table is refused unless no_pin=True
    (staging only). Verification: pack = sidecar file sha + (if any pin given) a FULL recompute of the
    content digest from the rows, so a forged pack with a rewritten sidecar cannot pass; folder = every
    file against RELEASE.json and the recomputed content digest."""
    import ddipack
    from ddipack.canon import content_digests
    expect_sha = (expect_sha or os.environ.get("DDI_TABLE_CONTENT_SHA256") or "").strip().lower() or None
    expect_file_sha = (expect_file_sha or os.environ.get("DDI_TABLE_FILE_SHA256") or "").strip().lower() or None
    pinned = bool(expect_sha or expect_file_sha)
    if not pinned and not no_pin:
        raise NoPin("no pin: give --expect-content-sha256 (and/or --expect-file-sha256), "
                    "or --no-pin-i-know for staging only")
    src = ddipack.source(path, verify=False)
    try:
        if isinstance(src, ddipack.Pack):
            fsha = ddipack.sha256_file(src.path)
            if expect_file_sha and fsha != expect_file_sha:
                raise ddipack.VerifyError("file sha256 %s is not the expected %s" % (fsha, expect_file_sha))
            src.verify(full=pinned, expected_content_sha256=expect_sha)
            content, table_sha = src.content_sha256, fsha
            tdir, fmt = _materialize(src), ddipack.PACK_FORMAT
        else:
            if expect_file_sha:
                raise ddipack.VerifyError("--expect-file-sha256 applies to a .ddipack file, not a folder")
            src.verify()
            content = content_digests(src)[0]
            if expect_sha and content != expect_sha:
                raise ddipack.VerifyError("content_sha256 %s is not the expected %s" % (content, expect_sha))
            table_sha = hashlib.sha256(src.release_text.encode("utf-8")).hexdigest()
            tdir, fmt = src.path, None
    finally:
        src.close()
    return tdir, {"content_sha256": content, "table_sha256": table_sha, "pack_format": fmt, "pinned": pinned}


def open_v4(path=None, expect_sha=None, no_pin=False):
    """-> the data of the V4 data pack, or None when no pack is named. Refuses (raises) as for the table: any
    mismatch, a pack without a pin unless no_pin, and a pin with no pack."""
    from ddipack import v4data
    path = path or os.environ.get("DDI_V4_PACK") or None
    expect_sha = (expect_sha or os.environ.get("DDI_V4_CONTENT_SHA256") or "").strip().lower() or None
    if not path:
        if expect_sha:
            raise ValueError("a V4 data pin is given but no V4 data pack: give --v4-data (or DDI_V4_PACK)")
        return None
    if not expect_sha and not no_pin:
        raise NoPin("no pin for the V4 data pack: give --v4-expect-content-sha256, "
                    "or --no-pin-i-know for staging only")
    return v4data.load(path, expect_sha)


def open_v5(path=None, expect_sha=None, no_pin=False):
    """-> the data of the V5 data pack, or None when no pack is named. Same refusals as for the V4 data pack."""
    from ddipack import v5data
    path = path or os.environ.get("DDI_V5_PACK") or None
    expect_sha = (expect_sha or os.environ.get("DDI_V5_CONTENT_SHA256") or "").strip().lower() or None
    if not path:
        if expect_sha:
            raise ValueError("a V5 data pin is given but no V5 data pack: give --v5-data (or DDI_V5_PACK)")
        return None
    if not expect_sha and not no_pin:
        raise NoPin("no pin for the V5 data pack: give --v5-expect-content-sha256, "
                    "or --no-pin-i-know for staging only")
    return v5data.load(path, expect_sha)


def open_v6(path=None, expect_sha=None, no_pin=False):
    """-> the data of the V6 data pack, or None when no pack is named. Same refusals as for the V5 data pack."""
    from ddipack import v6data
    path = path or os.environ.get("DDI_V6_PACK") or None
    expect_sha = (expect_sha or os.environ.get("DDI_V6_CONTENT_SHA256") or "").strip().lower() or None
    if not path:
        if expect_sha:
            raise ValueError("a V6 data pin is given but no V6 data pack: give --v6-data (or DDI_V6_PACK)")
        return None
    if not expect_sha and not no_pin:
        raise NoPin("no pin for the V6 data pack: give --v6-expect-content-sha256, "
                    "or --no-pin-i-know for staging only")
    return v6data.load(path, expect_sha)


def open_dr(path=None, expect_sha=None, no_pin=False):
    """-> the open Data Requisite pack (ddipack.drdata.DrPack, read-only), or None when no pack is named. Same refusals as the V6 pack."""
    from ddipack import drdata
    path = path or os.environ.get("DDI_DR_PACK") or None
    expect_sha = (expect_sha or os.environ.get("DDI_DR_CONTENT_SHA256") or "").strip().lower() or None
    if not path:
        if expect_sha:
            raise ValueError("a DR data pin is given but no DR pack: give --dr-data (or DDI_DR_PACK)")
        return None
    if not expect_sha and not no_pin:
        raise NoPin("no pin for the DR pack: give --dr-expect-content-sha256, "
                    "or --no-pin-i-know for staging only")
    return drdata.load(path, expect_sha)


def open_dr_overlay(path=None, expect_sha=None, no_pin=False):
    """-> the data of the DR overlay pack, or None when no pack is named (then answers are exactly as without it).
    Same refusals as for the V6 data pack. Env: DDI_DR_OVERLAY, DDI_DR_OVERLAY_CONTENT_SHA256."""
    from ddipack import droverlay
    path = path or os.environ.get("DDI_DR_OVERLAY") or None
    expect_sha = (expect_sha or os.environ.get("DDI_DR_OVERLAY_CONTENT_SHA256") or "").strip().lower() or None
    if not path:
        if expect_sha:
            raise ValueError("a DR overlay pin is given but no DR overlay pack: give --dr-overlay (or DDI_DR_OVERLAY)")
        return None
    if not expect_sha and not no_pin:
        raise NoPin("no pin for the DR overlay pack: give --dr-overlay-expect-content-sha256, "
                    "or --no-pin-i-know for staging only")
    return droverlay.load(path, expect_sha)


def load_service(table, expect_sha=None, expect_file_sha=None, no_pin=False, v4_path=None, v4_expect_sha=None,
                 v5_path=None, v5_expect_sha=None, v6_path=None, v6_expect_sha=None, dr_path=None, dr_expect_sha=None,
                 overlay_path=None, overlay_expect_sha=None, client_cat_path=None, client_cat_expect_sha=None):
    import engine
    import resolver
    tdir, info = open_table(table, expect_sha, expect_file_sha, no_pin)
    v4 = open_v4(v4_path, v4_expect_sha, no_pin)
    v5 = open_v5(v5_path, v5_expect_sha, no_pin)
    v6 = open_v6(v6_path, v6_expect_sha, no_pin)
    dr = open_dr(dr_path, dr_expect_sha, no_pin)
    ov = open_dr_overlay(overlay_path, overlay_expect_sha, no_pin)
    from . import pulse702  # 7.0.2: optional client catalogue (env DDI_CLIENT_CATALOGUE + DDI_CLIENT_CATALOGUE_SHA256); refuses like a pack
    ccat = pulse702.ClientCatalogue.open(client_cat_path, client_cat_expect_sha, no_pin)
    info["engine_version"] = module_version(engine)
    info["resolver_version"] = module_version(resolver)
    eng = engine.load(tdir)
    if ov is not None:  # optional DR overlay (V7 ddi): engine/dr_overlay.py, documented in HOOKS.md
        from engine import dr_overlay
        dr_overlay.apply(eng, ov, info.get("content_sha256"))
    svc = Service(resolver.load(tdir), eng, tdir, info, v4_data=v4, v5_data=v5, v6_data=v6, dr_pack=dr, overlay_data=ov, client_cat=ccat)
    warm_up(svc)
    return svc


def warm_up(svc):
    """Throw-away requests so lazy indexes (fuzzy, token) are built before the first real call."""
    body = json.dumps({"items": [{"text": "paracetamol"}, {"text": "warfarin 5 mg tab"},
                                 {"text": "zzqxv"}, {"text": "Dolo 650"}]}).encode()
    for _ in range(3):
        svc.check(body)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m api.serve")
    ap.add_argument("--table", required=True, help="table folder, .ddipack file or STAGING pointer file")
    ap.add_argument("--expect-content-sha256", default=None)
    ap.add_argument("--expect-file-sha256", default=None, help="pin the .ddipack file bytes")
    ap.add_argument("--v4-data", default=None, help="V4 data pack (.ddipack with its .sha256 sidecar)")
    ap.add_argument("--v4-expect-content-sha256", default=None, help="pin the content of the V4 data pack")
    ap.add_argument("--v5-data", default=None, help="V5 data pack (.ddipack with its .sha256 sidecar)")
    ap.add_argument("--v5-expect-content-sha256", default=None, help="pin the content of the V5 data pack")
    ap.add_argument("--v6-data", default=None, help="V6 data pack (.ddipack with its .sha256 sidecar)")
    ap.add_argument("--v6-expect-content-sha256", default=None, help="pin the content of the V6 data pack")
    ap.add_argument("--dr-data", default=None, help="optional Data Requisite pack (monograph and search endpoints; env DDI_DR_PACK)")
    ap.add_argument("--dr-expect-content-sha256", default=None, help="pin the content of the DR pack (env DDI_DR_CONTENT_SHA256)")
    ap.add_argument("--dr-overlay", default=None, help="Data Requisite overlay pack (.ddipack with its .sha256 sidecar); optional (env DDI_DR_OVERLAY)")
    ap.add_argument("--dr-overlay-expect-content-sha256", default=None, help="pin the content of the DR overlay pack (env DDI_DR_OVERLAY_CONTENT_SHA256)")
    ap.add_argument("--client-catalogue", default=None, help="client catalogue map (TSV; optional; env DDI_CLIENT_CATALOGUE)")
    ap.add_argument("--client-catalogue-expect-sha256", default=None, help="pin the sha256 of the client catalogue file (env DDI_CLIENT_CATALOGUE_SHA256)")
    ap.add_argument("--no-pin-i-know", action="store_true", help="start WITHOUT a pin (staging only; logged loudly)")
    ap.add_argument("--keys", default=DEFAULT_KEYS)
    ap.add_argument("--log", default=DEFAULT_LOG)
    ap.add_argument("--rate", default="50:100", help="requests/s per key, optionally :burst (default 50:100)")
    ap.add_argument("--auth-fail-rate", default="10:20", help="failed-auth limit per remote address, R[:BURST] (default 10:20)")
    ap.add_argument("--read-timeout", type=float, default=10.0, help="socket read timeout in seconds (default 10)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18100)
    a = ap.parse_args(argv)
    if not host_allowed(a.host):
        print("refusing host %r: loopback only (127.0.0.1/localhost); 0.0.0.0 only with DDI_IN_CONTAINER=1" % a.host, file=sys.stderr)
        return 2
    old = {}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGINT):
            old[sig] = signal.signal(sig, _on_signal)
    srv = unrecognised = None
    try:
        reap_stale_temp_dirs()
        try:
            rate, burst = parse_rate(a.rate)
            frate, fburst = parse_rate(a.auth_fail_rate)
            keys = KeyStore(a.keys)
            svc = load_service(a.table, a.expect_content_sha256, a.expect_file_sha256, a.no_pin_i_know,
                               a.v4_data, a.v4_expect_content_sha256, a.v5_data,
                               a.v5_expect_content_sha256, a.v6_data, a.v6_expect_content_sha256,
                               a.dr_data, a.dr_expect_content_sha256, a.dr_overlay, a.dr_overlay_expect_content_sha256,
                               a.client_catalogue, a.client_catalogue_expect_sha256)
            if not svc.pinned:
                print("WARNING: *** STARTED WITHOUT A TABLE PIN (--no-pin-i-know): staging only, the table content is NOT verified against a reviewed digest ***", file=sys.stderr, flush=True)
        except Exception as e:  # refuse to start; message names the problem, never a key
            print("refusing to start: %s: %s" % (type(e).__name__, e), file=sys.stderr)
            return 2
        path = os.environ.get(ENV_LOG)
        if path:
            try:
                if os.path.realpath(path) in (os.path.realpath(a.log), os.path.realpath(a.keys)):
                    raise ValueError("the file is also the request log or the keys file")
                unrecognised = UnrecognisedLog(path)
            except (OSError, ValueError) as e:  # the operator asked for the log: refuse rather than run without it
                print("refusing to start: %s: %s: %s" % (ENV_LOG, type(e).__name__, e), file=sys.stderr)
                return 2
        try:
            srv = make_server(svc, a.host, a.port, keys, RateLimiter(rate, burst), RequestLog(a.log), RateLimiter(frate, fburst), a.read_timeout, unrecognised=unrecognised)
        except OSError as e:
            if e.errno == errno.EADDRINUSE:
                print("port %d is in use" % a.port, file=sys.stderr)
                return 3
            print("cannot listen on port %d: %s" % (a.port, e.strerror or "error"), file=sys.stderr)
            return 3
        print("ddi-api listening on %s:%d table=%s refuted=%s content_sha256=%s" % (
            srv.server_address[0], srv.server_address[1], svc.table_id, svc.refuted, svc.content_sha256), flush=True)
        _SERVER.append(srv)
        try:
            srv.serve_forever(poll_interval=0.1)
        except (KeyboardInterrupt, Terminate):
            pass
        # drain: stop accepting, let requests in flight finish (at most DRAIN_SECONDS), then clean up and exit 0
        for sig in old:
            signal.signal(sig, signal.SIG_IGN)
        left = srv.drain(DRAIN_SECONDS)
        if left:
            print("shutdown: %d request(s) still running after %.0f s were cut" % (left, DRAIN_SECONDS), file=sys.stderr, flush=True)
        return 0
    except Terminate:
        return 0
    finally:
        for sig in old:  # a second signal during cleanup must not abort it
            signal.signal(sig, signal.SIG_IGN)
        if srv is not None:
            if _SERVER and _SERVER[0] is srv:
                _SERVER.clear()
            srv.server_close()
        if unrecognised is not None:
            unrecognised.close()
        _cleanup()
        for sig, h in old.items():
            signal.signal(sig, h)


if __name__ == "__main__":
    sys.exit(main())
