#!/usr/bin/env python3
"""Build the Data Requisite overlay pack (ddi-droverlay-<period>-<hash8>.ddipack + .sha256). Deterministic.

  python3 tools/build_dr_overlay.py --table-pack T.ddipack --drpack D.ddipack --recon DIR --out DIR [--code CODE_DIR]

Pair identities are derived from the DR pack (product_ingredients.molecule_id x product_interactions.partner_molecule_id,
single-ingredient products only: the table's own molecule ids). The recon CSVs (names) are re-resolved against the
table's preferred names and must agree with that derivation on identity and severity; a pair they do not both
corroborate is left out and listed in identity_check.csv. Rules: see engine/dr_overlay.py.
"""
import argparse, collections, csv, json, os, re, sqlite3, sys

HERE = os.path.dirname(os.path.abspath(__file__))
SEV_ORDER = {"Life-threatening": 3, "Severe": 2, "Moderate": 1, "Mild": 0}
DR_TO_GRADE = {"Life-threatening": "major", "Severe": "major", "Moderate": "moderate", "Mild": "minor"}
RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}
ADVICE_MAX = 300


def sidecar(p):
    d = dict(l.split() for l in open(p + ".sha256") if len(l.split()) == 2)
    return d["content_sha256"]


# Raw DR names that carry a formulation qualifier on top of a molecule the table holds (checked by hand against the
# table's preferred names). Every other raw name must itself be a table alias/preferred name of the id DR resolved it to.
ACCEPT_QUALIFIED = {("doxorubicin plain", 276), ("doxorubicin liposomal", 276), ("progesterone natural micronized", 649),
                    ("levonorgestrel intrauterine delivery system", 442), ("calcium leucovorin", 440)}


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", s.lower())).strip()


def derive(drpack, alias_index):
    """-> (severity counters per pair, advice counters, drpack meta, rejected {(raw, id, side): entries})"""
    c = sqlite3.connect("file:%s?mode=ro&immutable=1" % drpack, uri=True)
    q = """select i.raw, i.molecule_id, pi.partner_raw, pi.partner_molecule_id, pi.severity, pi.advice, count(*)
           from product_interactions pi join (select product_id, raw, molecule_id from product_ingredients
             where product_id in (select product_id from products where n_ingredients=1)) i on i.product_id=pi.product_id
           where pi.severity!='' and i.molecule_id is not null and pi.partner_molecule_id is not null
           group by 1,2,3,4,5,6"""
    sev = collections.defaultdict(collections.Counter)
    adv = collections.defaultdict(collections.Counter)
    rejected = collections.Counter()
    memo = {}

    def ok(raw, mid):
        key = (norm(raw), mid)
        if key not in memo:
            memo[key] = mid in alias_index.get(key[0], ()) or key in ACCEPT_QUALIFIED
        return memo[key]
    for raw, m, praw, p, s, a, n in c.execute(q):
        if m == p:
            continue
        bad = [(r, i, side) for r, i, side in ((raw, m, "drug"), (praw, p, "partner")) if not ok(r, i)]
        if bad:
            for r, i, side in bad:
                rejected[norm(r), i, side] += n
            continue
        k = (min(m, p), max(m, p))
        sev[k][s] += n
        adv[k, s][a] += n
    meta = dict(c.execute("select key,value from meta"))
    c.close()
    return sev, adv, meta, rejected


def majority(counter):
    """(severity, inconsistent). Majority by entries; a tie goes to the milder (the table decides on doubt)."""
    best = sorted(counter.items(), key=lambda kv: (-kv[1], SEV_ORDER[kv[0]]))
    return best[0][0], len(counter) > 1


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--table-pack", required=True)
    ap.add_argument("--drpack", required=True)
    ap.add_argument("--recon", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--code", default=os.path.join(HERE, "..") if os.path.isdir(os.path.join(HERE, "..", "api")) else os.path.join(HERE, "..", "code"))
    ap.add_argument("--period", default="202610")
    a = ap.parse_args(argv)
    sys.path.insert(0, os.path.abspath(a.code))
    sys.dont_write_bytecode = True
    from api.serve import open_table
    import engine
    from ddipack import droverlay
    pin = sidecar(a.table_pack)
    tdir, info = open_table(a.table_pack, pin)
    eng = engine.load(tdir)
    names = eng.mol_names
    by_name = collections.defaultdict(list)
    for m, n in names.items():
        by_name[n.lower()].append(m)
    signed = {(s["mol_a"], s["mol_b"]) for s in eng.signed_set}

    al = sqlite3.connect("file:%s?mode=ro&immutable=1" % a.table_pack, uri=True)
    alias_index = collections.defaultdict(set)
    for alias, m in al.execute("select alias_light, mol_id from aliases"):
        alias_index[norm(alias)].add(m)
    for m, n in names.items():
        alias_index[norm(n)].add(m)
    al.close()
    sev, adv, drmeta, rejected = derive(a.drpack, alias_index)
    drsha = drmeta.get("content_sha256", "")

    # recon, re-resolved by preferred name against the table's molecules
    recon = {}
    for f in ("disagree_up", "disagree_down", "new_pairs", "inconsistent_pairs"):
        with open(os.path.join(a.recon, f + ".csv"), encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                ia, ib = by_name.get(r["mol_a"].lower(), []), by_name.get(r["mol_b"].lower(), [])
                recon.setdefault(f, []).append((r, ia, ib))
    corroborated, check_rows = {}, []
    for f, lst in recon.items():
        for r, ia, ib in lst:
            ident = "ok"
            if len(ia) != 1 or len(ib) != 1:
                ident = "name_not_unique_in_table"
            else:
                k = (min(ia[0], ib[0]), max(ia[0], ib[0]))
                if k not in sev:
                    ident = "pair_absent_in_dr_pack_ids"
                else:
                    if f == "inconsistent_pairs":
                        rs = set(json.loads(r["severity_counts"]))
                    else:
                        rs = set(r["dr_severity_set"].split(";"))
                    if rs != set(sev[k]):
                        ident = "severity_set_differs"
                    else:
                        corroborated.setdefault(k, set()).add(f)
            check_rows.append({"file": f, "mol_a": r["mol_a"], "mol_b": r["mol_b"], "result": ident})

    rows, skipped, pharm, inconsistent = [], collections.Counter(), [], []
    for k in sorted(sev):
        s, inc = majority(sev[k])
        drg = DR_TO_GRADE[s]
        advice = adv[k, s].most_common()
        advice = sorted(advice, key=lambda kv: (-kv[1], kv[0]))[0][0][:ADVICE_MAX]
        cur = eng._pairs.get(k)
        base = {"mol_a": k[0], "mol_b": k[1], "name_a": names[k[0]], "name_b": names[k[1]], "dr_severity": s,
                "dr_advice": advice, "dr_entries": sum(sev[k].values()),
                "dr_severity_counts": json.dumps(dict(sorted(sev[k].items())), separators=(",", ":")),
                "inconsistent": "1" if inc else "0"}
        if inc:
            inconsistent.append(dict(base, table_grade=None if cur is None else eng._rec(k)["grade"]))
        if cur is None:
            skipped_kind = "new"
            rows.append(dict(base, grade=drg, kind="new", table_grade=""))
            continue
        rec = eng._rec(k)
        tg = rec["grade"]
        if k in signed or rec["signed"] is True:
            skipped["signed_untouched"] += 1
            continue
        if tg not in RANK:
            skipped["table_grade_" + tg] += 1
            continue
        if tg in ("moderate", "minor") and s in ("Severe", "Life-threatening"):
            rows.append(dict(base, grade="major", kind="raise", table_grade=tg))
        elif RANK[drg] > RANK[tg]:  # DR rates lower
            rows.append(dict(base, grade=tg, kind="info", table_grade=tg))
            pharm.append(dict(base, table_grade=tg))
        else:
            skipped["agree_or_dr_higher_no_rule"] += 1
    counts = collections.Counter(r["kind"] for r in rows)
    # cross-check of my own classification against recon's lists (identity AND direction)
    want = {"raise": "disagree_up", "info": "disagree_down", "new": "new_pairs"}
    xc = collections.Counter()
    for r in rows:
        k = (r["mol_a"], r["mol_b"])
        xc[r["kind"], "in_recon_" + want[r["kind"]] if want[r["kind"]] in corroborated.get(k, ()) else "NOT_in_recon_list"] += 1
    xcheck = {"%s:%s" % kk: v for kk, v in sorted(xc.items())}
    meta = {"table_content_sha256": pin, "table_pack_id": info and eng.table_id, "drpack_content_sha256": drsha,
            "counts": dict(sorted(counts.items())), "skipped": dict(sorted(skipped.items())),
            "rules": "D-213/D-214: table decides where it has a row; signed never touched; raise to major only; new from DR single source; info for DR lower"}
    os.makedirs(a.out, exist_ok=True)
    res = droverlay.write(rows, a.out, a.period, meta)
    for name, data, cols in (("identity_check.csv", check_rows, ["file", "mol_a", "mol_b", "result"]),):
        with open(os.path.join(a.out, name), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, cols, lineterminator="\n"); w.writeheader(); w.writerows(data)
    with open(os.path.join(a.out, "identity_rejects.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n"); w.writerow(["dr_raw_name_norm", "dr_resolved_mol_id", "side", "entries_dropped"])
        for (r, i, side), n in sorted(rejected.items()):
            w.writerow([r, i, side, n])
    for name, data in (("pharmacist_dr_lower.csv", pharm), ("dr_inconsistent.csv", inconsistent)):
        cols = list(data[0]) if data else []
        with open(os.path.join(a.out, name), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, cols, lineterminator="\n"); w.writeheader(); w.writerows(data)
    print(json.dumps({"pack": res["out"], "table_id": res["table_id"], "content_sha256": res["content_sha256"],
                      "counts": dict(counts), "skipped": dict(skipped),
                      "identity_rejected_names": len(rejected), "identity": dict(collections.Counter(r["result"] for r in check_rows)), "vs_recon": xcheck}, indent=1))


if __name__ == "__main__":
    main()
