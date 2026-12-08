"""Condition tables: the EMR's own facts decide the conditions of a row. Only entries a second reader agreed are in the pack.

  indication  an ICD-10 prefix list per indication: "establishes" = the criterion's condition holds, "excludes" = it does not hold.
              A code of both lists, or no code of either, decides nothing (the answer stays review, needs).
  duration    the thresholds the criterion text itself states (PPI scheduled use > 8 weeks, metoclopramide > 12 weeks).
  formulation the release type of the catalog product (api: engine sets item["release"] from the agreed catalog entry).
Held, rejected, unlisted or unreadable input decides nothing: the caller keeps the review item and its needs."""
import re

OPEN_WORDS = re.compile(r"\b(to continue|continue|continuing|till next review|until next review|long[- ]?term|lifelong|life long|ongoing|indefinite|chronic)\b", re.I)
PRN_WORDS = re.compile(r"\b(sos|prn|as needed|as required|if required|when required|stat|single dose|once only|one dose only|once(?!\s*(?:daily|a day|per day|each day|every|a week|weekly|nightly|at night)))\b", re.I)


def duration_facts(text, days):
    """The duration field of a line -> (days or None, open_ended, prn). days is rxfields' reading; the words are read only here."""
    t = str(text or "")
    return days, bool(OPEN_WORDS.search(t)) and days is None, bool(PRN_WORDS.search(t)) and days is None


# Prefixes added on top of the agreed table so that a code of a kidney or heart complication of a diagnosis is never read as "glycaemic only"
#: the agreed table counts E11 as glycaemic and N18/I50/I13 as not; a code that points both ways decides nothing.
OVERLAY_EXCLUDES = {"IND:sglt2_glycemic": ("E11.2", "I12")}

NEG_CUE = re.compile(r"\b(no|not|non|nil|never|without|denies|denied|negative|absent|resolved|excluded|ruled out|rule out|r/o|free of|family history|"
                     r"fh|fhx|mother|father|brother|sister|sibling|parent|son|daughter|grandmother|grandfather|screen(ed|ing) for)\b|ruled[- ]out|\bh/o family\b", re.I)
UNC_CUE = re.compile(r"\?|\b(suspect(ed)?|possible|probable|query|queried|likely|\?\?|differential|ddx|cannot exclude|to exclude|to rule out|"
                     r"under investigation|awaiting|\bvs\b|versus|questionable|equivocal|borderline)\b", re.I)
# wording that contains a condition word and is another condition
NOT_THE_CONDITION = re.compile(r"non[- ]?diabetic|not diabetic|type\s*(?:1|i|one)\b(?:\s*(?:diabetes(?:\s+mellitus)?|dm|diabetic))?|diabetes(?:\s+mellitus)?\s*,?\s*type\s*(?:1|i|one)\b|"
                               r"\bt1dm\b|\biddm\b|juvenile diabetes|pre[- ]?diabet\w*|hypoglyc\w*|gestational diabetes(?:\s+mellitus)?|"
                               r"diabetes insipidus|ventricular fibrillation|\bv-?fib\b|\bvf\b|ventricular flutter", re.I)


def dx_texts(entries):
    """The diagnosis entries -> (affirmed text, uncertain text), both lower case. Clauses that deny, exclude, belong to a relative or are
    not a diagnosis of the patient are left out of the affirmed text; hedged ones (suspected, possible, "?") go to the uncertain text."""
    aff, unc = [], []
    for e in entries or []:
        t = str((e or {}).get("text") or "")
        if t:
            for cl in re.split(r"[;,.\n]+|\band\b|\bbut\b|\bwith\b", t.casefold()):
                cl = " ".join(cl.split())
                if not cl:
                    continue
                if NEG_CUE.search(cl):
                    continue
                if UNC_CUE.search(cl):
                    unc.append(cl)
                    continue
                aff.append(NOT_THE_CONDITION.sub(" ", cl))
    return " ".join(aff), " ".join(unc)


def _prefix_hit(up, prefixes):
    return any(c.startswith(x) for c in up for x in prefixes)


def icd_both(table, ind, codes):
    """True when the codes point both ways for the indication (some establish it, some exclude it)."""
    e = (table or {}).get(ind)
    if not e or not codes:
        return False
    up = [str(c).strip().upper().replace(" ", "") for c in codes if c]
    exc = tuple(e.get("excludes", ())) + OVERLAY_EXCLUDES.get(ind, ())
    return _prefix_hit(up, e.get("establishes", ())) and _prefix_hit(up, exc)


def icd_state(table, ind, codes):
    """-> "met" | "not_met" | None for one indication id and the diagnosis codes of the request."""
    e = (table or {}).get(ind)
    if not e or not codes:
        return None
    up = [str(c).strip().upper().replace(" ", "") for c in codes if c]
    est = _prefix_hit(up, e.get("establishes", ()))
    exc = _prefix_hit(up, tuple(e.get("excludes", ())) + OVERLAY_EXCLUDES.get(ind, ()))
    if est and not exc:
        return "met"
    if exc and not est:
        return "not_met"
    return None


# The eight conditions of AGS Beers Table 3 (drug-disease), written as ICD-10-CM prefixes (chapter definitions of the code set; not a reader verdict).
T3_ICD = (
    ("heart failure", ("I50", "I11.0", "I13.0", "I13.2")),
    ("syncope", ("R55",)),
    ("delirium", ("F05", "R41.0")),
    ("dementia", ("F00", "F01", "F02", "F03", "G30", "G31.0", "G31.1", "G31.8", "G31.83", "F06.7", "G31.84")),
    ("cognitive impairment", ("F00", "F01", "F02", "F03", "G30", "G31.0", "G31.1", "G31.8", "G31.83", "F06.7", "G31.84")),
    ("falls", ("Z91.81", "R29.6", "W0", "W1")),
    ("fractures", ("S02", "S12", "S22", "S32", "S42", "S52", "S62", "S72", "S82", "S92", "M80", "M48.4", "M84.4", "Z87.81")),
    ("parkinson", ("G20", "G21")),
    ("ulcer", ("K25", "K26", "K27", "Z87.11")),
    ("incontinence", ("N39.3", "N39.4", "R32")),
)


def t3_state(condition, entries):
    """Beers Table 3: is the criterion's condition shown by the diagnoses? -> "met" | "not_met" | "unknown".
    Text is read as words (affirmed clauses only); a code is read through T3_ICD. A hedged mention, or a code with no text for a condition
    this table does not map, is "unknown", never "not met"."""
    cond = str(condition or "").lower()
    keys = [(k, pf) for k, pf in T3_ICD if k in cond]
    aff, unc = dx_texts(entries)
    codes = [str(e.get("code")).strip().upper().replace(" ", "") for e in entries or [] if e.get("code")]
    words = [w for w in re.findall(r"[a-z]{5,}", cond) if w not in ("history", "disease", "with", "chronic", "acute", "patients", "women", "types")]
    if any(w in aff for w in words[:6]) or any(k in aff for k, _ in keys):
        return "met"
    if any(_prefix_hit(codes, pf) for _, pf in keys):
        return "met"
    if any(w in unc for w in words[:6]) or any(k in unc for k, _ in keys):
        return "unknown"
    if not keys and any(e.get("code") and not e.get("text") for e in entries or []):
        return "unknown"
    return "not_met"


def duration_state(rule, med, as_of=None):
    """-> "met" | "not_met" | None for a duration rule {days, op} and the medicine's duration facts.
    The duration field is the length of ONE order, not the use so far: it can show the threshold passed, never that it was not.
    "Not met" needs the start date too: the use is then at most the larger of the days since the start and the length of this order."""
    if not rule:
        return None
    days, op_open, prn = med.get("duration_days"), med.get("duration_open"), med.get("duration_prn")
    if op_open:
        return "met"
    if prn:
        return "not_met"
    thr = rule["days"]
    sd = med.get("start_date")
    since = (as_of - sd).days if (as_of is not None and sd is not None and as_of >= sd) else None
    if (days is not None and days > thr) or (since is not None and since > thr):
        return "met"
    if since is not None and days is not None and max(since, days) <= thr:
        return "not_met"
    return None


class FormCatalog:
    """The agreed release types of catalog products. The file holds hospital item codes, so it is never in the repository: the
    deployment names it in DDI_FORMULATION_CATALOG (docs/V6.md). Without it nothing is looked up and a release the request does not
    state stays unknown (review, needs)."""
    _KINDS = {"modified": "extended", "immediate": "immediate"}

    def __init__(self, rows):
        self.uid, self.code, self.brand = {}, {}, {}
        for r in rows:
            rel = self._KINDS.get((r.get("release_type") or "").strip().lower())
            if not rel:
                continue
            if r.get("uid"):
                self.uid[r["uid"].strip()] = rel
            if r.get("drug_code"):
                self.code[r["drug_code"].strip().casefold()] = rel
            if r.get("brand_name"):
                self.brand.setdefault(re.sub(r"[^a-z0-9]+", "", r["brand_name"].lower()), set()).add(rel)

    @classmethod
    def load(cls, path=None):
        import csv
        import os
        path = path or os.environ.get("DDI_FORMULATION_CATALOG")
        if not path or not os.path.exists(path):
            return None
        with open(path, newline="", encoding="utf-8") as f:
            return cls(list(csv.DictReader(f)))

    def release(self, uid=None, drug_code=None, brand=None):
        """-> "extended" | "immediate" | None. uid first, then the item code, then the exact brand text (only when it names one release)."""
        if uid and str(uid).strip() in self.uid:
            return self.uid[str(uid).strip()]
        if drug_code and str(drug_code).strip().casefold() in self.code:
            return self.code[str(drug_code).strip().casefold()]
        k = re.sub(r"[^a-z0-9]+", "", str(brand or "").lower())
        rels = self.brand.get(k) if k else None
        return next(iter(rels)) if rels and len(rels) == 1 else None
