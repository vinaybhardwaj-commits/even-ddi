"""route_condition and dose_condition of a pairs.csv row, evaluated at grade time. Grades are never changed here.

Three answers: True (met), False (KNOWN not met), None (cannot be evaluated: the warning stays and says so).
A warning is only withdrawn on a positive statement of the line; anything absent, mixed or unrecognised is None.

* The route is judged on the drug the dose limit or the salt names: sorbitol for "(sorbitol or resin)", calcium for
  "(calcium salt)". A sorbitol line known to be neither oral nor rectal does not meet the row whatever the resin's route.
* The dose is read ONLY from the line's structured `dose`, as one quantity per intake in mg or g, on a line whose
  single ingredient is that drug. Nothing is read from free text, strengths, volumes, units or daily totals.
* No patient age reaches the engine: at or above the adult limit is met, below the child limit is not met, anything
  between cannot be evaluated.
* A condition string this module does not recognise cannot be evaluated.
"""
import re
from collections import namedtuple

# one prescription line as the condition sees it. alone: the drug is the line's only ingredient;
# single_intake: no other line holds it too; local: the line looks local (never enough to say "not met")
Subject = namedtuple("Subject", "form route local dose alone single_intake")

# exact route_condition cell -> (drug it is judged on, routes that meet it, wording)
ROUTE_CONDITIONS = {
    "oral (calcium salt)": ("calcium", frozenset({"oral"}), "calcium (the calcium salt) is given by mouth"),
    "oral;rectal (sorbitol or resin)": ("sorbitol", frozenset({"oral", "rectal"}),
                                        "sorbitol is given by mouth or rectally"),
}
_DOSE_CONDITION = re.compile(
    r"([a-z ]+?) per intake >= (\d+(?:\.\d+)?) g \(child\) or >= (\d+(?:\.\d+)?) g \(adult\)")
_QUANTITY = re.compile(
    r"(\d+(?:\.\d+)?)\s*(mg|g|gm|gms|gram|grams)"
    r"(?:\s+(?:per dose|per intake|stat|once|od|bd|bid|tds|tid|qds|qid|prn|sos))?")
# routes that, stated outright, are neither oral nor rectal. 'parenteral', 'sublingual' and local sites are not here.
_ELSEWHERE = frozenset({"iv", "im", "sc", "inhaled", "transdermal", "rectal", "oral"})
_IRRIGATION = frozenset({"irrigation", "irrigant", "irrigating"})
_IRRIGATION_FILLER = frozenset({"bladder", "urological", "solution", "fluid", "for"})

def _irrigation(toks):
    return bool(set(toks) & _IRRIGATION) and all(t in _IRRIGATION or t in _IRRIGATION_FILLER for t in toks)


def route_met(allowed, s):
    from . import core  # core imports this module
    rt, ft = core._toks(s.route), core._toks(s.form)
    if _irrigation(rt) or (not rt and _irrigation(ft)):
        return False
    got = core.classify_form(s.form, s.route)["route"]
    if got in allowed:
        return None if s.local else True
    if s.local or got not in _ELSEWHERE:
        return None
    # every word that states the route must say so ('iv/ryles tube' is not a statement of iv)
    words = [t for t in (rt or ft) if t not in core._FILLER and not t.isdigit()
             and (rt or t not in core._NEUTRAL)]
    if not words or any(core._canon(t) not in (got, "parenteral") for t in words):
        return None
    solid, implied = core.normalise_form(s.form)
    if implied in allowed or (solid is True and "oral" in allowed):
        return None  # the form contradicts the route
    return False


def grams(dose):
    """One quantity in grams, or None when the text is anything else."""
    m = _QUANTITY.fullmatch(" ".join(str(dose or "").lower().split()))
    if not m:
        return None
    v = float(m.group(1)) / (1000.0 if m.group(2) == "mg" else 1.0)
    return v if v > 0 else None


def dose_met(child, adult, s):
    v = grams(s.dose) if s.alone else None
    if v is None:
        return None
    if v >= adult:
        return True
    if v < child and s.single_intake:
        return False
    return None


def evaluate(route_condition, dose_condition, subject_of):
    """-> (None, None) for a row without a condition, else (met: True|False|None, condition_text).
    subject_of(drug name) -> Subject of the pair's line holding that drug, or None."""
    rc, dc = (route_condition or "").strip(), (dose_condition or "").strip()
    if not rc and not dc:
        return None, None
    answers, needs = [], []
    if rc:
        known = ROUTE_CONDITIONS.get(rc)
        s = subject_of(known[0]) if known else None
        answers.append(route_met(known[1], s) if s else None)
        needs.append(known[2] if s else "the route condition holds: %s" % rc)
    if dc:
        m = _DOSE_CONDITION.fullmatch(dc)
        s = subject_of(m.group(1)) if m else None
        answers.append(dose_met(float(m.group(2)), float(m.group(3)), s) if s else None)
        needs.append("the %s dose per intake is %s g or more in a child, or %s g or more in an adult" % m.groups()
                     if s else "the dose condition holds: %s" % dc)
    met = False if False in answers else (True if all(a is True for a in answers) else None)
    return met, "This warning applies only if " + " AND ".join(needs) + "."
