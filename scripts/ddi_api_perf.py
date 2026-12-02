#!/usr/bin/env python3
"""HTTP timing for POST /v1/check on a REPRESENTATIVE workload (scripts/ddi_api_workload.py: brands, codes,
fuzzy, unresolved, 1-14 items), auth ON, request log ON, open-loop with SCHEDULED send times.

Open loop: request k of a client is scheduled at t0 + k*interval and its latency is measured from that
scheduled time to the end of the response, so a slow response makes the following requests count their
queueing delay (no coordinated omission). Clients are separate processes (they do not share the server's GIL).
  --fake     fixture table + interface-exact fakes (labelled FAKE)
  --table X  real resolver+engine on a table folder / .ddipack / pointer (labelled REAL, unpinned staging load)
Capacity is stated ONLY from this run: the highest rate whose p99 stays under 25 ms."""
import argparse, http.client, json, os, shutil, statistics, sys, tempfile, threading, time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from api.keys import KeyStore, add_key
from api.ratelimit import RateLimiter
from api.reqlog import RequestLog
from api.server import make_server
from ddi_api_workload import workload

RATES = (50, 100, 150, 200, 250, 300)
CLIENTS = 8
TARGET_MS = 25.0


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100.0 * (len(xs) - 1))))]


def _client(port, key, sched, bodies, q):
    """sched: list of offsets (s) from t0; bodies: parallel list of JSON strings. Open loop."""
    hdr = {"Authorization": "Bearer " + key}
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    for b in bodies[:20]:  # warm this connection (not counted)
        conn.request("POST", "/v1/check", body=b, headers=hdr); conn.getresponse().read()
    t0 = time.perf_counter() + 0.2
    lat, inproc, errs = [], [], []
    for off, b in zip(sched, bodies):
        due = t0 + off
        w = due - time.perf_counter()
        if w > 0:
            time.sleep(w)
        conn.request("POST", "/v1/check", body=b, headers=hdr)
        r = conn.getresponse(); d = r.read()
        done = time.perf_counter()
        lat.append((done - due) * 1000.0)  # from the SCHEDULED time
        if r.status != 200:
            errs.append(r.status); continue
        inproc.append(json.loads(d)["timing_ms"])
    conn.close()
    q.put((lat, inproc, errs, time.perf_counter() - t0))


def run(port, key, bodies, rate, n):
    import multiprocessing as mp
    ctx = mp.get_context("fork")
    q = ctx.Queue()
    ps = []
    for c in range(CLIENTS):
        idx = list(range(c, n, CLIENTS))
        sched = [i / float(rate) for i in idx]  # request i is due at i/rate: aggregate rate = `rate`
        ps.append(ctx.Process(target=_client, args=(port, key, sched, [bodies[i % len(bodies)] for i in idx], q)))
    for p in ps: p.start()
    got = [q.get() for _ in ps]
    for p in ps: p.join()
    lat = [x for g in got for x in g[0]]; inproc = [x for g in got for x in g[1]]
    errs = [e for g in got for e in g[2]]
    assert not errs, errs[:5]
    wall = max(g[3] for g in got)
    return lat, inproc, len(lat) / wall


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--fake", action="store_true")
    g.add_argument("--table")
    ap.add_argument("--seed", type=int, default=20261202)
    ap.add_argument("--n-rx", type=int, default=200, help="distinct prescriptions in the workload")
    ap.add_argument("--seconds", type=float, default=8.0)
    ap.add_argument("--out")
    a = ap.parse_args()
    if a.fake:
        from api.core import Service
        from tests.test_api_support import FIXTURE, FakeEngine, FakeResolver
        svc, label, wdir = Service(FakeResolver(), FakeEngine(), FIXTURE), "FAKE resolver+engine on fixture table (HTTP layer only)", FIXTURE
    else:
        from api.serve import load_service
        t0 = time.perf_counter()
        svc = load_service(a.table, no_pin=True)
        label = "REAL resolver+engine, table %s (start incl. warm-up %.0f ms), engine %s, resolver %s" % (
            svc.table_id, (time.perf_counter() - t0) * 1000, svc.engine_version, svc.resolver_version)
        wdir = a.table
    wl = workload(wdir, a.n_rx, a.seed)
    bodies = [json.dumps(b) for b in wl]
    nitems = sum(len(b["items"]) for b in wl) / float(len(wl))
    tmp = tempfile.mkdtemp(prefix="ddi-perf-")
    res = []
    try:
        kf = os.path.join(tmp, "keys.json")
        add_key(kf, "perf")
        kid, key = add_key(kf, "perf2")
        srv = make_server(svc, "127.0.0.1", 0, KeyStore(kf), RateLimiter(1e6, 1e6), RequestLog(os.path.join(tmp, "requests.log")))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        # service time: one client, one request in flight (closed loop is right for service time only)
        import http.client as hc
        c = hc.HTTPConnection("127.0.0.1", port, timeout=60)
        for b in bodies:
            c.request("POST", "/v1/check", body=b, headers={"Authorization": "Bearer " + key}); c.getresponse().read()
        st = []
        for b in bodies * 3:
            t = time.perf_counter()
            c.request("POST", "/v1/check", body=b, headers={"Authorization": "Bearer " + key}); c.getresponse().read()
            st.append((time.perf_counter() - t) * 1000)
        c.close()
        for rate in RATES:
            n = max(400, int(rate * a.seconds))
            worst = None
            for rep in range(2):  # two runs per rate, the worse p99 is reported (shared, noisy box)
                lat, inproc, ach = run(port, key, bodies, rate, n)
                row = (rate, ach, statistics.median(lat), pct(lat, 95), pct(lat, 99), max(lat), pct(inproc, 99), len(lat))
                if worst is None or row[4] > worst[4]:
                    worst = row
            res.append(worst)
        srv.shutdown(); srv.server_close()
    finally:
        shutil.rmtree(tmp, True)
    met = [r[0] for r in res if r[4] < TARGET_MS]
    cap = 0
    for r in res:  # highest rate such that it and every lower rate meet the target
        if r[4] < TARGET_MS:
            cap = r[0]
        else:
            break
    md = ["# DDI API HTTP timing, round 3 (/v1/check, API key auth ON, request log ON)", "",
          "- Label: **%s**" % label,
          "- Workload: `scripts/ddi_api_workload.py` seed %d, %d distinct prescriptions, mean %.1f items per request (1-14): brands, formulary codes, item text, generics with strengths, fuzzy (misspelt), unresolved." % (a.seed, a.n_rx, nitems),
          "- Method: OPEN LOOP. %d client processes, keep-alive. Each request has a scheduled send time (aggregate rate = row rate); latency = response end minus SCHEDULED time, so queueing behind a slow response is counted (no coordinated omission). 2 runs per rate, the worse p99 shown. >= %.0f s per run, >= 400 requests." % (CLIENTS, a.seconds),
          "", "## Capacity per process (from this run only)",
          "- Single-request service time (one client, closed loop, %d requests): p50 %.2f ms, p95 %.2f ms, p99 %.2f ms, max %.2f ms." % (len(st), statistics.median(st), pct(st, 95), pct(st, 99), max(st)),
          ("- **The 25 ms p99 target is met up to %d req/s per process** (highest tested rate with p99 under 25 ms; every lower tested rate also met it)." % cap) if cap else "- **The 25 ms p99 target is not met at any tested rate (lowest tested: %d req/s).**" % RATES[0],
          ("- It is NOT met at %s req/s." % ", ".join(str(r[0]) for r in res if r[4] >= TARGET_MS)) if any(r[4] >= TARGET_MS for r in res) else "- It is met at every tested rate.",
          "- Need more capacity: run more processes on other ports (the table is read-only). One process = one core (GIL).",
          "", "| target req/s | achieved req/s | p50 ms | p95 ms | p99 ms | max ms | server timing_ms p99 | n | p99 < 25 ms |", "|---|---|---|---|---|---|---|---|---|"]
    for r in res:
        md.append("| %d | %.0f | %.2f | %.2f | %.2f | %.2f | %.2f | %d | %s |" % (r + ("yes" if r[4] < TARGET_MS else "NO",)))
    md += ["", "Generated by `scripts/ddi_api_perf.py`. The box is shared (load varies), so treat figures as indicative; rerun to reproduce.", ""]
    out = "\n".join(md)
    print(out)
    if a.out:
        with open(a.out, "w") as fh:
            fh.write(out)


if __name__ == "__main__":
    main()
