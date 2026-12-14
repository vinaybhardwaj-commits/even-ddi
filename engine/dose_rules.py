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
_STAT = re.compile(r"(?<![a-z])(?:stat|single dose|one[- ]time dose|once only|only once|immediately)(?![a-z])", re.I)
_UNIT = r"(mg|mcg|µg|μg|ug|microgram|micrograms|g|gm|gram|grams)(?![a-z])"
_NUM = r"(\d+(?:\.\d+)?)"
_AMOUNT = re.compile(r"(?<![\d./])" + _NUM + r"\s*" + _UNIT, re.I)
_SLASH = re.compile(_NUM + r"\s*/\s*" + _NUM + r"(?:\s*/\s*" + _NUM + r")?\s*" + _UNIT, re.I)
_PERML = re.compile(_NUM + r"\s*" + _UNIT + r"\s*(?:/|per)\s*" + r"(?:" + _NUM + r"\s*)?(?:ml|cc)(?![a-z])", re.I)
_ML = re.compile(r"(?<![\d./])" + _NUM + r"\s*(?:ml|cc)(?![a-z])", re.I)
_COUNT = re.compile(r"(?<![\d./a-z])(?:(\d+(?:\.\d+)?)|(\d+)\s*/\s*(\d+)|(half|a half|one|two|three|four|five|six))\s*(?:x\s*)?"
                    r"(?:tablets?|tabs?|caps?|capsules?|pills?|sachets?)(?![a-z])", re.I)
_WORDS = {"half": 0.5, "a half": 0.5, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_HALF = re.compile(r"\b(?:half|1/2|½)\s*(?:a\s+|of\s+a\s+)?(?:tablets?|tabs?|caps?|capsules?)\b", re.I)
_GRID = re.compile(r"(?<![\d./-])(\d+(?:\.\d+)?|\d/\d|½)\s*-\s*(\d+(?:\.\d+)?|\d/\d|½)\s*-\s*(\d+(?:\.\d+)?|\d/\d|½)(?:\s*-\s*(\d+(?:\.\d+)?|\d/\d|½))?(?![\d.-])")


def _mg(n, unit):
    u = unit.lower()
    v = float(n)
    if u in ("g", "gm", "gram", "grams"):
        return v * 1000.0
    if u in ("mcg", "µg", "μg", "ug", "microgram", "micrograms"):
        return v / 1000.0
    return v


def _slot(tok):
    if tok == "½":
        return 0.5
    if "/" in tok:
        a, b = tok.split("/")
        return float(a) / float(b) if float(b) else None
    return float(tok)


def _norm(t):
    return " ".join(str(t or "").lower().replace(",", " ").split())


def _generics(r):
    """The medicine names written in the generic field, in their written order."""
    g = _norm(r.get("generic"))
    return [x.strip() for x in re.split(r"\s*(?:\+|/|&|\band\b|;)\s*", g) if x.strip()]


EXTRA_NAMES = {}   # mol_id -> (name, ...): every table molecule, registered by the engine (context rules read any drug)


def register_names(mol_names):
    for m, n in (mol_names or {}).items():
        if n and m not in _NAMES:
            EXTRA_NAMES[m] = (" ".join(str(n).lower().split()),)


def _names_of(mol):
    return _NAMES.get(mol) or EXTRA_NAMES.get(mol) or ()


# a bare strength after a product name ("Ecosprin 75", "Atorva 40"): not a pack size, count, percentage or volume
_BARE = re.compile(r"(?<![\d./a-z])(\d+(?:\.\d+)?)(?![\d.]|\s*(?:s\b|'s|x\b|%|ml|g\b|gm|kg|tabs?\b|caps?\b|tablets?|capsules?|strips?|iu\b|/|-|lac|lakh|k\b))", re.I)


def _from_product_name(ln, r):
    """GRADING strength_from_product_name: a single-ingredient line whose name carries one bare number."""
    from . import grading
    if not grading.on("strength_from_product_name") or len(ln.get("ingredients") or []) != 1:
        return None
    for src in (r.get("text"), r.get("brand")):
        t = _norm(src)
        if not t or _PERML.search(t):
            continue
        nums = {float(x) for x in _BARE.findall(t)}
        if len(nums) == 1:
            v = nums.pop()
            if 0 < v <= 2000:
                return v
    return None


def _position(r, mol):
    """(index, count) of `mol` among the generic names of the line, or (None, count)."""
    gs = _generics(r)
    for i, g in enumerate(gs):
        if any(re.search(r"(?<![a-z])" + re.escape(nm) + r"(?![a-z])", g) for nm in _names_of(mol)):
            return i, len(gs)
    return None, len(gs)


def strength_mg(ln, mol):
    """mg of `mol` in one unit (tablet) of the line, or None. A slash strength ("150/75 mg") is given to the generic
    names in their written order when the counts match, and is otherwise unread (DB3): the single amount of a pair is never taken."""
    r = ln.get("rx") or {}
    for src in (r.get("strength"), r.get("text"), r.get("brand"), r.get("generic")):
        t = _norm(src)
        if not t:
            continue
        for nm in _names_of(mol):
            name = r"(?<![a-z])" + re.escape(nm) + r"(?![a-z])"
            m = re.search(name + r"\W{0,3}" + _NUM + r"\s*" + _UNIT + r"(?!\s*/)", t, re.I)
            if m and not re.match(r"\s*/\s*\d", t[m.end():]):
                return _mg(m.group(1), m.group(2))
            m = re.search(name + r"\W{0,3}" + _NUM + r"(?![\d.]|\s*(?:" + _UNIT + r"|x|/|-))", t, re.I)
            if m:
                return float(m.group(1))   # 'rosuvastatin 40': the number written right after the name
            m = re.search(_NUM + r"\s*" + _UNIT + r"(?!\s*/)\W{0,3}(?:of\s+)?" + name, t, re.I)
            if m and not re.search(r"/\s*$", t[:m.start()]):
                return _mg(m.group(1), m.group(2))
        m = _SLASH.search(t)
        if m:
            nums = [x for x in m.groups()[:3] if x]
            i, n = _position(r, mol)
            if i is not None and n == len(nums):
                return _mg(nums[i], m.group(4))
            return None   # a pair of strengths that cannot be given to the names: unread
        mu = re.search(r"(?<![\d.])" + _NUM + r"\s*" + _UNIT + r"\s*/\s*" + _NUM + r"\s*" + _UNIT, t, re.I)
        if mu:             # "40mg/30mg": a strength for each ingredient, in the written order of the names; never one amount for all
            am = re.findall(r"(?<![\d.])" + _NUM + r"\s*" + _UNIT, t, re.I)
            i, n = _position(r, mol)
            return _mg(*am[i]) if i is not None and n == len(am) else None
        if "+" in t:       # "40mg+30mg" with "Pantoprazole + Domperidone": the amounts go to the names in their written order
            am = _AMOUNT.findall(t)
            if len(am) > 1:
                i, n = _position(r, mol)
                if i is not None and n == len(am):
                    return _mg(*am[i])
        per = _PERML.search(t)
        if per:
            continue
        found = {round(_mg(a, u), 6) for a, u in _AMOUNT.findall(t)}
        if len(found) == 1 and src is r.get("strength"):
            return found.pop()
        if len(found) == 1 and len(_generics(r)) <= 1 and "+" not in t:
            return found.pop()
    return _from_product_name(ln, r)


def units_per_dose(ln, mol):
    """(mg per administration, ok). The dose / dosage field is an amount ("75 mg"), a count ("2 tablets", "half tablet", "2")
    or a volume ("10 ml" against a per-5-ml strength). Nothing written means one unit. A written quantity that cannot be read is
    not guessed (ok False -> the higher branch)."""
    r = ln.get("rx") or {}
    dose = [x for x in (ln.get("dose"), r.get("dosage")) if x not in (None, "")]
    st = strength_mg(ln, mol)
    perml = None
    t0 = _norm(r.get("strength"))
    pm = _PERML.search(t0)
    if pm:
        perml = _mg(pm.group(1), pm.group(2)) / (float(pm.group(3)) if pm.group(3) else 1.0)
        st = None
    for d in dose:
        t = _norm(d)
        a = _AMOUNT.search(t)
        if a and not _PERML.search(t) and not _SLASH.search(t):
            return _mg(a.group(1), a.group(2)), True        # an amount written as the dose
        ml = _ML.search(t)
        if ml:
            return (float(ml.group(1)) * perml, True) if perml else (None, False)
        if _HALF.search(t):
            return (0.5 * st, True) if st else (None, False)
        c = _COUNT.search(t)
        if c:
            n = float(c.group(1)) if c.group(1) else (float(c.group(2)) / float(c.group(3)) if c.group(2) else _WORDS[c.group(4).lower()])
            return (n * st, True) if st and 0 < n <= 20 else (None, False)
        m = re.fullmatch(_NUM, t)
        if m and 0 < float(t) <= 10 and st:
            return float(t) * st, True                        # a bare number beside a known strength is a count
        return None, False
    if perml and not st:
        return None, False
    return (st, True) if st else (None, False)


def schedule(ln):
    """(administrations on a dosing day, largest slot multiple, sum of the slot multiples) or None.
    A grid ("2-0-2") has a multiple per slot (DB2); a frequency word is that many single doses; a dose given less often than
    daily is judged on the dosing day (m6: no averaging)."""
    r = ln.get("rx") or {}
    for src in (r.get("frequency"), r.get("text")):
        if not src:
            continue
        m = _GRID.search(str(src))
        if m:
            sl = [_slot(x) for x in m.groups() if x is not None]
            if None in sl or not any(sl):
                return None
            return sum(1 for x in sl if x > 0), max(sl), sum(sl)
        n, weekly, refused = dose6.frequency(str(src))
        if n is None or refused:
            continue
        if n < 1:
            return 1, 1.0, 1.0
        return int(round(n)), 1.0, float(n)
    for src in (r.get("frequency"), r.get("text")):
        if src and _STAT.search(str(src)):
            return 1, 1.0, 1.0      # a stat or single dose is one administration
    return None


def per_dose_mg(ln, mol):
    """mg per administration of `mol`: strength x units per dose x the largest slot of the grid."""
    mg, ok = units_per_dose(ln, mol)
    if not ok or mg is None or mg <= 0:
        return None
    sc = schedule(ln)
    return mg * (sc[1] if sc else 1.0)


def daily_mg(ln, mol):
    """mg per dosing day of `mol`: the line's own daily dose when it states one, else strength x units x the sum of the slots."""
    g = ln.get("geri") or {}
    dd, unit = g.get("daily_dose"), g.get("dose_unit")
    if isinstance(dd, (int, float)) and not isinstance(dd, bool) and dd > 0:
        return float(dd) / 1000.0 if unit == "microgram" else float(dd)
    mg, ok = units_per_dose(ln, mol)
    sc = schedule(ln)
    if not ok or mg is None or mg <= 0 or sc is None:
        return None
    return mg * sc[2]


def administrations(ln):
    sc = schedule(ln)
    return None if sc is None else sc[0]


def aspirin_daily_total(lines):
    """mg of aspirin a day over every planned / active aspirin-containing line of the request (DB4), or None when any such line's daily amount is unknown."""
    total, seen = 0.0, False
    for ln in lines:
        if not any(int(i["mol_id"]) == ASPIRIN for i in ln.get("ingredients") or []):
            continue
        if ln.get("item_status") in ("stopped", "held"):      # fix7 (m-b): only planned / active lines count; a stopped (or held) line is not taken
            continue
        seen = True
        d = daily_mg(ln, ASPIRIN)
        if d is None:
            return None
        total += d
    return total if seen else None


def decide(k, lines_by_mol, aspirin_total=None):
    """(grade or None, action_text) for pair k, or None when the pair has no dose rule. grade None = no alert.
    lines_by_mol: {mol_id: the engine line that holds it}. aspirin_total: mg of aspirin a day over all lines (None = unknown)."""
    if k == (ASPIRIN, RIVAROXABAN):
        riv = lines_by_mol[RIVAROXABAN]
        d_riv, n_riv = per_dose_mg(riv, RIVAROXABAN), administrations(riv)
        if (d_riv is not None and abs(d_riv - RIVAROXABAN_DOSE) < 1e-9 and n_riv == 2
                and aspirin_total is not None and aspirin_total <= ASPIRIN_DAILY_MAX):
            return "moderate", ("Rivaroxaban 2.5 mg per dose, twice daily, with aspirin at most 100 mg a day in all: moderate. "
                                "Any other rivaroxaban dose or frequency, or aspirin above 100 mg a day, with this pair is major.")
        return "major", ("Major unless rivaroxaban is 2.5 mg per dose twice daily with aspirin at most 100 mg a day in all, "
                         "which is moderate. The lines do not meet that dose condition, or a dose or frequency is not stated.")
    if k == (ASPIRIN, APIXABAN):
        return "major", "Major at every dose of apixaban and aspirin; the dose does not lower it."
    if k == (FENOFIBRATE, ROSUVASTATIN):
        d = per_dose_mg(lines_by_mol[ROSUVASTATIN], ROSUVASTATIN)
        if d is not None and d < ROSUVASTATIN_TOP:
            return "moderate", "Rosuvastatin below 40 mg per dose with fenofibrate: moderate. Rosuvastatin 40 mg per dose is contraindicated."
        return "contraindicated", ("Rosuvastatin 40 mg per dose with fenofibrate is contraindicated; below 40 mg it is moderate. "
                                   "This line is at 40 mg, or the rosuvastatin dose is not stated.")
    if k == (ASPIRIN, TICAGRELOR):
        if aspirin_total is not None and aspirin_total <= ASPIRIN_DAILY_MAX:
            return None, "Aspirin at most 100 mg a day in all with ticagrelor: no alert."
        return "major", ("Aspirin above 100 mg a day in all with ticagrelor is major; keep aspirin at 100 mg a day or less. "
                         "The lines are above 100 mg a day, or an aspirin dose or frequency is not stated.")
    return None


PAIRS = frozenset({(ASPIRIN, RIVAROXABAN), (ASPIRIN, APIXABAN), (FENOFIBRATE, ROSUVASTATIN), (ASPIRIN, TICAGRELOR)})
NO_ALERT_REASON = "dose_rule_no_alert"
