"""Measure the resolver on a table and write docs/product/resolver-perf.md and resolver-coverage.md.

    python3 -m resolver.report --table DIR [--label TEXT] [--out docs/product]
Inputs are the table's own formulary item texts and brand names, so the numbers are real
whenever DIR is a real release (label says which).
"""
import argparse
import gc
import json
import os
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from . import core, load


def _pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, int(round(q * len(xs))) - 1))]


def _cold_load(table, n=3):
    """Fresh interpreter per run (no warm imports/caches of ours); returns [(wall, cpu)]."""
    code = ("import time,sys;sys.path.insert(0,%r);import resolver;"
            "c=time.process_time();t=time.perf_counter();resolver.load(%r);"
            "print(time.perf_counter()-t,time.process_time()-c)" % (str(Path(__file__).parent.parent), str(table)))
    out = []
    for _ in range(n):
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
        w, c = res.stdout.split()
        out.append((float(w), float(c)))
    return out


def _time_lines(r, lines):
    ts = []
    gc.disable()
    try:
        for t in lines:
            t0 = time.perf_counter()
            r.resolve(t)
            ts.append(time.perf_counter() - t0)
    finally:
        gc.enable()
    return ts


def _lat(ts):
    return {"n": len(ts), "p50_ms": _pct(ts, 0.5) * 1e3, "p95_ms": _pct(ts, 0.95) * 1e3,
            "p99_ms": _pct(ts, 0.99) * 1e3, "max_ms": max(ts) * 1e3}


def _typo(s):
    """Deterministic one-edit damage: drop the middle character."""
    m = len(s) // 2
    return s[:m] + s[m + 1:]


def collect(table):
    table = Path(table)
    if table.is_file() and table.suffix != ".ddipack":
        table = core._pointer(table)
    cold = _cold_load(table)
    t0, c0 = time.perf_counter(), time.process_time()
    r = load(table)
    load_wall, load_cpu = time.perf_counter() - t0, time.process_time() - c0
    r1 = load(table)
    t0 = time.perf_counter()
    r1.resolve("Crocin")                       # first brand lookup pays the lazy brand/ingredient parse
    first_brand_s = time.perf_counter() - t0
    del r1
    t0 = time.perf_counter()
    r.warm()
    warm_s = time.perf_counter() - t0
    fh, frows = core._open_rows(table / "formulary_items.csv", False)
    items = [dict(zip(fh, x)) for x in frows]
    bh, brows = core._open_rows(table / "brands.csv", False)
    names = [x[bh.index("brand_name")] for x in brows]
    step = max(1, len(names) // 5000)
    brand_sample = names[::step][:5000]
    item_texts = [i["item_text"] for i in items]
    typos = [_typo(t.lower()) for t in brand_sample[:2000]] + ["zz%dqx" % i for i in range(300)]
    perf = {
        "formulary_item_texts": _lat(_time_lines(r, item_texts)),
        "brand_names_5000": _lat(_time_lines(r, brand_sample)),
        "typos_and_garbage_worst_case": _lat(_time_lines(r, typos)),
    }
    cov = {"load": (load_wall, load_cpu)}
    # coverage: formulary items (text only, then with code), brand names
    cov["items_text"] = _coverage(r, [(i["item_text"], None, i) for i in items])
    cov["items_code"] = _coverage(r, [(i["item_text"], i["item_code"] or None, i) for i in items])
    cov["brands"] = _coverage_brands(r, brand_sample)
    return {"first_brand_s": first_brand_s, "cold": cold, "load": (load_wall, load_cpu), "warm_s": warm_s, "perf": perf, "cov": cov,
            "n_aliases": len(r.alias), "n_brand_rows": len(r._bkey), "n_brand_keys": len(r.brand_idx),
            "n_items": len(items), "table_id": r.table_id, "refuted": r.release.get("refuted")}


def _coverage(r, lines):
    tiers, reasons, agree, disagree, unres = Counter(), Counter(), 0, [], []
    for text, code, item in lines:
        x = r.resolve(text, code=code)
        if x["status"] == "resolved":
            tiers[x["ingredients"][0]["match"]] += 1
            want = tuple(sorted(int(m) for m in item["mol_ids"].replace(",", ";").split(";") if m.strip()))
            got = tuple(i["mol_id"] for i in x["ingredients"])
            if want:
                if want == got:
                    agree += 1
                else:
                    disagree.append((text, want, got, x["ingredients"][0]["match"]))
        else:
            reasons[x["unresolved_reason"]] += 1
            unres.append((text, x["unresolved_reason"], item.get("unresolved_reason", "")))
    return {"n": len(lines), "tiers": tiers, "reasons": reasons, "agree": agree,
            "disagree": disagree, "unres": unres}


def _coverage_brands(r, names):
    tiers, reasons, unres, agree, disagree = Counter(), Counter(), [], 0, []
    for name in names:
        x = r.resolve(name)
        if x["status"] == "resolved":
            tiers[x["ingredients"][0]["match"]] += 1
            key = core.N.light(name)
            rec = r._brand_rec(key) if key in r.brand_idx else None
            if rec and rec[0] is not None:
                if tuple(i["mol_id"] for i in x["ingredients"]) == rec[0]:
                    agree += 1
                else:
                    disagree.append((name, rec[0], tuple(i["mol_id"] for i in x["ingredients"]),
                                     x["ingredients"][0]["match"]))
        else:
            reasons[x["unresolved_reason"]] += 1
            unres.append((name, x["unresolved_reason"], ""))
    return {"n": len(names), "tiers": tiers, "reasons": reasons, "agree": agree,
            "disagree": disagree, "unres": unres}


def _md_perf(d, label):
    load_runs = d["cold"]
    L = ["# Resolver performance (P1, R4)", "",
         "Table: `%s` (%s), refuted=%s per its RELEASE.json.  **%s**" % (
             d["table_id"], label, d["refuted"], "FIXTURE, not a real table" if d["table_id"].startswith("fixture") else "REAL table"),
         "Measured %s on a shared host (load average %s, %d cores); numbers move with contention."
         % (time.strftime("%Y-%m-%d %H:%M IST"), ", ".join("%.1f" % x for x in os.getloadavg()), os.cpu_count()),
         "", "## Cold load (fresh interpreter, `resolver.load(table)`)", "",
         "| run | wall s | cpu s |", "|---|---|---|"]
    for i, (w, c) in enumerate(load_runs, 1):
        L.append("| %d | %.3f | %.3f |" % (i, w, c))
    best = min(w for w, _ in load_runs)
    L += ["", "Target < 1 s: **%s** (best wall %.3f s, median %.3f s)." % (
        "met" if best < 1.0 else "NOT met", best, statistics.median(w for w, _ in load_runs)),
        "", "`load()` reads only molecules, aliases, formulary items, links and non-drug terms.  Brands, brand ingredients, "
        "pairs (for `has_pairs`), the fuzzy / brand-prefix indexes and the token keys are built on first use; the first "
        "brand lookup after `load()` costs **%.2f s**.  `Resolver.warm()` builds everything at once: **%.2f s** after load "
        "(call it at service start and report ready only afterwards).  Per-line numbers below are measured after `warm()`."
        % (d["first_brand_s"], d["warm_s"]),
        "", "Table size: %d alias keys, %d brand rows (%d distinct keys), %d formulary items."
        % (d["n_aliases"], d["n_brand_rows"], d["n_brand_keys"], d["n_items"]),
        "", "## Per-line latency (`Resolver.resolve`, in-process, GC off during timing)", "",
        "| set | lines | p50 ms | p95 ms | p99 ms | max ms | p50<2 | p99<10 |", "|---|---|---|---|---|---|---|---|"]
    for k, v in d["perf"].items():
        L.append("| %s | %d | %.3f | %.3f | %.3f | %.3f | %s | %s |" % (
            k, v["n"], v["p50_ms"], v["p95_ms"], v["p99_ms"], v["max_ms"],
            "yes" if v["p50_ms"] < 2 else "NO", "yes" if v["p99_ms"] < 10 else "NO"))
    L += ["", "Sets: every formulary item text of the table; 5,000 brand names (evenly spaced over brands.csv, raw "
          "`brand_name`); worst case = 2,000 brand names with the middle character dropped plus 300 garbage strings "
          "(these fall through to the fuzzy tier)."]
    return "\n".join(L) + "\n"


def _block(title, c):
    n = c["n"]
    res = sum(c["tiers"].values())
    L = ["### " + title, "", "%d lines: %d resolved, %d unresolved." % (n, res, n - res), "",
         "| tier | lines |", "|---|---|"]
    for k, v in sorted(c["tiers"].items(), key=lambda kv: (-kv[1], kv[0])):
        L.append("| %s | %d |" % (k, v))
    L += ["", "Unresolved by reason: " + (", ".join("%s %d" % kv for kv in sorted(c["reasons"].items())) or "none"),
          "", "Agreement with the table's own ingredient list for the same line: %d agree, %d differ."
          % (c["agree"], len(c["disagree"]))]
    if c["disagree"]:
        L += ["", "First differences (text, table mols, resolver mols, tier):", ""]
        for t, w, g, m in c["disagree"][:15]:
            L.append("- `%s` table %s resolver %s (%s)" % (t, list(w), list(g), m))
    L += ["", "Top 50 unresolved (every line counts once; sorted by text):", ""]
    for t, why, tbl in sorted(c["unres"])[:50]:
        L.append("- `%s` -> %s%s" % (t, why, (" (table says: %s)" % tbl) if tbl else ""))
    return "\n".join(L) + "\n"


def _md_cov(d, label):
    L = ["# Resolver coverage (P1, R4)", "",
         "Table: `%s` (%s), refuted=%s per its RELEASE.json.  **%s**" % (
             d["table_id"], label, d["refuted"], "FIXTURE, not a real table" if d["table_id"].startswith("fixture") else "REAL table"), "",
         "Inputs are the table's own lines, so this is a self-consistency and coverage check, not a "
         "measurement on live prescriptions (the shadow replay does that).", ""]
    L.append(_block("Formulary item texts, text only (no item code)", d["cov"]["items_text"]))
    L.append(_block("Formulary item texts with item code", d["cov"]["items_code"]))
    L.append(_block("5,000 brand names (raw brand_name)", d["cov"]["brands"]))
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--table", required=True)
    ap.add_argument("--label", default="")
    ap.add_argument("--out", default="docs/product")
    a = ap.parse_args(argv)
    d = collect(a.table)
    label = a.label or Path(a.table).name
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "resolver-perf.md").write_text(_md_perf(d, label), encoding="utf-8")
    (out / "resolver-coverage.md").write_text(_md_cov(d, label), encoding="utf-8")
    print(json.dumps({"perf": d["perf"], "cold": d["cold"], "warm_s": d["warm_s"]}, indent=1))


if __name__ == "__main__":
    main()
