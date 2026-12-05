#!/usr/bin/env python3
"""Compiles the V4 data pack (kept outside the code tree) from the reviewed input folders. Deterministic; no network.

usage: build_v4_data.py GERI-RULES.json ALLERGY-CONSENSUS.csv MOLECULE-CLASSES.csv POP-CONSENSUS.csv molecules.csv OUT_DIR
       build_v4_data.py --from-json JSON_DIR OUT_DIR      (v4_geri.json, v4_allergy.json, v4_population.json)
Reader columns, hospital use counts and mapping notes are not carried into the output.
"""
import csv
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ddipack import v4data  # noqa: E402
from engine.v4 import CLASS_ALIASES, tnorm  # noqa: E402

# class key -> ATC prefixes that make a molecule a member of it (WHO ATC, as held in the table's molecules.csv)
CLASS_ATC = {
    "penicillin": ("J01CA", "J01CE", "J01CF", "J01CR"),
    "cephalosporin": ("J01DB", "J01DC", "J01DD", "J01DE", "J01DI01", "J01DI02", "J01DI54"),
    "carbapenem": ("J01DH",),
    "betalactam": ("J01CA", "J01CE", "J01CF", "J01CR", "J01CG", "J01DB", "J01DC", "J01DD", "J01DE", "J01DF",
                   "J01DH", "J01DI"),
    "nsaid": ("M01AA", "M01AB", "M01AC", "M01AE", "M01AG", "M01AH", "M01AX01", "M01AX17", "M02AA"),
    "salicylate": ("N02BA",),
    "sulfonamide": ("J01EB", "J01EC", "J01ED", "J01EE", "D06BA01", "S01AB04", "A07EC01"),
    "quinolone": ("J01M",),
    "fluoroquinolone": ("J01MA",),
    "macrolide": ("J01FA",),
    "tetracycline": ("J01AA",),
    "aminoglycoside": ("J01GA", "J01GB"),
    "nitroimidazole": ("J01XD", "P01AB"),
    "rifamycin": ("J04AB02", "J04AB04", "J04AB05", "A07AA11"),
    "echinocandin": ("J02AX04", "J02AX05", "J02AX06"),
    "azole antifungal": ("J02AB", "J02AC"),
    "opioid": ("N02A", "N07BC02", "N07BC03", "R05DA04", "N01AH"),
    "ace inhibitor": ("C09AA",),
    "thiazide": ("C03AA", "C03BA"),
    "benzodiazepine": ("N05BA", "N05CD", "N03AE01"),
    "barbiturate": ("N05CA", "N03AA02", "N03AA03"),
    "phenothiazine": ("N05AA", "N05AB", "N05AC", "R06AD02"),
    "tricyclic": ("N06AA",),
    "platinum": ("L01XA",),
    "taxane": ("L01CD",),
    "bisphosphonate": ("M05BA",),
    "substituted benzimidazole": ("A02BC",),
    "thienopyridine": ("B01AC04", "B01AC05", "B01AC22"),
}
# ATC codes the table's molecules.csv lacks
ATC_FIX = {"403": "J01DH51"}  # imipenem
EPC_CLASS = {"Nonsteroidal Anti-inflammatory Drug [EPC]": "nsaid"}


def rows(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def geri(path):
    with open(path, encoding="utf-8") as f:
        g = json.load(f)
    drop = {"rx_180d", "on_missing", "score_sources"}
    out = []
    for r in g["rules"]:
        r = {k: v for k, v in r.items() if k not in drop}
        r["drugs"] = [{"mol_id": d["mol_id"], "molecule": d["molecule"]} for d in r["drugs"]]
        if r["source"].startswith("v4allergy"):
            r["source"], r["version"] = "proposed duplicate group (not printed in STOPP A3)", "proposed, unreviewed"
        r["version"] = re.sub(r"; doi [^)]*", "", r["version"])  # the journal reference identifies the edition
        r["version"] = re.sub(r"; see \S+ SOURCES\.md", "", r["version"])
        if "caveat" in r:
            r["caveat"] = r["caveat"].replace("per brief, ", "").replace("per brief ", "")
        r.pop("verbatim_note", None)
        if "held" in r:
            r["held"] = "aspirin counts as an NSAID here only when the flag says it is taken as one"
        out.append(r)
    return {"input_sha256": sha(path), "concepts": g["concepts"], "rules": out}


def allergy(cons, classes, molecules):
    mols = rows(molecules)
    members = {k: set() for k in CLASS_ATC}
    for m in mols:
        codes = [c for c in (m.get("atc_codes") or "").split(";") if c]
        codes += [ATC_FIX[m["mol_id"]]] if m["mol_id"] in ATC_FIX else []
        for k, prefixes in CLASS_ATC.items():
            if any(c.startswith(prefixes) for c in codes):
                members[k].add(int(m["mol_id"]))
    for r in rows(classes):
        for epc, k in EPC_CLASS.items():
            if epc in r["pharm_class_epc"]:
                members[k].add(int(r["mol_id"]))
    by_name = {}
    for m in mols:
        by_name.setdefault(tnorm(m["preferred_name"]), []).append(int(m["mol_id"]))
    facts = {}
    for r in rows(cons):
        key = CLASS_ALIASES.get(r["target_key"], r["target_key"])
        f = {"target": key, "as_written": r["cross_reactive_with"], "target_type": r["target_type"],
             "target_mols": [] if key in members else sorted(by_name.get(key, [])),
             "strength": r["strength"], "negated": r["negated"] == "True", "sentence": r["sentence"],
             "section": r["section"], "doc_id": r["doc_id"], "url": r["url"], "effective_date": r["effective_date"]}
        facts.setdefault(str(int(r["mol_id"])), []).append(f)
    return {"input_sha256": sha(cons), "members": {k: sorted(v) for k, v in members.items()}, "facts": facts,
            "names": {str(int(m["mol_id"])): m["preferred_name"] for m in mols}}


def population(path):
    out, seen = {}, set()
    for r in rows(path):
        if r["translation"]:  # D-121 5: a statement that is not in English (it carries a translation) is not shipped
            continue
        k = (r["mol_id"], r["population"], r["statement"], r["trimester_or_age_key"], r["sentence"])
        if k in seen:
            continue
        seen.add(k)
        out.setdefault(str(int(r["mol_id"])), []).append(
            {"population": r["population"], "statement": r["statement"], "qualifier": r["trimester_or_age_key"],
             "trimester_or_age": r["trimester_or_age"], "sentence": r["sentence"],
             "translation": r["translation"] or None, "source": r["source"], "section": r["section"],
             "doc_id": r["doc_id"], "url": re.sub(r"\s", "", r["url"]), "effective_date": r["effective_date"] or None,
             "fact_id": r["fact_id"]})
    return {"input_sha256": sha(path), "statements": out}


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main(argv):
    if argv[:1] == ["--from-json"]:
        src, out = argv[1:]
        g, a, p = (load_json(os.path.join(src, "v4_%s.json" % n)) for n in ("geri", "allergy", "population"))
    else:
        gp, ap, cp, pp, mp, out = argv
        g, a, p = geri(gp), allergy(ap, cp, mp), population(pp)
    r = v4data.write(g, a, p, out)
    print("%s file_sha256=%s content_sha256=%s size=%d" % (r["out"], r["sha256"], r["content_sha256"], r["size"]))


if __name__ == "__main__":
    main(sys.argv[1:])
