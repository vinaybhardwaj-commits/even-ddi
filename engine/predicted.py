"""Signed grading policy for PREDICTED interactions, loaded as data (predicted_policy.json, predicted_matrix.json,
predicted_modifiers.json).

No predicted-interaction fact is compiled yet, so nothing here reaches an answer. What is here: the load, with
refusal of data that breaks the signed limits; grade(), which turns a signed rule, a fact about the pair and the
patient fields into a predicted grade; and cap(), which every predicted grade passes through.  Nothing here touches
the grade of a table row.

Executed: the ceiling; label wins; deliberate boosting; the under-30%-of-clearance step down; laboratory-data-only;
age over 65 (effect list, anticoagulant pair); kidney impairment (drug list); the one-step cap on patient step-ups;
the adopted modifiers.  Not executed, because no size or effect is signed: the wide-safety-margin step down, and the
two count rules (they act only through a modifier that names the same count).

A patient factor this code cannot decide from the request is listed in `needs`, never taken as absent."""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
GRADES = ("none", "minor", "moderate", "major", "contraindicated")  # low to high
# actions a predicted fact may carry; anything else is treated as stronger than the ceiling
ACTIONS = ("", "none", "monitor", "review", "adjust_dose", "adjust_dose with levels", "adjust_dose with level/INR",
           "avoid")


class PolicyError(ValueError):
    """The signed data cannot be used. The message names the rule or policy."""


# fields a fact about one predicted pair may carry; an unknown field is refused, so a misspelt one is never ignored
FACT = ("case", "in_vitro_only", "modelled_level_rise", "label_entry", "effects", "kidney_group", "anticoagulant_pair",
        "affected_clearance_fraction", "wide_margin", "perpetrator", "victim_antiretroviral", "deliberate_boosting",
        "modifiers", "renal_impairment")
BOOSTERS = ("ritonavir", "cobicistat")
EFFECTS = {"up": "step up one", "down": "step down one", "avoid": "step up one; action avoid",
           "minor": "to minor", "moderate": "to moderate", "monitor": "grade kept; action monitor",
           "review": "grade kept; action review", "major": "already major; no grade change",
           "reverse": "no grade change; do not apply as loss of effect, check for raised effect"}
_STRENGTH = ("strong", "moderate", "weak")
# "renal impairment" signed without a number is taken as eGFR below 60 (a choice made here; it only raises)
_RENAL_CUT = 60


def _below(key, cut):
    return lambda p, f: None if p.get(key) is None else p[key] < cut


def _above(cut):
    return lambda p, f: None if p.get("age_years") is None else p["age_years"] > cut


def _renal(p, f):
    return True if f.get("renal_impairment") else _below("egfr", _RENAL_CUT)(p, f)


def _age75(p, f):
    age = p.get("age_years")
    if age is None:
        return None
    return True if age > 75 else False if age <= 65 else None          # a prior bleed is not a request field


def _age_harm(p, f):
    old = _above(65)(p, f)
    if old is False:
        return False
    effects = f.get("effects")
    if effects is None or old is None:
        return None
    return bool(set(effects) & {"sedation", "bleeding"})


def _low_k(or_magnesium):
    def test(p, f):
        low = _below("potassium", 3.5)(p, f)
        return None if or_magnesium and not low else low               # magnesium is not a request field
    return test


# modifier wording -> a test on the patient fields.  Every other modifier is decided only by the fact's `modifiers`.
FROM_PATIENT = {
    "Age over 65": _above(65), "Age over 75": _above(75), "Age over 75, or over 65 with a prior bleed": _age75,
    "Age over 65 and substrate harm is sedation/CNS (falls) or bleeding": _age_harm,
    "CrCl <50 mL/min": _below("crcl", 50),
    "eGFR <30": _below("egfr", 30), "Renal impairment (eGFR <30)": _below("egfr", 30),
    "eGFR <45": _below("egfr", 45), "Renal impairment (eGFR <45)": _below("egfr", 45),
    "eGFR <60": _below("egfr", 60), "Renal impairment (eGFR <60)": _below("egfr", 60),
    "Renal impairment": _renal,
    "Hypokalaemia": _low_k(False), "Low potassium or magnesium": _low_k(True),
    "Female sex": lambda p, f: None if p.get("sex") is None else p["sex"] == "female",
    "Bradycardia (HR <50)": lambda p, f: (None if (p.get("vitals") or {}).get("heart_rate") is None
                                          else p["vitals"]["heart_rate"] < 50),
}


class Policy:
    def __init__(self, policy, matrix, modifiers):
        try:
            self.policies = {p["id"]: p["rule"] for p in policy["policies"]}
            top, lab = self.policies["POL-CEILING"], self.policies["POL-INVITRO"]
            self.max_grade, self.max_action = top["max_predicted_grade"], top["max_predicted_action"]
            self.lab_grade, self.lab_never = lab["max_grade"], lab["never_action"]
            self.lab_confidence, self.lab_text = lab["confidence"], lab["alert_text"]
            self.rules = {r["rule_id"]: r for r in matrix["rules"]}
            self.step_cap = self.policies["POL-ONE-STEP-CAP"]["max_total_patient_factor_step_up"]
            self.clearance = self.policies["POL-CLEARANCE-LT30"]
            self.age_kidney = self.policies["POL-AGE-KIDNEY-COUNT"]
            blanket = self.policies["POL-NO-BLANKET-STEPDOWN"]
            self.boost_grade = self.policies["POL-BOOSTING"]["set_grade"]
            lab_class = (lab["assign_strength_class"], lab["modelled_level_rise_assigns_class"])
            self.modifiers = {}
            for m in modifiers["modifiers"]:
                if m["rule_id"] not in self.rules or m["factor"] not in ("patient", "drug/regimen"):
                    raise PolicyError("a modifier names an unknown rule or factor")
                if m["status"] not in ("adopted", "signed_row", "covered_by_signed"):
                    raise PolicyError("%s: unknown modifier status" % m["rule_id"])
                if m["status"] != "covered_by_signed":      # already in the signed text, tiers or policy
                    if m["effect"] not in EFFECTS.values():
                        raise PolicyError("%s: unknown modifier effect" % m["rule_id"])
                    self.modifiers.setdefault(m["rule_id"], []).append(m)
        except (KeyError, TypeError) as e:
            raise PolicyError("predicted policy data is incomplete: %s" % e) from None
        # the signed limits may be tightened by data, never loosened
        if (self.max_grade not in GRADES[:4] or self.max_action != "avoid" or self.lab_grade not in GRADES[:3]
                or self.lab_never != "avoid" or self.step_cap not in (0, 1) or blanket["blanket_step_down"] is not False
                or blanket["label"] != "always wins" or lab_class != (False, False) or self.boost_grade != "none"
                or self.clearance["steps"] != 1 or self.age_kidney["five_or_more_drugs_raises_every_pair"] is not False
                or self.age_kidney["age_alone_steps_up_enzyme_rules"] is not False):
            raise PolicyError("predicted policy data loosens a signed limit")
        if len(self.rules) != len(matrix["rules"]):
            raise PolicyError("predicted matrix repeats a rule id")
        for rid, r in self.rules.items():
            lab_rule = "INVITRO" in rid
            for t in [r] + list(r["tiers"]):
                if t["grade"] not in GRADES or t["action"] not in ACTIONS:
                    raise PolicyError("%s: unknown grade or action" % rid)
                got = self.cap(t["grade"], t["action"], lab_rule)
                if (got["grade"], got["action"]) != (t["grade"], t["action"]):
                    raise PolicyError("%s: the rule exceeds a signed limit" % rid)

    def cap(self, grade, action, in_vitro_only=False):
        """A proposed predicted grade and action -> what may be said. Never raises a grade."""
        if grade not in GRADES:
            raise PolicyError("unknown grade")
        if not isinstance(in_vitro_only, bool):
            raise PolicyError("in_vitro_only must be true or false")
        limit = self.lab_grade if in_vitro_only else self.max_grade
        g = GRADES[min(GRADES.index(grade), GRADES.index(limit))]
        a = action if action in ACTIONS else self.max_action
        if in_vitro_only and a == self.lab_never:
            a = "review"
        out = {"grade": g, "action": a, "predicted": True, "capped": (g, a) != (grade, action)}
        if in_vitro_only:
            out.update(confidence=self.lab_confidence, alert_text=self.lab_text)
        return out


    def grade(self, rule_id, fact=None, patient=None):
        """One signed rule applied to one predicted pair.  `fact` holds FACT fields; `modifiers` there is
        {modifier wording: True | False} for what the caller knows.  `patient` is the parsed patient of engine.dosing.
        -> {"predicted": False, "superseded_by_label": True} when a label entry exists; otherwise grade, action,
        confidence, `applied` (what changed it) and `needs` (patient or pair factors that could not be decided)."""
        f, p = dict(fact or {}), patient or {}
        r = self.rules.get(rule_id)
        if r is None:
            raise PolicyError("unknown rule id")
        extra = sorted(set(f) - set(FACT))
        if extra:
            raise PolicyError("unknown fact field(s): %s" % ", ".join(extra))
        for k in ("in_vitro_only", "modelled_level_rise", "label_entry", "anticoagulant_pair", "wide_margin",
                  "victim_antiretroviral", "deliberate_boosting", "renal_impairment"):
            if k in f and not isinstance(f[k], bool):
                raise PolicyError("%s must be true or false" % k)
        if f.get("label_entry"):
            return {"predicted": False, "superseded_by_label": True}
        mine = self.modifiers.get(rule_id, [])
        told = f.get("modifiers") or {}
        unknown = sorted(set(told) - {m["modifier"] for m in mine})
        if unknown or not all(isinstance(v, bool) for v in told.values()):
            raise PolicyError("unknown modifier for %s, or a value that is not true or false" % rule_id)
        lab = bool(f.get("in_vitro_only")) or "INVITRO" in rule_id
        needs, applied = [], []
        base, case = r, f.get("case")
        if case is not None:
            if (lab or f.get("modelled_level_rise")) and any(w in case.split() for w in _STRENGTH):
                raise PolicyError("laboratory or modelled data assigns no strength class")
            base = next((t for t in r["tiers"] if t["case"] == case), None)
            if base is None:
                raise PolicyError("%s has no such case" % rule_id)
        g, action = GRADES.index(base["grade"]), base["action"]
        text = base.get("action_text") or r["action_text"]
        if case is None and r["tiers"]:
            if [t["case"] for t in r["tiers"]] == ["over 65, eGFR <60 or dehydrated", "none of these"]:
                got = self._any((_above(65)(p, f), _below("egfr", 60)(p, f), told.get("Dehydration")))
                if got is None:
                    needs.append("over 65, eGFR <60 or dehydrated")
                base = r["tiers"][0 if got else 1]
                g, action = GRADES.index(base["grade"]), base["action"]
            elif r["tiers"][-1]["case"] == "eGFR <45 or K >5.0":
                k = p.get("potassium")
                got = self._any((_below("egfr", 45)(p, f), None if k is None else k > 5.0))
                if got is None:
                    needs.append(r["tiers"][-1]["case"])
                base = r["tiers"][-1 if got else 0]
                g, action = GRADES.index(base["grade"]), base["action"]
                text = base.get("action_text") or r["action_text"]
            else:
                needs.append("case: " + " | ".join(t["case"] for t in r["tiers"]))
        patient_up, drug_up, down, ceilings, actions, avoid = [], [], [], [], [], False
        for m in mine:
            name = m["modifier"]
            value = told.get(name)
            if value is None and name in FROM_PATIENT:
                value = FROM_PATIENT[name](p, f)
            if value is None:
                needs.append(name)
                continue
            if not value:
                continue
            effect = m["effect"]
            applied.append(name)
            if effect in (EFFECTS["up"], EFFECTS["avoid"]):
                (patient_up if m["factor"] == "patient" else drug_up).append(name)
                avoid = avoid or effect == EFFECTS["avoid"]
            elif effect == EFFECTS["down"]:
                down.append(name)
            elif effect in (EFFECTS["minor"], EFFECTS["moderate"]):
                ceilings.append(GRADES.index(effect.split()[-1]))
            elif effect in (EFFECTS["monitor"], EFFECTS["review"]):
                actions.append(effect.split()[-1])
        old = _above(65)(p, f)
        enzyme = r["mechanism_family"].startswith("pk_enzyme")
        by_effect = set(f.get("effects") or ()) & set(self.age_kidney["age_over_65_steps_up"])
        for wanted, test, label in (
                (by_effect and not enzyme, old, "age over 65: " + ", ".join(sorted(by_effect))),
                (f.get("anticoagulant_pair"), old, "age over 65: anticoagulant pair"),
                (f.get("kidney_group") in self.age_kidney["kidney_impairment_steps_up"], _renal(p, f),
                 "kidney impairment: %s" % f.get("kidney_group"))):
            if wanted and test is None:
                needs.append(label)
            elif wanted and test:
                patient_up.append(label)
                applied.append(label)
        share = f.get("affected_clearance_fraction")
        if share is not None:
            if isinstance(share, bool) or not isinstance(share, (int, float)) or not 0 <= share <= 1:
                raise PolicyError("affected_clearance_fraction must be between 0 and 1")
            if share < 0.30:
                down.append("under 30% of clearance")
                applied.append(down[-1])
        if f.get("wide_margin"):
            needs.append("wide safety margin: the size of the step down is not signed")
        g += min(len(patient_up), self.step_cap) + len(drug_up) - len(down)
        g = max(0, min([g, GRADES.index(self.max_grade)] + ceilings))
        if actions:
            action = actions[-1]
        if avoid:
            action = self.max_action
        boosted = (f.get("deliberate_boosting") and f.get("victim_antiretroviral")
                   and f.get("perpetrator") in BOOSTERS)
        if boosted:
            g, action, applied = GRADES.index(self.boost_grade), "none", ["deliberate boosting"]
        out = self.cap(GRADES[g], action, lab)
        if lab:
            text = self.lab_text
        out.update(rule_id=rule_id, action_text=text, applied=applied, needs=[] if boosted else needs)
        out.setdefault("confidence", r["confidence"])
        return out

    @staticmethod
    def _any(values):
        """True if one is true; False if all are known false; else None."""
        return True if any(v is True for v in values) else None if any(v is None for v in values) else False


def load(directory=HERE):
    def read(name):
        try:
            with open(os.path.join(directory, name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError) as e:
            raise PolicyError("%s could not be read (%s)" % (name, type(e).__name__)) from None
    return Policy(read("predicted_policy.json"), read("predicted_matrix.json"), read("predicted_modifiers.json"))
