"""Dose reading for V6. Reads the amount, the frequency and the total per day of one line; refuses what cannot be believed.

Numbers: "2,5" is 2.5 (one or two digits after a comma), "1,200" is 1200 (exactly three digits), anything else with a comma is unreadable.
Frequencies: OD, BD/BID, TDS/TID, QID, HS, qNh, "N hourly", "every N hours", m-n-o (1-0-1, 1-1-1, 0-0-1, half = 0.5); once, twice or thrice weekly and
"every week" are weekly and never daily. daily_dose (with its unit) is used first and is never overwritten by text."""
import csv
import os
import re
import unicodedata

NUM = r"\d+(?:[.,]\d+)*"
UNIT = r"(mg|mgs|mcg|mcgs|microgram|micrograms|µg|μg|ug|ugs|µgs|μgs|g|gm|gms|gram|grams|milligram|milligrams)"
AMOUNT = re.compile(r"(?<![\d.,])(" + NUM + r")\s*" + UNIT + r"(?![a-z])(\s*/\s*(kg|m2|m²|sqm))?", re.I)
WORDNUM = {"once": 1, "one": 1, "twice": 2, "two": 2, "thrice": 3, "three": 3, "four": 4, "1": 1, "2": 2, "3": 3, "4": 4}
OMEGA = "(?<![a-z])"
DEFAULT_MAX = 20000.0  # mg per day: no systemic medicine is taken in a larger amount (a generic ceiling; molecules in dose_limits.csv have their own)


DIGITS = "".join(str(i) for i in range(10))


def norm_text(text):
    """Unicode digits and separators -> ASCII. -> (text, mixed): mixed is True when one number holds digits of two scripts."""
    out, mixed, tok, scripts = [], False, "", set()
    t = (text or "").replace("\u066b", ".").replace("\u066c", ",").replace("\u00a0", "\u00a0").replace("\u202f", "\u00a0").replace("\u2009", "\u00a0")
    for ch in t:
        if ch.isdigit() and ch not in "0123_456789".replace("_", ""):
            try:
                d = str(unicodedata.decimal(ch))
            except (ValueError, TypeError):
                d = ch
            scripts.add(unicodedata.name(ch, "X").split(" DIGIT")[0])
            out.append(d)
            tok += ch
        elif ch in DIGITS:
            scripts.add("ASCII")
            out.append(ch)
            tok += ch
        elif ch in ".,\u00a0" and tok:
            out.append(ch)
        else:
            if len(scripts) > 1:
                mixed = True
            scripts, tok = set(), ""
            out.append(ch)
    if len(scripts) > 1:
        mixed = True
    # a no-break space between a digit and a group of exactly three digits is a thousands separator
    s2 = re.sub(r"(?<=\d)\u00a0(?=\d{3}(?!\d))", ",", "".join(out))
    return s2.replace("\u00a0", " "), mixed


def number(s):
    """'2.5' -> 2.5; '2,5' -> 2.5; '1,200' -> 1200; '1,2000', '1,5,0', '1.2,3' -> None (could not be read)."""
    s = s.strip()
    if re.fullmatch(r"\d+", s):
        return float(s)
    if re.fullmatch(r"\d+\.\d+", s):
        return float(s)
    if re.fullmatch(r"\d{1,3}(,\d{3})+", s):
        return float(s.replace(",", ""))
    m = re.fullmatch(r"(\d+),(\d{1,2})", s)
    if m:
        return float(m.group(1) + "." + m.group(2))
    return None


def to_mg(x, unit):
    u = unit.lower()
    if u in ("mcg", "mcgs", "microgram", "micrograms", "ug", "ugs", "µg", "μg", "µgs", "μgs"):
        return x / 1000.0
    if u in ("g", "gm", "gms", "gram", "grams"):
        return x * 1000.0
    return x


def _frac(t):
    t = t.strip().lower()
    if t in ("half", "1/2", "½", "0.5", ".5"):
        return 0.5
    if t in ("quarter", "1/4", "¼"):
        return 0.25
    try:
        return float(t)
    except ValueError:
        return None


_T = r"(1/2|½|half|\d{1,2}(?:\.\d)?)"
MNO = re.compile(r"(?<![\d.\-/])" + _T + r"\s*-\s*" + _T + r"\s*-\s*" + _T + r"(?:\s*-\s*" + _T + r")?(?![\d\-/])", re.I)


HINDI = {"subah": "m", "savere": "m", "dopahar": "n", "shaam": "e", "sham": "e", "raat": "t"}
HINDI_RX = re.compile(r"(?<![a-z])(subah|savere|dopahar|shaam|sham|raat)(?![a-z])")


def _hindi_slots(t):
    """-> None when the text has no time word; else (n or None, text with the time words and 'aur' between them blanked). n is None when it cannot be counted
    (two words for one time of day, a digit written beside a time word)."""
    ws = HINDI_RX.findall(t)
    if not ws:
        return None
    if re.search(r"(?<![a-z\d.])\d+(?:\.\d+)?\s*(?:x\s*)?(?:subah|savere|dopahar|shaam|sham|raat)(?![a-z])|(?:subah|savere|dopahar|shaam|sham|raat)\s*[:=-]?\s*\d+(?:\.\d+)?(?![\d.])(?!\s*(?:mg|mcg|g|gm|ml|ug|tab|cap))", t):
        return None, t
    slots = [HINDI[w] for w in ws]
    if len(set(slots)) != len(slots):
        return None, t
    u = HINDI_RX.sub(" ", t)
    u = re.sub(r"(?<![a-z])aur(?![a-z])", " ", u)
    return len(slots), u


def frequency(text):
    """text -> (doses_per_day or None, weekly: bool, refused: reason or None). weekly: doses_per_day is already a fraction of a day."""
    t = " " + (text or "").lower().replace("–", "-").replace("—", "-") + " "
    if re.search(r"(?<![a-z])(monthly|per month|a month|each month|every\s+(?:\d+\s+)?months?|yearly|annually|q\s*\d*\s*mo)(?![a-z])", t):
        return None, False, "a monthly or rarer dose is not turned into a daily amount"
    # weekly first: "once weekly" holds "once"
    m = re.search(r"(?<![a-z])(once|twice|thrice|one|two|three|1|2|3)?\s*(?:times?\s*)?(?:a|per|each|every)?\s*(?:weeks?|weekly)(?![a-z])", t)
    if re.search(r"(?<![a-z])(weekly|per week|a week|each week|every week|/\s*wk|/\s*week|q\s*1?\s*w|once a week|twice a week)(?![a-z])", t):
        k = re.search(r"(?<![a-z\d])(once|twice|thrice|one|two|three|\d)\s*(?:times?\s*)?(?:a|per|each|every)?\s*(?:week)", t)
        n = WORDNUM.get(k.group(1), 1) if k else 1
        if re.search(r"(?<![a-z])twice\s+weekly|(?<![a-z])2\s*x\s*weekly", t):
            n = 2
        if re.search(r"(?<![a-z])(thrice|three\s+times)\s+weekly", t):
            n = 3
        if re.search(r"(?<![a-z])every\s+(\d+)\s+weeks?", t):
            n = 1.0 / int(re.search(r"every\s+(\d+)\s+weeks?", t).group(1))
        return n / 7.0, True, None
    m = MNO.search(t)
    if m:
        vals = [_frac(x) for x in m.groups() if x is not None]
        if None in vals:
            return None, False, "the m-n-o frequency could not be read"
        tot = sum(vals)
        if tot <= 0:
            return None, False, "the m-n-o frequency adds up to nothing"
        return tot, False, None
    m = re.search(r"(?<![\w.])(\d+|one|two|three|four|five|six)\s*(?:times|time|x|×|doses|dose)\s*(?:a|per|each|/)?\s*(?:day|daily|d)(?![a-z])", t) or \
        re.search(r"(?<![\w.])(\d+)\s*/\s*day(?![a-z])", t)
    if m:
        n = WORDNUM.get(m.group(1)) or CW.get(m.group(1)) or (int(m.group(1)) if m.group(1).isdigit() else None)
        if n and 0 < n <= 24:
            return float(n), False, None
        return None, False, "the number of doses a day could not be read"
    rules = (
        (r"(?<![a-z])q\s*(\d{1,2})\s*h(?:rs?|ours?)?(?![a-z])", "q"),
        (r"(?<![a-z\d])(\d{1,2})\s*-?\s*hourly(?![a-z])", "q"),
        (r"(?<![a-z])every\s+(\d{1,2})\s*(?:h|hr|hrs|hour|hours)(?![a-z])", "q"),
    )
    for rx, _ in rules:
        m = re.search(rx, t)
        if m:
            n = int(m.group(1))
            if n <= 0 or n > 24:
                if n > 24 and n % 24 == 0:
                    return 24.0 / n, False, None
                return None, False, "the interval %s hours could not be read" % n
            return 24.0 / n, False, None
    m = re.search(r"(?<![a-z])every\s+(\d+)\s+days?(?![a-z])", t)
    if m and int(m.group(1)) > 0:
        return 1.0 / int(m.group(1)), False, None
    if re.search(r"(?<![a-z])(alternate days?|every other day|on alternate days|q\.?\s?o\.?\s?d\.?|e\.?o\.?d\.?)(?![a-z])", t):
        return 0.5, False, None
    # Hindi/Hinglish time words: each distinct time of day is one dose ("subah raat" is 2, "subah aur raat" is 2, "subah dopahar shaam" is 3). Two words for
    # the same time (subah savere) or a count we cannot make are not guessed
    hs = _hindi_slots(t)
    if hs is not None:
        n_h, t = hs
        if n_h is None:
            return None, False, "the time words (subah, savere, dopahar, shaam, raat) could not be counted as doses a day"
        if n_h > 4:
            return None, False, "more than four time words could not be counted as doses a day"
    else:
        n_h = None
    # every frequency phrase of the text is read once (and blanked), so "twice daily" is one phrase; two different frequencies in one text are not settled
    DAILY = r"(?:\s*(?:daily|a day|per day|each day|every day|/\s*day))?"
    found_f, rest = set(), t
    if n_h:
        found_f.add(n_h)
    for pat, n in ((r"(?<![a-z])(qid|qds|q\.i\.d\.?|four times|4 times|4x|four x)(?![a-z])" + DAILY, 4),
                   (r"(?<![a-z])(tid|tds|t\.d\.s\.?|t\.i\.d\.?|three times|thrice|3 times|3x|three x)(?![a-z])" + DAILY, 3),
                   (r"(?<![a-z])(bid|bd|b\.i\.d\.?|b\.d\.?|twice|2 times|2x|two times|two x)(?![a-z])" + DAILY, 2),
                   (r"(?<![a-z])(od|o\.d\.?|qd|q\.d\.?|once|daily|every day|each day|nocte|at night|hs|qhs|h\.s\.|bedtime|at bedtime|mane|qam|qpm|q24h|every 24 hours?|1 time|1x|per day|a day|/\s*day)(?![a-z])", 1)):
        if re.search(pat, rest):
            found_f.add(n)
            rest = re.sub(pat, " ", rest)
    if len(found_f) == 1:
        return float(next(iter(found_f))), False, None
    if len(found_f) > 1:
        return None, False, "more than one frequency in the text (%s a day); send one" % " and ".join("%g" % x for x in sorted(found_f))
    return None, False, None


def limits(path=None):
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "dose_limits.csv")
    out = {}
    if os.path.exists(path):
        with open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                try:
                    out[r["molecule"].strip().lower()] = float(r["max_per_day_mg"])
                except (KeyError, ValueError):
                    pass
                try:
                    if r["molecule"].strip() != "*":
                        MINS[r["molecule"].strip().lower()] = float(r["label_max_per_day_mg"]) / 1000.0
                except (KeyError, ValueError):
                    pass
    return out


_LIM = None
MINS = {}   # a molecule's implausibly low daily amount: at or under one thousandth of its label maximum (a unit slip)


def max_for(name):
    global _LIM
    if _LIM is None:
        _LIM = limits()
    return _LIM.get((name or "").lower(), _LIM.get("*", DEFAULT_MAX))


COUNT = r"(\d+(?:\.\d+)?|one|two|three|four|five|six|1/2|½|half|quarter|¼)"
CW = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "1/2": 0.5, "½": 0.5, "half": 0.5, "quarter": 0.25, "¼": 0.25}
UNITS_FORM = r"(?:tabs?|tablets?|caps?|capsules?|pills?)"
DURATION = r"(?!\s*(?:days?|weeks?|wks?|months?|d\b|times|doses))"


def _count(t):
    t = t.lower()
    return CW[t] if t in CW else float(t)


def amounts(text, bound=None):
    """text -> (dose_mg per administration or None, problem or None, refused or None). One amount, a count of tablets times a strength, or a
    concentration times a volume; anything else with two amounts, a per-kg or per-m2 strength or a strength with no volume is a problem."""
    text, mixed = norm_text(text)
    if mixed:
        return None, "one number is written with digits of two scripts", None
    t = text
    # "half a tablet of 5 mg", "a half", "one and a half tablets": the count words the multiplier reads
    t = re.sub(r"\b(?:one|1)\s+and\s+(?:a\s+)?half\b", "1.5", t, flags=re.I)
    t = re.sub(r"\b(?:half\s+(?:of\s+)?a|a\s+half(?:\s+of)?|one\s+half|half\s+of)\b", "half", t, flags=re.I)
    t = re.sub(r"\b(?:quarter\s+(?:of\s+)?a|a\s+quarter(?:\s+of)?|one\s+quarter)\b", "quarter", t, flags=re.I)
    # a bound with an amount after it ("max 2 x 300 mg daily", "up to 300 mg", "not more than 2 x 150 mg") stays a bound: the amount is read as
    # the upper value and the caller is told (bound list), so the gate uses it only when every reading at or below it gives one verdict
    BW = r"\b(?:max(?:imum)?|up\s*to|not\s+more\s+than|at\s+most)\b\.?\s*(?:of\s*)?"
    if re.search(BW + r"(?:\d+(?:[.,]\d+)*|one|two|three|four|five|six|half|1/2|\u00bd)\s*(?:x|\u00d7|times|tabs?|tablets?|caps?|capsules?)?\s*(?:of\s*)?" + NUM + r"\s*" + UNIT + r"(?![a-z])", t, re.I) or \
            re.search(BW + NUM + r"\s*" + UNIT + r"(?![a-z])", t, re.I):
        if bound is not None:
            bound.append(True)
        t = re.sub(BW, " ", t, count=1, flags=re.I)
    # "as needed, max 2 times a day" is a frequency (the stated maximum is the daily count), not a bound on the amount
    t = re.sub(r"\b(?:max(?:imum)?|up\s*to|not\s+more\s+than)\s*(?:of\s*)?(?:\d+|one|two|three|four|five|six)\s*(?:times|time|x|\u00d7|doses?)\s*(?:a|per|each|/)?\s*(?:day|daily|24\s*h(?:ours?)?)?(?![a-z])", " ", t, flags=re.I)
    # an amount written as an estimate or a bound ("approx 5 mg", "5 mg?", "<5 mg", "up to 5 mg", "at least 5 mg"): not one dose
    m = re.search(r"(?:approx\w*|\babout|\baround|\bcirca|\broughly|\bca\.|~|<|>|\u2264|\u2265|\bup\s*to|\bat\s+least|\bat\s+most|\bmax(?:imum)?\b|\bmin(?:imum)?\b|"
                  r"\bmore\s+than|\bless\s+than|\bover\b|\bunder\b|\bnot\s+more\b)\s*\.?\s*\d", t, re.I) or \
        re.search(r"\d\s*" + UNIT + r"\s*\??\s*\?", t, re.I) or re.search(r"\d\s*" + UNIT + r"\s*\(\s*\?\s*\)", t, re.I)
    if m:
        return None, "the amount %r is an estimate or a bound, not one dose; send the dose" % t.strip()[:40], None
    # a space, an apostrophe or an underscore inside a thousands number ("1 200 mg", "1'200 mg"): not guessed
    m = re.search(r"(?<![\d.,\-/x\u00d7])(\d{1,3})(?:\s+|['\u2019\u2018`\u00b4_])(\d{3})\s*" + UNIT + r"(?![a-z])", t, re.I)
    if m:
        return None, "the amount %r could not be read (a space or apostrophe inside a number: 1 200 may be 1200 or two amounts)" % m.group(0).strip(), None
    # two amounts as a range ("2.5-5 mg", "2.5 to 5 mg"): not one of them
    m = re.search(r"(?<![\d.,\-/])(" + NUM + r")\s*(?:" + UNIT + r")?\s*(?:-|\u2013|\u2014|\bto\b|\bor\b)\s*(" + NUM + r")\s*" + UNIT + r"(?![a-z])", t, re.I)
    if m and not re.search(r"(?<![\d.\-])\d+\s*-\s*\d+\s*-\s*\d+", m.group(0)):
        return None, "the amount %r is a range of two amounts; send one dose" % m.group(0).strip(), None
    # a comma or a dot that could be a decimal mark or a thousands mark beside a space or a middle dot: not guessed
    m = re.search(r"(?<![\d.,])(\d+)\s*(?:,\s+|\u00b7|\u2022|\.\s+|\u2024)\d+(?:[.,]\d+)*\s*" + UNIT + r"(?![a-z])", t, re.I)
    if m:
        return None, "the amount %r could not be read (a comma, dot or space inside a number)" % m.group(0).strip(), None
    m = re.search(r"(?<![\d.,])([1-9]\d{0,2})\.(\d0{2})\s*" + UNIT + r"(?![a-z])", t, re.I)
    if m:
        return None, "the amount %r could not be read (1.200 may be 1.2 or 1200)" % m.group(0).strip(), None
    # per kg / per m2: never a flat amount
    m = re.search(r"(?<![\d.,])(" + NUM + r")\s*" + UNIT + r"\s*/\s*(?:kg|m2|m²|sqm|sq\.? ?m)\b", t, re.I)
    if m:
        return None, "the dose %s%s is per kg or per m2; it is not read as a flat amount" % (m.group(1), m.group(2)), None
    # a concentration (80 mg/mL, 125 mg/5 mL) is a strength, not a dose: it needs a volume
    m = re.search(r"(?<![\d.,])(" + NUM + r")\s*" + UNIT + r"\s*/\s*(" + NUM + r")?\s*ml\b", t, re.I)
    if m:
        c, d = number(m.group(1)), (number(m.group(3)) if m.group(3) else 1.0)
        rest = t[:m.start()] + " " + t[m.end():]
        v = re.search(r"(?<![\d.,/])(" + NUM + r")\s*ml\b", rest, re.I)
        if c is None or d is None or d <= 0 or v is None or number(v.group(1)) is None:
            return None, "the strength %s%s per mL is not a dose: no volume was given" % (m.group(1), m.group(2)), None
        return to_mg(c, m.group(2)) / d * number(v.group(1)), None, None
    found = []
    refused = None
    for m in AMOUNT.finditer(t):
        x = number(m.group(1))
        if re.search(r"(?<![\d\w])-\s*$", t[:m.start()]):
            return None, None, "the dose -%s %s is not above zero" % (m.group(1), m.group(2))
        if x is None:
            return None, "the amount %r could not be read" % m.group(1), None
        if x <= 0:
            return None, None, "the dose %s %s is not above zero" % (m.group(1), m.group(2))
        found.append((x, m.group(2), m.span()))
    if not found:
        mm = re.search(r"(?<![\w.])(-\s*\d+(?:[.,]\d+)?|0+(?:[.,]0+)?)\s*" + UNIT + r"(?![a-z])", t, re.I)
        if mm:
            return None, None, "the dose %s %s is not above zero" % (mm.group(1), mm.group(2))
        return None, None, None
    mgs = {round(to_mg(x, u), 9) for x, u, _ in found}
    # a count tied to a strength: "4 tablets of 100 mg", "2 x 2.5 mg", "1/2 tab of 5 mg", "5 mg x 2"
    mult = None
    m1 = re.search(r"(?<![\d.,])" + COUNT + r"\s*(?:x|×|" + UNITS_FORM + r")(?:\s*of)?\s*(?:\(?\s*)(?=" + NUM + r"\s*" + UNIT + r")", t, re.I)
    if m1 and found and m1.end() <= found[0][2][0] + 1:
        mult = _count(m1.group(1))
    m2 = re.search(NUM + r"\s*" + UNIT + r"\s*(?:x|×)\s*" + COUNT + DURATION, t, re.I)
    if mult is None and m2:
        mult = _count(m2.group(m2.lastindex))
    if mult is None:
        cs = {_count(c) for c in re.findall(COUNT + r"\s*" + UNITS_FORM + r"\b", t, re.I)}
        if len(cs) == 1:
            mult = cs.pop()
        elif len(cs) > 1:
            return None, "more than one tablet count in the text", None
    if len(mgs) > 1:
        return None, "more than one dose amount in the text (a taper or a loading dose is not read; send daily_dose)", None
    x, u, _ = found[0]
    return to_mg(x, u) * (mult if mult is not None else 1.0), None, None


UNIT_WORDS = {"mg": "mg", "mgs": "mg", "milligram": "mg", "milligrams": "mg", "g": "g", "gm": "g", "gms": "g", "gram": "g", "grams": "g",
              "mcg": "mcg", "mcgs": "mcg", "microgram": "mcg", "micrograms": "mcg", "ug": "mcg", "ugs": "mcg", "µg": "mcg", "μg": "mcg"}
DIVIDED = re.compile(r"(?<![a-z\d.])(\d+|one|two|three|four|five|six)\s+divided\s+doses?(?![a-z])|"
                     r"(?<![a-z])divided\s+(?:in|into)\s+(\d+|one|two|three|four|five|six)\s+(?:equal\s+)?doses?(?![a-z])", re.I)
AS_NEEDED = re.compile(r"(?<![a-z])(sos|s\.o\.s\.?|prn|p\.r\.n\.?|as\s+needed|as\s+required|when\s+needed|when\s+required|if\s+needed|if\s+required|needed)(?![a-z])", re.I)
SOS_MAX_K = 4   # an as-needed line with no stated maximum: one to four administrations a day are tried
LOADING = re.compile(r"^(?P<first>[^;]*?)\bthen\b", re.I)


def drop_loading(text):
    """'loading 600 mg stat then 300 mg once daily' -> 'then' part: a one-off loading dose is not part of the daily regimen. Anything with a
    daily frequency before 'then' is a taper and is left as it is (two amounts are then refused)."""
    t = text or ""
    m = re.search(r"\bthen\b", t, re.I)
    if not m:
        return t
    head = t[:m.start()]
    if re.search(r"(?<![a-z])(loading|stat|single\s+dose|one[- ]time|once\s+only|initial\s+dose|initially)(?![a-z])", head, re.I) and \
            not re.search(r"(?<![a-z])(daily|bd|bid|tds|tid|qid|od|weekly|hourly|days?|weeks?|times|every|q\d)(?![a-z])", head, re.I):
        return t[m.end():]
    return t


LOADING_RX = re.compile(r"(?<![a-z])(loading|stat|single\s+dose|one[- ]time|once\s+only|initial\s+dose|initially)(?![a-z])", re.I)


def has_loading(text):
    """True when the text writes a loading or stat dose before 'then': it is not used, the line is review with a need."""
    t = text or ""
    m = re.search(r"\bthen\b", t, re.I)
    if not m:
        return False
    head = t[:m.start()]
    return bool(LOADING_RX.search(head)) and not re.search(r"(?<![a-z])(daily|bd|bid|tds|tid|qid|od|weekly|hourly|days?|weeks?|times|every|q\d)(?![a-z])", head, re.I)


def _num_word(x):
    x = str(x).lower()
    return WORDNUM.get(x) or CW.get(x) or (float(x) if x.replace(".", "", 1).isdigit() else None)


def _daily_amount(v, unit):
    """daily_dose -> mg: a number or a numeric string, in mg, microgram or g (the unit as it arrives). None when it cannot be read."""
    if isinstance(v, bool):
        return None
    if isinstance(v, str):
        s_ = v.strip()
        if not re.fullmatch(r"\d+(?:\.\d+)?", s_):
            return None
        v = float(s_)
    if not isinstance(v, (int, float)) or not 0 < v < 1e9:
        return None
    u = UNIT_WORDS.get(str(unit or "").strip().lower())
    if u is None:
        return None
    return float(v) * (1000.0 if u == "g" else 0.001 if u == "mcg" else 1.0)


def _parse_text(item, text_fallback=None, name=None):
    """-> {"dose_mg": per administration or None, "per_day_mg", "doses_per_day", "weekly": bool, "refused": reason or None,
    "unreadable": reason or None, "source": "daily_dose" | "text" | None, "alts": [per-day amounts] or None}. daily_dose is used first and is never
    overwritten. alts holds the readings of a line whose daily amount has more than one honest reading (an as-needed line with no stated
    maximum, "N divided doses"): per_day_mg is then None and the gate decides only when every reading gives the same verdict."""
    out = {"dose_mg": None, "per_day_mg": None, "doses_per_day": None, "weekly": False, "refused": None, "unreadable": None, "source": None, "intermittent": None, "alts": None, "bound_mg": None, "loading": False}
    dose_field = str(item.get("dose") or "")
    unit_word = UNIT_WORDS.get(str(item.get("dose_unit") or "").strip().lower())
    if unit_word and re.fullmatch(NUM, dose_field.strip()):
        dose_field = dose_field.strip() + " " + unit_word       # "5" with dose_unit "mg" is "5 mg"
    fields = " ".join([dose_field, str(item.get("frequency") or "")])
    text_fallback = text_fallback or ""
    if has_loading(fields) or has_loading(text_fallback):
        # a loading or "stat ... then" dose is not used: review with a need that names the loading dose
        out["loading"] = True
        out["unreadable"] = "a loading or stat dose is written before 'then'; it is not used, and the maintenance dose is not taken from it (send the daily dose)"
        dd_mg0 = _daily_amount(item.get("daily_dose"), item.get("dose_unit"))
        if dd_mg0 is not None:
            out["per_day_mg"], out["source"] = dd_mg0, "daily_dose"
            if 0 < dd_mg0 <= max_for(name):
                return out
            out["per_day_mg"], out["source"] = None, None
        return out
    if item.get("daily_dose_bad") and item.get("daily_dose") is None:
        out["refused"] = "daily_dose %s is not a believable amount" % item["daily_dose_bad"]
        return out
    bnd = []
    for text in (fields, text_fallback):
        if not text.strip() or out["dose_mg"] is not None:
            continue
        mg, problem, refused = amounts(text, bnd)
        if problem and "no volume was given" in problem and re.search(r"(?<![\d.,/])" + NUM + r"\s*ml\b", fields, re.I):
            # a per-mL strength beside a volume in the dose field
            mg, problem, refused = amounts(text + " " + fields)
        if refused:
            out["refused"] = refused
            break
        if problem:
            out["unreadable"] = problem
            break
        if mg is not None:
            out["dose_mg"] = mg
            if text is text_fallback and text is not fields and re.search(COUNT + r"\s*" + UNITS_FORM + r"\b", fields, re.I) and not re.search(AMOUNT, fields):
                # the strength is beside the name ("apixaban 2.5 mg tab") and the count is in the dose field ("2 tab"): count x strength
                mg2, problem2, refused2 = amounts(text + " " + fields)
                if refused2:
                    out["refused"], out["dose_mg"] = refused2, None
                elif problem2:
                    out["unreadable"], out["dose_mg"] = problem2, None
                elif mg2 is not None:
                    out["dose_mg"] = mg2
            break
    ftext = fields
    f, wk, why = frequency(norm_text(ftext)[0])
    if f is None and why is None:
        f, wk, why = frequency(norm_text(text_fallback)[0])
    if why:
        out["unreadable"] = out["unreadable"] or why
    out["doses_per_day"], out["weekly"] = f, wk
    dd, unit = item.get("daily_dose"), item.get("dose_unit")
    dd_mg = _daily_amount(dd, unit)
    if dd_mg is not None:
        out["per_day_mg"] = dd_mg
        out["source"] = "daily_dose"
    elif out["dose_mg"] is not None and re.search(UNIT + r"\s*(?:/|per)\s*(?:day|24\s*h)", (fields + " " + text_fallback).lower().replace("µ", "u")):
        out["per_day_mg"] = out["dose_mg"]       # "5 mg/day" is a total, never multiplied by a frequency
        out["source"] = "text"
    elif out["dose_mg"] is not None and f is not None and f < 1:
        # alternate days, weekly, every 3 days: an average is not a daily dose, and a row written for a daily dose is never decided on it
        out["intermittent"] = {"avg_mg": out["dose_mg"] * f, "max_mg": out["dose_mg"]}
    elif out["dose_mg"] is not None and f is not None:
        out["per_day_mg"] = out["dose_mg"] * f
        out["source"] = "text"
    elif out["dose_mg"] is not None and re.search(r"/\s*day|per day|a day", fields.lower()):
        out["per_day_mg"] = out["dose_mg"]
        out["source"] = "text"
    elif out["dose_mg"] is not None and not (out["refused"] or out["unreadable"]):
        dv = DIVIDED.search(" ".join([fields, text_fallback]))
        both = " ".join([fields, text_fallback])
        if dv:
            n = _num_word(dv.group(1) or dv.group(2))
            if n and 0 < n <= 24:
                # "10 mg, 2 divided doses": 10 mg is the whole day, or the amount of each dose; both readings are kept
                out["alts"] = sorted({out["dose_mg"], out["dose_mg"] * n})
                out["doses_per_day"] = None
        elif AS_NEEDED.search(both) and not re.search(r"(?<![a-z])(od|bd|bid|tds|tid|qid|daily|nocte|hs|weekly)(?![a-z])", both, re.I):
            # as needed, with no stated maximum: one to SOS_MAX_K administrations a day are all possible
            out["alts"] = [out["dose_mg"] * k for k in range(1, SOS_MAX_K + 1)]
    if bnd and out["dose_mg"] is not None and out["source"] != "daily_dose" and not (out["refused"] or out["unreadable"]):
        # a bound is not one dose: its per-day value is the upper reading; the gate uses it only when every reading at or below it gives one verdict
        up = out["per_day_mg"] if out["per_day_mg"] is not None else (out["dose_mg"] * f if f is not None and f >= 1 else None)
        out["per_day_mg"], out["source"], out["alts"], out["intermittent"] = None, None, None, None
        if up is not None and 0 < up <= max_for(name):
            out["bound_mg"] = up
    if out["alts"] is not None and len(out["alts"]) == 1:
        out["per_day_mg"], out["source"], out["alts"] = out["alts"][0], "text", None
    if out["refused"] or out["unreadable"]:
        out["intermittent"] = None
        out["alts"] = None
        if out["source"] != "daily_dose":
            out["per_day_mg"] = None
            out["source"] = None
    if out["alts"]:
        mx = max_for(name)
        out["alts"] = [a for a in out["alts"] if 0 < a <= mx] or None
    if out["per_day_mg"] is not None:
        if out["per_day_mg"] <= 0:
            out["refused"] = out["refused"] or "the daily dose is not above zero"
            out["per_day_mg"] = None
        elif name and (max_for(name), MINS.get((name or "").lower()))[1] is not None and out["per_day_mg"] <= MINS[(name or "").lower()]:
            out["refused"] = "the daily dose %g mg is far below any dose of %s (a unit slip?): confirm it" % (out["per_day_mg"], name)
            out["per_day_mg"] = None
        elif out["per_day_mg"] > max_for(name):
            out["refused"] = "the daily dose %g mg is above %g mg, the most that is believable for %s" % (out["per_day_mg"], max_for(name), name or "a medicine")
            out["per_day_mg"] = None
    return out


#  fallback: a dose-dependent row is decided only from numeric structured fields. Anything read from free text is review.
STRUCT_FREQ = {"od": 1, "bd": 2, "tds": 3, "qid": 4, "once daily": 1, "twice daily": 2, "three times daily": 3, "four times daily": 4,
               "q6h": 4, "q8h": 3, "q12h": 2, "q24h": 1, "weekly": 1.0 / 7}


def _structured(item):
    d = item.get("dose")
    if isinstance(d, bool) or d is None:
        return False
    if isinstance(d, str):
        m = re.fullmatch(r"(\d+(?:\.\d+)?)(?:\s*(mg|mcg|ug|g|gm))?", d.strip().lower())
        if not m:
            return False
        if m.group(2):          # "5 mg": the number and its unit are the whole field
            f = item.get("frequency")
            return isinstance(f, str) and f.strip().lower() in STRUCT_FREQ
    elif not isinstance(d, (int, float)) or not 0 < d < 1e9:
        return False
    if UNIT_WORDS.get(str(item.get("dose_unit") or "").strip().lower()) is None:
        return False
    f = item.get("frequency")
    return isinstance(f, str) and f.strip().lower() in STRUCT_FREQ


def parse(item, text_fallback=None, name=None):
    out = _parse_text(item, text_fallback, name)
    if out.get("source") == "daily_dose" or out.get("refused"):
        return out
    if item.get("daily_dose") is not None and out.get("source") != "daily_dose":
        pass    # a daily_dose that cannot be used (no valid dose_unit) may disagree with the dose text: nothing is decided from either
    elif _structured(item):
        # the frequency is from the fixed list: the text reader's reading must agree with it, else it is not used
        f, wk, _ = frequency(norm_text(item["frequency"].strip().lower())[0])
        want = STRUCT_FREQ[item["frequency"].strip().lower()]
        ok = out.get("dose_mg") is not None and f is not None and abs(f - want) < 1e-9 and not out.get("loading") and not out.get("bound_mg") and not out.get("alts") \
            and (out.get("intermittent") or (out.get("per_day_mg") is not None and abs(out["per_day_mg"] - out["dose_mg"] * want) < 1e-9))   # structured path: per day must equal dose x the listed frequency
        if ok:
            return out
    bad = dict(out, per_day_mg=None, source=None, intermittent=None, alts=None, bound_mg=None, loading=False, doses_per_day=None)
    bad["unreadable"] = "the dose is not given as numbers (dose, dose_unit and a listed frequency) or daily_dose: send daily_dose in mg"
    return bad
