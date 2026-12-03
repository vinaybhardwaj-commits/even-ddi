"""Builds the schema-exact fixture table tests/fixtures/tests_table/ (DDI-TABLE-SCHEMA-v1). Deterministic."""
import csv, hashlib, json, os, sys

MOLS = ["warfarin", "aspirin", "ibuprofen", "clarithromycin", "simvastatin", "amiodarone", "sertraline", "tramadol",
        "linezolid", "sildenafil", "isosorbide mononitrate", "methotrexate", "trimethoprim", "digoxin", "verapamil",
        "metformin", "amlodipine", "paracetamol", "omeprazole", "clopidogrel", "ciprofloxacin", "calcium carbonate",
        "levothyroxine", "ondansetron", "haloperidol", "fluconazole", "phenytoin", "lithium", "enalapril",
        "spironolactone", "potassium chloride", "tetracycline", "mupirocin"]
ID = {n: i + 1 for i, n in enumerate(MOLS)}
# (a, b, grade, basis, signed, cond, cond_drug, action)
PAIRS = [
    ("warfarin", "aspirin", "major", "signed_v", True, "", "", "avoid"),
    ("warfarin", "ibuprofen", "major", "signed_v", True, "", "", "avoid"),
    ("warfarin", "clarithromycin", "major", "rule_signed", True, "", "", "monitor"),
    ("warfarin", "amiodarone", "major", "signed_v", True, "", "", "change_dose"),
    ("warfarin", "fluconazole", "major", "regulator", True, "", "", "change_dose"),
    ("warfarin", "paracetamol", "minor", "signed_v", True, "", "", "monitor"),
    ("aspirin", "ibuprofen", "moderate", "signed_v", True, "", "", "separate_timing"),
    ("aspirin", "clopidogrel", "moderate", "draft_v3", False, "", "", "monitor"),
    ("ibuprofen", "methotrexate", "major", "signed_v", True, "systemic_only", "ibuprofen", "avoid"),
    ("ibuprofen", "enalapril", "moderate", "source_stated", False, "", "", "monitor"),
    ("clarithromycin", "simvastatin", "contraindicated", "signed_v", True, "", "", "avoid"),
    ("simvastatin", "amiodarone", "major", "rule_signed", True, "", "", "cap_dose"),
    ("simvastatin", "verapamil", "major", "rule_signed_net", True, "", "", "cap_dose"),
    ("simvastatin", "amlodipine", "moderate", "source_stated", False, "", "", "cap_dose"),
    ("simvastatin", "fluconazole", "major", "regulator", False, "", "", "avoid"),
    ("amiodarone", "digoxin", "major", "signed_v", True, "", "", "change_dose"),
    ("amiodarone", "haloperidol", "major", "rule_signed", True, "", "", "avoid"),
    ("amiodarone", "ondansetron", "major", "rule_signed", True, "", "", "avoid"),
    ("amiodarone", "phenytoin", "moderate", "draft_v3", False, "iv_only", "phenytoin", "monitor"),
    ("sertraline", "tramadol", "major", "signed_v", True, "", "", "avoid"),
    ("sertraline", "linezolid", "contraindicated", "signed_v", True, "", "", "avoid"),
    ("sertraline", "clopidogrel", "minor", "imputed_class", False, "", "", "none"),
    ("sertraline", "ondansetron", "moderate", "rule_signed", False, "", "", "monitor"),
    ("tramadol", "linezolid", "major", "signed_v", True, "", "", "avoid"),
    ("tramadol", "ondansetron", "moderate", "source_stated", False, "", "", "monitor"),
    ("sildenafil", "isosorbide mononitrate", "contraindicated", "signed_v", True, "", "", "avoid"),
    ("methotrexate", "trimethoprim", "major", "signed_v", True, "", "", "avoid"),
    ("trimethoprim", "enalapril", "moderate", "source_stated", False, "", "", "monitor"),
    ("digoxin", "verapamil", "major", "signed_v", True, "", "", "change_dose"),
    ("digoxin", "spironolactone", "minor", "source_stated", False, "", "", "monitor"),
    ("verapamil", "phenytoin", "minor", "source_stated", False, "", "", "monitor"),
    ("metformin", "ciprofloxacin", "moderate", "source_stated", False, "", "", "monitor"),
    ("omeprazole", "clopidogrel", "major", "regulator", True, "", "", "avoid"),
    ("omeprazole", "ciprofloxacin", "minor", "source_stated", False, "", "", "none"),
    ("clopidogrel", "fluconazole", "moderate", "source_stated", False, "", "", "monitor"),
    ("ciprofloxacin", "calcium carbonate", "moderate", "policy_v_signed", False, "solid_oral_only", "ciprofloxacin", "separate_timing"),
    ("ciprofloxacin", "tetracycline", "minor", "source_stated", False, "", "", "none"),
    ("calcium carbonate", "levothyroxine", "moderate", "policy_v_signed", False, "oral_only", "levothyroxine", "separate_timing"),
    ("calcium carbonate", "tetracycline", "moderate", "source_stated", False, "oral_only", "tetracycline", "separate_timing"),
    ("haloperidol", "lithium", "major", "signed_v", True, "", "", "monitor"),
    ("haloperidol", "ondansetron", "major", "rule_signed", True, "", "", "avoid"),
    ("lithium", "enalapril", "major", "signed_v", True, "", "", "change_dose"),
    ("lithium", "spironolactone", "moderate", "source_stated", False, "", "", "monitor"),
    ("enalapril", "spironolactone", "major", "signed_v", True, "", "", "monitor"),
    ("enalapril", "potassium chloride", "major", "signed_v", True, "", "", "monitor"),
    ("spironolactone", "potassium chloride", "contraindicated", "signed_v", True, "", "", "avoid"),
    # insufficient: must never alert
    ("aspirin", "metformin", "insufficient", "source_stated", False, "", "", "none"),
    ("amlodipine", "levothyroxine", "insufficient", "source_stated", False, "", "", "none"),
    ("omeprazole", "tetracycline", "insufficient", "source_stated", False, "", "", "none"),
    ("sildenafil", "amlodipine", "insufficient", "source_stated", False, "", "", "none"),
    ("phenytoin", "lithium", "insufficient", "source_stated", False, "", "", "none"),
    ("metformin", "potassium chloride", "insufficient", "source_stated", False, "", "", "none"),
]
BRANDS = [("Coumadin 5 mg tablet", "coumadin", "tablet", "oral", ["warfarin"]),
          ("Brufen 400 mg tablet", "brufen", "tablet", "oral", ["ibuprofen"]),
          ("Zocor 20 mg tablet", "zocor", "tablet", "oral", ["simvastatin"]),
          ("Zoloft 50 mg tablet", "zoloft", "tablet", "oral", ["sertraline"]),
          ("Bactroban ointment", "bactroban", "ointment", "topical", ["mupirocin"]),
          ("Cipro 500 mg tablet", "cipro", "tablet", "oral", ["ciprofloxacin"]),
          ("Dilantin injection", "dilantin", "injection", "iv", ["phenytoin"])]
RAISED = {("sertraline", "tramadol"): "contraindicated"}  # signed major, exported contraindicated by regulator (D-27 style)
NON_DRUG = ["water", "normal saline", "diet", "rest", "physiotherapy"]


def light(s):
    return " ".join("".join(c if c.isalnum() else " " for c in s.lower()).split())


def w(d, name, header, rows):
    with open(os.path.join(d, name), "w", newline="", encoding="utf-8") as f:
        cw = csv.writer(f, lineterminator="\n")
        cw.writerow(header)
        cw.writerows(rows)


# even mol_ids carry an ATC code in every local set (skin D, eye S01, ear S02, nose R01A, vaginal G01, mouth A01), so the fixture has local-capable molecules
LOCAL_ATC_FIXTURE = "D07AA02;S01BA01;S02CA01;R01AD05;G01AA01;A01AB09"


def build(d):
    os.makedirs(d, exist_ok=True)
    w(d, "molecules.csv", ["mol_id", "preferred_name", "status", "atc_codes", "class_tags", "on_formulary", "systemic_on_formulary"],
      [[ID[n], n, "anchored_rxnorm", LOCAL_ATC_FIXTURE if ID[n] % 2 == 0 else "", "", "true", "false" if n == "mupirocin" else "true"] for n in MOLS])
    al = [(light(n), ID[n], "preferred", "") for n in MOLS]
    al += [(b[1], ID[b[4][0]], "brand_generic", "") for b in BRANDS]
    al += [("paracetamol", ID["paracetamol"], "rxnorm", ""), ("acetaminophen", ID["paracetamol"], "rxnorm", ""),
           ("dolo", ID["paracetamol"], "confirmed_fix", "physician (V)")]
    w(d, "aliases.csv", ["alias_light", "mol_id", "kind", "confirmed_by"], sorted(set(al), key=lambda r: (r[0], r[1])))
    w(d, "interaction_links.csv", ["from_name_light", "to_mol_id", "ruled_by", "note"],
      [["warfarin sodium", ID["warfarin"], "physician (V)", "for interaction checks; not a molecule merge"]])
    w(d, "non_drug_terms.csv", ["term_light"], [[t] for t in NON_DRUG])
    w(d, "brands.csv", ["product_id", "brand_name", "brand_light", "form", "route"],
      [[i + 1, b[0], light(b[0]), b[2], b[3]] for i, b in enumerate(BRANDS)])
    w(d, "brand_ingredients.csv", ["product_id", "mol_id", "strength_text"],
      [[i + 1, ID[m], ""] for i, b in enumerate(BRANDS) for m in b[4]])
    w(d, "formulary_items.csv", ["item_code", "item_text", "item_light", "form", "route", "mol_ids", "unresolved_reason"],
      [["F001", "TAB WARFARIN 5MG", "tab warfarin 5mg", "tablet", "oral", ID["warfarin"], ""],
       ["F002", "INJ PHENYTOIN 250MG", "inj phenytoin 250mg", "injection", "iv", ID["phenytoin"], ""],
       ["F003", "SYP LITHIUM", "syp lithium", "syrup", "oral", ID["lithium"], ""],
       ["F004", "MISC WOUND KIT", "misc wound kit", "", "", "", "no_match"]])
    pr = []
    for a, b, g, basis, sg, cond, cd, act in PAIRS:
        ma, mb = sorted((ID[a], ID[b]))
        na = MOLS[ma - 1]; nb = MOLS[mb - 1]
        sg_grade = g
        g = RAISED.get((a, b), g)
        pr.append([ma, mb, na, nb, g, basis, str(sg).lower(), "R-%d-%d" % (ma, mb) if sg else "", "P1" if basis.startswith("policy") else "",
                   g, "", "mech " + na + "/" + nb, act, "%s: %s with %s" % (act, na, nb), cond, ID[cd] if cd else "",
                   "false", "ev%d" % (ma * 100 + mb)])
    SIGNED_GRADE = {(ID[a] if ID[a] < ID[b] else ID[b], max(ID[a], ID[b])): g for a, b, g, _, sg, *_ in PAIRS}
    pr.sort(key=lambda r: (r[0], r[1]))
    assert len({(r[0], r[1]) for r in pr}) == len(pr)
    w(d, "pairs.csv", ["mol_a", "mol_b", "name_a", "name_b", "grade", "grade_basis", "signed", "rule_ids", "policy_id", "source_level",
                       "regulator_level", "mechanism", "action", "action_text", "form_condition", "form_condition_drug", "review_v", "evidence"], pr)
    w(d, "class_rules.csv", ["rule_id", "class_a", "class_b", "grade", "action_text", "signed"], [])
    w(d, "signed_set.csv", ["mol_a", "mol_b", "name_a", "name_b", "signed_grade", "signed_by", "signed_on", "sheet"],
      [[r[0], r[1], r[2], r[3], SIGNED_GRADE[(r[0], r[1])], "physician (V)", "2026-12-01", "s1"] for r in pr if r[6] == "true"])
    files = sorted(os.listdir(d))
    sha = {f: hashlib.sha256(open(os.path.join(d, f), "rb").read()).hexdigest() for f in files if f != "RELEASE.json"}
    rel = {"table_id": "ddi-table-v0.9-f1a7e570", "schema": "DDI-TABLE-SCHEMA-v1", "kb_version": "fixture", "merge_commit": "none",
           "build_hash": "f1a7e570", "created_ist": "2026-12-02 00:00", "refuted": False, "refutation_path": "",
           "signed_raised_by_regulator": ["%s + %s: signed %s, exported %s" % (a, b, SIGNED_GRADE[(min(ID[a], ID[b]), max(ID[a], ID[b]))], g) for (a, b), g in sorted(RAISED.items())],
           "counts": {"pairs": len(pr), "signed": sum(1 for r in pr if r[6] == "true")}, "basis_vocab": sorted({p[3] for p in PAIRS}),
           "form_condition_vocab": ["solid_oral_only", "oral_only", "systemic_only", "iv_only"], "sha256": sha}
    with open(os.path.join(d, "RELEASE.json"), "w") as f:
        json.dump(rel, f, indent=1, sort_keys=True)


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "fixtures", "tests_table")
    build(d)
    from . import truth  # the fixture's own frozen truth (used by the unit tests only)
    t = truth.capture(d)
    os.makedirs(truth.DIR, exist_ok=True)
    json.dump(t, open(truth.path_for(t["table_id"]), "w"), indent=1, sort_keys=True)
