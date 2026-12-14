#!/usr/bin/env python3
"""Replay every text of an EMR baseline file through a running checker and count read / partly / unread / not_medicine.

    python3 tools/pulse_baseline.py run --url http://127.0.0.1:18172 --key-file KEYFILE --baseline baseline.json.gz --out run-702.json.gz
    python3 tools/pulse_baseline.py table run-701.json.gz run-702.json.gz        # the two tables, weighted by n
    python3 tools/pulse_baseline.py noloss run-701.json.gz run-702.json.gz       # every text 7.0.1 read fully must read the same ingredients

baseline.json.gz: a list of {kind, key, text, n, ...}. Each text is sent alone as one line (status "planned", layers off), exactly as
the baseline was first made. A text is `read` when it gave ingredients and nothing unresolved, `partly` when it gave ingredients and
something unresolved, `unread` when it gave none and is unresolved, `not_medicine` when the answer lists it in `not_medicine`.
The key file holds the API key on its first line (or a `key (...): KEY` line printed by api.keys). Nothing here is patient data.
"""
import argparse
import collections
import concurrent.futures as cf
import gzip
import json
import sys
import time
import urllib.error
import urllib.request

ORDER = ("read", "partly", "unread", "not_medicine", "empty", "error")


def _key(path):
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line.startswith("key ("):
            return line.split(": ", 1)[1].strip()
        if line:
            return line
    raise SystemExit("empty key file")


def call(url, key, text, route=None, tries=6):
    item = {"line_id": "L0", "text": text, "status": "planned"}
    if isinstance(route, str) and route.strip():
        item["route"] = route.strip()
    body = {"items": [item], "context": {"as_of": "2026-12-12"},
            "options": {"v4": False, "v5": False, "v6": False}}
    req = urllib.request.Request(url.rstrip("/") + "/v1/check", json.dumps(body).encode(),
                                 {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    for t in range(tries):
        try:
            o = json.load(urllib.request.urlopen(req, timeout=60))
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(0.5 * (t + 1))
                continue
            return {"status": "error", "err": e.code}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "err": type(e).__name__}
        ing = sorted({i.get("name") for r in o.get("resolved", []) for i in r.get("ingredients", [])} - {None})
        un = [u.get("reason") for u in o.get("unresolved", [])]
        nm = [x.get("kind") for x in o.get("not_medicine", [])]
        if nm and not ing:
            st = "not_medicine"
        else:
            st = "unread" if not ing and un else ("partly" if un else "read")
            if not ing and not un:
                st = "unread"
        return {"status": st, "ing": ing, "unres": un, "not_medicine": nm}
    return {"status": "error", "err": 429}


def run(a):
    rows = json.load(gzip.open(a.baseline, "rt", encoding="utf-8"))
    jobs = [r for r in rows if (r.get("text") or "").strip()]
    key = _key(a.key_file)
    out = []
    t0 = time.time()
    with cf.ThreadPoolExecutor(a.threads) as ex:
        for r, res in zip(jobs, ex.map(lambda r: call(a.url, key, r["text"], route=r.get("route") or r.get("route_of_administration")), jobs)):
            out.append({"key": r.get("key"), "kind": r.get("kind"), "text": r["text"], "n": r.get("n", 1), **res})
    empty = [r for r in rows if not (r.get("text") or "").strip()]
    for r in empty:
        out.append({"key": r.get("key"), "kind": r.get("kind"), "text": r.get("text") or "", "n": r.get("n", 1), "status": "empty", "ing": [], "unres": []})
    json.dump({"label": a.label or a.url, "seconds": round(time.time() - t0, 1), "rows": out}, gzip.open(a.out, "wt", encoding="utf-8"))
    print("wrote %s (%d texts, %.0fs)" % (a.out, len(out), time.time() - t0))
    print_table(a.label or a.url, out)


def load(path):
    d = json.load(gzip.open(path, "rt", encoding="utf-8"))
    return d["label"], d["rows"]


def tally(rows):
    w, d = collections.Counter(), collections.Counter()
    for r in rows:
        w[r["status"]] += r["n"]
        d[r["status"]] += 1
    return w, d


def print_table(label, rows):
    w, d = tally(rows)
    tw, td = sum(w.values()), sum(d.values())
    print("\n%s" % label)
    print("%-14s %12s %8s %10s %8s" % ("status", "uses (n)", "%", "distinct", "%"))
    for s in ORDER:
        if w[s] or d[s]:
            print("%-14s %12d %7.2f%% %10d %7.2f%%" % (s, w[s], 100.0 * w[s] / tw, d[s], 100.0 * d[s] / td))
    print("%-14s %12d %8s %10d" % ("total", tw, "", td))


def table(a):
    for p in a.runs:
        label, rows = load(p)
        print_table(label, rows)


def noloss(a):
    la, ra = load(a.old)
    lb, rb = load(a.new)
    by = {(r["key"], r["text"]): r for r in rb}
    bad, same, newly = [], 0, 0
    for r in ra:
        if r["status"] != "read":
            continue
        x = by.get((r["key"], r["text"]))
        if x is None:
            bad.append((r, None))
        elif x["status"] == "read" and sorted(x["ing"]) == sorted(r["ing"]):
            same += 1
        else:
            bad.append((r, x))
    print("no-loss: %s -> %s" % (la, lb))
    print("texts %s read fully: %d; identical in %s: %d; different: %d" % (la, same + len(bad), lb, same, len(bad)))
    for r, x in sorted(bad, key=lambda t: -t[0]["n"]):
        print("  n=%-6d %r\n      old: %s\n      new: %s %s" % (r["n"], r["text"], r["ing"],
              (x or {}).get("status"), ((x or {}).get("ing"), (x or {}).get("unres")) if x else ""))
    if a.json:
        json.dump([{"text": r["text"], "n": r["n"], "old": r["ing"], "new": (x or {}).get("ing"), "new_status": (x or {}).get("status")} for r, x in bad],
                  open(a.json, "w"), indent=1)
    return 1 if bad and a.strict else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--url", required=True)
    r.add_argument("--key-file", required=True)
    r.add_argument("--baseline", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--label")
    r.add_argument("--threads", type=int, default=8)
    r.set_defaults(fn=run)
    t = sub.add_parser("table")
    t.add_argument("runs", nargs="+")
    t.set_defaults(fn=table)
    n = sub.add_parser("noloss")
    n.add_argument("old")
    n.add_argument("new")
    n.add_argument("--json")
    n.add_argument("--strict", action="store_true")
    n.set_defaults(fn=noloss)
    a = ap.parse_args(argv)
    return a.fn(a) or 0


if __name__ == "__main__":
    sys.exit(main())
