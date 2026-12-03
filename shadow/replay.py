"""python3 -m shadow.replay --table DIR --input FILE --out REPORT.md [--json OUT.json]"""
import argparse
import datetime
import json
import os
import subprocess
import sys

from . import core, diff, guard, inputs, report


def harness_commit():
    d = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        sha = subprocess.run(["git", "-C", d, "rev-parse", "--short=10", "HEAD"], capture_output=True, text=True, timeout=10, check=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", d, "status", "--porcelain", "--untracked-files=no", "--", "shadow", "engine", "resolver", "tests"], capture_output=True, text=True, timeout=10).stdout.strip()
        return sha + ("+uncommitted changes" if dirty else "")
    except Exception:
        return "unknown"


def default_loaders():
    sys.path.insert(0, os.getcwd())
    import engine
    import resolver
    return resolver.load, engine.load


def resolve_table(path):
    """--table may be a table folder or a pointer file (data/tables/CURRENT, STAGING: one line, a table_id)."""
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            tid = f.read().strip().splitlines()[0].strip()
        return os.path.join(os.path.dirname(os.path.abspath(path)), tid)
    return path


def run(table_dir, input_path, loaders=None, rx_total=None, not_a_result=None, top=50, notes=None):
    """-> (markdown, result_dict)."""
    load_r, load_e = loaders or default_loaders()
    table_dir = resolve_table(table_dir)
    return _run_loaded(load_r(table_dir), load_e(table_dir), input_path, rx_total, not_a_result, top, notes)


def _run_loaded(resolver, engine, input_path, rx_total=None, not_a_result=None, top=50, notes=None):
    started = datetime.datetime.now().astimezone()
    form = inputs.detect_form(input_path)
    h = {"table_id": engine.table_id, "refuted": engine.refuted, "input": input_path, "sha256": inputs.sha256_file(input_path),
         "form": {"A": "A (per-prescription JSONL)", "B": "B (pair-level counts)", "C": "C (reference-checker comparison TSV)"}[form], "top": top, "not_a_result": not_a_result, "notes": list(notes or []), "phi_guard": guard.DESCRIPTION}
    if getattr(resolver, "table_id", engine.table_id) != engine.table_id:
        raise SystemExit("resolver and engine table_id differ: %s vs %s" % (resolver.table_id, engine.table_id))
    if form == "B":
        rows, rejected, nhdr, sidecar = inputs.read_form_b(input_path)
        r = core.replay_pairs(rows, resolver, engine)
        n_sum = sum(x["n"] for x in rows)
        if sidecar and isinstance(sidecar.get("pair_instances"), int):
            denom, src = sidecar["pair_instances"], "sidecar pair_instances in %s.totals.json" % os.path.basename(input_path)
        else:
            denom, src = n_sum, "sum of n over the %d rows in the file; no sidecar pair_instances" % len(rows)
        if rx_total is None and not sidecar and nhdr == "n_prescriptions_12m" and os.path.basename(input_path) == report.RISK_FILE_NAME:
            rx_total = report.RISK_FILE_RX
        h["row_counts"] = "%d rows read, %d rejected, %d checked (both names resolved), %d with an unresolved name; n summed %d" % (
            len(rows), len(rejected), r["rows_checked"], len(r["unresolved_pairs"]), n_sum)
        if sidecar:
            h["row_counts"] += "; sidecar: " + json.dumps(sidecar, sort_keys=True)
        h["run_time"] = started.isoformat(timespec="seconds")
        h["commit"] = harness_commit()
        r["top25_ci_major"] = report.top_ci_major(r["alerting"])
        md = report.render_b(h, r, len(rows), denom, src, rx_total)
        res = {"header": h, "denominator": denom, "denominator_source": src, "rx_total_lower_bound": rx_total,
               "rejected_lines": rejected, "pair_level_replay": True, **r}
    elif form == "C":
        rows, rejected = inputs.read_form_c(input_path)
        r = core.replay_reference(rows, resolver, engine)
        h["row_counts"] = "%d rows read, %d rejected, n summed %d" % (len(rows), len(rejected), r["n_total"])
        h["run_time"] = started.isoformat(timespec="seconds")
        h["commit"] = harness_commit()
        r["top25_ci_major"] = report.top_ci_major(r["rows"], "ours_grade")
        md = report.render_c(h, r)
        res = {"header": h, "rejected_lines": rejected, **r}
    else:
        rxs, rejected = inputs.read_form_a(input_path)
        r = core.replay_prescriptions(rxs, resolver, engine)
        h["row_counts"] = "%d prescriptions read, %d rejected, %d checked (>=2 resolved lines), %d items" % (
            len(rxs), len(rejected), r["rx_checked"], sum(len(x["items"]) for x in rxs))
        h["run_time"] = started.isoformat(timespec="seconds")
        h["commit"] = harness_commit()
        md = report.render_a(h, r)
        res = {"header": h, "rejected": rejected, **r}
    res["header"]["wall_seconds"] = round((datetime.datetime.now().astimezone() - started).total_seconds(), 3)
    return md, res


def run_many(table_dir, input_paths, loaders=None, rx_total=None, not_a_result=None, top=50, notes=None):
    """Several inputs in one run: one section per file plus a combined summary. -> (markdown, result)."""
    load_r, load_e = loaders or default_loaders()
    table_dir = resolve_table(table_dir)
    resolver, engine = load_r(table_dir), load_e(table_dir)
    outs = [_run_loaded(resolver, engine, p, rx_total, not_a_result, top, notes) for p in input_paths]
    if len(outs) == 1:
        return outs[0]
    L = ["# DDI shadow replay: %d inputs, table %s" % (len(outs), engine.table_id), "", "## Combined summary", ""]
    rows = []
    for md, r in outs:
        h = r["header"]
        rows.append((os.path.basename(h["input"]), h["form"], h["row_counts"], _headline(r)))
    L += report.table(["input", "form", "rows", "headline"], rows) + [""]
    body = []
    for i, (md, r) in enumerate(outs, 1):
        body += ["---", "", "# Input %d of %d" % (i, len(outs)), ""] + [md]
    return "\n".join(L + body), {"inputs": [r for _, r in outs], "table_id": engine.table_id}


def _headline(r):
    if "classes" in r:
        c = r["classes"]
        return "; ".join("%s n=%d" % (k, v["n"]) for k, v in c.items()) + " (of %d)" % r["n_total"]
    if "by_grade" in r:
        return "alerting n=%d of %d pair-instances (%s)" % (sum(r["by_grade"].values()), r["denominator"], ", ".join("%s %d" % kv for kv in r["by_grade"].items() if kv[1]))
    return "alert rx=%d of %d" % (sum(r["top_grade"].values()), r["n_rx"])


def add_diffs(md, res, prev_paths):
    """Append a diff section per previous json whose input sha256 equals one of this run's inputs."""
    cur = res["inputs"] if "inputs" in res else [res]
    sections = []
    for pp in prev_paths:
        with open(pp, encoding="utf-8") as f:
            prev = json.load(f)
        match = [c for c in cur if c["header"]["sha256"] == prev["header"]["sha256"]]
        if not match:
            raise SystemExit("--compare %s: no input of this run has the same sha256" % pp)
        c = match[0]
        form = c["header"]["form"][0]
        if form not in ("B", "C"):
            raise SystemExit("--compare supports Form B and C only")
        d = diff.compare(prev, c, form)
        c["diff"] = d
        sections.append(report.render_diff(d))
    return md + "\n" + "\n".join(sections), res


def main(argv=None, loaders=None):
    ap = argparse.ArgumentParser(prog="python3 -m shadow.replay", description="DDI shadow replay harness (Form A or B detected from the file)")
    ap.add_argument("--table", required=True, help="data/tables/<table_id>/")
    ap.add_argument("--input", required=True, nargs="+", help="one or more files (Form A, B or C)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--json", dest="json_out")
    ap.add_argument("--top", type=int, default=50)
    ap.add_argument("--rx-total", type=int, help="Form B: prescriptions behind the file; per-100 figures are then labelled LOWER BOUND")
    ap.add_argument("--compare", action="append", help="previous --json of the same input (repeatable); adds a diff section")
    ap.add_argument("--note", action="append", help="context line for the report header (repeatable)")
    ap.add_argument("--not-a-result", metavar="WHY", help="stamp the report NOT A RESULT (fixtures, fakes)")
    a = ap.parse_args(argv)
    nar = a.not_a_result
    if nar is None and ("tests/fixtures" in os.path.abspath(a.table) or os.path.basename(os.path.abspath(a.table)).startswith("fixture")):
        nar = "Run against a fixture table, not a published table."
    try:
        md, res = run_many(a.table, a.input, loaders, a.rx_total, nar, a.top, a.note)
    except inputs.InputError as e:
        print("input error:", e, file=sys.stderr)
        return 2
    if a.compare:
        md, res = add_diffs(md, res, a.compare)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(md)
    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1, sort_keys=True, default=lambda o: sorted(o) if isinstance(o, set) else str(o))
    print("wrote", a.out, "table_id", res.get("table_id") or res["header"]["table_id"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
