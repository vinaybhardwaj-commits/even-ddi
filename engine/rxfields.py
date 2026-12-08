"""rxfields: read EMR / new-EMR medicine fields exactly as they are sent.

EMR sends RelevantMedicine (brand, generic, strength, dosage, frequency,
duration, route); the new EMR sends emrpb.Medication with the same fields
(brand_name, generic_molecule, duration_days, ...).  This module reads those
fields separately instead of re-parsing a free-text line.

Semantics follow Even's the reference audit audit (dose_aggregation.go, read_schedule.go,
medicine_dose_times.go) except where REPORT.md lists a deliberate difference.
Rule: never guess.  A value that cannot be read says why (``reason``); a
default Even would apply silently is recorded in ``assumptions`` instead.

Self-contained: standard library only.  Public API:
    parse_med(fields) -> dict
    parse_frequency / parse_dosage / parse_strength / parse_duration
"""
from __future__ import annotations

import re
from fractions import Fraction

__all__ = ["parse_med", "parse_frequency", "parse_dosage", "parse_strength",
           "parse_duration", "units_per_dose", "strength_token_to_mg"]

# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
_DASHES = str.maketrans({"–": "-", "—": "-", "‑": "-", "−": "-", " ": " ",
                         "µ": "u", "μ": "u"})
_WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
            "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12,
            "half": 0.5}
_NUM = r"\d+(?:\.\d+)?"


def _s(v) -> str:
    if v is None:
        return ""
    return str(v).translate(_DASHES).strip()


def _norm(v) -> str:
    return re.sub(r"\s+", " ", _s(v)).strip()


def _num(tok: str):
    """'1', '0.5', '1/2', '1 1/2' -> float, else None."""
    tok = tok.strip()
    try:
        m = re.fullmatch(r"(\d+)\s+(\d+)/(\d+)", tok)
        if m:
            return int(m[1]) + int(m[2]) / int(m[3])
        if "/" in tok:
            a, b = tok.split("/")
            return None if float(b) == 0 else float(a) / float(b)
        return float(tok)
    except ValueError:
        return None


def _clean(x: float):
    return int(x) if float(x).is_integer() else round(x, 6)


def _unread(reason, **kw):
    d = {"read": False, "reason": reason}
    d.update(kw)
    return d


# --------------------------------------------------------------------------
# frequency
# --------------------------------------------------------------------------
_SOS_RE = re.compile(
    r"(?<![a-z])(sos|s\.o\.s\.?|s/o/s|prn|as\s+needed|as\s+required|if\s+needed|"
    r"if\s+required|when\s+needed|when\s+required|only\s+if|in\s+case\s+of|"
    r"if\s+(?:fever|pain|vomit\w*)|as\s+and\s+when)(?![a-z])", re.I)
_SOS_LOOSE_RE = re.compile(
    r"^(?:sip by sip\s+)?(?:after\s+(?:each|every)\s+\w*\s*(?:loose|purge|stool|motion|vomit)|"
    r"for\s+\w+)", re.I)
_SOS_EVENT_RE = re.compile(
    r"after\s+(?:each|every)\s+(?:loose|purge|stool|motion|vomit|episode)", re.I)
_STAT_RE = re.compile(
    r"\bstat\b|\bsingle\s+dose\b|\bone\s+dose\b|\b1\s+dose\b|\bonce\s+only\b|"
    r"\bone\s+time\s+only\b|\bimmediately\b|\bonce\s+in\s+(?:a\s+)?life\s*time\b|"
    r"\bone\s+dose\s*-?\s*annual", re.I)
_PHASE_RE = re.compile(
    r"\b(then|followed|f/b|later|thereafter|afterwards|after\s+that|"
    r"(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?s?\s*"
    r"(?:to|and|&|,)\s*(?:mon|tue|wed|thu|fri|sat|sun)|"
    r"from\s+(?:mon|tue|wed|thu|fri|sat|sun)|on\s+(?:mon|tue|wed|thu|fri|sat|sun))",
    re.I)
_DAYNAME = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?"
_RANGE_RE = re.compile(
    r"\b\d+\s*(?:-|to)\s*\d+\s*(?:times|x|hourly|hours?|hrs?|houlry|days?|h)\b|"
    r"\b(?:once|1)\s+or\s+(?:twice|2)\b|\b\w+\s+or\s+\w+\s+(?:times|a\s+(?:day|week))|"
    r"\b\d+\s*(?:-|to)\s*\d+\s*(?:hourly|houlry|hours?)", re.I)

_WORD_COUNT = {"once": 1, "one": 1, "twice": 2, "two": 2, "thrice": 3,
               "three": 3, "four": 4, "five": 5, "six": 6, "1": 1, "2": 2,
               "3": 3, "4": 4, "5": 5, "6": 6, "7": 7}
_CNT = r"(once|one|twice|two|thrice|three|four|five|six|\d)"

_WEEK_PHRASES = [
    # (regex, times per week)
    (re.compile(r"\b(?:once|1|one)\s*(?:time\s*)?(?:a|per|in\s+a|every|/)?\s*week(?:ly)?\b"), 1),
    (re.compile(r"\bweekly\s+once\b|\bonce\s+weekly\b|\bweek\s*once\b|\bonce\s+week\b|\bonce\s+1\s+week\b"), 1),
    (re.compile(r"^\s*(?:weekly|every\s+week)\s*$"), 1),
    (re.compile(r"\b1\s*/\s*week\b"), 1),
    (re.compile(r"\b(?:every|on|each)\s+" + _DAYNAME + r"\s*$"), 1),
    (re.compile(r"^\s*" + _DAYNAME + r"s?\s*$"), 1),
    (re.compile(r"\b(?:twice|two\s+times|2\s+times|2x)\s*(?:a|per|in\s+a)?\s*week(?:ly)?\b|\bweekly\s+twice\b|\btwice\s+weekly\b|\b2\s*x?\s*/?\s*week\b"), 2),
    (re.compile(r"\b(?:thrice|three\s+times|3\s+times|3x)\s*(?:a|per|in\s+a)?\s*week(?:ly)?\b|\bweekly\s+thrice\b|\bthrice\s+weekly\b"), 3),
    (re.compile(r"\b(?:four|4)\s*(?:times|x)\s*(?:a|per)?\s*week(?:ly)?\b"), 4),
    (re.compile(r"\b(?:five|5)\s*(?:times|x)\s*(?:a|per)?\s*week(?:ly)?\b"), 5),
    (re.compile(r"\b(\d)\s*days?\s*(?:a|per|in\s+a)\s*week\b"), None),
]
_MONTH_RE = re.compile(
    r"\b(?:once\s*(?:a|in\s+a|per|every)?\s*month(?:ly)?|monthly(?:\s+once)?|1\s*/\s*month|"
    r"once\s+in\s+(?:a\s+)?month)\b")
_YEAR_RE = re.compile(r"\bonce\s+(?:a|in\s+a|per)?\s*year\b|\bonce\s+annually\b|\bannually\b|\bone\s+dose\s*-\s*annually\b|\byearly\b")
_ALT_RE = re.compile(
    r"\balternate\s+(?:day|days|night|nights)\b|\bevery\s+other\s+(?:day|night)\b|"
    r"\bon\s+alternate\s+(?:day|days|nights?)\b|^alternate$|\balternate\s+day\b|\bevery\s+2\s+days?\b|\bevery\s+second\s+day\b", re.I)
_EVERY_N_DAYS = re.compile(r"\bevery\s+(\d+)\s+(day|week|month)s?\b")
_DAYLIST = re.compile(r"^(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b[\s,&/]*(?:and\s*)?)+$")
_DAYTOK = re.compile(r"mon|tue|wed|thu|fri|sat|sun")
_ONCE_IN_N = re.compile(r"\bonce\s+(?:in|every)\s+(\d+)\s+(day|week|month)s?\b")

_PER_DAY_PHRASES = [
    (re.compile(r"\bq\.?i\.?d\b|\bqds\b|\bfour\s+times\s*(?:a|per|in\s+a)?\s*(?:day|daily)?\b|\b4\s*(?:times|x)\s*(?:a|per|in\s+a)?\s*(?:day|daily)?\b"), 4),
    (re.compile(r"\bfive\s+times\b|\b5\s+times\b"), 5),
    (re.compile(r"\bt\.?i\.?d\b|\btds\b|\bthr?ice\b|\bthree\s+times\b|\b3\s*(?:times|x)\b"), 3),
    (re.compile(r"\bb\.?i\.?d\b|\bbds?\b|\btwice\b|\btwo\s+times\b|\b2\s*(?:times|x)\b"), 2),
    (re.compile(r"\bo\.?d\b|\bod\b|\bonce\b|\bone\s+time\b|\b1\s*(?:time|x)\b|\bdaily\b|\bevery\s*day\b|\beveryday\b|"
                r"\bone\s+(?:tablet|tab|capsule|cap)\s+(?:per|a)\s+day\b|\b0nce\b|\bper\s+day\b|\ba\s+day\b"), 1),
]
_ONCE_ANCHOR = re.compile(
    r"^(?:(?:at|in|on)\s+(?:the\s+)?)?(?:night|bed\s*time|morning|evening|afternoon|nocte|hs|"
    r"dinner(?:\s+time)?|lunch|breakfast|\d{1,2}(?::\d\d)?\s*(?:am|pm)|"
    r"(?:the\s+)?night|daily\s+night|night\s+daily)(?:\s+(?:at\s+)?\d{1,2}\s*(?:am|pm))?$"
    r"|^after\s+(?:breakfast|lunch|dinner)$|^before\s+(?:breakfast|lunch|dinner)$|^pre\s*meal$|^(?:daily\s+)?night(?:\s*time)?$|"
    r"^(?:at\s+)?night\s*-\s*(?:at\s+)?\d{1,2}\s*pm$|^at\s+night\s*(?:-\s*)?(?:at\s+)?\d{1,2}\s*pm$|^at\s+night\s+for\s+\w[\w ]*$", re.I)
_HOURLY = [
    re.compile(r"\bevery\s+(\d+)\s*(?:h|hr|hrs|hour|hours|hourly)\b"),
    re.compile(r"\bq\s*(\d+)\s*h\b"),
    re.compile(r"\b(\d+)\s*(?:th\s+)?(?:hourly|hrly|hrs?|hours?)\b"),
    re.compile(r"\b(\d+)\s*th\s+hourly\b"),
    re.compile(r"\b(\d+)\s*th\s*hourly\b"),
]
_GRID_TOKEN = re.compile(r"^\s*(\d+(?:\.\d+)?(?:\s*/\s*\d+)?)\s*([a-z]*)\s*$", re.I)
_TRAIL_OK = re.compile(
    r"^(?:\s*[,;.\-)]*\s*)?(?:(?:before|after|with|empty|on|at|in|10|30|15|20)\b.*|"
    r"(?:morning|night|evening|afternoon|daily|everyday|morning\s*-?\s*after\s+food.*|"
    r"morning\s+and\s+night.*|night\s*-?\s*after\s+food.*)\s*)?$", re.I)


def _grid_slots(s: str):
    """Return list of slot tokens if s looks like a positional grid."""
    t = re.sub(r"[=_]", "-", s)
    t = re.sub(r"\s*-\s*", "-", t)
    t = re.sub(r"-{2,}", "-", t)
    # a single comma grid: 1,0,1
    m = re.match(r"^\(?\s*((?:[\d./a-z]+[ ]?)(?:[-,][ ]?[\d./a-z]+[ ]?)+)", t, re.I)
    return t, m


def _frequency_grid(raw: str, low: str):
    t = re.sub(r"[=_]", "-", low)
    t = re.sub(r"(?<=\d)\s*o\s*(?=-|$)|(?<=-)\s*o\s*(?=-|\d|$)", "0", t)  # 1-o-1
    t = re.sub(r"\s*-\s*", "-", t)
    t = re.sub(r"-{2,}", "-", t)
    t = re.sub(r"(?<=\d)\s*,\s*(?=\d)", "-", t)
    t = re.sub(r"\bhalf\b(?!\s*(?:an?\s+)?hour)", "1/2", t)
    t = re.sub(r"(?<=\d)\s+(?=[a-z])", "", t) if re.match(r"^\s*\d", t) and re.search(r"\d\s+(?:ml|cc|puffs?|drops?|tsp|tsf|units?|mg)\b", t) else t
    slot = (r"(?:\d+(?:\.\d+)?(?:\s*/\s*\d+)?)(?:\s?(?:ml|cc|puffs?|drops?|drop|tsp|tsf|tbsp|mg|mcg|g|units?|iu|am|pm|"
            r"sachets?|tabs?|caps?))?")
    m = re.match(r"^\(?\s*(" + slot + r"(?:-" + slot + r")+)", t)
    if not m:
        return None
    grid = m.group(1)
    rest = t[m.end():]
    slots = grid.split("-")
    if len(slots) == 2 and re.match(r"^\s*(?:times?|x\b|hourly|hours?|hrs?|houlry|days?|weekly|a\s+day|per\s)", rest):
        return None  # "2-3 times a day", "4-6 hourly": a range, not a grid
    return slots, rest, t


def parse_frequency(raw, *, default_sos_cap: float = 3) -> dict:
    """Read one frequency string.

    Keys: read, kind (regular|weekly|alternate_days|periodic|prn|stat|once|
    unreadable), doses_per_day (regular only), per_week (weekly / alternate /
    periodic average), interval_days, prn_cap_per_day, slot_amounts, assumptions,
    reason (when not read).
    """
    s = _norm(raw)
    if not s:
        return _unread("empty", kind="unreadable", empty=True)
    low = s.lower()
    out = {"read": True, "kind": None, "assumptions": []}

    # a duration written in the frequency field
    if re.fullmatch(r"\d+\s*(?:days?|weeks?|months?)", low):
        return _unread("duration written in frequency field", kind="unreadable")

    # -------- PRN / event driven --------
    sos = bool(_SOS_RE.search(low)) or bool(_SOS_EVENT_RE.search(low))
    sos_loose = bool(_SOS_LOOSE_RE.match(low)) and not re.search(r"\b(once|daily|night|twice|bd|od|tds|\d-\d)\b", low)
    # grid first (it also yields the cap for "1-1-1 SOS")
    g = _frequency_grid(s, low)
    if g:
        slots, rest, t = g
        parsed = []
        unit_in_slot = False
        for sl in slots:
            mm = re.fullmatch(r"\s*(\d+(?:\.\d+)?(?:\s*/\s*\d+)?)\s*([a-z]*)\s*", sl)
            if not mm:
                return _unread("malformed grid", kind="unreadable")
            digits = mm.group(1).replace(" ", "")
            if mm.group(2) in ("am", "pm"):
                return _unread("clock times written in the frequency grid", kind="unreadable")
            if mm.group(2):
                unit_in_slot = True
            if re.fullmatch(r"0\d+", digits.split("/")[0]) and "." not in digits:
                return _unread("malformed grid (slot with leading zero: %r)" % sl.strip(), kind="unreadable")
            v = _num(digits)
            if v is None:
                return _unread("malformed grid", kind="unreadable")
            parsed.append(v)
        if len(slots) > 8:
            return _unread("grid longer than 8 slots", kind="unreadable")
        if len(slots) == 2 and max(parsed) >= 10 and not unit_in_slot:
            return _unread("ambiguous 2-slot grid", kind="unreadable")
        if max(parsed) > 10 and not unit_in_slot:
            return _unread("slot >10 looks like a measure, not a count", kind="unreadable")
        units_seen = {re.sub(r"s$", "", re.sub(r"\d|\.|/|\s", "", sl)) for sl in slots} - {""}
        if len(units_seen) > 1:
            return _unread("mixed units inside the frequency grid", kind="unreadable")
        slot_unit = units_seen.pop() if units_seen else None
        if slot_unit and slot_unit not in ("ml", "cc", "puff", "drop", "tsp", "tsf", "mg", "unit"):
            return _unread("unrecognised unit inside the frequency grid", kind="unreadable")
        if _PHASE_RE.search(rest) or re.search(r"\bfor\s+\d+\s+(?:day|week|month)", rest) and re.search(r"\d-\d", rest) or \
                re.search(r"\d\s*-\s*\d", rest) and not re.fullmatch(r"[\s\d\-]*", rest):
            return _unread("multi-phase or day-restricted schedule", kind="unreadable")
        if any(p.search(rest) for p, _ in _WEEK_PHRASES) or _MONTH_RE.search(rest) or _ALT_RE.search(rest):
            return _unread("grid combined with a weekly/periodic phrase", kind="unreadable")
        total = sum(parsed)
        amounts = any(v not in (0, 1) for v in parsed)
        if sos_loose or sos or re.search(r"\bsos\b|\bas needed\b", rest):
            cap = total if total > 0 else None
            return {"read": True, "kind": "prn", "doses_per_day": None,
                    "prn_cap_per_day": cap, "slot_amounts": amounts,
                    "assumptions": [], "note": "grid with SOS: cap only"}
        if total == 0:
            return _unread("grid sums to zero", kind="unreadable")
        if slot_unit:
            if slot_unit in ("tsp", "tsf"):
                slot_unit, parsed = "ml", [v * 5 for v in parsed]
            elif slot_unit == "cc":
                slot_unit = "ml"
            out.update(kind="regular", doses_per_day=sum(1 for v in parsed if v > 0), slot_amounts=True,
                       slot_unit=slot_unit, slot_total=_clean(sum(parsed)), slots=[_clean(v) for v in parsed])
            out["assumptions"].append("amounts written inside the frequency slots (%s)" % slot_unit)
            return out
        out.update(kind="regular", doses_per_day=_clean(total), slot_amounts=amounts,
                   slots=[_clean(v) for v in parsed])
        return out

    # -------- PRN --------
    if sos or sos_loose:
        out.update(kind="prn", doses_per_day=None, prn_cap_per_day=None, slot_amounts=False)
        m = re.search(r"max(?:imum)?\s*(?:of\s*)?(\d+)", low)
        if m:
            out["prn_cap_per_day"] = int(m[1])
        else:
            for pat, n in _PER_DAY_PHRASES:
                if re.search(r"max(?:imum)?\s+" + pat.pattern, low):
                    out["prn_cap_per_day"] = n
                    break
        return out

    # stat / single dose
    if _STAT_RE.search(low):
        if _PHASE_RE.search(low):
            return _unread("multi-phase schedule", kind="unreadable")
        out.update(kind="stat", doses_per_day=None, doses_total=1)
        return out
    if re.fullmatch(r"(?:iv|im|sc|po)", low):
        return _unread("route written in frequency field", kind="unreadable")

    if _DAYLIST.match(low):
        n = len(_DAYTOK.findall(low))
        out.update(kind="weekly", doses_per_day=None, per_week=n, interval_days=7 if n == 1 else None)
        return out

    # -------- multi-phase --------
    if _PHASE_RE.search(low) or re.search(r"\bfor\s+\d+\s+(?:day|week|month)s?\b.*\b(?:day|week|month|once|\d-\d)", low):
        return _unread("multi-phase or day-restricted schedule", kind="unreadable")

    # ranges ("2-3 times a day", "every 4-6 hours", "once or twice a day")
    m = re.search(r"\b(\d)\s*(?:-|to)\s*(\d)\s*times\s*(?:a|per)?\s*(day|daily)?\b(?!\s*(?:a|per)?\s*week)", low)
    if m and not re.search(r"week|month", low) and int(m[1]) < int(m[2]):
        out.update(kind="regular", doses_per_day=None, doses_min=int(m[1]), doses_max=int(m[2]), slot_amounts=False, range=True)
        return out
    m = re.search(r"\b(?:once|1)\s+or\s+(?:twice|2)\b(?!\s*(?:a\s+)?week)", low)
    if m and not re.search(r"week|month", low):
        out.update(kind="regular", doses_per_day=None, doses_min=1, doses_max=2, slot_amounts=False, range=True)
        return out
    m = re.search(r"\bevery\s*(\d+)\s*(?:-|to)\s*(\d+)\s*(?:h|hr|hrs|hours?|hourly|houlry)\b|\b(\d+)\s*-\s*(\d+)\s*(?:hourly|houlry)\b|\bever\s+(\d+)\s*-\s*(\d+)\s*houlry", low)
    if m:
        a, b = [int(x) for x in m.groups() if x]
        if 0 < a < b <= 24:
            out.update(kind="regular", doses_per_day=None, doses_min=max(1, 24 // b), doses_max=max(1, 24 // a),
                       slot_amounts=False, range=True)
            return out
    if _RANGE_RE.search(low):
        return _unread("range (not a single frequency)", kind="unreadable")

    # -------- weekly / periodic --------
    for pat, n in _WEEK_PHRASES:
        m = pat.search(low)
        if m:
            if n is None:
                n = int(m.group(1))
            out.update(kind="weekly", doses_per_day=None, per_week=n, interval_days=7 if n == 1 else None)
            return out
    m = _ONCE_IN_N.search(low)
    if m:
        n = int(m[1]) * {"day": 1, "week": 7, "month": 30}[m[2]]
        out.update(kind="alternate_days" if n == 2 else "periodic", doses_per_day=None,
                   interval_days=n, per_week=7 / n)
        return out
    if _ALT_RE.search(low):
        out.update(kind="alternate_days", doses_per_day=None, interval_days=2, per_week=3.5)
        return out
    m = _EVERY_N_DAYS.search(low)
    if m and int(m[1]) > 0:
        n = int(m[1]) * {"day": 1, "week": 7, "month": 30}[m[2]]
        out.update(kind="periodic", doses_per_day=None, interval_days=n, per_week=7 / n)
        return out
    if _MONTH_RE.search(low):
        out.update(kind="periodic", doses_per_day=None, interval_days=30, per_week=7 / 30)
        return out
    if _YEAR_RE.search(low):
        out.update(kind="periodic", doses_per_day=None, interval_days=365, per_week=7 / 365)
        return out

    # -------- hours --------
    for pat in _HOURLY:
        m = pat.search(low)
        if m:
            h = int(m[1])
            if h <= 0 or h > 24:
                return _unread("hourly interval out of range", kind="unreadable")
            out.update(kind="regular", doses_per_day=max(1, 24 // h), slot_amounts=False)
            if 24 % h:
                out["assumptions"].append("24/%d floored (as Even)" % h)
            return out

    # -------- per-day phrases --------
    for pat, n in _PER_DAY_PHRASES:
        if pat.search(low):
            out.update(kind="regular", doses_per_day=n, slot_amounts=False)
            return out
    if _ONCE_ANCHOR.match(low):
        out.update(kind="regular", doses_per_day=1, slot_amounts=False)
        out["assumptions"].append("single time-of-day anchor read as once daily")
        return out
    if re.fullmatch(r"(?:one\s+)?(?:tablet|tab)\s+per\s+day|one tablet per day", low):
        out.update(kind="regular", doses_per_day=1, slot_amounts=False)
        return out
    if re.fullmatch(r"(?:morning|evening)\s+and\s+(?:night|evening)(?:\s+before\s+food)?|morning and night", low):
        out.update(kind="regular", doses_per_day=2, slot_amounts=False)
        return out
    m = re.fullmatch(r"(\d+(?:\.\d+)?(?:/\d+)?)", low)
    if m:
        v = _num(m[1])
        if v is not None and 0 < v <= 10:
            out.update(kind="regular", doses_per_day=_clean(v), slot_amounts=False)
            out["assumptions"].append("bare number read as doses per day")
            return out
    if re.search(r"\d+\s*units?\b", low) or re.search(r"\bpuffs?\b|\bdrops?\b", low):
        return _unread("dose amount written in frequency field", kind="unreadable")
    if re.search(r"\b(?:headwash|face\s*wash|local\s+application|application|apply|massage)\b", low):
        return _unread("application instruction, no frequency", kind="unreadable")
    return _unread("free text, no recognised frequency", kind="unreadable")


# --------------------------------------------------------------------------
# dosage (units per dose)
# --------------------------------------------------------------------------
_COUNT_UNITS = r"(?:tablets?|tabs?|tabl\w*|caps?|capsu\w*|capsuel|sachets?|amps?|ampoules?|vials?|puffs?|sprays?|patch(?:es)?|lozenges?|pills?|strips?|suppositor(?:y|ies)|pessar(?:y|ies)|respules?|inj(?:ection)?s?|doses?|nos?\.?|pcs|pieces?|packets?)"
_VOL = re.compile(r"(?<![\d.])(" + _NUM + r")\s*(ml|mls|cc|ltr|l)\b", re.I)
_TSP = re.compile(r"(?<![\d.])(" + _NUM + r"(?:/\d+)?)\s*(?:tsps?|tsf|teaspoons?|tea\s*spoons?)\b", re.I)
_TBSP = re.compile(r"(?<![\d.])(" + _NUM + r")\s*(?:tbsp|tablespoons?)\b", re.I)
_MASS_DOSE = re.compile(r"^(" + _NUM + r")\s*(mg|mcg|ug|g|gm|iu)\.?$", re.I)


def parse_dosage(raw) -> dict:
    """Read the dosage field: how many units (or mL, or mg) per administration.

    Keys: read, form ('count'|'volume'|'mass'|'other'|'unspecified'), amount,
    unit, assumptions, reason.
    """
    s = _norm(raw)
    if not s:
        return {"read": True, "form": "unspecified", "amount": None, "unit": None,
                "empty": True, "assumptions": ["dosage absent"]}
    low = s.lower()
    if re.search(r"\d\s*-\s*\d\s*-\s*\d", low) or re.fullmatch(r"\d+\s*-\s*\d+", low):
        return {"read": True, "form": "misfiled_frequency", "amount": None, "unit": None,
                "misfiled": s, "assumptions": ["frequency grid in the dosage field: not a unit count, one unit assumed (as Even)"]}
    if re.fullmatch(r"(?:twice|once|thrice|bd|od|tds|tid|qid|sos|stat|daily|weekly)\b.*", low):
        return {"read": True, "form": "misfiled_frequency", "amount": None, "unit": None,
                "misfiled": s, "assumptions": ["frequency in the dosage field: not a unit count, one unit assumed"]}
    m = re.fullmatch(r"(" + _NUM + r")\s*(?:-|to)\s*(" + _NUM + r")\s*(ml|mls|cc|tabs?|tablets?|caps?|capsules?|drops?|puffs?|sprays?|tsp|tsf|units?)?", low)
    if m and float(m[1]) < float(m[2]):
        return {"read": True, "form": "range", "amount": None, "unit": (m[3] or "unit").lower(),
                "amount_min": _clean(float(m[1])), "amount_max": _clean(float(m[2])), "assumptions": []}
    if re.search(r"\d\s*(?:-|to)\s*\d+(?:\.\d+)?\s*(?:ml|tab|cap|drop|puff|tsp)", low) or \
            re.search(r"\d\s*(?:-|to)\s*\d", low) and not re.search(r"/", low):
        return _unread("range or compound dose text", form="range")
    if re.search(r"\b(each|both|every)\b", low) and re.search(r"nostril|eye|ear|side|breast|nare", low):
        return {"read": True, "form": "other", "amount": None, "unit": "per_site", "assumptions":
                ["dose is per site (each/both): total not stated"]}
    if re.search(r"nebul|whole\s+bottle|empty\s+stomach|after\s+food|before\s+food|with\s+water|^locally?\b|^topical\b|^nasal\b|^oral\b|^syrup$|^inhaler$|^serum$|^cream$|^gel$", low) and not re.search(r"\d", low):
        return {"read": True, "form": "as_directed", "amount": None, "unit": None,
                "assumptions": ["instruction only, no quantity stated"]}
    if re.match(r"^(?:as\s+directed|as\s+advised|as\s+required|as\s+per|per\s+|as\s+instructed|as\s+needed)", low):
        return {"read": True, "form": "as_directed", "amount": None, "unit": None,
                "assumptions": ["no quantity stated (as directed)"]}
    m = _MASS_DOSE.match(low)
    if m:
        unit = m[2].lower()
        val = float(m[1])
        mg = _to_mg(val, unit)
        return {"read": True, "form": "mass", "amount": mg[0], "unit": mg[1],
                "assumptions": [], "raw_amount": val}
    if re.fullmatch(r"\d+(?:\.\d+)?\s*/\s*\d+(?:\.\d+)?\s*(?:mg|mcg|g)", low):
        return {"read": True, "form": "misfiled_strength", "amount": None, "unit": None, "misfiled": s,
                "assumptions": ["combination strength written in the dosage field: no unit count, one unit assumed"]}
    vol = _VOL.search(low)
    tsp = _TSP.search(low)
    tbsp = _TBSP.search(low)
    if vol:
        v = float(vol[1])
        if vol[2].lower() in ("l", "ltr"):
            v *= 1000
        return {"read": True, "form": "volume", "amount": _clean(v), "unit": "ml", "assumptions": []}
    if tsp:
        v = _num(tsp[1])
        return {"read": True, "form": "volume", "amount": _clean(v * 5), "unit": "ml",
                "assumptions": ["1 tsp = 5 mL"]}
    if tbsp:
        return {"read": True, "form": "volume", "amount": _clean(float(tbsp[1]) * 15), "unit": "ml",
                "assumptions": ["1 tbsp = 15 mL"]}
    # count forms
    m = re.match(r"^(?:(" + _NUM + r"(?:\s*/\s*\d+)?|\d+\s+\d+/\d+|half|one|two|three|four|five)\s*(?:½)?\s*)?(" + _COUNT_UNITS + r")\b", low)
    if m:
        n = m[1]
        if n is None:
            return {"read": True, "form": "count", "amount": 1, "unit": _unit_name(m[2]),
                    "assumptions": ["no number, one unit assumed"]}
        v = _WORDNUM.get(n) if n in _WORDNUM else _num(n)
        return _count(v, _unit_name(m[2]))
    m = re.match(r"^(" + _NUM + r"(?:\s*/\s*\d+)?)\s*(drops?|applications?|units?|finger\s*tip\s*units?|ftu|spoons?|scoops?|kits?|bottles?|ampules?|ampoules?|puffs?|respules?|gm|g|bag|tetrapack|transcap|atb)\b", low)
    if m:
        v = _num(m[1])
        return {"read": True, "form": "other", "amount": _clean(v), "unit": re.sub(r"s$", "", m[2]),
                "assumptions": []}
    m = re.fullmatch(r"(" + _NUM + r"(?:\s*/\s*\d+)?)", low)
    if m:
        v = _num(m[1])
        if v is None or v <= 0 or v > 20:
            return _unread("bare number outside 0-20 (not a unit count)", form="text")
        return {"read": True, "form": "count", "amount": _clean(v), "unit": "unit",
                "assumptions": ["bare number read as a unit count"]}
    if re.search(r"\b(drops?|puffs?|spray|application|apply|cream|ointment|gel|topical|layer|nebuli|neb|lotion|oil|powder|finger\s*tip|foam)\b", low):
        m = re.search(r"(" + _NUM + r")\s*(drops?|puffs?|sprays?)", low)
        if m:
            return {"read": True, "form": "other", "amount": _clean(float(m[1])),
                    "unit": re.sub(r"s$", "", m[2]), "assumptions": [], "note": "qualifier ignored"}
        return {"read": True, "form": "other", "amount": None, "unit": "topical",
                "assumptions": ["topical/inhaled: no countable amount"]}
    if re.fullmatch(r"(?:tablet|tab|capsule|cap)s?", low):
        return {"read": True, "form": "count", "amount": 1, "unit": low.rstrip("s"),
                "assumptions": ["no number, one unit assumed"]}
    return _unread("free text, no quantity", form="text")


def _unit_name(u):
    return re.sub(r"s$", "", u.lower().rstrip("."))


def _count(v, unit):
    if v is None or v <= 0:
        return _unread("zero or unreadable count", form="count")
    if v > 20:
        return _unread("count >20 (Even would silently use 1)", form="count")
    return {"read": True, "form": "count", "amount": _clean(v), "unit": unit, "assumptions": []}


def units_per_dose(dosage) -> float:
    """Even's UnitsPerDose (port, for parity tests): never fails, default 1."""
    s = _s(dosage)
    if not s:
        return 1.0
    if re.search(r"\d\s*-\s*\d\s*-\s*\d", s) or re.search(
            r"\d\s*mls?\b|\bcc\b|\btsp\b|teaspoons?|\bdrops?\b", s, re.I):
        return 1.0
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    n = float(m[1]) if m else 1.0
    return n if 0 < n <= 20 else 1.0


# --------------------------------------------------------------------------
# strength
# --------------------------------------------------------------------------
_MASS_MG = {"mg": 1.0, "g": 1000.0, "gm": 1000.0, "gms": 1000.0, "gram": 1000.0, "grams": 1000.0,
            "mcg": 0.001, "ug": 0.001, "mcgs": 0.001}


def _to_mg(v, unit):
    unit = unit.lower()
    if unit in _MASS_MG:
        return _clean(round(v * _MASS_MG[unit], 9)), "mg"
    if unit in ("iu", "units", "unit", "u"):
        return _clean(v), "iu"
    return _clean(v), unit


def strength_token_to_mg(tok):
    """Even's StrengthTokenToMg (port): number with optional unit -> mg; bare is mg."""
    m = re.search(r"(?i)(\d+(?:\.\d+)?)\s*(mg|mcg|ug|g|gm)?\b", _s(tok))
    if not m:
        return None
    v = float(m[1])
    u = (m[2] or "mg").lower()
    return v * _MASS_MG[u]


_PACK_ONLY = re.compile(r"^(" + _NUM + r")\s*(ml|l|ltr|gm|g|cm.*|mtr.*)$", re.I)
_SIMPLE = re.compile(r"^(" + _NUM + r")\s*(mg|mcg|ug|g|gm|gms|gram|grams|iu|units?|k|kiu|au|cu|lf|meq|mmol|million|billion)\b\.?\s*(.*)$", re.I)
_PCT = re.compile(r"^(" + _NUM + r")\s*%\s*(w\s*/\s*[vw])?\s*$|^(" + _NUM + r")\s*(w/w|w/v)$", re.I)
_CONC = re.compile(
    r"^(" + _NUM + r")\s*(mg|mcg|ug|g|gm|gms|iu|units?|meq|mmol)\s*(?:/|per|in|-)\s*(" + _NUM + r")?\s*(ml|g|gm|spray|puff|dose|drop|l)\b$", re.I)
_CONTAIN = re.compile(r"^(" + _NUM + r")\s*ml\s+contains?\s+(" + _NUM + r")\s*(mg|mcg|g)\b", re.I)
_ORG = re.compile(r"^(" + _NUM + r")\s*(billion|million)\s*(cfu|spores?)\b", re.I)


def _parse_strength_token(tok: str) -> dict:
    t = _norm(tok)
    low = t.lower()
    if not low:
        return _unread("empty strength part")
    if low in ("na", "n/a", "-", "nil"):
        return _unread("not applicable")
    # words in the strength field (names of products, sizes)
    m = _CONC.match(low)
    if m:
        unit_num = float(m[3]) if m[3] else 1.0
        den = m[4].lower()
        val, unit = _to_mg(float(m[1]), m[2])
        if den in ("ml", "l"):
            if den == "l":
                unit_num *= 1000
            return {"read": True, "form": "concentration", "value": val, "unit": unit,
                    "per": _clean(unit_num), "per_unit": "ml",
                    "per_ml": _clean(round(val / unit_num, 9))}
        if den in ("g", "gm"):
            return {"read": True, "form": "concentration", "value": val, "unit": unit,
                    "per": _clean(unit_num), "per_unit": "g"}
        return {"read": True, "form": "per_actuation", "value": val, "unit": unit,
                "per": _clean(unit_num), "per_unit": den}
    m = re.match(r"^(" + _NUM + r")\s*(mg|mcg|ug|g|gm)\s*-\s*(" + _NUM + r")\s*ml$", low)
    if m:  # "2.5 MG- 5 ML"
        val, unit = _to_mg(float(m[1]), m[2])
        n = float(m[3])
        return {"read": True, "form": "concentration", "value": val, "unit": unit,
                "per": _clean(n), "per_unit": "ml", "per_ml": _clean(round(val / n, 9))}
    m = re.match(r"^(" + _NUM + r")\s*(mg|mcg|ug|g|gm)\s+in\s+(" + _NUM + r")\s*ml$", low)
    if m:
        val, unit = _to_mg(float(m[1]), m[2])
        n = float(m[3])
        return {"read": True, "form": "concentration", "value": val, "unit": unit,
                "per": _clean(n), "per_unit": "ml", "per_ml": _clean(round(val / n, 9))}
    m = _CONTAIN.match(low)
    if m:
        val, unit = _to_mg(float(m[2]), m[3])
        n = float(m[1])
        return {"read": True, "form": "concentration", "value": val, "unit": unit,
                "per": _clean(n), "per_unit": "ml", "per_ml": _clean(round(val / n, 9))}
    m = _PCT.match(low)
    if m:
        v = float(m[1] or m[3])
        basis = (m[2] or m[4] or "").replace(" ", "")
        d = {"read": True, "form": "percent", "value": _clean(v), "unit": "%", "basis": basis or None}
        if basis == "w/v":
            d["per_ml_mg"] = _clean(round(v * 10, 6))
        return d
    m = re.match(r"^(" + _NUM + r")\s*w/w$", low)
    if m:
        return {"read": True, "form": "percent", "value": _clean(float(m[1])), "unit": "%", "basis": "w/w"}
    m = re.match(r"^(" + _NUM + r")\s*k$", low)
    if m:
        return {"read": True, "form": "plain", "value": _clean(float(m[1]) * 1000), "unit": "iu",
                "note": "K read as thousand IU"}
    m = re.match(r"^(" + _NUM + r")\s*(?:lac|lakh)s?$", low)
    if m:
        return _unread("lakh unit unclear")
    m = _SIMPLE.match(low)
    if m and not m[3].strip():
        unit = m[2].lower()
        v = float(m[1])
        if unit == "k":
            return {"read": True, "form": "plain", "value": _clean(v * 1000), "unit": "iu",
                    "note": "K read as thousand IU"}
        if unit in ("million", "billion"):
            return _unread("organism count, no unit")
        val, u = _to_mg(v, unit)
        return {"read": True, "form": "plain", "value": val, "unit": u}
    m = _ORG.match(low)
    if m:
        v = float(m[1]) * (1e9 if m[2] == "billion" else 1e6)
        return {"read": True, "form": "plain", "value": _clean(v), "unit": m[3].lower()}
    m = re.match(r"^(" + _NUM + r")\s*(million|billion|milli)\s*(spores?|cells?|cfu)", low)
    if m:
        scale = {"million": 1e6, "billion": 1e9, "milli": 1e3}[m[2]]
        return {"read": True, "form": "plain", "value": _clean(float(m[1]) * scale), "unit": m[3].lower()}
    m = re.match(r"^(" + _NUM + r")\s*(units?)$", low)
    if m:
        return {"read": True, "form": "plain", "value": _clean(float(m[1])), "unit": "iu"}
    m = _PACK_ONLY.match(low)
    if m:
        return {"read": True, "form": "pack_size", "value": _clean(float(m[1])), "unit": m[2].lower(),
                "note": "pack/volume size, not a per-unit strength"}
    if re.fullmatch(_NUM, low):
        return _unread("number without unit")
    if re.search(r"\d", low) and re.search(r"[a-z]{3,}", low):
        return _unread("product name or free text in the strength field")
    return _unread("no recognisable strength")


def parse_strength(raw) -> dict:
    """Read the strength field, split on '+'. Returns {read, parts:[...], reason}.

    ``read`` is True only when every part is readable.
    """
    s = _norm(raw)
    if not s:
        return _unread("empty", parts=[], empty=True)
    # parenthesised remarks like "(r" or "(30ml)"
    s2 = re.sub(r"\(.*?\)", " ", s)
    parts_raw = [p.strip() for p in s2.split("+") if p.strip()]
    if not parts_raw:
        return _unread("empty", parts=[], empty=True)
    parts = []
    for p in parts_raw:
        d = _parse_strength_token(p)
        d["raw"] = p
        parts.append(d)
    bad = [p for p in parts if not p["read"]]
    if bad:
        return _unread("; ".join(sorted({b["reason"] for b in bad})), parts=parts)
    return {"read": True, "parts": parts, "reason": None}


# --------------------------------------------------------------------------
# duration
# --------------------------------------------------------------------------
_DUR_UNITS = {"d": 1, "day": 1, "days": 1, "dy": 1, "dys": 1, "week": 7, "weeks": 7, "wk": 7, "wks": 7, "w": 7,
              "month": 30, "months": 30, "mth": 30, "mo": 30, "mos": 30, "m": 30, "year": 365, "years": 365,
              "yr": 365, "yrs": 365}
_OPEN = re.compile(r"\b(continue|continuing|ongoing|regular|lifelong|life\s*long|review|sos|needed|required|stat|"
                   r"indefinite|long\s*term|till|until|as\s+advised|as\s+directed|permanent|lifetime)\b", re.I)


def parse_duration(raw) -> dict:
    """Read a duration into days (week=7, month=30, year=365 as Even's parser).

    Keys: read, days (single value or None), days_min/days_max (ranges),
    kind ('days'|'range'|'open_ended'|'prn'|'single_dose'), reason, assumptions.
    A stated open-ended / as-needed / single-dose duration is *read* (kind says
    what it is) but has no day count, as Even's ParseDurationDays (-1).
    """
    s = _norm(raw)
    if not s:
        return _unread("empty", days=None, kind=None, empty=True)
    low = s.lower()
    unit_re = r"(days?|dys?|d|nights?|weeks?|wks?|w|months?|mth|mos?|years?|yrs?)"
    m = re.fullmatch(r"(?:for\s+)?(" + _NUM + r"|one|two|three|four|five|six|seven|ten|twelve)\s*"
                     + unit_re + r"\.?(?:\s*only)?", low)
    if m:
        n = float(_WORDNUM[m[1]]) if m[1] in _WORDNUM else float(m[1])
        if n <= 0:
            return _unread("zero duration", days=None, kind=None)
        u = m[2].rstrip("s") if m[2].startswith("night") else m[2]
        days = n * (1 if u.startswith("night") else _DUR_UNITS[m[2]])
        return {"read": True, "kind": "days", "days": _clean(days), "assumptions": []}
    m = re.fullmatch(r"(" + _NUM + r")\s*(?:-|to)\s*(" + _NUM + r")\s*" + unit_re + r"\.?", low)
    if m:
        k = 1 if m[3].startswith("night") else _DUR_UNITS[m[3]]
        lo, hi = float(m[1]) * k, float(m[2]) * k
        if 0 < lo < hi:
            return {"read": True, "kind": "range", "days": None, "days_min": _clean(lo),
                    "days_max": _clean(hi), "assumptions": []}
        return _unread("range not increasing", days=None, kind=None)
    m = re.fullmatch(r"(\d+)", low)
    if m:
        n = int(m[1])
        if 0 < n <= 365:
            return {"read": True, "kind": "days", "days": n, "assumptions": ["bare number read as days"]}
        return _unread("bare number outside 1-365", days=None, kind=None)
    if re.search(r"\bsos\b|\bprn\b|when\s+needed|as\s+needed|as\s+required|if\s+needed|till\s+needed", low):
        return {"read": True, "kind": "prn", "days": None, "assumptions": []}
    if re.fullmatch(r"(?:stat|single dose|once|one dose|one time|1 dose|immediately)(?: only)?", low):
        return {"read": True, "kind": "single_dose", "days": None, "assumptions": []}
    if re.search(r"\d\s*(?:-|to)\s*\d\s*-\s*\d|\d-\d-\d", low):
        return _unread("frequency grid written in the duration field", days=None, kind=None)
    if _OPEN.search(low) or re.fullmatch(r"(?:daily|regularly|everyday|to be continued|continued)", low) or \
            re.search(r"^(?:till|until)\b", low):
        if re.search(r"\d+\s*(?:days?|weeks?|months?)", low) and re.search(r"later|then|followed", low):
            return _unread("multi-phase duration", days=None, kind=None)
        return {"read": True, "kind": "open_ended", "days": None, "assumptions": []}
    if re.search(r"\bshots?\b|\blater\b|\bthen\b|\bfollowed\b|\bf/b\b|\bdose\b|\bdoses\b|\bvaccin", low):
        return {"read": True, "kind": "multi_phase", "days": None, "assumptions": []}
    if re.search(r"\d", low):
        return _unread("text around the number (not a plain duration)", days=None, kind=None)
    return _unread("no number", days=None, kind=None)


# --------------------------------------------------------------------------
# parse_med
# --------------------------------------------------------------------------
_ALIASES = {
    "brand": ("brand", "brand_name"),
    "generic": ("generic", "generic_name", "generic_molecule"),
    "strength": ("strength",),
    "dosage": ("dosage", "dose"),
    "frequency": ("frequency",),
    "duration": ("duration", "duration_days"),
    "route": ("route", "route_of_administration"),
    "drug_code": ("drug_code",),
}


def _pick(fields, key):
    for k in _ALIASES[key]:
        v = fields.get(k)
        if v is not None and str(v).strip() != "":
            return v
    return None


_LIQUID_FORM = re.compile(r"syrup|suspension|solution|\bdrops?\b|elixir|linctus|\bliquid\b|\bsyp\b|\bsusp\b|\bemulsion\b|\binj", re.I)
_TOPICAL_FORM = re.compile(r"\b(cream|gel|ointment|oint|lotion|shampoo|soap|spray|foam|paint|powder|solution|wash|oil|serum|scalp|dusting)\b", re.I)


def _split_generic(g):
    if not g:
        return []
    g2 = re.sub(r"\(.*?\)", " ", g)
    return [p.strip() for p in g2.split("+") if p.strip()]


def _embedded_strength(frag):
    m = re.search(r"(?i)(\d+(?:\.\d+)?)\s*(mg|mcg|ug|g|gm)\b", frag)
    return _parse_strength_token(m.group(0)) if m else None


def _mk_ingredient(name, st):
    ing = {"name": name, "strength": None, "strength_value": None, "strength_unit": None,
           "per_ml": None, "strength_form": None, "read": False, "reason": None}
    if st is None:
        ing["reason"] = "strength missing"
        return ing
    if not st["read"]:
        ing["reason"] = "strength unreadable: " + st["reason"]
        return ing
    ing.update(strength=st, strength_value=st["value"], strength_unit=st["unit"],
               strength_form=st["form"], per_ml=st.get("per_ml"), read=True)
    return ing


def parse_med(fields: dict) -> dict:
    """Parse one medicine from its EMR/EMR fields.  Never raises on bad data."""
    fields = fields or {}
    brand = _pick(fields, "brand")
    generic = _pick(fields, "generic")
    strength_raw = _pick(fields, "strength")
    dosage_raw = _pick(fields, "dosage")
    freq_raw = _pick(fields, "frequency")
    dur_raw = _pick(fields, "duration")
    route = _pick(fields, "route")

    reasons = []
    assumptions = []
    freq = parse_frequency(freq_raw)
    dos = parse_dosage(dosage_raw)
    if not freq["read"] and dos.get("form") == "misfiled_frequency":
        alt = parse_frequency(dos["misfiled"])
        if alt["read"]:
            freq = alt
            freq["assumptions"] = freq.get("assumptions", []) + ["frequency taken from the dosage field"]
    st = parse_strength(strength_raw)
    dur = parse_duration(dur_raw)

    if not freq["read"]:
        reasons.append("frequency: " + freq["reason"])
    if not dur["read"] and not dur.get("empty"):
        reasons.append("duration: " + dur["reason"])
    if not dos["read"]:
        reasons.append("dosage: " + dos["reason"])
    if st.get("empty"):
        reasons.append("strength: empty")
    elif not st["read"]:
        reasons.append("strength: " + st["reason"])
    assumptions += freq.get("assumptions", []) + dos.get("assumptions", [])

    # ---------- ingredients ----------
    names = _split_generic(_s(generic) if generic else "")
    sparts = st.get("parts", [])
    # strength given only inside the generic fragment ("Chlorzoxazone 500 Mg")
    ingredients = []
    if names:
        aligned = len(sparts) == len(names)
        for i, nm in enumerate(names):
            if aligned:
                tok = sparts[i]
                ingredients.append(_mk_ingredient(nm, tok))
                continue
            emb = _embedded_strength(nm)
            if emb is not None and emb["read"]:
                ingredients.append(_mk_ingredient(nm, emb))
            elif len(names) == 1 and len(sparts) == 1:
                ingredients.append(_mk_ingredient(nm, sparts[0]))
            elif not sparts:
                ingredients.append(_mk_ingredient(nm, None))
            else:
                x = _mk_ingredient(nm, None)
                x["reason"] = "%d strength parts for %d ingredients" % (len(sparts), len(names))
                ingredients.append(x)
    else:
        for tok in sparts:
            ing = _mk_ingredient(None, tok)
            ingredients.append(ing)
        if not sparts:
            ingredients.append(_mk_ingredient(None, None))
        if len(sparts) > 1 or sparts:
            assumptions.append("generic absent: ingredients taken from strength parts, names unknown")

    # ---------- amounts ----------
    kind = freq["kind"]
    dpd = freq.get("doses_per_day")
    unit_amt = dos.get("amount")
    form = dos.get("form")
    if form in ("misfiled_frequency", "misfiled_strength"):
        form, unit_amt = "unspecified", None   # Even: unit count 1
    dmin, dmax = freq.get("doses_min"), freq.get("doses_max")
    slot_unit, slot_total = freq.get("slot_unit"), freq.get("slot_total")
    brand_s = _s(brand)
    liquid = bool(_LIQUID_FORM.search(brand_s))
    topical = bool(_TOPICAL_FORM.search(brand_s)) and not re.search(r"\btab|\bcap", brand_s, re.I)
    per_week_doses = freq.get("per_week")

    for ing in ingredients:
        ing["units_per_dose"] = None
        ing["daily_amount"] = None
        ing["per_week_amount"] = None
        ing["amount_per_dose"] = None
        ing["amount_unit"] = ing["strength_unit"]
        ing["daily_amount_min"] = ing["daily_amount_max"] = None
        ing["amount_reason"] = None
        ing["assumptions"] = []
        r = None
        if not ing["read"]:
            r = ing["reason"]
        elif ing["strength_form"] == "pack_size":
            r = "strength field is a pack size, not a per-unit strength"
        elif not dos["read"]:
            r = "dosage unreadable: " + dos["reason"]
        elif form == "as_directed":
            r = "dosage is 'as directed': no quantity"
        elif form == "range":
            r = "dosage is a range"
        elif slot_unit:
            sf = ing["strength_form"]
            if slot_unit == "ml" and sf == "concentration" and ing.get("per_ml") is not None:
                ing["daily_amount"] = _clean(round(slot_total * ing["per_ml"], 9))
                ing["amount_per_dose"] = None
            elif slot_unit in ("puff", "drop", "unit") and sf == "per_actuation" and slot_unit == "puff":
                ing["daily_amount"] = _clean(round(slot_total * ing["strength_value"], 9))
            else:
                r = "amounts in the frequency slots (%s) do not match the strength form" % slot_unit
        elif kind in ("prn",):
            r = "PRN: daily amount unknown" + (" (cap %s doses/day)" % freq["prn_cap_per_day"] if freq.get("prn_cap_per_day") else "")
        elif kind == "stat":
            r = "stat: single dose, no daily amount"
        elif kind == "unreadable":
            r = "frequency unreadable: " + freq["reason"]
        elif topical and ing["strength_form"] in ("percent", "concentration") and form in ("other", "unspecified"):
            r = "topical product: no mass-per-dose"
        else:
            # per-dose amount
            sf = ing["strength_form"]
            apd = None
            if form == "mass":
                if len(ingredients) == 1:
                    if dos["unit"] == ing["strength_unit"] or sf == "plain" and dos["unit"] == ing["strength_unit"]:
                        apd = dos["amount"]
                        ing["assumptions"].append("dosage given as a mass: used directly")
                    else:
                        r = "dosage mass unit differs from strength unit"
                else:
                    r = "dosage given as a mass for a combination product"
            elif sf in ("plain",):
                if form == "count" or form == "unspecified":
                    ing["units_per_dose"] = unit_amt if unit_amt is not None else 1
                    if unit_amt is None:
                        ing["assumptions"].append("units per dose assumed 1 (dosage absent; as Even)")
                    if liquid and form == "unspecified":
                        r = "liquid product with no volume dose"
                    else:
                        apd = ing["units_per_dose"] * ing["strength_value"]
                elif form == "volume":
                    r = "volume dose but strength is not a concentration"
                else:
                    r = "dosage is not a countable unit (%s)" % dos.get("unit")
            elif sf == "concentration":
                if form == "volume" and ing.get("per_ml") is not None:
                    ing["units_per_dose"] = unit_amt
                    apd = unit_amt * ing["per_ml"]
                elif form in ("count", "unspecified") and ing["strength"].get("per_unit") == "ml":
                    r = "concentration strength with no volume dose"
                else:
                    r = "concentration strength with dosage not in mL"
            elif sf == "per_actuation":
                if form == "other" and dos.get("unit") in ("puff", "spray") and unit_amt:
                    ing["units_per_dose"] = unit_amt
                    apd = unit_amt * ing["strength_value"]
                elif form == "count" and dos.get("unit") in ("puff", "spray", "unit") and unit_amt:
                    ing["units_per_dose"] = unit_amt
                    apd = unit_amt * ing["strength_value"]
                else:
                    r = "per-actuation strength without a puff/spray count"
            elif sf == "percent":
                r = "percent strength: needs a volume or weight"
            if r is None and apd is not None:
                apd = _clean(round(apd, 9))
                ing["amount_per_dose"] = apd
                if kind == "regular" and dpd is None and dmin is not None:
                    ing["daily_amount_min"] = _clean(round(apd * dmin, 9))
                    ing["daily_amount_max"] = _clean(round(apd * dmax, 9))
                    r = "frequency is a range: min/max daily amount given"
                    ing["amount_reason"] = r
                elif kind == "regular":
                    if freq.get("slot_amounts") and ing["units_per_dose"] not in (None, 1):
                        r = "ambiguous: grid slots are amounts and the dosage also gives a count"
                    else:
                        ing["daily_amount"] = _clean(round(apd * dpd, 9))
                elif kind in ("weekly", "alternate_days", "periodic"):
                    pw = freq["per_week"]
                    ing["per_week_amount"] = _clean(round(apd * pw, 9))
                    r = "%s: no daily amount, per-week average given" % kind.replace("_", " ")
                    ing["amount_reason"] = r
                elif kind == "once":
                    r = "once: single dose, no daily amount"
        if r and not ing["amount_reason"]:
            ing["amount_reason"] = r
        if ing["daily_amount"] is None and ing["amount_reason"] is None:
            ing["amount_reason"] = "not computed"
        # drop the nested raw token to keep the output flat
    for ing in ingredients:
        ing.pop("strength", None)

    out = {
        "brand": brand_s or None,
        "generic": _s(generic) or None,
        "route": _s(route) or None,
        "drug_code": _s(fields.get("drug_code")) or None,
        "ingredients": ingredients,
        "n_ingredients": len(ingredients),
        "dosage": {k: dos.get(k) for k in ("read", "form", "amount", "unit", "reason")},
        "units_per_dose": dos.get("amount") if dos.get("form") in ("count", "volume") else None,
        "schedule": {
            "kind": kind,
            "doses_per_day": dpd,
            "per_week": per_week_doses,
            "interval_days": freq.get("interval_days"),
            "prn_cap_per_day": freq.get("prn_cap_per_day"),
            "doses_min": freq.get("doses_min"), "doses_max": freq.get("doses_max"),
            "slot_unit": freq.get("slot_unit"),
            "slot_amounts": freq.get("slot_amounts", False),
            "read": freq["read"],
            "reason": freq.get("reason"),
        },
        "duration_days": dur.get("days"),
        "duration_read": bool(dur["read"]),
        "reasons": reasons,
        "assumptions": assumptions,
    }
    # convenience: first/only ingredient daily amount
    out["daily_amounts"] = [i["daily_amount"] for i in ingredients]
    return out
