"""Pair context rules (Veda, veda_review.md and logic review Q6/Q10/Q13/Q19; approved by Vinay Bhardwaj 14 Dec 2026).

A context rule may raise or lower the grade of one pair from the dose, frequency and other lines of the prescription.
Each change carries a rule id and a reason in the grade trail. A dose that cannot be read keeps the higher branch.
The daily dose of a drug is summed over every line of the prescription that holds it (fixed-dose combinations too).
"""
import re

from . import dose_rules as D
from . import grading as G

_SINGLE = re.compile(r"\b(?:stat|single dose|one dose|1 dose|once only|one time|only once|kit)\b", re.I)
_WEEKLY = re.compile(r"\b(?:weekly|once a week|per week|/week|every week|twice a week|thrice a week|three times a week|biweekly)\b", re.I)


def _ctx():
    return G.policy()["context"]


def _ids(engine, key):
    return G.names(engine).many(_ctx()[key])


def total_daily(lines, mol, only=None, once_daily=False):
    """mg/day of mol over the prescription (None when any holding line is unreadable). once_daily: a statin line with a
    strength but no schedule is read as one dose a day (statins are taken once daily)."""
    use = lines if G.on("daily_dose_sum_across_lines") or only is None else [only]
    tot, seen = 0.0, False
    for ln in use:
        if not any(int(i["mol_id"]) == mol for i in ln.get("ingredients") or []):
            continue
        if ln.get("item_status") in ("stopped", "held"):
            continue
        seen = True
        d = D.daily_mg(ln, mol)
        if d is None and once_daily and D.schedule(ln) is None:
            d = D.per_dose_mg(ln, mol)
        if d is None:
            return None
        tot += d
    return tot if seen else None


def _text(ln):
    rx = ln.get("rx") or {}
    return " ".join(str(x) for x in (rx.get("text"), rx.get("frequency"), rx.get("dosage"), ln.get("duration"),
                                     " ".join(str(w) for w in ln.get("written") or () if w)) if x)


def _set(a, grade, text, rule, reason):
    before = a["grade"]
    a["grade"] = grade
    a["action_text"] = text
    a["text_basis"] = "context_rule"
    a.setdefault("rule_ids", [])
    a["rule_ids"] = list(a["rule_ids"]) + [rule]
    a["context_rule"] = rule
    if grade == "contraindicated":
        a["action"] = "avoid"
    elif a.get("action") in (None, "", "none", "avoid"):
        a["action"] = "review" if grade == "major" else "monitor"
    a["action_missing"] = False
    G.trail(a, "6_context", before, grade, rule, reason)
    return a


def apply(engine, a, by_lid, lines, context):
    """Apply at most one context rule to alert a (in place)."""
    if not G.on("context_rules"):
        return a
    k = (a["mol_a"], a["mol_b"])
    la, lb = by_lid.get(str(a["line_a"])), by_lid.get(str(a["line_b"]))
    if la is None or lb is None:
        return a
    line_of = {k[0]: la, k[1]: lb}
    ids = lambda nm: G.names(engine).ids(nm)  # noqa: E731

    def pair(xs, ys):
        X, Y = (G.names(engine).many(xs) if isinstance(xs, (list, tuple)) else xs), (G.names(engine).many(ys) if isinstance(ys, (list, tuple)) else ys)
        if k[0] in X and k[1] in Y:
            return k[0], k[1]
        if k[1] in X and k[0] in Y:
            return k[1], k[0]
        return None
    age = (context or {}).get("age_years") if isinstance(context, dict) else None

    # CTX-01 domperidone + fluconazole (veda_review pair 1; logic review Q19)
    p = pair(["domperidone"], ["fluconazole"])
    if p:
        dom, flu = p
        fl = line_of[flu]
        ft = _text(fl)
        flu_daily = total_daily(lines, flu, fl)
        sched = D.administrations(fl)
        single = bool(_SINGLE.search(ft))
        weekly = bool(_WEEKLY.search(ft))
        repeat = (not single and not weekly and flu_daily is not None and flu_daily >= 200
                  and sched is not None and sched >= 1 and G.duration_days(fl.get("duration")) not in (None, 1))
        repeat = repeat or (not single and not weekly and sched is not None and sched >= 2)
        dom_daily = total_daily(lines, dom, line_of[dom])
        if dom_daily is None:
            n = D.administrations(line_of[dom])
            dom_over = n is None or n >= 2      # no unit of domperidone holds more than 30 mg
        else:
            dom_over = dom_daily > 30
        qt = _ids(engine, "qt_known_risk") - ids("domperidone") - ids("fluconazole") - ids("azithromycin")
        other_qt = any(int(i["mol_id"]) in qt for ln in lines if ln.get("item_status") not in ("stopped", "held")
                       for i in ln.get("ingredients") or [])
        reasons = []
        if repeat:
            reasons.append("fluconazole on more than one day")
        if dom_over:
            reasons.append("domperidone above 30 mg a day (or its dose is not stated)")
        if not isinstance(age, (int, float)) or age >= 60:
            reasons.append("age 60 or over, or age not given")
        if other_qt:
            reasons.append("another QT-prolonging drug on the prescription")
        if reasons:
            return _set(a, "contraindicated", "Do not combine: domperidone with fluconazole (%s). Stop domperidone for the "
                        "antifungal course; a PPI alone usually suffices." % "; ".join(reasons), "CTX-01",
                        "conditional contraindication: " + "; ".join(reasons))
        return _set(a, "major", "Fluconazole single dose with domperidone: CYP3A4 and QT effect small but present. Avoid a second "
                    "fluconazole dose within 7 days. Stop domperidone if it is not needed. State the fluconazole duration.",
                    "CTX-01", "single or weekly fluconazole, domperidone at most 30 mg a day, age under 60, no other QT drug")

    # CTX-02 fibrate + rosuvastatin (veda_review pair 2)
    p = pair(["rosuvastatin"], _ctx()["fibrates"])
    if p:
        ros, fib = p
        rd = total_daily(lines, ros, line_of[ros], once_daily=True)
        gem = fib in ids("gemfibrozil")
        fd = total_daily(lines, fib, line_of[fib])
        if rd is not None and rd >= 40:
            return _set(a, "contraindicated", "Rosuvastatin 40 mg a day with a fibrate is contraindicated (Asian patients).",
                        "CTX-02", "rosuvastatin total %.0f mg/day" % rd)
        if rd is None:
            return _set(a, "major", "Rosuvastatin with a fibrate: the rosuvastatin dose is not stated; 40 mg a day is contraindicated, "
                        "20 mg or less is moderate. Confirm the dose.", "CTX-02", "rosuvastatin dose unknown")
        if gem:
            return _set(a, "major", "Gemfibrozil raises rosuvastatin exposure: avoid, or keep rosuvastatin at 10 mg or less.",
                        "CTX-02", "gemfibrozil")
        if rd > 20 or (fd is not None and fd > 160 and fib in ids("fenofibrate")):
            return _set(a, "major", "Rosuvastatin above 20 mg a day, or more than one fenofibrate source: check for duplicate lines.",
                        "CTX-02", "rosuvastatin %.0f mg/day; fibrate %s mg/day" % (rd, "?" if fd is None else "%.0f" % fd))
        return _set(a, "moderate", "Rosuvastatin 20 mg a day or less with fenofibrate: accepted combination; monitor for muscle symptoms.",
                    "CTX-02", "rosuvastatin %.0f mg/day with one fenofibrate source" % rd)

    # CTX-03 atorvastatin + itraconazole / clarithromycin (veda_review pair 21)
    p = pair(["atorvastatin"], _ctx()["strong_3a4_atorva"])
    if p and a["grade"] in ("contraindicated", "major", "moderate"):
        at = p[0]
        d = total_daily(lines, at, line_of[at], once_daily=True)
        if d is not None and d <= 20:
            return _set(a, "moderate", "Atorvastatin 20 mg a day or less with itraconazole or clarithromycin: within the label cap; "
                        "watch for muscle symptoms.", "CTX-03", "atorvastatin %.0f mg/day" % d)
        return _set(a, "major", "Atorvastatin above 20 mg a day (or dose not stated) with itraconazole or clarithromycin: reduce to "
                    "20 mg or pause it during the course.", "CTX-03", "atorvastatin above 20 mg/day or unknown")

    # CTX-04 linezolid + tricyclic (veda_review pairs 13, 15)
    p = pair(["linezolid"], _ctx()["tricyclics"])
    if p and G.on("fda_crosscheck"):
        return a                # withdrawn by Veda's FDA cross-check: the tricyclic labels contraindicate MAOIs (section 4)
    if p:
        tca = p[1]
        d = total_daily(lines, tca, line_of[tca])
        if d is not None and d <= 25:
            return _set(a, "major", "Low-dose tricyclic with linezolid: avoid if another option exists; if both are needed keep the low "
                        "dose and watch for serotonin toxicity during the linezolid course.", "CTX-04", "tricyclic %.0f mg/day" % d)
        return a

    # CTX-05 azithromycin / roxithromycin + ergot: major, not contraindicated (veda_review pair 17)
    p = pair(_ctx()["weak_macrolides"], _ctx()["ergots"])
    if p and a["grade"] == "contraindicated":
        return _set(a, "major", "Azithromycin is a weak CYP3A4 inhibitor: avoid with ergots (theoretical ergotism); use a non-ergot "
                    "migraine drug or a non-macrolide antibiotic.", "CTX-05", "weak CYP3A4 inhibitor")

    # CTX-06 two long-acting beta-agonists: duplicate class, major (veda_review pair 19)
    p = pair(_ctx()["labas"], _ctx()["labas"])
    if p:
        a["alert_type"] = "duplicate_class"
        if a["grade"] != "major":
            return _set(a, "major", "Two long-acting beta-agonists: duplicate drug class (overdose risk). Keep one.", "CTX-06",
                        "duplicate LABA")
        return a

    # CTX-07 DOAC + aspirin: never contraindicated (veda_review pairs 5, 7); triple therapy flag
    p = pair(_ctx()["doacs"] + ["warfarin", "acenocoumarol"], ["aspirin"])
    if p:
        if G.on("triple_antithrombotic_flag"):
            p2 = G.names(engine).many(_ctx()["p2y12"])
            if any(int(i["mol_id"]) in p2 for ln in lines if ln.get("item_status") not in ("stopped", "held")
                   for i in ln.get("ingredients") or []):
                a["triple_therapy"] = True
                a["action_text"] = ((a.get("action_text") or "") + " Triple antithrombotic therapy (anticoagulant + aspirin + "
                                    "P2Y12 inhibitor): confirm the indication and the stent date.").strip()
        if a["grade"] == "contraindicated" and p[0] in G.names(engine).many(_ctx()["doacs"]):
            return _set(a, "major", "DOAC with aspirin: bleeding risk rises; no label contraindicates the pair.", "CTX-07",
                        "DOAC + aspirin capped at major")
        return a

    # CTX-08 calcium + calcium polystyrene sulfonate: minor with timing (veda_review pair 9)
    p = pair(["calcium polystyrene sulfonate"], ["calcium carbonate", "calcium citrate", "calcium gluconate"])   # FIX18 / O2: plain calcium + resin stays contraindicated (owner ruling D-231, Vinay Bhardwaj, 13 Dec 2026, locked in grading_policy.json keep_contraindicated)
    if p and a["grade"] in ("contraindicated", "major", "moderate"):
        return _set(a, "minor", "Separate the resin from other oral drugs by 3 hours; check serum calcium.", "CTX-08",
                    "calcium supplement does not make the resin contraindicated")
    return a
