"""Frozen, committed truth for the golden and form_condition checks.

tests/product/truth/<table_id>.json is captured ONCE from a refuted table and committed. The packs compare the SERVED table to it and
FAIL on any difference (missing or extra signed row, changed grade, flipped form_condition, changed content digest, changed counts).
Nothing the packs read from the table under test can move the truth.

Update after a table swap, only after the sign-off of the new reviewed table (this is the documented command):
    python3 -m tests.product.truth --table data/tables/<new_table_id> --write
then commit the new file. Never run it to make a failing pack pass."""
import argparse, csv, json, os, sys

from .tabledata import ROOT, Table

DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "truth")


def content_sha(table_dir):
    from ddipack.pack import FolderSource, content_digests
    return content_digests(FolderSource(table_dir))[0]


def capture(table_dir):
    t = Table(table_dir)
    srows = {(int(r["mol_a"]), int(r["mol_b"])): r for r in t.signed}
    signed = []
    for k in sorted(srows):
        r, p = srows[k], t.pairs.get(k)
        signed.append({"mol_a": k[0], "mol_b": k[1], "name_a": r["name_a"], "name_b": r["name_b"], "signed_grade": r["signed_grade"],
                       "exported_grade": p["grade"] if p else None, "form_condition": p["form_condition"] if p else None,
                       "form_condition_drug": p["form_condition_drug"] if p else None})
    conds = [{"mol_a": k[0], "mol_b": k[1], "name_a": p["name_a"], "name_b": p["name_b"], "grade": p["grade"],
              "form_condition": p["form_condition"], "form_condition_drug": p["form_condition_drug"]}
             for k, p in sorted(t.pairs.items()) if p["form_condition"]]
    return {"table_id": t.table_id, "content_sha256": content_sha(table_dir), "refuted": bool(t.release.get("refuted")),
            "release_counts_signed": (t.release.get("counts") or {}).get("signed"), "n_signed": len(signed), "n_pairs": len(t.pairs),
            "n_form_condition": len(conds), "signed": signed, "form_conditions": conds,
            "signed_raised_by_regulator": list(t.release.get("signed_raised_by_regulator") or [])}


def path_for(table_id):
    return os.path.join(DIR, table_id + ".json")


def load(table_id):
    p = path_for(table_id)
    return json.load(open(p)) if os.path.isfile(p) else None


def compare(table_dir, truth=None):
    """-> list of differences (strings) between the served table folder and the frozen truth. Empty list = identical."""
    t = Table(table_dir)
    truth = truth or load(t.table_id)
    if truth is None:
        return None
    d = []
    if truth["table_id"] != t.table_id:
        d.append("table_id %s != truth %s" % (t.table_id, truth["table_id"]))
    sha = content_sha(table_dir)
    if sha != truth["content_sha256"]:
        d.append("content_sha256 %s != frozen %s" % (sha[:16], truth["content_sha256"][:16]))
    rc = (t.release.get("counts") or {}).get("signed")
    if rc != truth["release_counts_signed"]:
        d.append("RELEASE.json counts.signed %s != frozen %s" % (rc, truth["release_counts_signed"]))
    if len(t.signed) != rc:
        d.append("signed_set.csv has %d rows but RELEASE.json counts.signed is %s" % (len(t.signed), rc))
    if len(t.signed) != truth["n_signed"]:
        d.append("signed_set.csv rows %d != frozen %d" % (len(t.signed), truth["n_signed"]))
    if len(t.pairs) != truth["n_pairs"]:
        d.append("pairs.csv rows %d != frozen %d" % (len(t.pairs), truth["n_pairs"]))
    srows = {(int(r["mol_a"]), int(r["mol_b"])): r for r in t.signed}
    for s in truth["signed"]:
        k = (s["mol_a"], s["mol_b"])
        r, p = srows.get(k), t.pairs.get(k)
        nm = "%s x %s" % (s["name_a"], s["name_b"])
        if r is None:
            d.append("signed row missing from signed_set.csv: " + nm)
        elif r["signed_grade"] != s["signed_grade"]:
            d.append("signed_grade of %s: %s != frozen %s" % (nm, r["signed_grade"], s["signed_grade"]))
        if p is None:
            d.append("pairs.csv row missing for signed pair " + nm)
        else:
            if p["grade"] != s["exported_grade"]:
                d.append("exported grade of %s: %s != frozen %s" % (nm, p["grade"], s["exported_grade"]))
            if p["form_condition"] != s["form_condition"]:
                d.append("form_condition of signed pair %s: %r != frozen %r" % (nm, p["form_condition"], s["form_condition"]))
    for k in sorted(set(srows) - {(s["mol_a"], s["mol_b"]) for s in truth["signed"]}):
        d.append("extra signed row not in the frozen truth: %s x %s" % (srows[k]["name_a"], srows[k]["name_b"]))
    served = {k: p for k, p in t.pairs.items() if p["form_condition"]}
    for c in truth["form_conditions"]:
        k = (c["mol_a"], c["mol_b"])
        p = t.pairs.get(k)
        nm = "%s x %s" % (c["name_a"], c["name_b"])
        if p is None:
            d.append("form_condition pair row missing: " + nm)
        elif (p["form_condition"], p["form_condition_drug"], p["grade"]) != (c["form_condition"], c["form_condition_drug"], c["grade"]):
            d.append("form_condition row changed %s: (%s, %s, %s) != frozen (%s, %s, %s)" % (nm, p["form_condition"], p["form_condition_drug"], p["grade"],
                                                                                          c["form_condition"], c["form_condition_drug"], c["grade"]))
    for k in sorted(set(served) - {(c["mol_a"], c["mol_b"]) for c in truth["form_conditions"]}):
        d.append("form_condition on a pair not in the frozen truth: %s x %s -> %r" % (served[k]["name_a"], served[k]["name_b"], served[k]["form_condition"]))
    if sorted(t.release.get("signed_raised_by_regulator") or []) != sorted(truth["signed_raised_by_regulator"]):
        d.append("signed_raised_by_regulator list differs from the frozen list")
    return d


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--table", required=True)
    ap.add_argument("--write", action="store_true", help="capture and write tests/product/truth/<table_id>.json (only after V sign-off)")
    a = ap.parse_args(argv)
    if a.write:
        t = capture(a.table)
        if not t["refuted"]:
            print("refusing: table %s is not refuted" % t["table_id"]); return 2
        os.makedirs(DIR, exist_ok=True)
        json.dump(t, open(path_for(t["table_id"]), "w"), indent=1, sort_keys=True)
        print("wrote", path_for(t["table_id"]), "signed", t["n_signed"], "pairs", t["n_pairs"], "form_conditions", t["n_form_condition"])
        return 0
    diffs = compare(a.table)
    print("no frozen truth for this table" if diffs is None else ("%d differences" % len(diffs)))
    for x in diffs or []:
        print(" -", x)
    return 0 if diffs == [] else 1


if __name__ == "__main__":
    sys.exit(main())
