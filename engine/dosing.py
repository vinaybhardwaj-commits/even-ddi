"""Patient-parameter dose advice: renal, hepatic and age statements from product labels.

Additive and separate from interaction checking: nothing here reads or changes a grade or an interaction record.
Creatinine clearance, eGFR and GFR are three different measures and are never exchanged. Two values are derived
(engine/egfr.py): eGFR by CKD-EPI 2021 and creatinine clearance by Cockcroft-Gault; an answer that uses one says so.
A rule whose input is missing says "needs <input>". A rule marked check_sentence is shown with its label sentence and
never decided. Nothing here calls another system.
The rules are data (dosing_rules.json beside this module). Pure standard library.
"""
import json
import math
import os
import re
from datetime import date

from . import egfr as kidney

RULES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dosing_rules.json")
UMOL_PER_MGDL = kidney.UMOL_PER_MGDL
SCR_MGDL_MIN = 0.1  # a smaller figure is more likely another unit (mmol/L); using it would hide kidney impairment
DIAGNOSES_MAX = 100
ADULT_AGE = 18
SCR_MGDL_MAX = 25.0  # a larger figure without a unit is far more likely to be umol/L
ORGAN_ORDER = {"renal": 0, "hepatic": 1, "age": 2}
_KNOWN = ("age_years", "sex", "weight_kg", "height_cm", "serum_creatinine", "serum_creatinine_unit", "egfr", "crcl",
          "child_pugh", "pregnant", "lactating",
          "serum_creatinine_date", "potassium", "sodium", "diagnoses", "vitals")
# read by the v4 layers (engine/v4.py), not by dose advice; known only when the request asks for the layers
_KNOWN_LAYERS = ("allergies", "trimester", "flags", "as_of", "calcium_corrected_mmol_l", "qtc_ms", "bmi", "nyha_class",
          "post_void_residual_ml", "pao2_kpa", "paco2_kpa", "urine_albumin_mg_24h", "fev1_percent_predicted",
          "bmd_t_score", "vitamin_d_25oh_nmol_l")
_RANGES = {"age_years": (0, 130), "weight_kg": (0.2, 500), "height_cm": (20, 260), "egfr": (0, 250), "crcl": (0, 400),
           "potassium": (1, 12), "sodium": (80, 220)}
_ZERO_OK = frozenset(("age_years", "egfr", "crcl"))
RENAL_UNIT = {"CrCl": "mL per min", "eGFR": "mL per min per 1.73 m2"}
VITALS = {"systolic_bp": (30, 320), "diastolic_bp": (10, 220), "heart_rate": (15, 350)}
BARE_ICD10 = re.compile(r"[A-Z][0-9]{2}[0-9A-Z]?(\.[0-9A-Z]{1,4})?", re.ASCII)  # a bare string must look like a code: letter, two digits ("T2D", "A1C" are not)
ICD10 = re.compile(r"[A-Z][0-9][0-9A-Z](\.[0-9A-Z]{1,4})?", re.ASCII)
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)
# request field -> the words used in "needs ..."
WORDS = {"serum_creatinine": "serum creatinine", "age_years": "age", "sex": "sex", "weight_kg": "weight"}
INPUTS_FOR = {"eGFR": ("serum_creatinine", "age_years", "sex"),
              "CrCl": ("serum_creatinine", "age_years", "weight_kg", "sex")}


def _number(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        v = float(v)
    except OverflowError:
        return None
    return v if math.isfinite(v) else None


def _in_range(name, v):
    n = _number(v)
    lo, hi = _RANGES[name]
    if n is None or n > hi or n < lo or (n == lo and name not in _ZERO_OK):
        return None
    return n


def _scr_unit(u):
    if not isinstance(u, str):
        return None
    u = u.strip().lower().replace("µ", "u").replace("μ", "u").replace(" ", "")
    return {"mg/dl": "mg/dL", "umol/l": "umol/L", "micromol/l": "umol/L"}.get(u)


def cockcroft_gault(age_years, weight_kg, serum_creatinine_mgdl, sex):
    """Creatinine clearance in mL per min, unrounded, never below zero."""
    return max(kidney.cockcroft_gault_raw(age_years, weight_kg, serum_creatinine_mgdl, sex), 0.0)


def parse_context(ctx, layers=False, v6=False):
    """-> (patient dict, notes). A value that cannot be used is named in the notes, never guessed and never
    a reason to refuse the request. Values are not echoed in notes."""
    p, notes = {}, []
    ctx = ctx if isinstance(ctx, dict) else {}
    known = _KNOWN + _KNOWN_LAYERS if layers else _KNOWN
    unknown = [k for k in ctx if k not in known]
    if unknown:
        notes.append("%d context field(s) are not known and were not used." % len(unknown))
    given = {k: ctx[k] for k in known if ctx.get(k) is not None}

    def bad(name):
        notes.append("context.%s could not be read or is out of range; it was not used." % name)

    for k in _RANGES:
        if k in given:
            n = _in_range(k, given[k])
            if n is None:
                bad(k)
            else:
                p[k] = n
    if "sex" in given:
        s = given["sex"].strip().lower() if isinstance(given["sex"], str) else ""
        s = {"m": "male", "male": "male", "f": "female", "female": "female"}.get(s)
        if s:
            p["sex"] = s
        else:
            bad("sex")
    if "serum_creatinine" in given:
        v, unit, when = given["serum_creatinine"], given.get("serum_creatinine_unit"), given.get("serum_creatinine_date")
        if isinstance(v, dict):
            v, unit, when = v.get("value"), v.get("unit"), v.get("date", when)
        n, u = _number(v), "mg/dL" if unit is None else _scr_unit(unit)
        if n is None or n <= 0 or u is None or n > 1e6:
            bad("serum_creatinine")
        else:
            mgdl = kidney.umol_to_mgdl(n) if u == "umol/L" else n
            if mgdl > SCR_MGDL_MAX:
                notes.append("context.serum_creatinine is too high for mg/dL; send its unit. It was not used.")
            elif mgdl < SCR_MGDL_MIN:
                notes.append("context.serum_creatinine is too low to be believed in the unit given. It was not used.")
            else:
                p["serum_creatinine_mgdl"] = mgdl
                p["serum_creatinine_sent"] = "%g %s" % (n, u)
                if when is None:
                    notes.append("The serum creatinine has no date; how old it is was not judged.")
                elif _date_ok(when):
                    p["serum_creatinine_date"] = when[:10]
                    notes.append("The serum creatinine date is shown; how old it is was not judged.")
                else:
                    bad("serum_creatinine date")
    _parse_other(given, p, notes, bad, v6)
    if "child_pugh" in given:
        v = given["child_pugh"]
        if isinstance(v, str) and v.strip().upper() in ("A", "B", "C"):
            p["child_pugh_class"] = v.strip().upper()
        else:
            if isinstance(v, str) and v.strip().isdigit() and len(v.strip()) <= 2:
                v = int(v.strip())
            n = _number(v)
            if n is None or n != int(n) or not 5 <= n <= 15:
                bad("child_pugh")
            else:
                p["child_pugh_score"] = int(n)
                p["child_pugh_class"] = "A" if n <= 6 else "B" if n <= 9 else "C"
    for k in ("pregnant", "lactating"):
        if k in given:
            if isinstance(given[k], bool):
                p[k] = given[k]
            else:
                bad(k)
            if given[k] is not False:
                notes.append("Pregnancy and lactation are not checked by this service." if k == "pregnant"
                             else "Lactation is not checked by this service.")
    _derive_egfr(p, notes)
    _derive_crcl(p, notes)
    return p, notes


def _date_ok(v):
    if not isinstance(v, str) or not _DATE.fullmatch(v[:10]) or (len(v) > 10 and v[10] != "T"):
        return False
    try:
        date(int(v[:4]), int(v[5:7]), int(v[8:10]))
    except ValueError:
        return False
    return True


def _parse_other(given, p, notes, bad, v6=False):
    """Diagnoses and vitals: read and counted. No rule uses them (nor potassium or sodium) yet."""
    if "diagnoses" in given:
        got, v = [], given["diagnoses"]
        if not isinstance(v, list) or len(v) > DIAGNOSES_MAX:
            bad("diagnoses")
        else:
            wrong = 0
            diff = 0
            for d in v:
                if isinstance(d, str):
                    # V6: a bare string shaped like an ICD-10 code ("I21.9") is a code, not free text
                    d = {"code": d.strip()} if v6 and BARE_ICD10.fullmatch(d.strip().upper()) else {"text": d}
                if v6 and isinstance(d, dict) and any(str(d.get(k_)).strip().lower() not in ("", "none", "false", "no", "n", "0", "null")
                                               for k_ in ("is_differential_diagnosis", "is_differential", "differential", "differential_diagnosis")
                                               if d.get(k_) is not None):
                    diff += 1   # a differential diagnosis is a possibility, not a diagnosis: it decides nothing (, v6-cond)
                    continue
                code = d.get("code") if isinstance(d, dict) else None
                text = d.get("text") if isinstance(d, dict) else None
                code = code.strip().upper() if isinstance(code, str) else ""
                text = text.strip() if isinstance(text, str) else ""
                if code and not ICD10.fullmatch(code):
                    code, wrong = "", wrong + 1
                if code or text:
                    got.append({"code": code or None, "text": text or None})
                elif not (isinstance(d, dict) and d.get("code")):
                    wrong += 1
            p["diagnoses"] = got
            if v6 and (wrong or diff):
                p["dx_unread"] = wrong + diff
            if diff:
                notes.append("%d diagnosis entr%s flagged as a differential diagnosis %s not used." % (diff, "y" if diff == 1 else "ies", "was" if diff == 1 else "were"))
            if wrong:
                notes.append("%d diagnosis entry or code could not be read." % wrong)
    if "vitals" in given:
        v = given["vitals"]
        if not isinstance(v, dict):
            bad("vitals")
        else:
            got = {}
            for k, (lo, hi) in VITALS.items():
                if v.get(k) is not None:
                    n = _number(v[k])
                    if n is None or not lo <= n <= hi:
                        bad("vitals." + k)
                    else:
                        got[k] = n
            if any(k not in VITALS for k in v):
                notes.append("context.vitals holds fields that are not known; they were not used.")
            p["vitals"] = got
    unused = [k for k in ("potassium", "sodium", "diagnoses", "vitals") if k in p]
    if unused:
        notes.append("Accepted and not used by any rule yet: %s." % ", ".join(unused))


def _derive_egfr(p, notes):
    """p["egfr"] becomes the value the rules use: CKD-EPI 2021 computed here; when an eGFR was also sent, the LOWER
    of the two (both are shown)."""
    if "egfr" in p:
        p["egfr_supplied"] = p["egfr"]
        p["egfr_basis"] = "sent in the request"
    if missing_fields("eGFR", p):
        return
    if p["age_years"] < ADULT_AGE:
        notes.append("eGFR was not calculated: CKD-EPI 2021 is not used under %d years." % ADULT_AGE)
        return
    v = kidney.ckd_epi_2021(p["age_years"], p["serum_creatinine_mgdl"], p["sex"])
    p["egfr_computed"] = v
    if "egfr_supplied" in p and p["egfr_supplied"] < v:
        notes.append("The eGFR sent is lower than the eGFR calculated here; the rules used the one sent.")
        return
    if "egfr_supplied" in p and p["egfr_supplied"] > v:
        notes.append("The eGFR sent is higher than the eGFR calculated here; the rules used the calculated one.")
    p["egfr"] = v
    p["egfr_basis"] = "calculated by CKD-EPI 2021 from age %g years, serum creatinine %s, sex %s" % (
        p["age_years"], p["serum_creatinine_sent"].replace("/", " per "), p["sex"])


def missing_fields(measure, p):
    """The request fields still needed to calculate a measure."""
    return [k for k in INPUTS_FOR.get(measure, ()) if k != "serum_creatinine" and k not in p] + (
        ["serum_creatinine"] if measure in INPUTS_FOR and "serum_creatinine_mgdl" not in p else [])


def kidney_report(p):
    computed, cg = p.get("egfr_computed"), p.get("crcl_computed")
    needs = []
    for measure in ("eGFR", "CrCl"):
        if (computed if measure == "eGFR" else cg) is None:
            needs += ["needs " + WORDS[k] for k in missing_fields(measure, p)]
    return {"ckd_epi_2021": computed, "stage": None if computed is None else kidney.stage(computed),
            "cockcroft_gault": cg,
            "conservative": None if computed is None else (computed if cg is None else min(computed, cg)),
            "supplied": p.get("egfr_supplied"),
            "used_for_rules": ({"value": p["egfr"], "basis": p["egfr_basis"]} if "egfr" in p else None),
            "serum_creatinine_date": p.get("serum_creatinine_date"),
            "needs": sorted(set(needs))}


def _derive_crcl(p, notes):
    if "crcl" in p:
        p["crcl_basis"] = "sent in the request"
    if "serum_creatinine_mgdl" not in p:
        return
    missing = [k for k in ("age_years", "weight_kg", "sex") if k not in p]
    if missing:
        notes.append("Creatinine clearance was not calculated: %s not available." % ", ".join(missing))
        return
    if p["age_years"] < ADULT_AGE:
        notes.append("Creatinine clearance was not calculated: Cockcroft-Gault is not used under %d years." % ADULT_AGE)
        return
    if p["age_years"] >= 140:
        return
    v = kidney.cockcroft_gault(p["age_years"], p["weight_kg"], p["serum_creatinine_mgdl"], p["sex"])
    p["crcl_computed"] = v
    if "crcl" in p:
        return
    p["crcl"] = v
    p["crcl_basis"] = ("calculated by Cockcroft-Gault from age %g years, weight %g kg (actual weight as sent), "
                       "serum creatinine %s (%.3f mg per dL), sex %s" % (
                           p["age_years"], p["weight_kg"], p["serum_creatinine_sent"].replace("/", " per "),
                           p["serum_creatinine_mgdl"], p["sex"]))


def _compare(cond, x):
    lo, hi = cond.get("low"), cond.get("high")
    if lo is not None and (x < lo or (x == lo and not cond.get("low_inclusive"))):
        return False
    if hi is not None and (x > hi or (x == hi and not cond.get("high_inclusive"))):
        return False
    return True


def _age_in(age, unit):
    """Age in the rule's unit; completed years / months where the label counts in whole ones."""
    v = age * {"years": 1.0, "months": 12.0, "weeks": 365.25 / 7, "days": 365.25}[unit]
    return float(math.floor(v + 1e-9))


def _threshold_text(rule):
    c, name = rule["condition"], rule["parameter"]
    if not c["comparator"]:
        return "no number stated in this reading of the label"
    if c["comparator"] == "class":
        return "Child-Pugh class " + ", ".join(c["classes"])
    unit = c["unit"] or ""
    label = "age" if name == "age_years" else name
    if c["comparator"] == "between":
        return ("%s %s %g and %s %g %s" % (label, "at least" if c["low_inclusive"] else "above", c["low"],
                                          "at most" if c["high_inclusive"] else "below", c["high"], unit)).strip()
    sign = {"lt": "below", "lte": "at most", "gt": "above", "gte": "at least"}[c["comparator"]]
    return ("%s %s %g %s" % (label, sign, c["high"] if c["high"] is not None else c["low"], unit)).strip()


def _renal_values(p):
    out = []
    if "crcl" in p:
        out.append(("CrCl", p["crcl"]))
    if "egfr" in p:
        out.append(("eGFR", p["egfr"]))
    return out


def _show(values):
    return "; ".join("%s %.1f %s" % (n, v, RENAL_UNIT[n]) for n, v in values)


def _evaluate_condition(rule, p):
    """-> (status, patient_value dict or None, decided_by list, note). status None = condition not met."""
    organ, par, c = rule["organ"], rule["parameter"], rule["condition"]
    testable = bool(c["comparator"])
    if organ == "renal":
        have = _renal_values(p)
        wanted = [par] if par else ["eGFR", "CrCl"]
        if par == "GFR":
            wanted = ["measured GFR (not a request field)"]
        if not have:
            return ("needs_value", None, wanted,
                    "The label has renal dosing advice for this medicine and no renal value was available.")
        if not testable:
            return ("cannot_decide", {"text": _show(have)}, ["clinical judgement of renal impairment"],
                    "The label gives no testable number here. Read the sentence.")
        match = dict(have).get(par)
        if match is None:
            return ("measure_differs", {"text": _show(have)}, wanted,
                    "The label states this in %s. The value available is %s. These measures differ and one was "
                    "not used as the other." % (par, " and ".join(n for n, _ in have)))
        if not _compare(c, match):
            return None, None, [], None
        shown = {"parameter": par, "value": round(match, 1), "unit": RENAL_UNIT[par], "text": _show([(par, match)])}
        note = None
        if par == "CrCl":
            shown["basis"] = p["crcl_basis"]
            note = "Creatinine clearance was %s." % p["crcl_basis"]
        elif par == "eGFR":
            shown["basis"] = p["egfr_basis"]
            note = "eGFR was %s." % p["egfr_basis"]
        return "applies", shown, [par], note
    if organ == "hepatic":
        cls, score = p.get("child_pugh_class"), p.get("child_pugh_score")
        if cls is None:
            return ("needs_value", None, ["child_pugh"],
                    "The label has hepatic dosing advice for this medicine and no Child-Pugh value was sent.")
        shown = {"parameter": "Child-Pugh", "value": score if score is not None else cls, "unit": None,
                 "text": "Child-Pugh class %s%s" % (cls, "" if score is None else " (score %d)" % score)}
        if not testable:
            return ("cannot_decide", shown, ["clinical judgement of hepatic impairment"],
                    "The label gives no Child-Pugh class for this statement. Read the sentence.")
        if c["comparator"] == "class":
            return ("applies", shown, ["child_pugh"], None) if cls in c["classes"] else (None, None, [], None)
        if score is not None:
            return ("applies", shown, ["child_pugh"], None) if _compare(c, score) else (None, None, [], None)
        lo, hi = {"A": (5, 6), "B": (7, 9), "C": (10, 15)}[cls]
        got = {_compare(c, s) for s in range(lo, hi + 1)}
        if got == {True}:
            return "applies", shown, ["child_pugh"], None
        if got == {False}:
            return None, None, [], None
        return ("cannot_decide", shown, ["Child-Pugh score"],
                "The label states a score and the class sent covers values on both sides. Send the score.")
    age = p.get("age_years")
    if age is None:
        return ("needs_value", None, ["age_years"],
                "The label has age-related dosing advice for this medicine and no age was sent.")
    shown = {"parameter": "age_years", "value": age, "unit": "years", "text": "age %g years" % age}
    if not testable:
        return ("cannot_decide", shown, ["clinical judgement of age group"],
                "The label gives no age limit in this reading. Read the sentence.")
    if _compare(c, _age_in(age, c["unit"])):
        return "applies", shown, ["age_years"], None
    return None, None, [], None


def evaluate(rule, p):
    """One rule against one patient -> (status, patient_value, decided_by, notes) or None when the rule is not for
    this patient. An adult rule is never applied to a child, nor a child's rule to an adult."""
    if rule["action"] == "check_sentence":  # shown whenever the medicine is there; no patient value decides it
        return "check_sentence", None, [], ["This statement is not decided by this service. Read the label sentence."
                                            ] + rule["caveats"]
    age, who, c = p.get("age_years"), rule["applies_to"], rule["condition"]
    child = age is not None and age < ADULT_AGE
    if (who == "child" and age is not None and not child) or (who == "elderly" and child):
        return None
    # an age rule with a stated limit and no stated population is decided by its own limit
    own_limit = rule["organ"] == "age" and who == "not_stated" and bool(c["comparator"])
    if child and rule["organ"] == "age" and who == "adult":
        return None
    status, value, decided_by, note = _evaluate_condition(rule, p)
    if status is None:
        return None
    notes = [note] if note else []
    if child and who in ("adult", "not_stated") and not own_limit:
        if status != "needs_value":
            status = "not_for_this_age_group"
            notes.append("The patient is under %d. This statement is %s, so it was not applied." % (
                ADULT_AGE, "for adults" if who == "adult" else "not stated to cover children"))
    elif age is None and rule["organ"] != "age":
        if who == "child":
            status = "needs_value"
            decided_by = ["age_years"] + [d for d in decided_by if d != "age_years"]
            notes.append("This statement is for children and no age was sent.")
        elif status == "applies" and who != "adult_and_child":
            status = "applies_if_adult"
            decided_by = ["age_years"]
            notes.append("No age was sent. Do not use this for a child without checking the label.")
    if status in ("applies", "applies_if_adult") and who == "elderly" and rule["organ"] != "age":
        notes.append("The sentence is about older patients.")
        status = "check_sentence"
    if status in ("applies", "applies_if_adult") and rule["caveats"]:
        status = "check_sentence"
        notes.append("The number matches, but the sentence has conditions this service did not test.")
    return status, value, decided_by, notes + rule["caveats"]


def needs(status, decided_by, p):
    """-> ("needs <input>" or None, request fields that would supply it)."""
    if status == "applies_if_adult":
        return "needs age", ["age_years"]
    if status == "cannot_decide" and decided_by == ["Child-Pugh score"]:
        return "needs Child-Pugh score", ["child_pugh"]
    if status not in ("needs_value", "measure_differs"):
        return None, []
    words, fields = [], []
    for d in decided_by:
        if d == "age_years":
            words.append("age"); fields.append("age_years")
        elif d == "child_pugh":
            words.append("Child-Pugh"); fields.append("child_pugh")
        elif d.startswith("measured GFR"):
            words.append("measured GFR")
        else:
            words.append(d)
            fields += [f for f in ["egfr" if d == "eGFR" else "crcl"] + missing_fields(d, p) if f not in fields]
    return "needs " + " or ".join(words), fields


class Advisor:
    def __init__(self, path=RULES_FILE, merged=None):
        """merged: {molecule id: the id it is merged into}, as the interaction engine holds it."""
        with open(path, encoding="utf-8") as f:
            rules = json.load(f)["rules"]
        self._merged = merged or {}
        self._by_mol = {}
        for r in rules:
            self._by_mol.setdefault(self._merged.get(r["mol_id"], r["mol_id"]), []).append(r)

    def advise(self, lines, context=None, local_kinds=None, layers=False):
        """lines: the resolved lines [{line_id, ingredients}] -> (dose_advice list, context report or None).
        local_kinds: {line_id: kind} for lines judged to be local products."""
        p, notes = parse_context(context, layers)
        out = []
        for ln in lines:
            seen = set()
            for ing in ln.get("ingredients") or []:
                mol = int(ing["mol_id"])
                key = self._merged.get(mol, mol)
                if key in seen:
                    continue
                seen.add(key)
                for r in self._by_mol.get(key, ()):
                    got = evaluate(r, p)
                    if got is None:
                        continue
                    status, value, decided_by, why = got
                    need, fields = needs(status, decided_by, p)
                    kind = (local_kinds or {}).get(ln["line_id"])
                    if kind:
                        why = why + ["This line is a local product; the label sentence may be for another form."]
                        if status in ("applies", "applies_if_adult"):
                            status = "check_sentence"
                    c = r["condition"]
                    out.append({
                        "line_id": ln["line_id"], "mol_id": mol, "name": ing.get("name") or r["molecule"],
                        "organ": r["organ"], "status": status, "needs": need, "missing_fields": fields,
                        "parameter": r["parameter"],
                        "patient_value": value, "decided_by": decided_by,
                        "threshold": {"comparator": c["comparator"], "low": c["low"], "high": c["high"],
                                      "low_inclusive": c["low_inclusive"], "high_inclusive": c["high_inclusive"],
                                      "classes": list(c["classes"]) if c["classes"] else None, "unit": c["unit"],
                                      "text": _threshold_text(r)},
                        "action": r["action"], "action_value": r["action_value"], "action_unit": r["action_unit"],
                        "applies_to": r["applies_to"], "label_severity": r["label_severity"],
                        "note": " ".join(why) or None, "evidence_quote": r["evidence_quote"],
                        "source": dict(r["source"]), "confidence": r["confidence"],
                        "two_readers_agree": r["two_readers_agree"], "single_reader": r["single_reader"]})
        out.sort(key=lambda a: (a["line_id"], ORGAN_ORDER[a["organ"]], a["mol_id"]))
        if context is None:
            return out, None
        report = {"used": dict({k: p[k] for k in ("age_years", "sex", "weight_kg", "height_cm", "egfr",
                                                  "child_pugh_class", "child_pugh_score", "pregnant", "lactating",
                                                  "potassium", "sodium", "vitals") if k in p},
                               **({"diagnoses_read": len(p["diagnoses"])} if "diagnoses" in p else {})),
                  "kidney_function": kidney_report(p),
                  "creatinine_clearance": ({"value": round(p["crcl"], 1), "unit": RENAL_UNIT["CrCl"],
                                            "basis": p["crcl_basis"]} if "crcl" in p else None),
                  "notes": notes + ["Dose advice covers only some label statements. No entry does not mean that no "
                                    "adjustment is needed."]}
        return out, report
