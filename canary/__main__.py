"""python3 -m canary --table FILE.ddipack|DIR (--expect-content-sha256 HEX | --no-pin) [--out DIR] [--repeat N]

Runs every case of golden.json through the library entry, with outgoing network calls refused. Exit 0 only when
every case passes. --out writes CANARY.csv (one line per case) and CANARY.txt (counts and latency)."""
import argparse
import csv
import json
import math
import os
import socket
import sys
import time

from api.lib import TableRefused, open_checker

GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden.json")
# D-110: the 8 locked pairs approved by the clinical owner, and the lowest grade each may carry.  The floor is held
# here as well as in golden.json: a golden case edited downward fails.
LOCKED = {"warfarin-fluconazole": "major", "warfarin-metronidazole": "major",
          "methotrexate-trimethoprim": "contraindicated", "linezolid-": "contraindicated",
          "sildenafil-": "contraindicated", "clarithromycin-colchicine": "contraindicated",
          "potassium-": "major", "torsades": "major"}
RANK = ("insufficient", "none", "minor", "moderate", "major", "contraindicated")


def floor_of(case_id):
    """The signed floor for a locked case, or None when the id belongs to no locked pair."""
    name = case_id[len("locked-"):] if case_id.startswith("locked-") else ""
    return next((g for k, g in LOCKED.items() if name.startswith(k)), None)


def _below(grade, floor):
    return grade not in RANK or RANK.index(grade) < RANK.index(floor)


def cases():
    with open(GOLDEN, encoding="utf-8") as f:
        return json.load(f)["cases"]


def _matches(entry, want):
    for k, v in want.items():
        got = entry["threshold"][k] if k in ("low", "high") else entry[k]
        if got != v:
            return False
    return True


def judge(case, status, out):
    """-> list of failure texts (empty = pass)."""
    if status != 200:
        return ["status %s: %s" % (status, out.get("error"))]
    want, bad = case["expect"], []
    got = [(sorted([a["name_a"], a["name_b"]]), a["grade"]) for a in out["alerts"]]
    for a in want.get("alerts", []):
        grades = [g for pair, g in got if pair == a["pair"]]
        if grades != [a["grade"]]:
            bad.append("alert %s: want %s, got %s" % ("+".join(a["pair"]), a["grade"], grades or "none"))
    for a in want.get("at_least", []):
        grades = [g for pair, g in got if pair == a["pair"]]
        if len(grades) != 1 or _below(grades[0], a["grade"]):
            bad.append("alert %s: want at least %s, got %s" % ("+".join(a["pair"]), a["grade"], grades or "none"))
    if case["group"] == "locked":
        floor, asserted = floor_of(case["id"]), want.get("at_least", [])
        if floor is None or not asserted or any(_below(a["grade"], floor) for a in asserted):
            bad.append("locked case does not assert its signed floor %s" % floor)
    for lid, name in want.get("assumed", {}).items():
        have = [x["read_as"] for r in out["resolved"] if r["line_id"] == lid for x in r.get("spelling_assumed") or []]
        if have != [name]:
            bad.append("%s spelling assumed: want %s, got %s" % (lid, name, have))
    for lid, name in want.get("suggests", {}).items():
        have = [s for u in out["unresolved"] if u["line_id"] == lid for s in u.get("did_you_mean") or []]
        if name not in have:
            bad.append("%s should suggest %s, got %s" % (lid, name, have))
    if want.get("no_alerts") and got:
        bad.append("unexpected alert(s): %s" % got)
    if "unresolved" in want:
        un = sorted(u["line_id"] for u in out["unresolved"])
        if un != want["unresolved"]:
            bad.append("unresolved lines: want %s, got %s" % (want["unresolved"], un))
    for lid, names in want.get("resolved", {}).items():
        have = sorted(i["name"] for r in out["resolved"] if r["line_id"] == lid for i in r.get("ingredients") or [])
        if have != names:
            bad.append("%s read as %s, want %s" % (lid, have, names))
    for d in want.get("dose", []):
        if not any(_matches(e, d) and e["evidence_quote"] for e in out["dose_advice"]):
            bad.append("dose entry missing: %s" % d)
    for d in want.get("dose_absent", []):
        if any(_matches(e, d) for e in out["dose_advice"]):
            bad.append("dose entry should not be there: %s" % d)
    for k, v in want.get("kidney", {}).items():
        have = out.get("dose_advice_context", {}).get("kidney_function", {}).get(k, "absent")
        if have != v:
            bad.append("kidney_function.%s: want %s, got %s" % (k, v, have))
    return bad


KNOWN_TORSADES = "Known Risk of TdP"
TABLE_WIDE = "locked-torsades-table-wide"


def torsades_floor(resolver):
    """The two-known-torsades-drugs floor over EVERY pair row of the loaded table, not only the example cases.  The
    class: every molecule tagged qt_known, or named with the known-risk category by any pair row.  A pair of the class
    with no row at all fails too.  -> failure texts."""
    cols, rows = resolver._table("molecules", True)
    known = {r[cols.index("mol_id")] for r in rows if "qt_known" in r[cols.index("class_tags")].split(";")}
    head, pairs = resolver._table("pairs", True)
    a, b, g, qa, qb, na, nb = (head.index(k) for k in ("mol_a", "mol_b", "grade", "qt_category_a", "qt_category_b",
                                                       "name_a", "name_b"))
    known |= {r[a] for r in pairs if r[qa] == KNOWN_TORSADES} | {r[b] for r in pairs if r[qb] == KNOWN_TORSADES}
    mine = [r for r in pairs if r[a] in known and r[b] in known]
    low = ["%s+%s %s" % (r[na], r[nb], r[g]) for r in mine if _below(r[g], LOCKED["torsades"])]
    if not mine:
        return ["no pair of two known-torsades drugs in the table"]
    name = {r[cols.index("mol_id")]: r[cols.index("preferred_name")] for r in rows}
    have = {frozenset((str(r[a]), str(r[b]))) for r in mine}
    ids = sorted({str(m) for m in known}, key=int)
    names = {str(k): v for k, v in name.items()}
    gone = ["%s+%s" % (names.get(x, x), names.get(y, y)) for i, x in enumerate(ids) for y in ids[i + 1:]
            if frozenset((x, y)) not in have]
    bad = ["%d of %d pairs below %s: %s" % (len(low), len(mine), LOCKED["torsades"], ", ".join(low[:5]))] if low else []
    if gone:
        bad.append("%d locked pairs have no row: %s" % (len(gone), ", ".join(gone[:5])))
    return bad


def _refuse(*a, **k):
    raise RuntimeError("the checker tried to open a network connection")


def run(checker, repeat=1):
    """-> (rows [(id, group, [failures])], latencies in ms over all runs). Network calls are refused meanwhile."""
    saved = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo
    socket.socket.connect = socket.socket.connect_ex = socket.getaddrinfo = _refuse
    rows, ms = [], []
    try:
        for n in range(repeat):
            for c in cases():
                raw = json.dumps(c["request"]).encode("utf-8")
                t0 = time.perf_counter()
                status, out = checker.check_bytes(raw)
                ms.append((time.perf_counter() - t0) * 1000.0)
                if n == 0:
                    rows.append((c["id"], c["group"], judge(c, status, out)))
        service = getattr(checker, "service", None)
        if service is not None:
            rows.append((TABLE_WIDE, "locked", torsades_floor(service.resolver)))
    finally:
        socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = saved
    return rows, ms


def percentile(v, q):
    s = sorted(v)
    return s[max(0, int(math.ceil(q * len(s))) - 1)]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m canary")
    ap.add_argument("--table", required=True)
    ap.add_argument("--expect-content-sha256")
    ap.add_argument("--no-pin", action="store_true", help="staging only")
    ap.add_argument("--out")
    ap.add_argument("--repeat", type=int, default=20)
    a = ap.parse_args(argv)
    t0 = time.perf_counter()
    try:
        checker = open_checker(a.table, a.expect_content_sha256, no_pin=a.no_pin)
    except TableRefused as e:
        print("table refused: %s" % e, file=sys.stderr)
        return 2
    load_s = time.perf_counter() - t0
    with checker:
        rows, ms = run(checker, max(1, a.repeat))
        table = checker.service.table_id
    failed = [r for r in rows if r[2]]
    first = ms[:len(rows)]
    groups = {}
    for _, g, bad in rows:
        p, n = groups.get(g, (0, 0))
        groups[g] = (p + (not bad), n + 1)
    text = ["canary %s: %d/%d pass" % ("PASS" if not failed else "FAIL", len(rows) - len(failed), len(rows)),
            "table %s; load %.1f s" % (table, load_s),
            "by group: " + ", ".join("%s %d/%d" % (g, p, n) for g, (p, n) in sorted(groups.items())),
            "latency first pass (n=%d): p50 %.2f ms, p95 %.2f ms, max %.1f ms" % (
                len(first), percentile(first, .5), percentile(first, .95), max(first)),
            "latency all passes (n=%d): p50 %.2f ms, p95 %.2f ms, max %.1f ms" % (
                len(ms), percentile(ms, .5), percentile(ms, .95), max(ms))]
    text += ["FAIL %s: %s" % (i, "; ".join(bad)) for i, _, bad in failed]
    print("\n".join(text))
    if a.out:
        os.makedirs(a.out, exist_ok=True)
        with open(os.path.join(a.out, "CANARY.csv"), "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(["case", "group", "result", "detail"])
            w.writerows((i, g, "FAIL" if bad else "pass", "; ".join(bad)) for i, g, bad in rows)
        with open(os.path.join(a.out, "CANARY.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(text) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
