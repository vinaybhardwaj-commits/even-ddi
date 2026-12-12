"""Signed dose rules (decision D-228): four pairs whose shown grade depends on the dose written on the line.
The table rows are not changed; a rule only decides the grade an alert shows. A dose that is not stated on the line,
or cannot be read, keeps the HIGHER grade of the pair's two branches.

  aspirin + rivaroxaban    rivaroxaban 2.5 mg per dose AND aspirin <= 100 mg/day -> moderate; any other dose -> major
  aspirin + apixaban       major at every dose
  fenofibrate + rosuvastatin   rosuvastatin 40 mg per dose -> contraindicated; below 40 mg -> moderate
  aspirin + ticagrelor     aspirin <= 100 mg/day -> no alert; above 100 mg/day -> major
"""
import re

from . import dose6

DECISION = "D-228"
BASIS = "signed_dose_rule"
ASPIRIN, FENOFIBRATE, ROSUVASTATIN, RIVAROXABAN, TICAGRELOR, APIXABAN = 69, 646, 1639, 2308, 2311, 3505
ASPIRIN_DAILY_MAX = 100.0
RIVAROXABAN_DOSE = 2.5
ROSUVASTATIN_TOP = 40.0

_NAMES = {ASPIRIN: ("aspirin", "acetylsalicylic acid", "asa"), FENOFIBRATE: ("fenofibrate",),
          ROSUVASTATIN: ("rosuvastatin",), RIVAROXABAN: ("rivaroxaban",), TICAGRELOR: ("ticagrelor",),
          APIXABAN: ("apixaban",)}
_UNIT = r"(mg|mcg|µg|μg|ug|microgram|micrograms|g|gm|gram|grams)(?![a-z])"
_NUM = r"(\d+(?:\.\d+)?)"
_AMOUNT = re.compile(r"(?<![\d.])" + _NUM + r"\s*" + _UNIT, re.I)


def _mg(n, unit):
    u = unit.lower()
    v = float(n)
    if u in ("g", "gm", "gram", "grams"):
        return v * 1000.0
    if u in ("mcg", "µg", "μg", "ug", "microgram", "micrograms"):
        return v / 1000.0
    return v


def _amount_for(text, mol):
    """mg written next to the medicine's name in text ('aspirin 75 mg', '75 mg aspirin', 'aspirin 75'), else the one
    amount the text holds, else None. Two different amounts that no name sits beside are not guessed."""
    t = " ".join(str(text or "").lower().replace(",", " ").split())
    if not t:
        return None
    for nm in _NAMES[mol]:
        name = r"(?<![a-z])" + re.escape(nm) + r"(?![a-z])"
        m = re.search(name + r"\W{0,3}" + _NUM + r"\s*" + _UNIT, t, re.I)
        if m:
            return _mg(m.group(1), m.group(2))
        m = re.search(name + r"\W{0,3}" + _NUM + r"(?![\d.]|\s*(?:" + _UNIT + r"|x|/|-))", t, re.I)
        if m:
            return float(m.group(1))   # 'rosuvastatin 40': the number written right after the name
        m = re.search(_NUM + r"\s*" + _UNIT + r"\W{0,3}(?:of\s+)?" + name, t, re.I)
        if m:
            return _mg(m.group(1), m.group(2))
    found = {round(_mg(a, u), 6) for a, u in _AMOUNT.findall(t)}
    return found.pop() if len(found) == 1 else None


def per_dose_mg(ln, mol):
    """mg per administration of medicine `mol` on the line, or None. The dose field is read first, then the strength
    and the words written about the line (a combination product uses its own strength for the named medicine)."""
    r = ln.get("rx") or {}
    for src in (ln.get("dose"), r.get("strength"), r.get("text"), r.get("brand"), r.get("generic")):
        if src in (None, ""):
            continue
        s = str(src)
        v = _amount_for(s, mol)
        if v is None and src is ln.get("dose") and re.fullmatch(r"\s*" + _NUM + r"\s*", s):
            continue   # a bare number in the dose field has no unit: not read
        if v is not None and v > 0:
            return v
    return None


def daily_mg(ln, mol):
    """mg per day of medicine `mol`: the line's own daily dose when it states one, else per dose x doses a day."""
    g = ln.get("geri") or {}
    dd, unit = g.get("daily_dose"), g.get("dose_unit")
    if isinstance(dd, (int, float)) and not isinstance(dd, bool) and dd > 0:
        return float(dd) / 1000.0 if unit == "microgram" else float(dd)
    pd = per_dose_mg(ln, mol)
    if pd is None:
        return None
    r = ln.get("rx") or {}
    for src in (r.get("frequency"), r.get("text")):
        if not src:
            continue
        n, weekly, refused = dose6.frequency(str(src))
        if n is not None and not refused:
            return pd * n
    return None


def _daily_text(v):
    return ("%g" % v)


def decide(k, lines_by_mol):
    """(grade or None, action_text) for pair k, or None when the pair has no dose rule. grade None = no alert.
    lines_by_mol: {mol_id: the engine line that holds it}."""
    if k == (ASPIRIN, RIVAROXABAN):
        asa, riv = lines_by_mol[ASPIRIN], lines_by_mol[RIVAROXABAN]
        d_riv, d_asa = per_dose_mg(riv, RIVAROXABAN), daily_mg(asa, ASPIRIN)
        if d_riv is not None and abs(d_riv - RIVAROXABAN_DOSE) < 1e-9 and d_asa is not None and d_asa <= ASPIRIN_DAILY_MAX:
            return "moderate", ("Rivaroxaban 2.5 mg per dose (twice daily) with aspirin up to 100 mg a day: moderate. "
                                "Any other rivaroxaban dose, or aspirin above 100 mg a day, with this pair is major.")
        return "major", ("Major unless rivaroxaban is 2.5 mg per dose (twice daily) with aspirin at most 100 mg a day, "
                         "which is moderate. This line does not meet that dose condition, or the dose is not stated.")
    if k == (ASPIRIN, APIXABAN):
        return "major", "Major at every dose of apixaban and aspirin; the dose does not lower it."
    if k == (FENOFIBRATE, ROSUVASTATIN):
        d = per_dose_mg(lines_by_mol[ROSUVASTATIN], ROSUVASTATIN)
        if d is not None and d < ROSUVASTATIN_TOP:
            return "moderate", "Rosuvastatin below 40 mg per dose with fenofibrate: moderate. Rosuvastatin 40 mg per dose is contraindicated."
        return "contraindicated", ("Rosuvastatin 40 mg per dose with fenofibrate is contraindicated; below 40 mg it is moderate. "
                                   "This line is at 40 mg, or the rosuvastatin dose is not stated.")
    if k == (ASPIRIN, TICAGRELOR):
        d = daily_mg(lines_by_mol[ASPIRIN], ASPIRIN)
        if d is not None and d <= ASPIRIN_DAILY_MAX:
            return None, "Aspirin at most 100 mg a day with ticagrelor: no alert."
        return "major", ("Aspirin above 100 mg a day with ticagrelor is major; keep aspirin at 100 mg a day or less. "
                         "This line is above 100 mg a day, or the aspirin dose or frequency is not stated.")
    return None


PAIRS = frozenset({(ASPIRIN, RIVAROXABAN), (ASPIRIN, APIXABAN), (FENOFIBRATE, ROSUVASTATIN), (ASPIRIN, TICAGRELOR)})
NO_ALERT_REASON = "dose_rule_no_alert"
