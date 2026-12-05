#!/usr/bin/env python3
"""Silence digest: per ISO week, what the service did not say, from its request log.

    python3 scripts/silence_digest.py LOG [LOG ...] [--table DIR] [--top N] [--show-unread-text] [--json]

Reports unread lines, pairs with no data, withheld minor alerts and "needs <input>" counts. It reads only the
fields named below. client_ref, key_id and context_present are never read, so no patient field reaches the output.
Unread line text is left out unless --show-unread-text is given: it is whatever the client typed."""
import argparse
import csv
import json
import os
import sys
from collections import Counter
from datetime import datetime

PATHS = ("/v1/check", "/check")


def week_of(ts):
    y, w, _ = datetime.strptime(ts[:10], "%Y-%m-%d").isocalendar()
    return "%d-W%02d" % (y, w)


def _blank():
    return {"requests": 0, "unread_lines": 0, "requests_with_unread": 0, "no_data": Counter(), "pairs": Counter(),
            "no_row_pairs": 0, "minor_withheld": 0, "needs": Counter(), "unread_text": Counter()}


def collect(lines):
    """JSON log lines -> ({week: counts}, number of lines that could not be read)."""
    weeks, bad = {}, 0
    for line in lines:
        if not line.strip():
            continue
        try:
            r = json.loads(line)
            if r.get("path") not in PATHS or r.get("status") != 200:
                continue
            week = week_of(r["ts"])
            unread = int(r.get("n_unresolved", 0))
            text = Counter(str(s) for s in r.get("unresolved") or [])
            no_data = Counter(str(s) for s in r.get("no_data") or [])
            pairs = Counter((int(a), int(b)) for a, b in r.get("no_row_pairs") or [])
            n_pairs = int(r.get("no_row_pairs_total", len(r.get("no_row_pairs") or [])))
            minor = int(r.get("minor_withheld", 0))
            needs = Counter({str(k): int(v) for k, v in (r.get("needs_input") or {}).items()})
        except (ValueError, KeyError, TypeError, AttributeError):
            bad += 1
            continue
        w = weeks.setdefault(week, _blank())
        w["requests"] += 1
        w["unread_lines"] += unread
        w["requests_with_unread"] += unread > 0
        w["unread_text"].update(text)
        w["no_data"].update(no_data)
        w["pairs"].update(pairs)
        w["no_row_pairs"] += n_pairs
        w["minor_withheld"] += minor
        w["needs"].update(needs)
    return weeks, bad


def _names(table):
    if not table:
        return {}
    with open(os.path.join(table, "molecules.csv"), encoding="utf-8-sig", newline="") as f:
        return {int(r["mol_id"]): r["preferred_name"] for r in csv.DictReader(f)}


def report(weeks, bad, top=10, show_text=False, names=None):
    names = names or {}
    out = []
    for week in sorted(weeks):
        w = weeks[week]
        d = {"week": week, "requests": w["requests"], "unread_lines": w["unread_lines"],
             "requests_with_unread": w["requests_with_unread"], "no_data_pairs": w["no_row_pairs"],
             "no_data_pairs_top": [{"pair": [names.get(m, m) for m in p], "n": n} for p, n in w["pairs"].most_common(top)],
             "no_data_drugs_top": [{"name": s, "n": n} for s, n in w["no_data"].most_common(top)],
             "withheld_minors": w["minor_withheld"], "needs_input": dict(sorted(w["needs"].items()))}
        if show_text:
            d["unread_text_top"] = [{"text": s, "n": n} for s, n in w["unread_text"].most_common(top)]
        out.append(d)
    return {"weeks": out, "log_lines_not_read": bad}


def render(r):
    out = []
    for w in r["weeks"]:
        out.append("%s: %d checks; unread lines %d (in %d checks); pairs with no data %d; withheld minors %d" % (
            w["week"], w["requests"], w["unread_lines"], w["requests_with_unread"], w["no_data_pairs"],
            w["withheld_minors"]))
        out.append("  needs input: " + (", ".join("%s %d" % kv for kv in w["needs_input"].items()) or "none"))
        for key, label in (("no_data_pairs_top", "pair"), ("no_data_drugs_top", "name"), ("unread_text_top", "text")):
            for x in w.get(key) or []:
                v = " + ".join(map(str, x[label])) if label == "pair" else x[label]
                out.append("  %s %s: %d" % (key[:-4].replace("_", " "), json.dumps(v, ensure_ascii=True), x["n"]))
    out.append("log lines not read: %d" % r["log_lines_not_read"])
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="silence_digest")
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--table", help="table folder, to show pair names instead of ids")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--show-unread-text", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    def lines():
        for p in a.logs:
            with open(p, encoding="utf-8", errors="replace") as f:
                yield from f
    weeks, bad = collect(lines())
    r = report(weeks, bad, a.top, a.show_unread_text, _names(a.table))
    print(json.dumps(r, indent=1, sort_keys=True) if a.json else render(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
