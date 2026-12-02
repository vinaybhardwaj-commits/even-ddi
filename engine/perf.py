"""python3 -m engine.perf --table DIR [--out docs/product/engine-perf.md] [--label TEXT] [--n 10000]
python3 -m engine.perf --synth DIR  (writes a labelled synthetic table of realistic size into DIR first)"""
import argparse, csv, json, os, random, statistics, sys, time
from . import load


def make_synth(d, n_mol=3000, n_pairs=150000, seed=1):
    os.makedirs(d, exist_ok=True)
    r = random.Random(seed)
    with open(os.path.join(d, "molecules.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow("mol_id,preferred_name,status,atc_codes,class_tags,on_formulary,systemic_on_formulary".split(","))
        for i in range(1, n_mol + 1):
            w.writerow([i, "mol%d" % i, "name_only", "", "ssri" if i % 40 == 0 else "", "true", "true"])
    seen = set()
    grades = ["contraindicated", "major", "moderate", "minor", "insufficient", "none"]
    with open(os.path.join(d, "pairs.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow("mol_a,mol_b,name_a,name_b,grade,grade_basis,signed,rule_ids,policy_id,source_level,regulator_level,mechanism,action,action_text,form_condition,form_condition_drug,review_v,evidence".split(","))
        while len(seen) < n_pairs:
            a, b = sorted(r.sample(range(1, n_mol + 1), 2))
            if (a, b) in seen: continue
            seen.add((a, b))
            fc = r.choice(["", "", "", "oral_only", "solid_oral_only"])
            w.writerow([a, b, "mol%d" % a, "mol%d" % b, r.choice(grades), "source_stated", "false", "", "", "", "", "mech", "monitor", "text", fc, a if fc else "", "false", "EV1;src:x"])
    for n, h in (("class_rules.csv", "rule_id,class_a,class_b,grade,action_text,signed\n"), ("signed_set.csv", "mol_a,mol_b,name_a,name_b,signed_grade,signed_by,signed_on,sheet\n")):
        open(os.path.join(d, n), "w").write(h)
    json.dump({"table_id": "ddi-table-v0.0-synthetic", "refuted": False}, open(os.path.join(d, "RELEASE.json"), "w"))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--table"); ap.add_argument("--synth"); ap.add_argument("--out")
    ap.add_argument("--label", default=""); ap.add_argument("--n", type=int, default=10000)
    ap.add_argument("--seed", type=int, default=20261202)
    a = ap.parse_args(argv)
    if a.synth:
        make_synth(a.synth); a.table = a.synth
    cold = []
    for _ in range(3):
        t = time.perf_counter(); e = load(a.table); cold.append((time.perf_counter() - t) * 1000)
    r = random.Random(a.seed)
    pool = e.on_formulary
    lines_sets = []
    for _ in range(a.n):
        ls = []
        for i in range(10):  # ~30% of lines are 2-3 ingredient combinations
            k = r.choice([1, 1, 1, 1, 1, 1, 1, 2, 2, 3])
            ms = r.sample(pool, k)
            ls.append({"line_id": "L%d" % i, "ingredients": [{"mol_id": m, "name": "", "match": "exact_alias"} for m in ms],
                       "form": r.choice(["tablet", "syrup", "injection", "gel", None]),
                       "route": r.choice([None, "oral", "by mouth", "topical", "iv"]), "dose": None})
        lines_sets.append(ls)
    ts, nal = [], 0
    for ls in lines_sets:
        t = time.perf_counter(); res = e.check(ls); ts.append((time.perf_counter() - t) * 1000); nal += len(res["alerts"])
    ts.sort()
    q = lambda p: ts[min(len(ts) - 1, int(p * len(ts)))]
    out = ("# Engine performance (P2)\n\n- table: `%s` (%d pairs in table, %d from class-rule expansion)\n- label: %s\n"
           "- cold load (3 runs, ms): %s (min %.0f)\n- workload: %d seeded random prescriptions (seed %d), 10 lines each (30%% with 2-3 ingredients, mixed forms/routes incl. topical), drawn from %d on_formulary molecules\n"
           "- check() latency ms: p50 %.3f, p90 %.3f, p99 %.3f, max %.3f, mean %.3f\n- mean alerts per prescription: %.2f\n- target p99 < 10 ms: **%s**\n"
           % (e.table_id, e.pairs_in_table, e.class_expanded, a.label or "(none)", ", ".join("%.0f" % c for c in cold), min(cold), a.n, a.seed,
              len(pool), q(.5), q(.9), q(.99), ts[-1], statistics.mean(ts), nal / a.n, "PASS" if q(.99) < 10 else "FAIL"))
    print(out)
    if a.out:
        open(a.out, "a").write(out + "\n")


if __name__ == "__main__":
    main()
