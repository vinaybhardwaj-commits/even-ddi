"""python3 -m api.serve --table DIR|FILE.ddipack --keys FILE --log FILE --rate R[:BURST]
       [--expect-content-sha256 HEX] --host 127.0.0.1 --port N"""
import argparse
import atexit
import csv
import hashlib
import json
import os
import shutil
import sys
import tempfile

from .core import Service
from .keys import DEFAULT_KEYS, KeyStore
from .ratelimit import RateLimiter, parse_rate
from .reqlog import DEFAULT_LOG, RequestLog
from .server import host_allowed, make_server
from .versions import module_version


def _materialize(pack):
    """Export a .ddipack to a private temp folder (resolver/engine read folders)."""
    d = tempfile.mkdtemp(prefix="ddi-pack-")
    os.chmod(d, 0o700)
    atexit.register(shutil.rmtree, d, True)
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


def load_service(table, expect_sha=None, expect_file_sha=None, no_pin=False):
    import engine
    import resolver
    tdir, info = open_table(table, expect_sha, expect_file_sha, no_pin)
    info["engine_version"] = module_version(engine)
    info["resolver_version"] = module_version(resolver)
    svc = Service(resolver.load(tdir), engine.load(tdir), tdir, info)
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
    ap.add_argument("--no-pin-i-know", action="store_true", help="start WITHOUT a pin (staging only; logged loudly)")
    ap.add_argument("--keys", default=DEFAULT_KEYS)
    ap.add_argument("--log", default=DEFAULT_LOG)
    ap.add_argument("--rate", default="50:100", help="requests/s per key, optionally :burst (default 50:100)")
    ap.add_argument("--auth-fail-rate", default="10:20", help="failed-auth limit per remote address, R[:BURST] (default 10:20)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18100)
    a = ap.parse_args(argv)
    if not host_allowed(a.host):
        print("refusing host %r: loopback only (127.0.0.1/localhost); 0.0.0.0 only with DDI_IN_CONTAINER=1" % a.host, file=sys.stderr)
        return 2
    try:
        rate, burst = parse_rate(a.rate)
        frate, fburst = parse_rate(a.auth_fail_rate)
        keys = KeyStore(a.keys)
        svc = load_service(a.table, a.expect_content_sha256, a.expect_file_sha256, a.no_pin_i_know)
        if not svc.pinned:
            print("WARNING: *** STARTED WITHOUT A TABLE PIN (--no-pin-i-know): staging only, the table content is NOT verified against a reviewed digest ***", file=sys.stderr, flush=True)
    except Exception as e:  # refuse to start; message names the problem, never a key
        print("refusing to start: %s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 2
    srv = make_server(svc, a.host, a.port, keys, RateLimiter(rate, burst), RequestLog(a.log), RateLimiter(frate, fburst))
    print("ddi-api listening on %s:%d table=%s refuted=%s content_sha256=%s" % (
        srv.server_address[0], srv.server_address[1], svc.table_id, svc.refuted, svc.content_sha256), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
