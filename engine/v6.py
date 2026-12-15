"""The V6 layer: patient- and dose-aware checks (exposure, patient, stacks, pharmacogenomics, timing).

Deterministic: every item comes from a row of the V6 data pack and keeps that row's source url, quote and evidence
level. A rule whose input is missing returns the inputs it needs, never silence. The layer is advisory, and it never
changes an alert or a grade of the interaction table; where it meets a table alert on the same pair it shows one row
with the higher grade and both sources.
"""
import re
from datetime import date, datetime, timezone

from . import condx, dosing, geno, dose6, salts

GRADES = ("contraindicated", "major", "moderate", "minor")
RANK = {g: i for i, g in enumerate(GRADES)}
ADVISORY = ("Advisory only: these checks support, and do not replace, the judgement of the prescriber and the "
            "pharmacist. Each item carries the wording and the source it comes from.")
LIMITS = [
    "V6.0 does not compute an exposure change (no AUC band or fold change). The exposure section shows label statements: "
    "rows checked independently against the label carry their action and grade; rows that check did not confirm are mechanism only "
    "(review, grade at most minor); rows that were not individually checked (dose changes, monitoring) are capped at moderate; "
    "pharmacology-only rows are review only. A row with a condition (kidney or liver function, metabolizer status, dose, "
    "combination) applies only when the condition is met; when the input is missing the item is a review item that names it "
    "and carries no grade of its own (a table alert on the same pair is shown beside it as base_alert). "
    "In every section, a contraindicated, major, avoid or not-recommended output is given only for a statement that an independent check "
    "confirmed against the source for that exact row; any other statement is shown for review with its quote, at most minor.",
    "A row applies only to the route and the product it was read for: a row written from a systemic label gives nothing for a line read as skin, "
    "eye, ear, nose, inhaled, vaginal, mouth or local rectal, and a row read for one salt or product (an ester, a radiolabelled or colloidal form, a "
    "co-formulation) gives nothing for another. A condition written in a row (indication, formulation, route) that the request cannot decide gives a "
    "review item that names it, never a grade.",
    "Patient rules are not validated for patients under 18: the label wording, the Beers criteria and the dose rows read here are for adults, and an "
    "answer for a patient under 18 carries a note saying so.",
    "Kidney-banded rows are a coverage gap outside their band: an exposure row written for one kidney band (for example row 483, dabigatran with a P-gp "
    "inhibitor at CrCl 30-50) says nothing below it, and no row was invented (dabigatran with ketoconazole at CrCl below 30, the label says avoid).",
    "A nasal or inhaled line is read as local, so a systemic nasal or inhaled product (fentanyl, midazolam or ketorolac nasal spray, inhaled insulin) gets no V6 item "
    "from a systemic row; the interaction table still alerts (a ruling and a product list are needed). Valproate in pregnancy for epilepsy "
    "has no agreed row for the boxed fetal-risk wording.",
    "The AGS Beers anticholinergic table (Table 7) is not included.",
    "The Tisdale QTc risk score was validated in a cardiac intensive care population only; it is a monitoring score "
    "and its grade is capped at moderate.",
    "Warfarin dosing by genotype (CYP2C9, VKORC1, CYP4F2) is not included.",
    "Outcome learning is not included.",
]
BEERS_CLASS_EXCEPT = frozenset({"thiocolchicoside"})  # class member by pharmacology only; the Beers row stays review for it
BASAL_INSULINS = ("insulin glargine", "insulin detemir", "insulin degludec", "insulin isophane", "insulin nph", "nph insulin", "insulin human isophane")
MAOI_PSY = ("phenelzine", "tranylcypromine", "isocarboxazid", "selegiline", "moclobemide")
LOOP_DIURETICS = ("furosemide", "torsemide", "torasemide", "bumetanide", "ethacrynic acid")
STRENGTH_IDX = {"strong": 0, "moderate": 1, "weak": 2}
AMOUNT = re.compile(r"(\d+(?:\.\d+)?)\s*(mg|mcg|microgram|micrograms|ug|g|gm)\b", re.I)
FREQ = (("qid", 4), ("four times", 4), ("q6h", 4), ("q4h", 6), ("tid", 3), ("three times", 3), ("q8h", 3),
        ("bid", 2), ("twice", 2), ("q12h", 2), ("every 12", 2), ("every 8", 3), ("every 6", 4), ("q24h", 1),
        ("once", 1), ("daily", 1), ("qd", 1), ("od", 1), ("nocte", 1), ("at night", 1), ("every day", 1),
        ("weekly", 1 / 7.0), ("once a week", 1 / 7.0))
EXPOSURE_MAX = 400


def _cut(t, n):
    """t cut at a word boundary to about n characters (no trailing full stop)."""
    t = " ".join((t or "").split())
    if len(t) <= n:
        return t.rstrip(".")
    return t[:n].rsplit(" ", 1)[0].rstrip(".,;:") + " ..."


def _g_cap(g, top):
    """The grade g, but no more severe than top."""
    if g is None:
        return None
    return top if RANK[g] < RANK[top] else g


def _g_max(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return a if RANK[a] <= RANK[b] else b


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        x = float(v)
    except ValueError:
        return None
    return x if x == x and abs(x) < 1e9 else None


def _to_mg(amount, unit):
    u = unit.lower()
    return amount / 1000.0 if u in ("mcg", "microgram", "micrograms", "ug") else amount * 1000.0 if u in ("g", "gm") else amount


def parse_dose(item, text=None, name=None):
    """-> {"dose_mg": per administration or None, "per_day_mg": or None, "doses_per_day": or None, ...}; see engine/dose6.py."""
    return dose6.parse(item, text, name)


def _date(v):
    if isinstance(v, str) and len(v) >= 10:
        try:
            return date(int(v[:4]), int(v[5:7]), int(v[8:10]))
        except ValueError:
            return None
    return None


def src(row, **extra):
    d = {"source_url": row.get("source_url", ""), "quote": row.get("quote", ""),
         "evidence_level": row.get("evidence_level", ""), "fetched": row.get("fetched", "")}
    d.update(extra)
    return d


MECH_BASED = {"clarithromycin", "erythromycin", "phenelzine", "tranylcypromine", "isocarboxazid", "selegiline", "rasagiline", "safinamide", "moclobemide"}
MECH_IF_UNKNOWN = {"linezolid"}


def item(section, drugs, grade, action, why, row=None, needs=(), **extra):
    d = {"section": section, "drugs": list(drugs), "grade": grade, "action": action, "why": why,
         "needs": sorted(set(needs))}
    if row is not None:
        d.update(src(row))
        if row.get("cv") is not None:
            d["independent_check"] = row["cv"]
        if row.get("route") is not None:
            d["row_route"] = list(row["route"])
        if row.get("rid") is not None or row.get("row") is not None:
            d["rows_used"] = [{"row": row.get("rid") if row.get("rid") is not None else "exposure:%s" % row.get("row"),
                               "verdict": row.get("cv", row.get("verdict"))}]
    d.update(extra)
    return d


def crit_gate(grade, row):
    """A grade outside the exposure rows: contraindicated or major only when an independent check agreed with this exact row
    (cv == "agreed"). A row that was checked and not agreed, or that has no verdict, is review at most minor.
    -> (grade, capped)."""
    cv = row.get("cv")
    if cv == "agreed":
        return grade, False
    if cv is not None:
        return (grade if grade in (None, "minor") else "minor"), grade in ("contraindicated", "major", "moderate")
    if grade in ("contraindicated", "major"):
        return "minor", True
    return grade, False


def _unch(why):
    return why.rstrip(". ") + "." + UNCHECKED


UNCHECKED = " This statement was not confirmed by an independent check against the source, so it is shown for review and not graded."


BAD_ACT = re.compile(r"\b(contraindicated|avoid|not recommended|do not (use|start|prescribe|give|take|co-?administer)|should not)\b", re.I)
PRODRUG_ENZ = {"clopidogrel": ("CYP2C19",), "codeine": ("CYP2D6",), "tramadol": ("CYP2D6",), "tamoxifen": ("CYP2D6",),
               "prasugrel": ("CYP3A", "CYP2B6")}
LOCAL_WORDS = re.compile(r"ophthalm|\beye\b|eyedrop|ocular|restasis|ikervis|cequa|topical|intravitreal|\bcream\b|\bointment\b|\bgel\b|vaginal|otic|\bear\b", re.I)

# ---- route of a line. A V6 row written from a systemic label applies only to a line whose route or form is systemic
# (oral, IV, IM, SC, sublingual, buccal, transdermal patch, systemic rectal). A line read as skin, eye, ear, nose, inhaled, vaginal,
# mouth paint or local rectal is local; its kind names the route a row must carry (row["route"]) to apply to it.
ROUTE_WORDS = (
    ("eye", r"ophthalm|\be/d\b|\be\.d\.|\bgtts?\b|\bophth\b|\beyes?\b|eye ?drops?|eye ?oint|eye ?gel|\bocular|intravitreal|intraocular|conjunctiv|\bopht\b"),
    ("ear", r"\botic\b|\bears?\b|ear ?drops?|auricular"),
    ("nose", r"\bnasal|intranasal|\bnose\b|nasal ?(spray|drops?)"),
    ("inhaled", r"\bresp\b|inhal|nebuli[sz]|respules?|\brespir|aerosol|\binhaler|\bpuffers?\b|\bmdi\b|\bdpi\b|turbuhaler|accuhaler|evohaler|rotacaps?|"
                r"respimat|handihaler|breezhaler|\bpmdi\b|\bnebs?\b"),
    ("vaginal", r"vagin|pessar|\bpv\b"),
    ("mouth", r"mouth ?(wash|paint|gel|rinse|spray)|\bgargle|oromucosal|oropharyngeal|\boral (gel|paste|paint|rinse)|dental (gel|paste)|gum (gel|paint)|"
              r"teething|\bpaint\b|\bbuccal (gel|paste)"),
    ("rectal", r"\benema|rectal (foam|cream|ointment|gel)|\bhaemorrhoid|\bhemorrhoid|\bproct"),
    ("skin", r"\btopical|\bcutaneous|\bdermal\b|\bskin\b|\bcreams?\b|\boint(ment)?\b|\bointments?\b|\blotions?\b|shampoo|\bemulgel|"
             r"\bgels?\b|\bfoams?\b|\bpaste\b|\bliniment|\bscalp|\bwash\b|\bemollient|\bexternal\b|\bspray\b|\bpowder\b|"
             r"\bsoap\b|\bcleanser\b|\bscrub\b|\bsunscreen|\bsun ?block|\bspf\b|\bserum\b|\bshaving\b|\broll[- ]?on\b|\bbath\b|\bbar\b|\bpaint\b"),
)
ROUTE_RX = tuple((k, re.compile(v, re.I)) for k, v in ROUTE_WORDS)
SYSTEMIC_ROUTE = re.compile(r"\b(oral(ly)?|po|by mouth|iv|i\.v\.|intravenous|im|i\.m\.|intramuscular|sc|s\.c\.|subcut\w*|sublingual|sl|buccal|"
                            r"transdermal|parenteral|injection|infusion|suppositor\w*|systemic|tablets?|capsules?|syrup|elixir)\b", re.I)
LOCAL_PATCH_MOLS = ("lidocaine", "diclofenac", "capsaicin", "ketoprofen", "methyl salicylate", "menthol", "flurbiprofen", "loxoprofen", "felbinac",
                    "etofenamate", "salicylic acid", "lignocaine")
SYSTEMIC_GEL_MOLS = ("testosterone", "estradiol", "progesterone", "nicotine", "fentanyl", "rotigotine", "nitroglycerin", "glyceryl trinitrate",
                     "buprenorphine", "oxybutynin", "clonidine", "granisetron", "selegiline", "rivastigmine", "scopolamine", "methylphenidate")
ROUTE_CANON = {"ophthalmic": "eye", "eye": "eye", "intraocular": "eye", "intravitreal": "eye", "otic": "ear", "ear": "ear", "auricular": "ear",
               "nasal": "nose", "intranasal": "nose", "nose": "nose", "inhalation": "inhaled", "inhaled": "inhaled", "respiratory": "inhaled",
               "nebulised": "inhaled", "nebulized": "inhaled", "vaginal": "vaginal", "intravaginal": "vaginal", "topical": "skin", "cutaneous": "skin",
               "skin": "skin", "external": "skin", "dermal": "skin", "mouthwash": "mouth", "oromucosal": "mouth", "oropharyngeal": "mouth"}
LOCAL_KINDS = ("eye", "ear", "nose", "inhaled", "vaginal", "mouth", "rectal", "skin", "unknown")


ROUTE_LOCAL_WORDS = {
    "eye": {"ou", "both eyes", "each eye", "left eye", "right eye", "l eye", "r eye", "eyes", "eye drop", "eye drops", "ophth", "conjunctival", "e d"},
    "ear": {"au", "both ears", "each ear", "left ear", "right ear", "ears", "ear drop", "ear drops"},
    "nose": {"in", "nostril", "nostrils", "per nasal", "nasal spray", "nasal drops"},
    "inhaled": {"inh", "inhal", "resp", "pulmonary", "neb", "via inhaler", "by inhalation", "puff", "puffs", "mdi", "dpi"},
    "vaginal": {"pv", "per vaginal", "per vagina", "vag", "per vaginum"},
    "skin": {"la", "local", "locally", "local application", "local use", "for local use", "apply locally",
             "topical application", "topical use", "topical bath", "apply", "for external use", "external use",
             "transcutaneous", "on skin", "on the skin", "to skin", "to the skin", "ts", "slashaa"},
    "mouth": {"oral rinse", "mouth rinse", "oral paint", "gargle", "oral gel", "oral paste", "oral application", "oropharyngeal"},
}
ROUTE_SYSTEMIC_WORDS = {"oral", "po", "p o", "per os", "by mouth", "orally", "peroral", "per oral", "oral route", "iv", "i v", "intravenous", "intravenously", "iv push",
                        "iv infusion", "infusion", "im", "i m", "intramuscular", "intramuscularly", "sc", "s c", "sq", "subq", "subcut", "subcutaneous",
                        "subcutaneously", "sl", "s l", "sublingual", "sublingually", "buccal", "transdermal", "td", "parenteral", "enteral", "ng", "ngt", "gt",
                        "via ng tube", "ng tube", "g tube", "peg", "injection", "inj", "systemic", "intra osseous", "io", "pr", "per rectal", "per rectum", "rect", "rectal"}


_ROUTE_STRIP = re.compile(r"^(?:\d+(?:\.\d+)?|x\d+|\d+x|q\d+h?|q\d+-\d+h|bd|bid|tid|tds|qid|qds|qd|qhs|qam|qpm|daily|twice|thrice|once|times?|days?|weekly|"
                          r"every|hourly|hrs?|hours?|h|prn|stat|nocte|mane|morning|night|evening|bedtime|mg|mcg|ug|g|gm|ml|units?|iu|one|two|three|four|"
                          r"half|dose|doses|a|an|the|of|and|or|then|with|for|at|each|day|week|weeks|month|monthly|only|none|nil|null|na|n|not|applicable)$")
_ROUTE_GLUE = {"by", "per", "via", "route", "the", "a", "an", "of", "use", "for", "tube"}
_ROUTE_AMBIG = {"od", "os", "ad", "as"}
_ROUTE_SYS_TOKENS = {"oral", "orally", "po", "peroral", "mouth", "iv", "intravenous", "intravenously", "im", "intramuscular", "intramuscularly",
                     "sc", "sq", "subq", "subcut", "subcutaneous", "subcutaneously", "sl", "sublingual", "sublingually", "buccal", "transdermal", "td",
                     "parenteral", "enteral", "ng", "ngt", "gt", "peg", "injection", "injections", "inj", "infusion", "push", "bolus", "systemic", "io",
                     "intraosseous", "rectal", "pr", "rect", "rectum", "rectally", "tablet", "tablets", "tab", "tabs", "capsule", "capsules", "cap", "caps",
                     "syrup", "suspension", "sachet", "sachets", "granules", "elixir", "solution", "patch"}


def route_norm(route):
    """The route field folded for reading: width, case and accents folded, invisible characters dropped, split on all punctuation, runs of
    single letters joined ("p . o ." -> "po"). -> list of tokens."""
    import unicodedata
    t = unicodedata.normalize("NFKC", str(route or ""))
    t = "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) not in ("Mn", "Cf", "Cc") or c in " \t")
    t = t.casefold()
    parts = [w for w in re.split(r"[^0-9a-z\u0080-\uffff]+", t) if w]
    out, run = [], ""
    for w in parts + [""]:
        if len(w) == 1 and w.isalpha():
            run += w
            continue
        if run:
            out.append(run)
            run = ""
        if w:
            out.append(w)
    return out


def route_segments(route):
    """The route field -> list of segments (each a tuple of tokens), with frequency and quantity words removed."""
    import unicodedata
    t = unicodedata.normalize("NFKC", str(route or ""))
    # i/v, p/o, s/c, i/m, s/l are read as iv, po, sc, im, sl (checked before the "a/a" rule below)
    t = re.sub(r"(?<![^\W\d_])([ipsIPS])\s*/\s*([vomclVOMCL])(?![^\W\d_])",
               lambda m_: (" %s%s " % (m_.group(1), m_.group(2))) if (m_.group(1) + m_.group(2)).lower() in ("iv", "po", "sc", "im", "sl") else m_.group(0), t)
    t = re.sub(r"(?<![^\W\d_])([^\W\d_])\s*/\s*([^\W\d_])(?![^\W\d_])", r" slash\1\2 ", t)   #  C5: single letters around "/" are not joined ("a/a")
    segs = re.split(r"[,;/&+|]|\band\b|\bor\b|\bthen\b", t.casefold())
    res = []
    for sg in segs:
        toks = [w for w in route_norm(sg) if not _ROUTE_STRIP.match(w)]
        if toks:
            res.append(tuple(toks))
    return res


def route_field_kind(route):
    """The route field of a line -> ("local", kind) | ("systemic", None) | ("unknown", None). Empty -> (None, None).  allow-list: the
    field is systemic only when every part of it is a systemic canon word (oral, PO, by mouth, tablet, capsule, syrup, suspension, sachet,
    granules, IV, IM, SC, injection, infusion, sublingual, buccal, transdermal patch, systemic rectal); a recognised local route is local;
    any other non-empty value is "unknown" (the items it would decide are shown for review, never graded)."""
    segs = route_segments(route)
    if not segs:
        r_ = str(route or "")
        if re.search(r"\d", r_) and not re.search(r"[^\W\d_]", r_):
            return "unknown", None   # a bare number is not a route and not "no value"
        return None, None
    kinds, sysn = set(), 0
    for sg in segs:
        if any(w in _ROUTE_AMBIG for w in sg) and sg != ("per", "os"):
            return "unknown", None
        phrase = " ".join(sg)
        kind = ROUTE_CANON.get(phrase)
        if kind is None:
            for k_, ws in ROUTE_LOCAL_WORDS.items():
                if phrase in ws:
                    kind = k_
                    break
        if kind is not None:
            kinds.add(kind)
            continue
        if phrase in ROUTE_SYSTEMIC_WORDS or sg == ("per", "os") or (any(w in _ROUTE_SYS_TOKENS for w in sg) and all(w in _ROUTE_SYS_TOKENS or w in _ROUTE_GLUE for w in sg)):
            sysn += 1
            continue
        return "unknown", None
    if kinds and sysn:
        return "unknown", None
    if len(kinds) > 1:
        return "unknown", None
    if kinds:
        return "local", next(iter(kinds))
    return "systemic", None


_FORM_NONSYS = re.compile(r"\bdrops?\b|\bgtts?\b|\bemulsions?\b|\binserts?\b|\bung\b|\bunguent\w*|\boph\w*|\birrigat\w*|\bimplants?\b|\blotion|\bsoln? for\b|\bocusert", re.I)
_FORM_SYS = re.compile(r"\b(tablets?|tabs?|capsules?|caps?|syrup|suspension|susp|sachets?|granules|elixir|injection|inj|infusion|iv|im|sc|oral|po|sublingual|buccal|transdermal|patch|suppositor\w*|powder for)\b", re.I)
_PCT = re.compile(r"\d\s*%")
_FORM_WORD_SYS = re.compile(r"\b(tablets?|tabs?|capsules?|caps?|syrup|injections?|inj)\b", re.I)
_FORM_LOCAL_PAIR = re.compile(r"\b(vagin\w*|pv|inhal\w*|rotacaps?|intravitreal|intraocular|ocular|ophth\w*)\W+(?:\w+\W+)?(tablets?|tabs?|capsules?|caps?|injections?|inj)\b|"
                              r"\b(tablets?|tabs?|capsules?|caps?|injections?|inj)\W+(?:for\W+|via\W+|by\W+)?(vagin\w*|inhal\w*|intravitreal|ocular)", re.I)


def sys_form_word(t):
    """True when the line text carries a systemic form word (tablet, tab, capsule, cap, syrup, injection, inj) that is not
    itself the local form of a site (vaginal tablet, capsule for inhalation, intravitreal injection)."""
    return bool(_FORM_WORD_SYS.search(t)) and not _FORM_LOCAL_PAIR.search(t)


def route_kind(texts, route=None, names=()):
    """-> None when the line is read as systemic (or nothing in it says otherwise), else the local kind: eye, ear, nose, inhaled, vaginal,
    mouth, rectal, skin, or "unknown" when the route field is wording that is not understood. The route field of the request (or the
    resolver's own reading of it) decides first; then the form words."""
    r = (route or "").strip().lower()
    t = " ".join(str(x or "") for x in texts).lower()
    mols = " ".join(names).lower()
    how, kind = route_field_kind(route)
    form_sys = sys_form_word(t)
    if how == "local":
        # a systemic form word (tablet, capsule, syrup, injection) with a local route field is a conflict: check route
        # (a local form such as "vaginal tablet" or "capsule for inhalation" is not a systemic form word)
        if form_sys:
            return "unknown"
        return kind
    if how == "unknown":
        return "unknown"
    if r and how == "systemic":
        if re.sub(r"[^a-z]", "", r) in ("rectal", "pr", "perrectal", "perrectum", "rect"):
            return "rectal" if re.search(r"enema|foam|cream|ointment|gel", t) else None
        # form words that name a local site contradict a systemic route field: check route, never a grade
        # a systemic form word on the line (tablet, tab, capsule, syrup, injection) beats site words in free text
        if (not form_sys and any(rx.search(t) for k_, rx in ROUTE_RX[:4])) or (_FORM_NONSYS.search(t) and not _FORM_SYS.search(t)):
            return "unknown"
        return None
    if form_sys and not (_FORM_NONSYS.search(t) and not _FORM_SYS.search(t)):
        return None   # the form word beats site words ("Tab clarithromycin (nasal sinusitis)")
    for kind, rx in ROUTE_RX[:-1]:
        if rx.search(t):
            return kind
    #  C5: the  allow-list on the form words: a form that is not on the systemic canon is shown for review, never graded
    if _FORM_NONSYS.search(t) and not _FORM_SYS.search(t):
        return "unknown"
    if re.search(r"\btransdermal\b|\bpatch(es)?\b|\bplasters?\b", t):
        if re.search(r"transdermal", t):
            return None
        if any(x in mols for x in LOCAL_PATCH_MOLS):
            return "skin"
        return None
    if ROUTE_RX[-1][1].search(t):
        if SYSTEMIC_ROUTE.search(t) and not re.search(r"\b(cream|ointment|lotion|gel|foam|paste|topical|shampoo|external)\b", t):
            return None
        if re.search(r"\b(gel|foam|paste)\b", t) and not re.search(r"\b(cream|ointment|lotion|topical|shampoo|external)\b", t) and \
                any(x in mols for x in SYSTEMIC_GEL_MOLS):
            return None
        if re.search(r"\bpowder\b", t) and not re.search(r"\b(topical|skin|cutaneous|external|dusting|dust|talc|foot|medicated|dermal)\b", t):
            return None
        return "skin"
    if not r and _PCT.search(t) and not _FORM_SYS.search(t) and not re.search(r"\b(iv|im|sc|po|oral|mg|mcg|units?|iu)\b", t):
        return "unknown"   # a percent strength is a weak local sign: it only lowers to review
    return None


def _norm_key(s):
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def is_agreed(it):
    """True when the output joins to a row that an independent check agreed with (exposure verdict agreed, or independent_check agreed)."""
    ru = it.get("rows_used") or []
    if any(u.get("verdict") not in ("agreed", None) for u in ru):
        return False  # every row the item rests on must be agreed, not only the section flag
    if it.get("basis") == "verified exposure row":
        return it.get("verdict") == "agreed"
    return it.get("independent_check") == "agreed"


def universal(it):
    """The one output rule: a contraindicated, major, avoid or not-recommended output needs an agreed row. Anything else is action
    review, grade at most minor, with its quote. -> True when the item was lowered (a backstop: the sections apply the rule first)."""
    high = it.get("grade") in ("contraindicated", "major")
    bad = bool(BAD_ACT.search(it.get("action") or ""))
    if not (high or bad) or is_agreed(it):
        return False
    gf = it.get("grade_floor")
    if gf and it.get("grade") == gf.get("grade") and not bad:
        return False  # raised to the grade of an agreed pair inside it (see _stack_floor)
    if it.get("grade") is not None:
        it["grade"] = "minor"
    it["action"] = "review"
    if UNCHECKED.strip() not in (it.get("why") or ""):
        it["why"] = _unch(it.get("why") or "")
    it["lowered_by_rule"] = True
    return True


def not_loaded():
    return {"status": "not_loaded", "note": "This service was started without the V6 data pack; nothing was checked."}


class Layer:
    def __init__(self, data):
        self.d = data
        self.table_id = data["table_id"]
        self.content_sha256 = data["content_sha256"]
        self.classes = data["classes"]
        self._wash = {}
        for r in (data.get("timing") or {}).get("washout", []):
            self._wash.setdefault((r["a"], r["b"]), []).append(r)
        self.class_of = {}
        for c, ms in self.classes.items():
            for m in ms:
                self.class_of.setdefault(m, set()).add(c)

    # ------------------------------------------------------------------ inputs
    def read_context(self, ctx):
        """-> (patient dict, notes). Reads the existing patient fields through the same reader as dose advice, and the
        V6 fields: magnesium, qtc_ms, inr, bilirubin, albumin, trimester, breastfeeding, genotypes, hla, as_of."""
        ctx = ctx if isinstance(ctx, dict) else {}
        cp = ctx.get("child_pugh")
        if isinstance(cp, str):
            # "Child-Pugh B", "CP-B", "class B", "grade C" are read as the class letter; anything else is left to the shared reader
            mcp = re.fullmatch(r"\s*(?:child[\s\-]*pugh|cp|ch[\s\-]*p|cps)?[\s\-:]*(?:class|grade|score|category|stage)?[\s\-:]*([abc])\s*", cp, re.I)
            if mcp:
                ctx = dict(ctx, child_pugh=mcp.group(1).upper())
        p, notes = dosing.parse_context(ctx, layers=True, v6=True)
        notes = [n for n in notes if "not checked by this service" not in n and "not used by any rule yet" not in n
                 and "context field(s) are not known" not in n]

        def num(k, lo, hi):
            n = _num(ctx.get(k)) if ctx.get(k) is not None else None
            if ctx.get(k) is not None and (n is None or not lo <= n <= hi):
                notes.append("context.%s could not be read or is out of range; it was not used." % k)
                return None
            return n
        for k, lo, hi in (("magnesium_mmol_l", 0.1, 5), ("qtc_ms", 200, 800), ("inr", 0.5, 20),
                          ("bilirubin_mg_dl", 0, 80), ("albumin_g_dl", 0.5, 7)):
            n = num(k, lo, hi)
            if n is not None:
                p[k] = n
        for src_key, dst in (("pregnant", "pregnant"), ("lactating", "breastfeeding"), ("breastfeeding", "breastfeeding")):
            v = ctx.get(src_key)
            if isinstance(v, bool):
                p[dst] = v
            elif v is not None and not any(n.startswith("context.%s could not be read" % src_key) for n in notes):
                notes.append("context.%s could not be read; it was not used." % src_key)  # one note per value: the shared reader may have said it
        tri = ctx.get("trimester", ctx.get("pregnancy_trimester"))
        if tri is not None:
            n = _num(tri)
            if n in (1.0, 2.0, 3.0):
                p["trimester"] = int(n)
            else:
                notes.append("context.trimester could not be read; it was not used.")
        p["as_of"] = _date(ctx.get("as_of")) or datetime.now(timezone.utc).date()
        if _date(ctx.get("as_of")) is not None:
            today_ = datetime.now(timezone.utc).date()
            if p["as_of"].year < 2000 or p["as_of"] > today_.replace(year=today_.year + 1) + (date(2000, 1, 2) - date(2000, 1, 1)):
                notes.append("context.as_of (%s) is before 2000 or more than a year ahead of today, which is not believable; check it. "
                             "It was used as written, so every date-dependent result is measured from it." % p["as_of"].isoformat())
        for k_ in ("egfr", "crcl"):
            if k_ in p and p[k_] <= 0:
                notes.append("context.%s of 0 or below is not a believable measurement (0 is often a missing value); it was not used." % k_)
                del p[k_]
                p.pop(k_ + "_basis", None)
        age_, sex_ = p.get("age_years"), p.get("sex")
        facts = []
        if p.get("pregnant") is True and sex_ == "male":
            facts.append("the patient is male and pregnant")
        if p.get("pregnant") is True and age_ is not None and (age_ < 10 or age_ > 60):
            facts.append("the patient is pregnant at age %g" % age_ + (" and breastfeeding" if p.get("breastfeeding") is True and age_ > 60 else ""))
        bf_facts = []
        if p.get("breastfeeding") is True and sex_ == "male":
            bf_facts.append("the patient is male and breastfeeding")
        if p.get("breastfeeding") is True and age_ is not None and (age_ < 10 or age_ > 60) and not (p.get("pregnant") is True):
            bf_facts.append("the patient is breastfeeding at age %g" % age_)
        # C4 patient-conflict gate: out-of-range weeks, trimester disagreeing with weeks or with itself, breastfeeding vs lactating, breastfeeding under 12
        ga = None
        for gk in ("gestational_age_weeks", "gestational_age", "gestation_weeks"):
            if ctx.get(gk) is not None:
                ga = _num(ctx.get(gk)) if not isinstance(ctx.get(gk), bool) else None
                if ga is None:
                    # a value that cannot be read is a need, never a conflict
                    p["ga_unreadable"] = True
                    notes.append("context.%s could not be read; it was not used and the gestational age is asked for." % gk)
                elif not 0 <= ga <= 44:
                    # a readable value that cannot be true (45 weeks) stays a contradictory fact (frozen F2947)
                    facts.append("the gestational age of %g weeks is outside 0 to 44 weeks" % ga)
                    ga = None
                break
        if ga is not None:
            p["gestational_weeks"] = ga
        tri_vals = set()
        for tk in ("trimester", "pregnancy_trimester"):
            if ctx.get(tk) is not None and not isinstance(ctx.get(tk), bool) and _num(ctx.get(tk)) in (1.0, 2.0, 3.0):
                tri_vals.add(int(_num(ctx.get(tk))))
        tri_facts = []
        if len(tri_vals) > 1:
            tri_facts.append("trimester is sent as both %s" % " and ".join(str(x) for x in sorted(tri_vals)))
        elif tri_vals and ga is not None:
            t_ = next(iter(tri_vals))
            if t_ != (1 if ga < 14 else 2 if ga < 28 else 3):
                tri_facts.append("trimester %d does not agree with %g weeks" % (t_, ga))
        if tri_facts:
            if p.get("pregnant") is False:
                facts += tri_facts
            else:
                # both readings say pregnant; only rows limited to a trimester or a week range become review (see pregnancy())
                p["tri_conflict"] = True
                notes.append("Contradictory patient facts: %s. Pregnancy rows that apply to all of pregnancy keep their grade; rows limited to a "
                             "trimester or a week range are shown for review." % "; ".join(tri_facts))
        if isinstance(ctx.get("breastfeeding"), bool) and isinstance(ctx.get("lactating"), bool) and ctx["breastfeeding"] != ctx["lactating"]:
            bf_facts.append("breastfeeding and lactating disagree")
            p["breastfeeding"] = True
        if p.get("breastfeeding") is True and age_ is not None and age_ < 12 and not any("breastfeeding at age" in x for x in bf_facts):
            bf_facts.append("the patient is breastfeeding at age %g" % age_)
        if facts:
            p["preg_conflict"] = True
            if p.get("breastfeeding") is True:
                p["bf_conflict"] = True
        if bf_facts:
            p["bf_conflict"] = True
        if facts or bf_facts:
            notes.append("Contradictory patient facts: %s. The pregnancy and breastfeeding items that depend on them are shown for review and ask you to confirm the status; "
                         "nothing is graded on a fact that contradicts the others." % "; ".join(facts + bf_facts))
        if "trimester" in p and p.get("pregnant") is False:
            notes.append("A trimester was sent with pregnant set to false; the two disagree, so the trimester was not used.")
            del p["trimester"]
        if age_ is not None and age_ < 18:
            notes.append("Patient rules in V6 are not validated for patients under 18 (the label wording, the Beers criteria and the dose rows are for adults); "
                         "every item is shown as written and must be read with that in mind.")
        gen, bad, hla_un = [], 0, []
        for g in (ctx.get("genotypes") if isinstance(ctx.get("genotypes"), list) else []):
            if not isinstance(g, dict) or not isinstance(g.get("gene"), str) or not g["gene"].strip():
                bad += 1
                continue
            e = {"gene": self._canon_gene(g["gene"])}
            for k in ("diplotype", "phenotype", "result") + (("allele",) if e["gene"].startswith("HLA") else ()):
                if isinstance(g.get(k), str) and g[k].strip():
                    e[k] = g[k].strip()
            if self.not_the_patients(*(g.get(k) for k in ("gene", "diplotype", "phenotype", "result", "allele"))):
                # another person's result, or a hedged one ("positive?", "mother", "probably"): not the patient's genotype. It is kept as an entry that
                # cannot be read, so the answer says "could not be read: confirm" and never gives standard dosing or a grade
                if len(e) > 1 and not e["gene"].startswith("HLA"):
                    e["hedged"] = True
                    gen.append(e)
                else:
                    bad += 1
                    if e["gene"].startswith("HLA"):
                        hla_un.append(self._hla_unread(e.values(), e["gene"]))
                continue
            if len(e) > 1:
                n_ = self._norm_genotype(e)
                if n_["gene"].startswith("HLA") and not n_.get("phenotype"):
                    bad += 1  # an HLA entry that names no single allele with one result word is not guessed
                    hla_un.append(self._hla_unread(e.values(), e["gene"]))  # it is a need on every drug the gene governs
                    continue
                gen.append(n_)
            else:
                bad += 1
        if ctx.get("genotypes") is not None and not isinstance(ctx.get("genotypes"), list):
            notes.append("context.genotypes must be a list; it was not used.")
        if ctx.get("hla") is not None and not isinstance(ctx.get("hla"), list):
            notes.append("context.hla must be a list; it was not used.")
        if ctx.get("as_of") is not None and _date(ctx.get("as_of")) is None:
            notes.append("context.as_of could not be read; today's date (UTC) was used.")
        for h in (ctx.get("hla") if isinstance(ctx.get("hla"), list) else []):
            a = self._hla(h)
            if a:
                gen.append(a)
            else:
                bad += 1
                hla_un.append(self._hla_unread(h.values() if isinstance(h, dict) else [h], h.get("gene", "") if isinstance(h, dict) else ""))
        if bad:
            notes.append("%d genotype entry or HLA allele could not be read." % bad)
        if len(gen) > 60:
            notes.append("%d genotype entries past the first 60 were not used." % (len(gen) - 60))
        p["genotypes"] = gen[:60]
        p["hla_unread"] = hla_un[:20]
        if "diagnoses" in p and not p["diagnoses"]:
            # an empty list, or entries with neither a code nor a text, is "not given", never "no conditions"
            del p["diagnoses"]
            notes.append("context.diagnoses held no readable diagnosis, so it was read as not given (an empty list does not mean the patient has no conditions).")
        dx = p.get("diagnoses") or []
        aff, unc = condx.dx_texts(dx)
        p["dx_text"] = (aff + " " + " ".join((x.get("code") or "").lower() for x in dx)).strip()
        p["dx_unc"] = unc
        p["dx_codes"] = [x["code"] for x in dx if x.get("code")]
        notes = list(dict.fromkeys(notes))  # one note per unreadable value
        return p, notes

    def _canon_gene(self, name):
        """"2D6", "CYP-2D6", "cytochrome P450 2D6", "SLCO-1B1" -> the gene name the pack uses; anything else stays as written, upper case."""
        up = name.strip().upper()
        known = getattr(self, "_gene_names", None)
        if known is None:
            known = {k.partition("|")[0] for k in list(self.d["diplo"]) + list(self.d.get("pgx_rules") or {})}
            self._gene_names = known
        if up in known:
            return up
        flat = re.sub(r"[^A-Z0-9]", "", re.sub(r"CYTOCHROME\s*P-?450", "CYP", up))
        by_flat = {re.sub(r"[^A-Z0-9]", "", k): k for k in known}
        for cand in (flat, "CYP" + flat, flat.replace("GENE", "")):
            if cand in by_flat:
                return by_flat[cand]
        return up

    HLA_ALLELE = re.compile(r"(?:HLA-)?\b([ABC])\*?\s?(\d{2}):?(\d{2,3})\b", re.I)
    # the result words read for an HLA allele; any other wording, or two alleles in one entry, is "could not be read"
    HLA_NEG = ("not detected", "not present", "non carrier", "non-carrier", "noncarrier", "undetected", "negative", "absent", "neg")
    HLA_POS = ("positive", "detected", "present", "carrier", "pos")

    # a result that belongs to another person, or that is hedged, is not the patient's result
    OTHER_PERSON = re.compile(r"\b(mother|mom|mum|father|dad|parents?|maternal|paternal|siblings?|brother|sister|son|daughter|child|children|relatives?|family|familial|"
                              r"cousin|twin|aunt|uncle|grand\w+|spouse|wife|husband|partner|donor|donors|neighbou?r|friend|someone|other person|his|her|their)\b|\bfh\b", re.I)
    HEDGED = re.compile(r"\?|\b(possible|possibly|probable|probably|unlikely|suspected|suspect|presumed|presumably|maybe|may be|might|unconfirmed|"
                        r"pending|awaiting|tentative|borderline|equivocal|uncertain|unclear|unknown|query|queried|to be confirmed|tbc|not confirmed|"
                        r"unverified|self[- ]reported|patient reports?|low[- ]resolution|intermediate[- ]resolution|serolog\w*|not tested|untested|incomplete|partial|"
                        r"approximately|approx)\b|\b(?:for|to)\s+(?:an\s+)?(?:another|other|different)\b|\b(?:another|different)\s+(?:risk\s+)?(?:allele|hla|gene|marker)\b", re.I)

    @classmethod
    def not_the_patients(cls, *texts):
        t = " ".join(str(x or "") for x in texts)
        return bool(cls.OTHER_PERSON.search(t) or cls.HEDGED.search(t))

    @classmethod
    def _hla_sign(cls, text):
        """positive | negative | None. One result word from the fixed lists; parentheses are remarks, but a remark that names another person or
        hedges the result makes it unreadable."""
        if cls.not_the_patients(text):
            return None
        t = re.sub(r"\([^)]*\)", " ", str(text or "")).lower()
        t = cls.HLA_ALLELE.sub(" ", t)
        found = []
        for w in cls.HLA_NEG:  # the negated words first: "not detected" holds "detected"
            if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", t):
                found.append("negative")
                t = re.sub(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", " ", t)
        for w in cls.HLA_POS:
            if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", t):
                found.append("positive")
        # a negation left next to a result word ("no allele detected", "NOT positive", "not negative") is not read
        if found and re.search(r"(?<![a-z])(no|not|non|never|without|neither|nor|n't)(?![a-z])", t):
            return None
        return found[0] if len(set(found)) == 1 and len(found) == 1 else None

    BARE_STAR = re.compile(r"(?<![A-Za-z0-9*])\*(\d{2}):?(\d{2,3})\b")

    @classmethod
    def _hla_text(cls, parts, gene=""):
        """The words of an HLA entry as one text; an allele written without its gene letter ("*57:01", {"gene": "HLA-B", "allele": "*15:02"})
        takes the letter of the gene, so that two alleles in one entry are counted as two."""
        t = " ".join(str(x or "") for x in parts)
        m = re.search(r"HLA-?\s*([ABC])\b", str(gene or ""), re.I) or re.fullmatch(r"\s*([ABC])\s*", str(gene or ""), re.I)
        if m:
            t = cls.BARE_STAR.sub(lambda x: "%s*%s:%s" % (m.group(1).upper(), x.group(1), x.group(2)), t)
            t = re.sub(r"\bHLA-?\s*([ABC])\s+(?=\d{2}:?\d{2,3}\b)", lambda x: "HLA-%s*" % x.group(1), t)
        return t

    @classmethod
    def _norm_genotype(cls, e):
        """Every shape of a genotype entry that read_context accepts (gene + phenotype, gene + diplotype, gene + result, an HLA allele
        written in the gene, the phenotype or the result with a result word) -> an entry whose "phenotype" or "diplotype" is set when
        it can be read. Never raises."""
        gene = e["gene"]
        out = dict(e)
        if not gene.startswith("HLA"):
            res = e.get("result")
            if res and not e.get("phenotype") and not e.get("diplotype"):
                if "/" in res or "*" in res or re.match(r"c\.", res.strip(), re.I):
                    out["diplotype"] = res
                else:
                    out["phenotype"] = res
            return out
        text = cls._hla_text([e.get(k) for k in ("gene", "allele", "phenotype", "result", "diplotype")], gene)
        alleles = {(m.group(1).upper(), m.group(2), m.group(3)) for m in cls.HLA_ALLELE.finditer(re.sub(r"\([^)]*\)", " ", text))}
        sign = cls._hla_sign(text)
        if len(alleles) == 1 and sign:
            a, b2, c = next(iter(alleles))
            out["gene"] = "HLA-" + a
            out["phenotype"] = "HLA-%s*%s:%s %s" % (a, b2, c, sign)
            out["result"] = sign
        return out

    @classmethod
    def _hla_unread(cls, vals, gene=""):
        """An HLA entry whose sign (or allele) could not be read -> {"allele": "B*15:02" | None, "text": short}. ."""
        txt = " ".join(str(v) for v in vals if isinstance(v, (str, int, float)) and not isinstance(v, bool))
        txt = cls._hla_text([txt], gene)
        al = {"%s*%s:%s" % (x.group(1).upper(), x.group(2), x.group(3)) for x in cls.HLA_ALLELE.finditer(re.sub(r"\([^)]*\)", " ", txt))}
        return {"allele": next(iter(al)) if len(al) == 1 else None, "text": " ".join(txt.split())[:40]}

    @classmethod
    def _hla(cls, h):
        """'HLA-B*15:02', 'B*1502' or {'allele': ..., 'result': 'positive'} -> a genotype entry or None."""
        res = "positive"
        keyed = False
        if isinstance(h, dict):
            signs = []
            for k in ("result", "status", "interpretation", "positive", "detected"):
                v = h.get(k)
                if v is None:
                    continue
                keyed = True
                if isinstance(v, bool):
                    signs.append("positive" if v else "negative")
                elif isinstance(v, str) and v.strip().lower() in ("true", "false", "yes", "no") and k in ("positive", "detected"):
                    signs.append("positive" if v.strip().lower() in ("true", "yes") else "negative")
                else:
                    signs.append(cls._hla_sign(v))
            if not keyed:
                res = "positive"  # a bare allele entry is a listed hit
            else:
                known = [s for s in signs if s]
                # a sign that cannot be read, or two that disagree, is unreadable: never positive, never negative
                # an unreadable word (a use status such as "new") beside a readable sign is not a result
                res = known[0] if known and len(set(known)) == 1 else None
            gene_ = h.get("gene")
            h = h.get("allele")
            if isinstance(h, str) and isinstance(gene_, str):
                h = cls._hla_text([h], gene_)  # "*15:02" with gene "HLA-B" is B*15:02
        if not isinstance(h, str) or res is None:
            return None
        m = re.fullmatch(r"\s*(?:HLA-?)?([ABC])\*?(\d{2}):?(\d{2,3})\s*", h, re.I)
        if not m and not keyed:
            # an allele written with its result word ("HLA-B*1502 positive", "B*5801 neg"): one allele, one readable sign
            alleles = {(x.group(1).upper(), x.group(2), x.group(3)) for x in cls.HLA_ALLELE.finditer(re.sub(r"\([^)]*\)", " ", h))}
            sign = cls._hla_sign(h) if len(alleles) == 1 else None
            if sign:
                a_, b_, c_ = next(iter(alleles))
                return {"gene": "HLA-" + a_, "phenotype": "HLA-%s*%s:%s %s" % (a_, b_, c_, sign), "result": sign}
            return None
        if not m:
            return None
        return {"gene": "HLA-" + m.group(1).upper(), "phenotype": "HLA-%s*%s:%s %s" % (m.group(1).upper(), m.group(2), m.group(3), res),
                "result": res}

    # ------------------------------------------------------------------ medicines
    def _key_set(self):
        if getattr(self, "_keys", None) is None:
            self._keys = salts.v6_keys(self.d)
        return self._keys

    def medicines(self, items, lines, p):
        """-> list of {mol, name, line_id, status, current, days_since_stop, dose}."""
        by_id = {i["line_id"]: i for i in items}
        out, seen = [], set()
        for ln in lines:
            it = by_id.get(ln.get("item_id", ln["line_id"]), {})
            st = it.get("status")
            stop = _date(it.get("stop"))
            start_d = _date(it.get("start"))
            bad = None
            if stop is not None and start_d is not None and stop < start_d:
                bad = "its stop date %s is before its start date %s" % (stop.isoformat(), start_d.isoformat())
            elif st == "stopped" and start_d is not None and start_d > p["as_of"]:
                bad = "it is marked stopped but its start date %s is after %s" % (start_d.isoformat(), p["as_of"].isoformat())
            elif st == "planned" and start_d is not None and start_d < p["as_of"]:
                bad = "it is marked planned but its start date %s is before %s (a planned start cannot be in the past)" % (start_d.isoformat(), p["as_of"].isoformat())
            if bad:
                stop = start_d = None  # the impossible dates are not used
            days = (p["as_of"] - stop).days if stop else None
            stopped = st == "stopped" or (days is not None and days >= 0)
            single = len(ln.get("ingredients") or []) == 1 and not ln.get("split")
            # daily_dose is used first and never overwritten; a dose written beside the name ("fluconazole 200 mg") fills what is missing
            dose = parse_dose(it, it.get("text") or "", (ln["ingredients"][0].get("name") or "").lower()) if single else parse_dose({})
            for ing in ln.get("ingredients") or []:
                name = (ing.get("name") or "").lower()
                key = (ln["line_id"], name)
                if not name or key in seen:
                    continue
                seen.add(key)
                names_ = [(i.get("name") or "") for i in ln.get("ingredients") or []]
                rf = it.get("route") if (it.get("route") or "").strip() else (ln.get("route") if route_field_kind(ln.get("route"))[0] in ("local", "systemic") else None)
                if not (it.get("route") or "").strip() and route_field_kind(ln.get("route"))[0] == "local" and sys_form_word(str(it.get("text") or "").lower()):
                    rf = None   # a local route the resolver read from a site word in the free text ("Tab ... (nasal sinusitis)") loses to the form word
                lk = route_kind([it.get("form"), ln.get("form"), it.get("text")] + [x for x in (ln.get("written") or [])], rf, names_)
                if lk is None and (ln.get("route") or "") in ROUTE_CANON and not (it.get("route") or "").strip() and \
                        not sys_form_word(str(it.get("text") or "").lower()):
                    lk = ROUTE_CANON[ln["route"]]
                ru = None
                if lk == "unknown":  # a route this layer does not know is shown for review, never graded and never dropped
                    ru = " ".join(str(rf or "").split())[:40]
                    lk = None
                local = lk is not None
                med = {"route_unknown": ru, "mol": ing.get("mol_id"), "name": name, "line_id": ln["line_id"], "status": st, "local": local, "lk": lk,
                       "current": not stopped, "stopped": stopped, "days_since_stop": days,
                       "stop_known": stop is not None, "stop_date": stop, "start_date": start_d, "dose": dose, "bad_dates": bad,
                       "planned": st == "planned", "release": it.get("release"),
                       "duration_days": it.get("duration_days"), "duration_open": it.get("duration_open"), "duration_prn": it.get("duration_prn"),
                       "text": " ".join(str(x or "") for x in (it.get("text"), it.get("form"), ln.get("form"), it.get("route"),
                                                               it.get("generic_name"), it.get("brand_name"))).lower(),
                       "line_names": [n_.lower() for n_ in names_]}
                out.append(med)
                # a salt or ester of a V6 key moiety reaches the rows of the moiety: the line also carries the moiety
                mo = salts.moiety(name, self._key_set())
                if mo is not None and (ln["line_id"], mo[0]) not in seen:
                    seen.add((ln["line_id"], mo[0]))
                    out.append(dict(med, name=mo[0], salt_of=name))
                # a row read for one product (a salt, an ester, a radiolabelled or colloidal form) applies only to a line that names that
                # product: the line then also carries that product as a medicine of its own
                tx = _norm_key(med["text"])
                for pk, pv in (self.d.get("products") or {}).items():
                    if pv["mol"] == name and pv["match"] in tx and (ln["line_id"], pk) not in seen:
                        seen.add((ln["line_id"], pk))
                        out.append(dict(med, name=pk, product_of=name))
        self._totals(out, by_id)
        return out

    @staticmethod
    def _route_group(it, ln):
        r = str(it.get("route") or ln.get("route") or "").lower().strip()
        if r in ("", "oral", "po", "by mouth", "systemic"):
            return "oral"
        toks = "".join(route_segments(r)[0]) if route_segments(r) else ""   # p/o, i/v, s/c, i/m group with po, iv, sc, im
        if route_field_kind(r)[0] == "systemic":
            for key, grp in (("po", "oral"), ("oral", "oral"), ("iv", "iv"), ("intravenous", "iv"), ("im", "im"), ("intramuscular", "im"),
                             ("sc", "sc"), ("subcut", "sc"), ("sq", "sc")):
                if toks.startswith(key):
                    return grp
        return r

    def _totals(self, meds, by_id):
        """The total daily dose of one molecule on one route across every line that is taken now."""
        groups = {}
        for m in meds:
            if m["current"] and not m.get("product_of"):
                it = by_id.get(m["line_id"], {})
                m["route_group"] = self._route_group(it, {"route": m.get("lk")})
                groups.setdefault((m["name"], m["route_group"]), []).append(m)
        for (name, rg), ms in groups.items():
            vals = [x["dose"]["per_day_mg"] for x in ms]
            total = None if any(v is None for v in vals) else sum(vals)
            for x in ms:
                x["dose"] = dict(x["dose"], total_per_day_mg=total, lines=len(ms))

    # ------------------------------------------------------------------ check
    def check(self, items, lines, ctx, base_alerts=(), unread_lines=()):
        p, notes = self.read_context(ctx)
        meds = self.medicines(items, lines, p)
        cur_all = [m for m in meds if m["current"]]
        seen_n = set()
        for m_ in meds:
            for why in (m_["dose"].get("refused"), m_["dose"].get("unreadable")):
                if why and m_["current"] and (m_["name"], why) not in seen_n:
                    seen_n.add((m_["name"], why))
                    notes.append("The dose of %s was not used: %s." % (m_["name"], why))
            if m_["current"] and m_["dose"].get("intermittent") and (m_["name"], "intermittent") not in seen_n:
                seen_n.add((m_["name"], "intermittent"))
                notes.append("The dose of %s is taken less often than daily (alternate days, weekly): it is not averaged to a daily amount. A row that needs a daily dose is decided only when "
                             "the average and the dose of one administration give the same answer; otherwise it asks for the daily dose." % m_["name"])
            if m_.get("bad_dates") and (m_["name"], "dates") not in seen_n:
                seen_n.add((m_["name"], "dates"))
                notes.append("The dates of %s were not used: %s." % (m_["name"], m_["bad_dates"]))
        # a row written from a systemic label applies only to a systemic line. Sections that read rows naming no local
        # route work on the systemic lines; renal, hepatic, pregnancy and breastfeeding test each row's own route (row["route"]).
        cur_all_before_local = bool(meds)
        cur = [m for m in cur_all if not m["local"]]
        meds = [m for m in meds if not m["local"]]
        out = {"status": "checked", "pack": {"table_id": self.table_id, "content_sha256": self.content_sha256},
               "advisory": ADVISORY, "as_of": p["as_of"].isoformat(), "inputs_read": self.inputs_read(p),
               "notes": notes}
        out["exposure"] = self.exposure(cur, p, base_alerts, [m for m in meds if m["stopped"]])
        out["patient"] = self.patient(cur, p, cur_all)
        out["stacks"] = self.stacks(cur, p, base_alerts)
        out["pgx"] = self.pgx(cur, p)
        cur_names = {m["name"] for m in cur_all}
        both = sorted({m["name"] for m in meds if m["stopped"] and m["name"] in cur_names})
        out["timing"] = self.timing([m for m in meds if not (m["stopped"] and m["name"] in cur_names)], p, base_alerts)
        for n_ in both:  # the same medicine taken on one line and stopped on another: one ungraded conflict, not a washout verdict
            out["timing"]["items"].append(item(
                "timing", [n_], None, "conflicting status: confirm whether %s is still taken" % n_,
                "%s appears as taken on one line and as stopped on another; no wait or persistence was worked out from the stopped line." % n_,
                None, needs=["whether %s is still taken" % n_], basis="request lines", computed=False))
        unk = {}
        for m_ in cur_all:
            if m_.get("route_unknown") is not None:
                unk[m_["name"]] = m_["route_unknown"]
                if (m_["line_id"], "route") not in seen_n:
                    seen_n.add((m_["line_id"], "route"))
                    notes.append("The route of line %s ('%s') is not one this layer reads as systemic or local, so every item that rests on it is shown for review and not graded; send a standard route (oral, IV, IM, SC, topical, eye, ear, nasal, inhaled, vaginal, rectal)." % (m_["line_id"], m_["route_unknown"]))
        self.route_review(out, unk)
        unread = [x for x in unread_lines if x]
        if unread:
            notes.append("%d line(s) could not be read as a medicine and were not checked by V6 (line id: %s)." % (
                len(unread), ", ".join(str(x) for x in unread[:20]) + (" ..." if len(unread) > 20 else "")))
        if not meds:
            if cur_all_before_local:
                notes.append("Every line was read as a local route (skin, eye, ear, nose, inhaled, vaginal, mouth, local rectal), so no systemic row applies and no V6 item was made.")
            else:
                notes.append("No medicine was sent or could be read, so nothing was checked.")
        self.patient_conflicts(out, p)
        self.status_notes(out, cur_all)
        self.route_guard(out, cur_all)
        self.dedupe(out)
        self.n_lowered = self.apply_rule(out)
        needs = {}
        for sec in ("exposure", "stacks"):
            for it in out[sec]:
                for n in it["needs"]:
                    needs[n] = needs.get(n, 0) + 1
        for sec, v in out["patient"].items():
            for it in (v if isinstance(v, list) else v.get("items", [])):
                for n in it["needs"]:
                    needs[n] = needs.get(n, 0) + 1
        for sec in ("pgx", "timing"):
            for it in out[sec]["items"]:
                for n in it["needs"]:
                    needs[n] = needs.get(n, 0) + 1
        for x in unread[:20]:
            needs["a readable medicine name for line %s" % x] = 1
        out["needs_summary"] = dict(sorted(needs.items()))
        out["limits"] = list(LIMITS) + [
            "Breastfeeding: the label wording and the LactMed record are both shown; the more cautious sets the grade. A "
            "LactMed record that only says 'see summary' is shown as its summary text, never as a safety statement.",
            "Timing: five-half-life windows are computed from label half-lives (marked computed); they do not model "
            "active metabolites or special populations."]
        return out

    def patient_conflicts(self, out, p):
        """Pregnancy-dependent items stay review when the pregnancy facts contradict each other."""
        for flag, sec, need, what in (("preg_conflict", "pregnancy", "confirm pregnancy status", "the pregnancy facts sent contradict each other"),
                                      ("bf_conflict", "breastfeeding", "confirm breastfeeding status", "the breastfeeding facts sent contradict each other")):
            if not p.get(flag):
                continue
            for it in out["patient"].get(sec, []):
                it["grade"] = None
                it["action"] = "review: " + need
                it["needs"] = sorted(set(it["needs"]) | {need})
                it["why"] = "%s (not graded: %s)." % (it["why"].rstrip("."), what)
                it["independent_check"] = it.get("independent_check")

    def status_notes(self, out, cur_all):
        """A held or planned line is graded as if taken, but the item says when it applies ( / swarm L01-L03)."""
        st = {}
        for m in cur_all:
            if m["status"] in ("held", "planned") and not m.get("product_of"):
                st.setdefault(m["name"], set()).add(m["status"])
        if not st:
            return
        for sec in ("exposure", "stacks"):
            for it in out[sec]:
                for n in it["drugs"]:
                    for s_ in sorted(st.get(n, ())):
                        it["why"] = it["why"].rstrip(".") + ". %s is %s: this applies %s." % (
                            n, s_, "when it is resumed" if s_ == "held" else "from its planned start")
                        it["applies_when"] = "resumed" if s_ == "held" else "planned start"

    def dedupe(self, out):
        """One item per molecule per rule: the same molecule on two lines, or a salt beside its moiety, gives one item. The more
        severe of two is kept and the needs are joined."""
        keys = self._key_set()

        def canon(n):
            mo = salts.moiety(n, keys)
            return mo[0] if mo else n

        def one(lst):
            seen, res = {}, []
            for it in lst:
                dr = []
                for d_ in it["drugs"]:
                    c = canon(d_)
                    if c not in dr:
                        dr.append(c)
                it["drugs"] = dr
                rows = tuple(sorted(str(r.get("row")) for r in it.get("rows_used") or []))
                qn = re.sub(r"[\W_]+", "", (it.get("quote") or "").lower())
                key = (tuple(sorted(dr)), None if qn else rows, it.get("gene"), it.get("section"),
                       qn or (None if rows else it.get("action")), it.get("phenotype"), it.get("action") if qn else None)
                if key in seen:
                    a = seen[key]
                    a["needs"] = sorted(set(a["needs"]) | set(it["needs"]))
                    if RANK.get(it["grade"], 9) < RANK.get(a["grade"], 9):
                        it["needs"] = a["needs"]
                        res[res.index(a)] = it
                        seen[key] = it
                    continue
                seen[key] = it
                res.append(it)
            # a role-only exposure item beside a row for the same pair is the same finding
            pairs = {tuple(sorted(i["drugs"])) for i in res if i.get("section") == "exposure" and i.get("row_id") is not None}
            res[:] = [i for i in res if not (i.get("section") == "exposure" and i.get("row_id") is None and tuple(sorted(i["drugs"])) in pairs)]
            lst[:] = res
        one(out["exposure"])
        one(out["stacks"])
        one(out["pgx"]["items"])
        one(out["timing"]["items"])
        for v_ in out["patient"].values():
            one(v_ if isinstance(v_, list) else v_.get("items", []))

    @staticmethod
    def apply_rule(out):
        """The universal output rule over every section. -> number of items lowered."""
        n = 0
        lists = [out["exposure"], out["stacks"], out["pgx"]["items"], out["timing"]["items"]]
        for v in out["patient"].values():
            lists.append(v if isinstance(v, list) else v.get("items", []))
        for lst in lists:
            for it in lst:
                n += universal(it)
            lst.sort(key=lambda x: (RANK.get(x["grade"], 9), x["drugs"]))
        return n

    @staticmethod
    def inputs_read(p):
        keys = ("age_years", "sex", "weight_kg", "egfr", "crcl", "child_pugh_class", "potassium", "magnesium_mmol_l",
                "qtc_ms", "inr", "bilirubin_mg_dl", "albumin_g_dl", "pregnant", "trimester", "breastfeeding")
        d = {k: p[k] for k in keys if k in p}
        if "egfr" in p:
            d["egfr_basis"] = p.get("egfr_basis")
        if "crcl" in p:
            d["crcl_basis"] = p.get("crcl_basis")
        d["genotypes"] = len(p.get("genotypes") or [])
        d["diagnoses"] = len(p.get("diagnoses") or [])
        return d

    # ------------------------------------------------------------------ exposure
    # V6.0 states roles only (who inhibits or induces which enzyme, who is a sensitive substrate of it). It does not
    # compute an exposure change, and from a role alone it never sets a grade above minor.
    def _roles(self, name):
        out, seen = [], set()
        for r in self.d["role"].get(name, []):
            role = r["role"].replace("index ", "")
            if (r["enz"], role) not in seen:
                seen.add((r["enz"], role))
                out.append((r, role))
        return out

    def role_pair(self, pa, vi):
        """Perpetrator pa (inhibitor or inducer) and victim vi (substrate) of the same enzyme or transporter, from the
        FDA role table. -> the best information row or None."""
        best = None
        for rr, role in self._roles(pa["name"]):
            parts = role.split()
            if len(parts) != 2 or parts[1] not in ("inhibitor", "inducer"):
                continue
            enz = rr["enz"]
            for vr, vrole in self._roles(vi["name"]):
                if not enzyme_match(vr["enz"], enz):
                    continue
                if parts[0] == "transporter":
                    if vrole != "transporter substrate":
                        continue
                    strength = 2
                elif vrole in ("sensitive substrate", "moderate sensitive substrate"):
                    strength = STRENGTH_IDX[parts[0]]
                else:
                    continue
                cand = (strength, enz, role, rr, vrole, vr)
                if best is None or cand[0] < best[0]:
                    best = cand
        return best

    # -- verified exposure rows. Each row is one label statement about one victim: who raises or lowers its
    # exposure, the action and grade (agreed rows carry them, held rows are mechanism only, unverified rows are capped at
    # moderate, pharmacology-only rows are never graded) and the condition under which it applies. A row whose condition
    # is not met does not fire; when the condition cannot be read from the request the row gives a review item that
    # names the missing input.
    HEPATIC = ("A", "B", "C")

    @staticmethod
    def _readings(m, thresholds):
        """The honest readings of a line's daily amount when it has more than one (alts, an intermittent dose, a bound), else None."""
        d = m["dose"]
        if d.get("lines", 1) != 1 or d.get("total_per_day_mg", d.get("per_day_mg")) is not None:
            return None
        if d.get("alts"):
            return list(d["alts"])
        if d.get("intermittent"):
            return [d["intermittent"]["avg_mg"], d["intermittent"]["max_mg"]]
        if d.get("bound_mg"):
            u = d["bound_mg"]
            pts = {u, u * 1e-3}
            for t in thresholds:
                for v in (t, t * 0.5, t * 1.0001):
                    if 0 < v <= u:
                        pts.add(v)
            return sorted(pts)
        return None

    def _gate(self, g, vi, pa, cur, p, ovr=None):
        """-> (status, needs): status ok | no | unknown. ovr: {molecule: daily mg} reads that molecule's dose as one chosen reading (the safe floor)."""
        k = g["k"]
        if k == "never":
            return "no", []
        if k == "systemic":
            who = [m for m in cur if m["name"] == g["name"]] or ([pa] if pa is not None else [])
            return ("no", []) if who and all(m.get("local") for m in who) else ("ok", [])
        if k == "stopped":
            return ("ok", []) if pa is not None and pa.get("stopped") else ("no", [])
        if k == "context":
            return "unknown", [g["needs"]]
        if k == "with":
            names = {m["name"] for m in cur if m is not vi}
            return ("ok", []) if all(any(n in names for n in grp) for grp in g["all"]) else ("no", [])
        if k == "without":
            names = {m["name"] for m in cur if m is not vi}
            return ("no", []) if any(n in names for n in g["any"]) else ("ok", [])
        if k == "product":
            parts = set(g["parts"])
            return ("ok", []) if parts <= {m["name"] for m in cur if m["line_id"] == vi["line_id"]} else ("no", [])
        if k in ("crcl", "rh"):
            vals = [p[x] for x in ("crcl", "egfr") if x in p]
            renal = (min(vals) if vals else None)
            cls = p.get("child_pugh_class")
            if k == "crcl":
                if renal is None:
                    return "unknown", ["CrCl or eGFR"]
                return ("ok", []) if _op_ok(renal, g.get("lo"), g.get("lo_op"), g.get("hi"), g.get("hi_op")) else ("no", [])
            r_imp = None if renal is None else renal < 60
            h_imp = None if cls is None else cls in self.HEPATIC
            if g["mode"] == "impaired":
                if r_imp or h_imp:
                    return "ok", []
                need = (["CrCl or eGFR"] if r_imp is None else []) + (["Child-Pugh class"] if h_imp is None else [])
                return ("unknown", need) if need else ("no", [])
            if r_imp or h_imp:
                return "no", []
            need = (["CrCl or eGFR"] if r_imp is None else []) + (["Child-Pugh class"] if h_imp is None else [])
            return ("unknown", need) if need else ("ok", [])
        if k == "dose":
            who = [m for m in cur if m["name"] == g["name"] and (m is vi if g["who"] == "victim" else m is pa)]
            if not who:
                who = [m for m in cur if m["name"] == g["name"]]
            vals = [m["dose"].get("total_per_day_mg", m["dose"]["per_day_mg"]) for m in who]
            if ovr is not None and g["name"] in ovr and len(who) == 1:
                vals = [ovr[g["name"]][0]]
            inter = [m["dose"].get("intermittent") for m in who if m["dose"].get("intermittent")]
            alts = [m["dose"].get("alts") for m in who if m["dose"].get("alts") and m["dose"].get("lines", 1) == 1]

            def _verdict(v_):
                return "no" if (("min_per_day_mg" in g and v_ < g["min_per_day_mg"]) or ("max_per_day_mg" in g and v_ > g["max_per_day_mg"])) else "ok"
            if ovr is not None and g["name"] in ovr and len(who) == 1:
                v_o = _verdict(vals[0])
                if ovr[g["name"]][1] and v_o == "ok" and "max_per_day_mg" in g and "min_per_day_mg" not in g:
                    return "unknown", ["%s daily dose" % g["name"]]   # a less-than-daily dose under a max-only row is not decided
                return v_o, []
            if len(who) == 1 and (not vals or vals[0] is None) and who[0]["dose"].get("bound_mg"):
                # a bound ("max 2 x 300 mg daily"): the upper value is used only when every reading at or below it gives the same verdict
                thr = [g[x] for x in ("min_per_day_mg", "max_per_day_mg") if x in g]
                res = {_verdict(v_) for v_ in self._readings(who[0], thr)}
                if len(res) == 1:
                    return res.pop(), []
                self._unc_read = True
                return "unknown", ["%s daily dose (only a maximum was written: the dose could be anything up to it)" % g["name"]]
            if inter and len(who) == 1 and (not vals or vals[0] is None):
                # a dose taken less often than daily is never averaged: the row is decided only when the average and the amount of one
                # administration give the same answer; otherwise it asks for the daily dose
                lo, hi = inter[0]["avg_mg"], inter[0]["max_mg"]
                res = {_verdict(v_) for v_ in (lo, hi)}
                # a row that holds at or under a daily amount (max only) describes a patient who takes that amount every day: a weekly or
                # alternate-day dose that stays under it is not that patient, so only a "no" is decided on it (, F3432)
                if len(res) == 1 and not (res == {"ok"} and "max_per_day_mg" in g and "min_per_day_mg" not in g):
                    return res.pop(), []
                self._unc_read = True
                return "unknown", ["%s daily dose (it is taken less often than daily)" % g["name"]]
            if alts and len(who) == 1 and (not vals or vals[0] is None):
                # more than one honest reading of the daily amount (an as-needed line with no stated maximum; "N divided doses"):
                # the row is applied only when every reading gives the same verdict, else it asks for the daily dose
                res = {_verdict(v_) for v_ in alts[0]}
                if len(res) == 1:
                    return res.pop(), []
                self._unc_read = True
                return "unknown", ["%s daily dose (the dose can be read more than one way)" % g["name"]]
            if not vals or any(v is None for v in vals):
                if any(m["dose"].get("loading") for m in who):
                    return "unknown", ["%s maintenance daily dose (a loading or stat dose is written; it is not used)" % g["name"]]
                return "unknown", ["%s daily dose: send daily_dose in mg" % g["name"]]
            return _verdict(max(vals)), []
        if k == "pheno":
            have = [g2 for g2 in p.get("genotypes") or [] if g2["gene"] == g["gene"]]
            if not have:
                return "unknown", ["%s phenotype or genotype" % g["gene"]]
            #  / a conflict or an unreadable result is "unknown", never "no": through _gene_state, not the first field read
            stt, got = self._gene_state(g["gene"], have)
            if stt != "one":
                return "unknown", ["%s genotype (the results disagree or could not be read: confirm it)" % g["gene"]]
            ph = self._norm_ph(got["ph"])
            if ph in g["in"] or (ph == "normal metabolizer" and "extensive metabolizer" in g["in"]):
                return "ok", []
            return "no", []
        if k == "combo_inhib":
            have = set()
            for m in cur:
                for rr, role in self._roles(m["name"]):
                    if role in ("strong inhibitor", "moderate inhibitor"):
                        have.add(enzyme_norm(rr["enz"]))
            both = all(enzyme_norm(x) in have for x in g["genes"])
            return ("ok", []) if both != bool(g.get("negate")) else ("no", [])
        return "unknown", ["a condition of the label row"]

    def _row_perps(self, row, vi, cur, named_elsewhere, pool=None):
        """The medicines that act as perpetrator for this row -> [([medicine, ...], how)]. A combination (a/b, a+b) is one
        perpetrator made of several members: it counts only when every member is present, on one line or across lines."""
        pool = cur if pool is None else pool
        out = []
        for pa in pool:
            if pa is vi or pa["line_id"] == vi["line_id"] or pa["name"] == vi["name"]:
                continue
            if pa["name"] in row["names"]:
                if any(g["k"] == "systemic" for g in row["gates"]) and pa.get("local"):
                    continue
                out.append(([pa], "named"))
        for combo in row["combos"]:
            have = {}
            for m in pool:
                if m["name"] in combo and m["line_id"] != vi["line_id"] and m["name"] != vi["name"] and m["name"] not in have:
                    have[m["name"]] = m
            if set(have) >= set(combo):
                out.append(([have[n] for n in combo], "combination"))
        # a row that also names one member alone (cobicistat: "ritonavir, lopinavir/ritonavir") is one item, not two
        single = {pas[0]["name"] for pas, how in out if how == "named"}
        out = [(pas, how) for pas, how in out if how != "combination" or not (single & {m["name"] for m in pas})]
        if row["class_match"]:
            enz_set = {enzyme_norm(x) for x in row["enz"]}
            for pa in pool:
                if pa is vi or pa["line_id"] == vi["line_id"] or pa["name"] == vi["name"]:
                    continue
                if pa["name"] in named_elsewhere and not any(g["k"] in ("crcl", "rh") for g in row["gates"]):
                    continue
                for rr, role in self._roles(pa["name"]):
                    parts = role.split()
                    if len(parts) == 2 and parts[1] == row["kind"] and parts[0] in row["strengths"] and \
                            enzyme_norm(rr["enz"]) in enz_set:
                        out.append(([pa], "class"))
                        break
        return out

    EFFECT = {"victim exposure rises": "raises the exposure of", "victim exposure falls": "lowers the exposure of",
              "no meaningful change": "does not change the exposure of"}
    BASIS = {"agreed": "checked independently against the label",
             "held": "the independent check did not confirm this row: mechanism only, no action or grade is taken from it",
             "unverified": "this row was not individually checked: its grade is capped at moderate"}

    @staticmethod
    def _names(pas):
        return " + ".join(m["name"] for m in pas)

    def _why(self, row, pas, vi, how):
        enzy = row["enzyme"] if row["enzyme"] and not re.match(r"(not stated|unspecified)", row["enzyme"], re.I) else "its clearance"
        if row.get("enz") and len(row["enz"]) > 1 and row.get("kind"):
            have = [e for e in row["enz"] if any(enzyme_norm(rr["enz"]) == enzyme_norm(e) and role.endswith(row["kind"])
                                                 for m_ in pas for rr, role in self._roles(m_["name"]))]
            if have:
                enzy = "; ".join(have)
        enzy = enzy.replace(";", " and ")
        kind = (row["kind"] + " of " + enzy) if row["kind"] else enzy
        pn = self._names(pas)
        stopped = any(g["k"] == "stopped" for g in row["gates"])
        prod = row.get("prodrug")
        if stopped:
            rises = row["kind"] == "inducer"
            falls = row["kind"] == "inhibitor"
            if prod:
                s = "%s (%s) is marked stopped: its effect on %s wears off, so the active metabolite of %s (a prodrug) %s" % (
                    pn, kind, vi["name"], vi["name"], "falls" if rises else "rises" if falls else "changes")
            else:
                s = "%s (%s) is marked stopped: its effect on %s wears off, so the exposure of %s %s" % (
                    pn, kind, vi["name"], vi["name"], "rises" if rises else "falls" if falls else "changes")
            return s + " (label instruction for stopping)."
        eff = self.EFFECT.get(row["direction"], "changes the exposure of")
        s = "%s (%s) %s %s" % (pn, kind, eff, vi["name"])
        if prod and row["kind"] == "inhibitor":
            s = "%s (%s) lowers the active metabolite of %s (a prodrug): less effect" % (pn, kind, vi["name"])
            if vi["name"] == "clopidogrel":
                s += " (the antiplatelet effect is lost, not raised exposure)"
            elif vi["name"] == "tramadol":
                s += " (less analgesia; the seizure and serotonin syndrome risks remain)"
        elif prod and row["kind"] == "inducer":
            s = "%s (%s) raises the active metabolite of %s (a prodrug): more effect" % (pn, kind, vi["name"])
        if how == "class":
            s += "; %s is read from the FDA role table as a %s %s of %s" % (pn, "/".join(row["strengths"]), row["kind"], enzy)
        return s + "."

    def _safe_floor(self, cands, cur, p):
        """Safe floor: when the dose of a line can be read more than one way and the readings select different rows, but every reading
        gives at least one row, the lowest of those grades is applied instead of review. A reading that selects no row, or a row that waits on some
        other condition, leaves the review as it is."""
        pend = [c for c in cands if c.get("readings")]
        if not pend:
            return
        rowc = [c for c in cands if c["applied"] or c.get("readings")]
        names, thr = {}, {}
        for c in pend:
            for g in c["row"]["gates"]:
                if g["k"] == "dose":
                    thr.setdefault(g["name"], []).extend(g[x] for x in ("min_per_day_mg", "max_per_day_mg") if x in g)
        opts = []
        for n_, th in sorted(thr.items()):
            who = [m for m in cur if m["name"] == n_]
            if len(who) != 1:
                return
            rd = self._readings(who[0], th)
            if rd is None:
                continue
            inter = bool(who[0]["dose"].get("intermittent")) and not who[0]["dose"].get("alts")
            opts.append([(n_, (v, inter)) for v in rd])
        if not opts:
            return
        combos = [()]
        for o in opts:
            combos = [c0 + (x,) for c0 in combos for x in o]
            if len(combos) > 200:
                return
        floor_rank = -1
        floor_c = None
        for cb in combos:
            ovr = dict(cb)
            best = None
            for c in rowc:
                st = "ok"
                for g in c["row"]["gates"]:
                    s2, _ = self._gate(g, c["vi"], c["pas"][0], cur, p, ovr)
                    if s2 == "unknown":
                        return
                    if s2 == "no":
                        st = "no"
                        break
                if st == "ok":
                    r_ = RANK.get(c["row"]["grade"], 9)
                    if best is None or r_ < best[0]:
                        best = (r_, c)
            if best is None:
                return
            if best[0] > floor_rank:
                floor_rank, floor_c = best[0], best[1]
        if floor_c is None or floor_rank >= 9:
            return
        if not floor_c["applied"]:
            floor_c["applied"] = True
            floor_c["grade"] = floor_c["row"]["grade"]
            floor_c["action"] = floor_c["row"]["action"]
            floor_c["why"] = self._why(floor_c["row"], floor_c["pas"], floor_c["vi"], floor_c["how"]) + \
                " The dose can be read more than one way; every reading gives at least this grade, so the lowest of them is shown (safe floor)."
        for c in pend:
            c["needs"] = []

    def exposure(self, cur, p, base_alerts, stopped=()):
        base = {}
        for a in base_alerts or []:
            k = frozenset((str(a.get("name_a", "")).lower(), str(a.get("name_b", "")).lower()))
            if k not in base or RANK.get(a["grade"], 9) < RANK.get(base[k]["grade"], 9):
                base[k] = a
        ex = self.d.get("exposure") or {}
        res = {}
        for vi in cur:
            rows = ex.get(vi["name"]) or []
            if not rows:
                continue
            named = {n for r in rows for n in r["names"]}
            for row in rows:
                on_stop = any(g["k"] == "stopped" for g in row["gates"])
                perps = self._row_perps(row, vi, cur, named, stopped if on_stop else None)
                if not perps:
                    continue
                st, need = "ok", []
                other_unk = False
                self._unc_read = False
                for g in row["gates"]:
                    self._unc_read = False
                    s2, n2 = self._gate(g, vi, perps[0][0][0], cur, p)
                    if s2 == "no":
                        st = "no"
                        break
                    if s2 == "unknown":
                        st = "unknown"
                        need += n2
                        other_unk = other_unk or not self._unc_read
                if st == "no":
                    continue
                seen_p = set()
                for pas, how in perps:
                    pk = tuple(sorted(m["name"] for m in pas))
                    if pk in seen_p:
                        continue
                    seen_p.add(pk)
                    key = (pk, vi["name"])
                    review = st == "unknown"
                    grade = None if review else row["grade"]
                    action = "review" if review else row["action"]
                    why = self._why(row, pas, vi, how)
                    if review:
                        why += " The label row applies only on a condition that was not given (%s); it was not applied." % "; ".join(sorted(set(need)))[:200]
                    cand = {"row": row, "pas": pas, "how": how, "grade": grade, "action": action, "why": why, "needs": sorted(set(need)),
                            "applied": not review, "readings": review and not other_unk, "vi": vi}
                    res.setdefault(key, []).append(cand)
        for cands in res.values():
            self._safe_floor(cands, cur, p)
        out = []
        covered = set()
        for (pk, vname), cands in sorted(res.items()):
            cands.sort(key=lambda c: (RANK.get(c["grade"], 9), 0 if c["applied"] else 1, c["row"]["row"]))
            c = cands[0]
            row, pas = c["row"], c["pas"]
            vi = next(m for m in cur if m["name"] == row["victim"])
            missing = sorted({n for o in cands for n in o["needs"]})
            pnames = [m["name"] for m in pas]
            d = item("exposure", pnames + [vi["name"]], c["grade"], c["action"], c["why"], row, needs=missing,
                     basis="verified exposure row", verdict=row["verdict"], basis_text=self.BASIS[row["verdict"]],
                     row_basis=row["basis"], match=c["how"], perpetrator=" + ".join(pnames), victim=vi["name"], enzyme=row["enzyme"],
                     direction=row["direction"], label_action=row["action_row"], row_id=row["row"], applied=c["applied"])
            if row["numeric"]:
                d["label_numbers"] = row["numeric"]
            if row["condition"]:
                d["condition"] = row["condition"]
            if any(g["k"] == "stopped" for g in row["gates"]):
                d["stopped_perpetrator"] = True
                dsx = [m.get("days_since_stop") for m in pas if m.get("days_since_stop") is not None]
                if dsx:
                    d["days_since_stop"] = max(dsx)
            others = []
            seen_o = set()
            for o in cands[1:]:
                kk = (o["row"]["action_row"], o["row"]["row"])
                if kk in seen_o:
                    continue
                seen_o.add(kk)
                others.append({"row_id": o["row"]["row"], "label_action": o["row"]["action_row"], "grade": o["grade"], "verdict": o["row"]["verdict"],
                               "condition": o["row"]["condition"][:200], "quote": o["row"]["quote"][:300], "applied": o["applied"]})
            if others:
                d["other_rows"] = others[:5]
            out.append(d)
            for n in pnames:
                covered.add(frozenset((n, vi["name"])))
        # roles only, for pairs without a verified row
        res2 = {}
        for pa in cur:
            for vi in cur:
                if pa["name"] == vi["name"] or frozenset((pa["name"], vi["name"])) in covered or pa["line_id"] == vi["line_id"]:
                    continue
                best = self.role_pair(pa, vi)
                if best is None:
                    continue
                strength, enz, role, rr, vrole, vr = best
                k = tuple(sorted((pa["name"], vi["name"])))
                if k in res2 and res2[k]["_s"] <= strength:
                    continue
                grade = "minor" if strength <= 1 else None
                vword = vrole if vrole != "transporter substrate" else "substrate"
                d = item("exposure", [pa["name"], vi["name"]], grade, "review",
                         "%s is a %s %s; %s is a %s of %s. This states roles only; it does not compute the size of the "
                         "change." % (pa["name"], role, enz, vi["name"], vword, enz), rr, needs=(), basis="role information",
                         perpetrator=pa["name"], victim=vi["name"], enzyme=enz, perpetrator_role="%s of %s" % (role, enz),
                         victim_role="%s of %s" % (vword, enz), victim_source={"source_url": vr["source_url"], "quote": vr["quote"],
                                                                                 "evidence_level": vr["evidence_level"]})
                d["_s"] = strength
                res2[k] = d
        for (a, b), row in sorted(res2.items()):
            row.pop("_s", None)
            out.append(row)
        final = []
        for row in out:
            # the interaction table's alert on the same pair: shown beside the item. Only an item that was applied from an
            # agreed or unchecked row takes the higher grade; a held, gated, missing-condition or role-only item keeps no
            # grade of its own and points to the existing alert.
            ba = None
            for n in row["drugs"][:-1]:
                x = base.get(frozenset((n, row["drugs"][-1])))
                if x is not None and (ba is None or RANK.get(x["grade"], 9) < RANK.get(ba["grade"], 9)):
                    ba = x
            if ba is not None:
                binfo = {"grade": ba["grade"], "source": "interaction table", "alert_id": ba.get("alert_id"),
                         "rule_ids": list(ba.get("rule_ids") or [])[:5]}
                own = (row.get("basis") == "verified exposure row" and row.get("applied") and row.get("verdict") == "agreed" and
                       not row.get("stopped_perpetrator"))
                if own:
                    row["base"] = binfo
                    if RANK.get(ba["grade"], 9) < RANK.get(row["grade"], 9):
                        row["grade"] = ba["grade"]
                        row["grade_source"] = "interaction table"
                        row["action"] = "see the interaction table alert"
                    else:
                        row["grade_source"] = "V6 data" if row["grade"] != ba["grade"] else "both"
                    row["sources"] = [{"source": "V6 data", "source_url": row.get("source_url"), "quote": row.get("quote")},
                                      {"source": "interaction table", "grade": ba["grade"]}]
                else:
                    row["base_alert"] = binfo
                    row["grade_source"] = "V6 data"
            else:
                row["grade_source"] = "V6 data"
            final.append(row)
            if len(final) >= EXPOSURE_MAX:
                break
        final.sort(key=lambda r: (RANK.get(r["grade"], 9), r["drugs"]))
        return final

    # ------------------------------------------------------------------ patient
    def patient(self, cur, p, cur_all=None):
        cur_all = cur if cur_all is None else cur_all
        out = {"renal": self.renal(cur_all, p), "hepatic": self.hepatic(cur_all, p), "older_adult": self.beers(cur, p),
               "anticholinergic": self.acb(cur, p), "qt": self.qt(cur, p), "pregnancy": self.pregnancy(cur_all, p),
               "breastfeeding": self.breastfeeding(cur_all, p)}
        return out

    # ---- conditions written in a row: indication, formulation, route. A row that carries one applies only when the request
    # shows it is met; when the request cannot decide it the item is review with needs naming the condition, never a grade.
    ER_YES = re.compile(r"extended|\bmr\b|\bcd\b|\ber\b|\bxr\b|\bxl\b|\bsr\b|\bcr\b|\bla\b|prolonged|modified|retard|depot|controlled[- ]release|slow[- ]release|sustained|\bcontin", re.I)
    ER_NO = re.compile(r"immediate|\bir\b|instant|fast[- ]release|short[- ]acting|\bsolution\b|\binjection\b|\bsyrup\b|\bdrops\b", re.I)
    PATCH_YES = re.compile(r"transdermal|patch|\bsystem\b|durogesic|matrifen|\bplaster", re.I)
    PATCH_NO = re.compile(r"inject|intraven|\biv\b|\bim\b|intramusc|subcut|\bsc\b|infusion|parenteral|\boral\b|tablet|lozenge|sublingual|buccal|nasal|spray|lollipop|actiq|ampoule|vial", re.I)
    PARENT = re.compile(r"inject|intraven|\biv\b|\bim\b|intramusc|subcut|\bsc\b|infusion|parenteral|ampoule|vial|\bpen\b|prefilled", re.I)

    def _cond1(self, c, m, p):
        """-> ok | no | unknown for one condition of a row."""
        k, txt = c["k"], m.get("text") or ""
        if k == "formulation_er":
            if m.get("release") == "extended" or self.ER_YES.search(txt):
                return "ok"
            if m.get("release") == "immediate" or self.ER_NO.search(txt) or self.PARENT.search(txt):
                return "no"
            return "unknown"
        if k == "formulation_patch":
            if self.PATCH_YES.search(txt):
                return "ok"
            if self.PATCH_NO.search(txt):
                return "no"
            return "unknown"
        if k == "route_oral":
            if self.PARENT.search(txt):
                return "no"
            # the criterion is for oral use: the request must show an oral form or route
            return "ok" if re.search(r"\boral(ly)?\b|\bpo\b|by mouth|\btabs?\b|tablets?|\bcaps?\b|capsules?|syrup|suspension|elixir|lozenge|\bsr\b|\ber\b|\bxr\b|\bsolution\b|\bdrops\b", txt, re.I) else "unknown"
        if k == "not_with_aspirin":
            return "no" if ("aspirin" in (m.get("line_names") or []) or m.get("release") == "extended" or self.ER_YES.search(txt)) else "ok"
        if k == "indication":
            if c.get("ind"):
                st = condx.icd_state((self.d.get("condx") or {}).get("icd"), c["ind"], p.get("dx_codes"))   # the agreed code table first
                if st == "met" and c["ind"] == "IND:sglt2_glycemic" and min([p[k_] for k_ in ("egfr", "crcl") if k_ in p] or [999]) < 60:
                    return "unknown"   # a kidney function under 60 is itself chronic kidney disease: the code E11 cannot show a glycaemic-only use
                if st == "met":
                    return "ok"
                if st == "not_met":
                    return "no"
                if condx.icd_both((self.d.get("condx") or {}).get("icd"), c["ind"], p.get("dx_codes")):
                    return "unknown"   # codes that point both ways decide nothing, and no word-reading overrides them
            yes, no = re.compile(c["yes"], re.I), re.compile(c["no"], re.I)
            if yes.search(txt):
                return "ok"
            if no.search(txt):
                return "no"
            dx = p.get("dx_text") or ""
            if p.get("diagnoses") is not None:
                has_yes, has_no = bool(yes.search(dx)), bool(no.search(dx))
                if has_no and not has_yes:
                    return "no"
                if has_yes and not has_no:
                    return "ok"
            return "unknown"
        return "unknown"

    # an exception that needs both conditions (I139: metoclopramide is accepted for gastroparesis AND a course of 12 weeks or less)
    EXCEPT_BOTH = {"IND:metoclopramide": "DUR:metoclopramide_12w"}

    def condx_member(self, x, med, p):
        """the condition tables decide what a Beers member's qualifiers ask for. -> (member with the decided qualifiers removed,
        True when a condition is shown not met, so the criterion does not apply). Anything undecided stays a qualifier (review, needs)."""
        cx = self.d.get("condx") or {}
        quals = list(x.get("qualifiers") or [])
        if not quals:
            return x, False
        decs = list(x.get("deciders") or [])
        as_of = p.get("as_of")
        for d in decs:
            if d in self.EXCEPT_BOTH and self.EXCEPT_BOTH[d] in decs:
                # the criterion does not apply only when the exception holds in full: gastroparesis shown AND the course shown at 12 weeks or less.
                # A course over the limit applies the criterion whatever the diagnosis; anything else stays review with its needs.
                g = condx.icd_state(cx.get("icd"), d, p.get("dx_codes")) == "not_met" or "gastroparesis" in (p.get("dx_text") or "")
                # diagnoses were sent (not an empty list) and none of them, not even a hedged one, is gastroparesis: the exception is not shown, so the criterion applies
                g_absent = (not g) and bool(p.get("diagnoses")) and "gastroparesis" not in (p.get("dx_unc") or "") and not any(
                    str(c_).upper().startswith("K31.8") for c_ in p.get("dx_codes") or [])
                du = condx.duration_state((cx.get("dur") or {}).get(self.EXCEPT_BOTH[d]), med, as_of)
                if g and du == "not_met":
                    return x, True
                if du == "met" or g_absent:
                    quals = [q for q in quals if q != "duration of use" and not q.startswith(("indication", "diagnosis"))]
                decs = [e for e in decs if e not in (d, self.EXCEPT_BOTH[d])]
        for d in decs:
            st, drop_q = None, None
            if d.startswith("IND:"):
                st = condx.icd_state(cx.get("icd"), d, p.get("dx_codes"))
                drop_q = lambda q: q.startswith(("indication", "diagnosis"))
            elif d.startswith("DUR:"):
                st = condx.duration_state((cx.get("dur") or {}).get(d), med, as_of)
                drop_q = lambda q: q == "duration of use"
            if st == "not_met":
                return x, True
            if st == "met":
                quals = [q for q in quals if not drop_q(q)]
        if any(q.startswith("formulation (the criterion is for immediate-release") for q in quals):
            if med.get("release") == "extended":
                return x, True
            if med.get("release") == "immediate":
                quals = [q for q in quals if not q.startswith("formulation (the criterion is for immediate-release")]
        return (x if quals == list(x.get("qualifiers") or []) else dict(x, qualifiers=quals)), False

    def cond_state(self, r, m, p):
        """-> (state, needs): no when any condition is shown not to be met; unknown (needs named) when one cannot be decided; else ok."""
        st, need = "ok", []
        for c in r.get("conds") or []:
            x = self._cond1(c, m, p)
            if x == "no":
                return "no", []
            if x == "unknown":
                st = "unknown"
                need.append(c["need"])
        return st, need

    def split_conds(self, rows, m, p):
        """rows -> (rows whose conditions are met, [(row, needs)] rows whose condition cannot be decided from the request); rows whose
        condition is shown not met are dropped."""
        ok, unk = [], []
        for r in rows:
            st, need = self.cond_state(r, m, p)
            if st == "ok":
                ok.append(r)
            elif st == "unknown":
                unk.append((r, need))
        return ok, unk

    @staticmethod
    def cond_item(section, m, r, need, what):
        return item(section, [m["name"]], None, "review: the label sentence applies only under a condition the request does not show",
                    "%s: %s. The sentence applies only to %s; the request does not show it, so nothing is graded." % (m["name"], what, "; ".join(need)),
                    r, needs=need)

    @staticmethod
    def fit(row, m):
        """does this row's route (written into the pack) cover the route of the line? Systemic rows cover systemic
        lines only; a row that names a local route covers that route only."""
        rt = row.get("route") or ("systemic",)
        return ("systemic" in rt) if m.get("lk") is None else (m["lk"] in rt)

    def route_review(self, out, unk):
        """an item that rests on a medicine whose route field is not on the systemic allow-list is never graded: it becomes
        "review: check route <value>" and keeps its row, quote and source."""
        if not unk:
            return
        keys = self._key_set()
        names = {}
        for n_, v_ in unk.items():
            mo = salts.moiety(n_, keys)
            names[n_] = v_
            if mo:
                names[mo[0]] = v_
        lists = [out["exposure"], out["stacks"], out["pgx"]["items"], out["timing"]["items"]]
        for v in out["patient"].values():
            lists.append(v if isinstance(v, list) else v.setdefault("items", []))
        for lst in lists:
            for it in lst:
                hit = [(d_, names[d_]) for d_ in it.get("drugs", ()) if d_ in names]
                if not hit or it.get("route_review"):
                    continue
                val = hit[0][1]
                it["route_review"] = True
                it["grade_before_route_review"] = it.get("grade")
                it["grade"] = None
                it["action"] = "review: check route %s" % (val or "(not readable)")
                it["why"] = ("The route '%s' of %s is not a route this layer knows as systemic, so this item is shown for review and not graded. " % (val, hit[0][0])) + (it.get("why") or "")
                it["needs"] = sorted(set(it.get("needs") or []) | {"the route of %s (oral, IV, IM, SC, ...)" % hit[0][0]})

    def route_guard(self, out, cur_all):
        """Answer-time backstop for the route rule: an item whose row carries a route list that does not cover a local line it names is
        removed (the sections apply the rule first)."""
        kinds = {}
        for m in cur_all:
            kinds.setdefault(m["name"], set()).add(m.get("lk"))
        def bad(it):
            rt = it.get("row_route")
            if rt is None:
                return False
            for d_ in it["drugs"]:
                ks = kinds.get(d_)
                if ks and all((("systemic" not in rt) if k is None else (k not in rt)) for k in ks):
                    return True
            return False
        n = 0
        def clean(lst):
            nonlocal n
            keep = [x for x in lst if not bad(x)]
            n += len(lst) - len(keep)
            lst[:] = keep
        clean(out["exposure"]); clean(out["stacks"]); clean(out["pgx"]["items"]); clean(out["timing"]["items"])
        for v in out["patient"].values():
            clean(v if isinstance(v, list) else v.setdefault("items", []))
        self.n_route_dropped = n

    RENAL_GRADE = {"contraindicated": "contraindicated", "avoid": "major", "reduce_dose": "moderate", "monitor": "minor"}
    RENAL_TEXT = {"contraindicated": "Do not use at this kidney function (the label says contraindicated).",
                  "avoid": "Avoid at this kidney function (label).", "reduce_dose": "Reduce the dose as the label instructs.",
                  "monitor": "Monitor as the label instructs."}

    @staticmethod
    def _start_state(m):
        """True: a new start (planned, or the start date is today or later); False: a continuing course; None: not shown."""
        if m.get("planned"):
            return True
        sd = m.get("start_date")
        if sd is not None:
            return sd >= m["as_of"]
        if m.get("status") in ("current", "active", "ongoing", "continuing", "taking"):
            return False
        return None

    def renal(self, cur, p):
        out = []
        for m in cur:
            rows = [r for r in self.d["renal"].get(m["name"], []) if r["act"] in self.RENAL_GRADE and self.fit(r, m)]
            # a row that says the label gives no dosing recommendation below a threshold: a review item quoting it, never a grade and never silence
            nr = [r for r in self.d["renal"].get(m["name"], []) if r["act"] == "no_recommendation" and self.fit(r, m)]
            nr_hit = None
            for r in nr:
                val = p.get(r["metric"], p.get("crcl" if r["metric"] == "egfr" else "egfr"))
                if val is not None and (r["lo"] is not None or r["hi"] is not None) and _op_ok(val, r["lo"], r["lo_op"], r["hi"], r["hi_op"]):
                    if nr_hit is None or r["quote"] < nr_hit[0]["quote"]:
                        nr_hit = (r, val)
            if nr_hit:
                r, val = nr_hit
                out.append(item("renal", [m["name"]], None, "review: the label gives no dosing recommendation at this kidney function",
                                "%s: the label has no dosing recommendation at this kidney function (%s %g); read its wording and decide by hand, "
                                "nothing is graded." % (m["name"], r["measure"], round(val, 1)), r, needs=["prescriber decision: the label gives no recommendation"],
                                value_used=round(val, 1), metric=r["metric"]))
            rows, unkc = self.split_conds(rows, m, p)
            for r, cneed in unkc:
                if r["lo"] is None and r["hi"] is None:
                    continue
                val = p.get(r["metric"], p.get("crcl" if r["metric"] == "egfr" else "egfr"))
                if val is not None and _op_ok(val, r["lo"], r["lo_op"], r["hi"], r["hi_op"]):
                    out.append(self.cond_item("renal", m, r, cneed, "kidney-function rule of the label (%s %g)" % (r["measure"], round(val, 1))))
            if not rows:
                continue
            hit, need, evaluable = None, set(), 0
            for r in rows:
                if r["lo"] is None and r["hi"] is None:
                    continue
                evaluable += 1
                metric = r["metric"]
                val = p.get(metric)
                if val is None:
                    val, metric = (p.get("crcl"), "crcl") if metric == "egfr" and p.get("crcl") is not None else (
                        (p.get("egfr"), "egfr") if metric == "crcl" and p.get("egfr") is not None else (None, metric))
                if val is None:
                    need.add("eGFR" if r["metric"] == "egfr" else "CrCl")
                    continue
                if _op_ok(val, r["lo"], r["lo_op"], r["hi"], r["hi_op"]):
                    g0 = self.RENAL_GRADE[r["act"]]
                    g1, capped = crit_gate(g0, r)
                    key = (RANK[g0], RANK.get(g1, 9), 0 if metric == r["metric"] else 1, r["quote"])
                    if hit is None or key < hit[0]:
                        hit = (key, r, val, metric, g1, capped)
            if hit:
                _, r, val, metric, g, capped = hit
                needs = []
                act = r["act"] + (": " + r["detail"] if r["detail"] else "")
                why = "%s: %s (%s %g)" % (m["name"], self.RENAL_TEXT[r["act"]], "eGFR" if metric == "egfr" else "CrCl", round(val, 1))
                if metric != r["metric"]:
                    why += "; the label gives its cut-off as %s, %s was used instead" % (r["measure"], "eGFR" if metric == "egfr" else "CrCl")
                if r.get("start_dependent"):
                    ns = self._start_state(dict(m, as_of=p["as_of"]))
                    if ns is None:
                        g = _g_cap(g, "moderate")
                        needs.append("whether this is a new start of %s" % m["name"])
                        why += "; the label advises against starting it at this kidney function, and the request does not show whether this is a new start"
                    elif ns is False:
                        g = "minor"
                        act = "review benefit and risk of continuing (the label advises against starting it at this kidney function)"
                        why += "; this is a continuing course, so the label's statement about starting does not apply as written"
                if r.get("indication"):
                    needs.append(r["indication"])
                    g = _g_cap(g, "moderate")
                if capped:
                    act = "review: " + act
                    why = _unch(why)
                out.append(item("renal", [m["name"]], g, act, why + ".", r, needs=needs, value_used=round(val, 1), metric=metric,
                                value_basis=p.get("egfr_basis" if metric == "egfr" else "crcl_basis")))
            elif need and evaluable and not ("egfr" in p or "crcl" in p):
                r = rows[0]
                nd = ["eGFR or CrCl"] + sorted(need) + [dosing.WORDS.get(x, x) for x in dosing.missing_fields("eGFR", p)]
                out.append(item("renal", [m["name"]], None, "needs eGFR",
                                "%s has a kidney-function rule in its label; the patient's kidney function was not given." %
                                m["name"], r, needs=sorted(set(nd))))
        return out

    HEP_GRADE = RENAL_GRADE

    HEP_GENERAL = re.compile(r"chronic liver disease|cirrhosis|active liver disease|hepatic (?:impairment|insufficiency|disease|failure)|liver (?:impairment|disease|failure)", re.I)
    HEP_MILD = re.compile(r"\bmild\b|child[\s\-]*pugh\s*(?:class\s*)?a\b|class a\b", re.I)

    def _hep_general(self, r):
        """C4: an agreed row that names liver disease or cirrhosis in general, with no Child-Pugh class written (the pack leaves classes empty)."""
        q = r.get("quote") or ""
        return r.get("cv") == "agreed" and bool(self.HEP_GENERAL.search(q)) and not self.HEP_MILD.search(q)

    def _hep_classes(self, r):
        """A general agreed liver-disease row applies from Child-Pugh B upward (class A is mild; the row names no class), so it is read as B and C."""
        if r["classes"]:
            return r
        return dict(r, classes="BC", class_basis="general liver-disease wording (no class written)")

    def hepatic(self, cur, p):
        out = []
        cls = p.get("child_pugh_class")
        cls = cls.strip().upper()[-1:] if isinstance(cls, str) else None
        for m in cur:
            rows = [self._hep_classes(r) for r in self.d["hepatic"].get(m["name"], [])
                    if r["act"] in self.HEP_GRADE and (r["classes"] or self._hep_general(r)) and self.fit(r, m)]
            rows, unkc = self.split_conds(rows, m, p)
            if cls is not None:
                for r, cneed in unkc:
                    if cls in r["classes"]:
                        out.append(self.cond_item("hepatic", m, r, cneed, "liver-impairment rule of the label (Child-Pugh %s)" % cls))
            if not rows:
                continue
            if cls is None:
                nd = ["Child-Pugh class"]
                if any(k in p for k in ("bilirubin_mg_dl", "albumin_g_dl", "inr")):
                    nd.append("ascites and encephalopathy grade (bilirubin, albumin and INR alone do not give the class)")
                out.append(item("hepatic", [m["name"]], None, "needs Child-Pugh class",
                                "%s has a liver-impairment rule in its label; the Child-Pugh class was not given." %
                                m["name"], rows[0], needs=nd))
                continue
            fit = [r for r in rows if cls in r["classes"]]
            if not fit:
                continue
            r = sorted(fit, key=lambda x: (RANK.get(crit_gate(self.HEP_GRADE[x["act"]], x)[0], 9), RANK[self.HEP_GRADE[x["act"]]],
                                           0 if x["class_basis"] == "stated" else 1, x["quote"]))[0]
            g, capped = crit_gate(self.HEP_GRADE[r["act"]], r)
            act = r["act"] + (": " + r["detail"] if r["detail"] else "")
            why = "%s: the label gives an instruction for liver impairment (Child-Pugh %s given)" % (m["name"], cls)
            if r["class_basis"] != "stated":
                why += "; the label words it as '%s' and that was read as Child-Pugh %s" % (r["severity"], r["classes"])
            if capped:
                act, why = "review: " + act, _unch(why)
            out.append(item("hepatic", [m["name"]], g, act, why.rstrip(".") + ".", r, needs=(), child_pugh_class=cls, class_basis=r["class_basis"]))
        return out

    SIDE = {"strong": "major", "weak": "moderate"}

    @staticmethod
    def _merged(cur):
        """One medicine record per molecule for the condition tables: the same molecule on two lines takes the longest duration, an open-ended
        one over any other, the earliest start, and counts as scheduled when any line is."""
        by = {}
        for m in cur:
            by.setdefault(m["name"], []).append(m)
        res = {}
        for n_, ms in by.items():
            if len(ms) == 1:
                res[n_] = ms[0]
                continue
            days = [x["duration_days"] for x in ms if x.get("duration_days") is not None]
            starts = [x["start_date"] for x in ms if x.get("start_date") is not None]
            res[n_] = dict(ms[0], duration_days=max(days) if days else None, duration_open=any(x.get("duration_open") for x in ms),
                           duration_prn=all(x.get("duration_prn") for x in ms), start_date=min(starts) if starts else None,
                           planned=all(x.get("planned") for x in ms), local=all(x.get("local") for x in ms))
        return res

    def beers(self, cur, p):
        out = []
        age = p.get("age_years")
        names = {m["name"] for m in cur}
        rows = self.d["beers"]
        involved = sorted({x["mol"] for r in rows for x in r["members"] if x["mol"] in names})
        if age is None:
            if involved:
                # the item carries the quote and source of the Beers row of the first medicine it names
                row0 = next((r for r in rows if any(x["mol"] == involved[0] for x in r["members"]) and r.get("quote") and r.get("source_url")), None) or \
                    next((r for r in rows if any(x["mol"] in involved for x in r["members"]) and r.get("quote")), {})
                out.append(item("older_adult", involved[:8], None, "needs age",
                                "These medicines appear in the AGS Beers criteria for adults aged 65 and over; the age "
                                "was not given.", row0, needs=["age"]))
            return out
        if age < 65:
            return out
        seen = set()
        pend, pend_unread = {}, set()
        curd = self._merged(cur)
        for r in rows:
            if age < r["min_age"]:
                continue
            tab = r["table"]
            present = [x for x in r["members"] if x["mol"] in names]
            if not present:
                continue
            # a member whose own row is held is never counted and never grades; it is shown as review
            held_m = sorted({x["mol"] for x in present if x.get("cv") == "held"})
            mem = [x for x in present if x.get("cv") != "held" or tab == "3_drug_disease"]
            # a condition written in the member's row (route, indication, formulation) gates it
            cneed, mem2 = [], []
            for x in mem:
                st_, nd_ = self.cond_state(x, curd[x["mol"]], p)
                if st_ == "no":
                    continue
                x, drop = self.condx_member(x, curd[x["mol"]], p)
                if drop:
                    continue
                if st_ == "unknown":
                    cneed += nd_
                mem2.append(x)
            mem = mem2
            if held_m and tab != "3_drug_disease" and (tab == "2_pim_independent" or mem or len(present) > len(held_m)):
                hk = ("held", tuple(held_m), r["group"])
                if hk not in seen:
                    seen.add(hk)
                    hx = item("older_adult", sorted({x["mol"] for x in present}), "minor", "review",
                              "AGS Beers criteria (age %g) name %s, but the independent check did not confirm that row, so it is not counted and not graded." % (
                                  age, " and ".join(held_m)), dict(r, cv="held"), needs=(), beers_table=tab, held_members=held_m)
                    hx["rows_used"] = [{"row": x["rid"], "verdict": x.get("cv")} for x in present if x["mol"] in held_m]
                    out.append(hx)
            if not mem:
                continue
            need, hits = list(cneed), []
            if r["sex"]:
                if "sex" not in p:
                    need.append("sex")
                elif p["sex"] != r["sex"]:
                    continue
            if tab == "5_drug_drug":
                rule = r["rule"]
                if "one object and one interacting" in rule:
                    o = sorted({x["mol"] for x in mem if x["role"] in ("object", "either")})
                    i = sorted({x["mol"] for x in mem if x["role"] in ("interacting", "either")})
                    pair = [(a, b) for a in o for b in i if a != b]
                    if not pair:
                        continue
                    hits = sorted(set(pair[0]))
                elif ">=3" in rule:
                    hits = sorted({x["mol"] for x in mem})
                    if len(hits) < 3:
                        continue
                else:
                    hits = sorted({x["mol"] for x in mem})
                    if len(hits) < 2:
                        continue
                    if "chronic kidney disease" in rule:
                        v = p.get("egfr", p.get("crcl"))
                        if v is None:
                            need.append("eGFR or CrCl")
                        elif v >= 60:
                            continue
            else:
                hits = sorted({x["mol"] for x in mem})
                if tab == "3_drug_disease":
                    if p.get("diagnoses") is None:
                        # diagnoses not given (or empty, which is the same): one pending item per set of medicines, naming the conditions the criteria list
                        pend.setdefault(tuple(hits), []).append((r, (r["condition"] or "").strip()))
                        continue
                    t3 = condx.t3_state(r["condition"], p["diagnoses"])
                    if t3 == "not_met":
                        continue
                    if t3 == "unknown":
                        # a hedged mention, or a code of a condition this table does not map, is unknown and never "absent"
                        pend.setdefault(tuple(hits), []).append((r, (r["condition"] or "").strip()))
                        pend_unread.add(tuple(hits))
                        continue
            # a criterion that excludes a route or a regimen does not apply when the request shows it
            mem = [x for x in mem if not ("no_local" in x.get("flags", []) and curd[x["mol"]].get("local")) and
                   not ("basal_insulin" in x.get("flags", []) and any(n in names for n in BASAL_INSULINS))]
            if not mem:
                continue
            top = sorted(mem, key=lambda x: (0 if x["rec"].lower().startswith("avoid") else 1, x["rec"]))[0]
            rec = top["rec"]
            avoid = rec.lower().startswith("avoid")
            grade = ("major" if top["strength"].lower().startswith("strong") else "moderate") if avoid else "minor"
            # criteria that depend on duration, dose or indication, or on a kidney-function cut-off, cannot be applied without that input
            hard = list(need)
            if tab != "3_drug_disease":
                hits = sorted({x["mol"] for x in mem}) if (tab != "5_drug_drug" or ">=3" not in r["rule"] and "one object" not in r["rule"]) else hits
                if tab == "5_drug_drug" and ">=3" in r["rule"] and len({x["mol"] for x in mem}) < 3:
                    continue
            quals = sorted({q for x in mem for q in x.get("qualifiers", [])})
            rl = next((x["renal_lt"] for x in mem if x.get("renal_lt")), None)
            if rl:
                val = p.get(rl[0], p.get("egfr" if rl[0] == "crcl" else "crcl"))
                if val is None:
                    need.append("eGFR or CrCl")
                elif val >= rl[1]:
                    continue
            if quals:
                # a condition (duration, dose, indication, formulation, route) that the request cannot decide is review with needs, never the grade
                need += quals
                hard += quals
                cneed = list(cneed) + quals
            capped = False
            if avoid and not (all(x.get("cv") == "agreed" for x in mem) and r.get("cv") in (None, "agreed")):
                grade, capped = "minor", True
            # C4: a molecule that the Beers row does not name (it was added as a class member by pharmacology, e.g. thiocolchicoside under the
            # skeletal muscle relaxants) is not "agreed" Beers criteria: shown for review, never graded as the Beers row
            # a molecule keeps the row's grade when the row names its class as a class (benzodiazepines, first-generation antihistamines,
            # skeletal muscle relaxants...). It is demoted only when the row names no class (specific molecules only) and this molecule is not one
            # of them, or when the molecule is one of the agreed exceptions (thiocolchicoside: not the muscle relaxants of the row).
            if avoid and tab == "2_pim_independent" and not capped and mem and all(
                    x.get("basis") == "class member (pharmacology)" and x["mol"].lower() not in ((r.get("item") or "") + " " + (r.get("quote") or "")).lower()
                    and (not (r.get("class_in_source") or "").strip() or x["mol"] in BEERS_CLASS_EXCEPT)
                    for x in mem):
                grade, capped = "minor", True
                need.append("reader verdict: the molecule is not named in the Beers row")
            key = (tuple(hits), tab, r["group"] if tab != "2_pim_independent" else rec[:20])
            if key in seen:
                continue
            seen.add(key)
            act = "avoid" if avoid else "use with caution" if "caution" in rec.lower() else "review"
            if cneed:
                act = (act if act.startswith("review") else "review: " + act) + " (only if the condition named in needs is met)"
            why = "AGS Beers criteria (age %g): %s." % (age, _cut(rec, 140))
            if quals:
                why += " The criterion depends on %s, which the request does not show." % " and ".join(quals)
            if capped:
                act, why = (act if act.startswith("review") else "review: " + act), _unch(why)
            bx = item("older_adult", hits, grade if not hard else None, act, why, dict(r, cv=("agreed" if (avoid and not capped) else
                                                                                                   (top.get("cv") if avoid else r.get("cv")))),
                      needs=sorted(set(need)), beers_table=tab, quality_of_evidence=top["quality"],
                      strength_of_recommendation=top["strength"], recommendation=rec,
                      class_member=top.get("basis") != "named in quote")
            ru = [{"row": x["rid"], "verdict": x.get("cv")} for x in mem] + [{"row": r.get("rid"), "verdict": r.get("cv")}]
            bx["rows_used"] = ru
            if avoid and any(u["verdict"] not in ("agreed", None) for u in ru):
                bx["independent_check"] = "unverified"
            out.append(bx)
        for hits, lst in sorted(pend.items()):
            conds = []
            for _, c in lst:
                if c and c not in conds:
                    conds.append(c)
            unread = tuple(hits) in pend_unread
            out.append(item("older_adult", list(hits), None, "needs diagnoses",
                            "AGS Beers criteria list conditions in which %s %s to be avoided or used with caution%s; %s." % (
                                " and ".join(hits), "is" if len(hits) == 1 else "are", " (" + _cut("; ".join(conds), 160) + ")" if conds else "",
                                "the diagnoses sent do not settle whether the patient has one of them (a hedged mention, or a code this layer cannot map to the condition)"
                                if unread else "no diagnoses were given"),
                            lst[0][0], needs=["diagnoses"], beers_table="3_drug_disease", conditions=conds[:12]))
        out.sort(key=lambda x: (RANK.get(x["grade"], 9), x["drugs"]))
        return out[:40]

    def acb(self, cur, p):
        rows, seen_a = [], set()
        for m in cur:  # each molecule is counted once, however many lines carry it
            if m["name"] in self.d["acb"] and m["name"] not in seen_a:
                seen_a.add(m["name"])
                rows.append((m["name"], self.d["acb"][m["name"]]))
        total = sum(r["score"] for _, r in rows)
        d = {"total": total, "members": [{"drug": n, "score": r["score"]} for n, r in rows], "items": []}
        if total >= 3:
            top = max(rows, key=lambda x: x[1]["score"])[1]
            age = p.get("age_years")
            older = age is not None and age >= 65
            d["items"].append(item("anticholinergic", [n for n, _ in rows], "moderate" if older else "minor", "review",
                                   "Anticholinergic Cognitive Burden total is %d (3 or more is the usual flag for clinical "
                                   "relevance)%s." % (total, "" if older else "; graded minor because the patient is under 65 or the age was not given"),
                                   top, needs=() if age is not None else ("age",), total=total,
                                   scores={n: r["score"] for n, r in rows}))
        return d

    def qt(self, cur, p):
        qd = self.d["qt"]
        mem, seen_q = [], set()
        for m in cur:
            if m["name"] in qd and m["name"] not in seen_q:  # the same medicine on two lines counts once
                seen_q.add(m["name"])
                mem.append((m["name"], qd[m["name"]]))
        items = []
        known = [n for n, r in mem if r["risk_class"] in ("known_risk_label", "possible_risk_label")]
        if not mem:
            return {"drugs": [], "tisdale": None, "items": []}
        needs = []
        if "qtc_ms" not in p:
            needs.append("QTc")
        if "potassium" not in p:
            needs.append("potassium")
        if "magnesium_mmol_l" not in p:
            needs.append("magnesium")
        top = sorted(mem, key=lambda x: ({"known_risk_label": 0, "possible_risk_label": 1}.get(x[1]["risk_class"], 2), x[0]))[0]
        tis = self.tisdale(known, p, cur)
        grade = None
        if len(known) >= 2:
            grade = "moderate"
        elif known and tis["score_min"] is not None and tis["band"] in ("moderate", "high"):
            grade = "moderate"
        elif known:
            grade = "minor"
        if known and tis["band"] in ("moderate", "high"):
            grade = "moderate"          # never from a held row alone (/166: held rows are review at most minor)
        elif not known:
            grade = None
        why = "%d medicine(s) with QT wording in the label (%s)." % (len(mem), ", ".join(n for n, _ in mem))
        held = [n for n, r in mem if r["risk_class"] == "review_only"]
        if held:
            why += " %s: the QT statement was not confirmed by an independent check, so it is shown for review and not counted." % ", ".join(held)
        if tis["score_min"] is not None:
            why += " Tisdale score %s%d (%s band)." % ("at least " if tis["needs"] else "", tis["score_min"], tis["band"])
        items.append(item("qt", [n for n, _ in mem], grade, "monitor ECG, potassium and magnesium" if grade else "review",
                           why, top[1], needs=needs, tisdale=tis, label_classes={n: r["risk_class"] for n, r in mem}))
        return {"drugs": [{"drug": n, "label_class": r["risk_class"]} for n, r in mem], "tisdale": tis, "items": items}

    def tisdale(self, known, p, cur):
        sc = self.d["qt_score"]
        if not sc:
            return {"score_min": None, "band": None, "needs": ["score table"], "points": {}}
        pts, needs = {}, []

        def add(key, cond, need=None):
            if cond is True and key in sc:
                pts[key] = sc[key]["points"]
            elif cond is None and need:
                needs.append(need)
        a = p.get("age_years")
        add("age_ge_68", None if a is None else a >= 68, "age")
        add("female", None if "sex" not in p else p["sex"] == "female", "sex")
        names = {m["name"] for m in cur}
        add("loop_diuretic", any(n in names for n in LOOP_DIURETICS))
        k = p.get("potassium")
        add("k_le_3_5", None if k is None else k <= 3.5, "potassium")
        q = p.get("qtc_ms")
        add("qtc_ge_450", None if q is None else q >= 450, "QTc")
        dx = p.get("dx_text") or ""
        codes = p.get("dx_codes") or []
        if p.get("diagnoses") is None:
            needs.append("diagnoses (acute MI, sepsis, heart failure)")
        else:
            add("acute_mi", bool(re.search(r"myocardial infarction|\bstemi\b|\bnstemi\b", dx)) or any(c.startswith("I21") for c in codes))
            add("sepsis", bool(re.search(r"sepsis|septic", dx)) or any(c[:3] in ("A40", "A41") for c in codes))
            add("heart_failure", bool(re.search(r"heart failure|cardiac failure", dx)) or any(c.startswith("I50") for c in codes))
            # "exact" only when every input was read: an unreadable entry, or a hedged mention of one of the three conditions, is a need
            if p.get("dx_unread") or re.search(r"myocardial infarction|\bstemi\b|\bnstemi\b|sepsis|septic|heart failure|cardiac failure", p.get("dx_unc") or ""):
                needs.append("diagnoses (an entry could not be read or is hedged: acute MI, sepsis, heart failure)")
        if known:
            add("qt_drug_1", True)
            add("qt_drugs_ge_2", len(known) >= 2)
        total = sum(pts.values())
        band = "high" if total >= 11 else "moderate" if total >= 7 else "low"
        ref = sc.get(next(iter(sc)))
        return {"score_min": total, "exact": not needs, "band": band, "points": pts, "needs": sorted(set(needs)),
                "note": "Monitoring score; validated in a cardiac intensive care population only; grade capped at moderate.",
                "source_url": ref["source_url"] if ref else None, "evidence_level": "clinical_study",
                "bands_quote": (self.d["qt_score_bands"].get("bands") or {}).get("quote")}

    PREG_GRADE = {"contraindicated": "contraindicated", "avoid": "major", "caution": "moderate", "no-known-risk": None,
                  "unclassified": None}
    PREG_ACTION = {"contraindicated": "do not use in pregnancy (label)", "avoid": "avoid in pregnancy (label)",
                   "caution": "review the pregnancy section of the label", "no-known-risk": "the label states no known risk (data limited)",
                   "unclassified": "read the label pregnancy wording"}

    def pregnancy(self, cur, p):
        out = []
        pregnant = p.get("pregnant")
        fem = p.get("sex") == "female"
        age = p.get("age_years")
        fertile = fem and (age is None or 12 <= age <= 55)
        sex_missing = p.get("sex") is None and age is not None and 12 <= age <= 55
        tri = p.get("trimester")
        order = ("contraindicated", "avoid", "caution", "no-known-risk", "unclassified")
        for m in cur:
            rows = [r for r in self.d["pregnancy"].get(m["name"], []) if self.fit(r, m)]
            rows, unkc = self.split_conds(rows, m, p)
            if pregnant is True:
                for r, cneed in unkc:
                    if r["pclass"] in ("contraindicated", "avoid"):
                        out.append(self.cond_item("pregnancy", m, r, cneed, "label pregnancy wording (%s)" % r["pclass"]))
            if pregnant is None and (fertile or sex_missing) and not [1 for o in out if o["drugs"] == [m["name"]]]:
                bar = [r for r, _ in unkc if r["pclass"] in ("contraindicated", "avoid")]
                if bar:
                    out.append(item("pregnancy", [m["name"]], None, "needs sex and pregnancy status" if sex_missing else "needs pregnancy status",
                                    "%s has label wording that bars or advises against use in pregnancy (under a condition the request does not show); %s was not "
                                    "given." % (m["name"], "sex and pregnancy status" if sex_missing else "pregnancy status"), bar[0],
                                    needs=["pregnancy (trimester)"] + (["sex"] if sex_missing else [])))
            if not rows:
                continue
            graded = []
            for x in rows:
                g0 = self.PREG_GRADE[x["pclass"]]
                if x["pclass"] == "caution" and (x.get("harm_basis") or "").strip().lower() in ("animal data", "mechanism"):
                    g0 = "minor"  # animal-only or mechanism-only wording is information, not a moderate pregnancy alert
                g1, capped = crit_gate(g0, x)
                graded.append((RANK.get(g1, 9), order.index(x["pclass"]), 0 if x["rid"].startswith("teratogen_new") else 1, x["quote"],
                               x, g1, capped))
            graded.sort(key=lambda t: t[:4])
            _, _, _, _, r, g, capped = graded[0]
            if pregnant is True:
                a = self.PREG_ACTION[r["pclass"]]
                need = []
                sc = r.get("scope_trimesters") or ""
                why = "%s: label pregnancy wording (%s)" % (m["name"], r["pclass"].replace("-", " "))
                if r["scope"] and r["pclass"] in ("contraindicated", "avoid", "caution"):
                    why += "; the label ties it to: %s" % r["scope"]
                    if sc:
                        if p.get("tri_conflict"):
                            g, a, capped = None, "review: confirm pregnancy status (the trimester and the weeks sent disagree; the label concern is limited to: " + r["scope"] + ")", False
                            need.append("confirm pregnancy status")
                        elif tri is None:
                            need.append("pregnancy trimester")
                        elif str(tri) not in sc:
                            g, a, capped = None, "the label concern is limited to: " + r["scope"], False
                elif "trimester" not in p and r["pclass"] in ("contraindicated", "avoid"):
                    need.append("pregnancy trimester")
                # C4: a row whose own quote limits the concern to a gestational age ("about 30 weeks onward") is not applied without the weeks
                wk = re.search(r"(?:at|from|after|beyond|starting)?\s*(?:about|approximately|around)?\s*(\d{2})\s*weeks?\s*(?:of gestation|gestation|gestational)?\s*(?:or later|onward|and (?:later|beyond)|of pregnancy)",
                               r.get("quote") or "", re.I)
                if wk and g is not None and r["pclass"] in ("contraindicated", "avoid", "caution"):
                    gw = p.get("gestational_weeks")
                    if p.get("tri_conflict"):
                        g, a, capped = None, "review: confirm pregnancy status (the trimester and the weeks sent disagree; the label concern is limited to %s weeks or later)" % wk.group(1), False
                        need.append("confirm pregnancy status")
                    elif gw is None and tri == 3:
                        gw = int(wk.group(1))  # the third trimester stands for the label's late-pregnancy limit
                    if p.get("tri_conflict"):
                        pass
                    elif gw is None or gw < int(wk.group(1)):
                        g, a, capped = None, "review: the label concern is limited to %s weeks or later; gestational age %s" % (
                            wk.group(1), "was not given" if gw is None else "is below that"), False
                        need.append("gestational age (weeks)")
                if p.get("ga_unreadable"):
                    need.append("gestational age (weeks) (the value sent could not be read)")
                if capped:
                    a, why = "review: " + a, _unch(why)
                out.append(item("pregnancy", [m["name"]], g, a, why.rstrip(".") + ".", r, needs=need, trimester=tri,
                                pregnancy_class=r["pclass"], harm_basis=r.get("harm_basis") or None))
            elif pregnant is None and (fertile or sex_missing) and r["pclass"] in ("contraindicated", "avoid") and not capped:
                out.append(item("pregnancy", [m["name"]], None, "needs sex and pregnancy status" if sex_missing else "needs pregnancy status",
                                "%s has label wording that bars or advises against use in pregnancy; %s was not "
                                "given." % (m["name"], "sex and pregnancy status" if sex_missing else "pregnancy status"), r,
                                needs=["pregnancy (trimester)"] + (["sex"] if sex_missing else [])))
        return out

    LM_GRADE = {"avoid": "major", "alternative preferred": "moderate", "use with caution": "minor", "monitor infant": "minor",
                "compatible": None, "see summary": None, "depends on dose": "moderate", "infant exposure can be high": "moderate"}

    def breastfeeding(self, cur, p):
        out = []
        bf = p.get("breastfeeding")
        fem = p.get("sex") == "female"
        for m in cur:
            rows = [r for r in self.d["lactation"].get(m["name"], []) if self.fit(r, m)]
            lm = [r for r in self.d["lactmed"].get(m["name"], []) if self.fit(r, m)]
            # a statement written for one formulation (the transdermal patch) applies only to a line that shows it
            rows, unk1 = self.split_conds(rows, m, p)
            lm, unk2 = self.split_conds(lm, m, p)
            if bf is True:
                for r_, nd_ in unk1 + unk2:
                    if (r_.get("action_stated") or r_.get("statement_class")) in ("avoid", "not_recommended"):
                        out.append(self.cond_item("breastfeeding", m, r_, nd_, "breastfeeding statement"))
                        break
            if not rows and not lm:
                continue
            strong = [r for r in rows if r["statement_class"] == "not_recommended"]
            lm_g = lambda x: crit_gate(self.LM_GRADE.get(x["action_stated"]), x)[0]
            lm_agreed_avoid = [x for x in lm if x["action_stated"] == "avoid" and x.get("cv") == "agreed"]
            if bf is True:
                lab = None
                if rows:
                    if strong:
                        r = sorted(strong, key=lambda x: (0 if x.get("cv") == "agreed" else 1, x["quote"]))[0]
                        g, capped = crit_gate("major", r)
                        lab = (g, "avoid while breastfeeding (label)" if not capped else "review: the label says not recommended",
                               r, capped)
                    else:
                        cau = [r for r in rows if r["statement_class"] == "caution"]
                        r = (cau or rows)[0]
                        lab = ("minor" if r["statement_class"] in ("in_milk", "caution") else None,
                               "decide whether to continue nursing or the drug (label)" if cau else "review the lactation section of the label",
                               r, False)
                lmx, lm_need = None, []
                if lm:
                    stated = [x for x in lm if x["action_stated"] != "see summary"] or lm
                    best = sorted(stated, key=lambda x: (RANK.get(lm_g(x), 9), x["record_id"]))[0]
                    act = best["action_stated"]
                    g, capped = crit_gate(self.LM_GRADE.get(act), best)
                    lm_need = []
                    if best.get("cond") and g is not None:
                        # an agreed statement that holds only under a condition the request does not carry
                        g, lm_need = None, [best["cond"]]
                    lmx = (g, "see the LactMed summary" if act == "see summary" else ("review: LactMed says %s only %s" % (act, best["cond"])
                                                                                       if best.get("cond") else "LactMed: " + act), best, capped)
                stated_real = lmx is not None and lmx[2]["action_stated"] != "see summary"
                # LactMed is the primary source: when it states a use, its statement sets the grade and the label is shown beside it
                pick = lmx if stated_real else (lab if lmx is None or (lab is not None and RANK.get(lab[0], 9) <= RANK.get(lmx[0], 9)) else lmx)
                g, a, r, capped = pick
                if lmx and lmx[2]["action_stated"] == "see summary" and lab is None:
                    why = "%s: LactMed has a record for this medicine; read its summary (it is not a safety statement)" % m["name"]
                elif stated_real:
                    why = "%s: LactMed (the primary source) says %s%s" % (m["name"], lmx[2]["action_stated"], (
                        "; the label's lactation wording (%s) is shown beside it" % lab[2]["statement_class"].replace("_", " ")) if lab else "")
                else:
                    why = "%s: %s%s" % (m["name"], "label lactation wording (%s)" % lab[2]["statement_class"].replace("_", " ") if lab
                                        else "LactMed summary of use",
                                        "; LactMed says %s" % lmx[2]["action_stated"] if lab and lmx else "")
                if capped:
                    why = _unch(why)
                d = item("breastfeeding", [m["name"]], g, a, why.rstrip(".") + ".", r, needs=lm_need if (lmx and pick is lmx) else ())
                if lab:
                    d["label"] = dict(src(lab[2]), grade=lab[0], statement_class=lab[2]["statement_class"])
                if lmx:
                    x = lmx[2]
                    d["lactmed"] = dict(src(x), grade=lmx[0], action=x["action_stated"], record_id=x["record_id"],
                                        last_revision=x["last_revision"], summary=x["quote"] if x["action_stated"] == "see summary" else None)
                    if x.get("read_note"):
                        d["lactmed"]["read_note"] = x["read_note"]
                    if len(lm) > 1:
                        d["lactmed"]["records"] = len(lm)
                if lab and lmx:
                    d["grade_note"] = ("The label and LactMed are both shown; LactMed, the primary source, sets the grade." if stated_real
                                       else "The label and LactMed are both shown; the more cautious sets the grade.")
                out.append(d)
            elif bf is None and fem and ([r for r in strong if r.get("cv") == "agreed"] or lm_agreed_avoid):
                r = [r for r in strong if r.get("cv") == "agreed"][0] if [r for r in strong if r.get("cv") == "agreed"] else lm_agreed_avoid[0]
                out.append(item("breastfeeding", [m["name"]], None, "needs breastfeeding status",
                                "%s has wording that advises against use while breastfeeding; breastfeeding status "
                                "was not given." % m["name"], r, needs=["breastfeeding"]))
        return out

    # ------------------------------------------------------------------ stacks
    def stacks(self, cur, p, base_alerts=()):
        """Stack items (serotonin load, CNS depressants, bleeding, potassium, triple whammy). a stack uses the member rows
        by their own verdict. A member whose row is held is never counted, never makes an item major or moderate, and is shown as a review
        item; a major item needs the rule and every member it rests on to be agreed; independent_check on an item is agreed only when every
        row it rests on is agreed."""
        out = []
        names = {m["name"]: m for m in cur}
        S = self.d["stacks"]

        def members(stack):
            return [r for r in S.get(stack, []) if r["drug"] in names]

        def counted(stack):
            return [r for r in members(stack) if r.get("cv") in ("agreed", "unverified", None)]

        def held(stack):
            return sorted({r["drug"] for r in members(stack) if r.get("cv") == "held"})

        def cls(n):
            return self.class_of.get(n, set())

        def used(rs, rule=None):
            u = [{"row": r.get("rid"), "verdict": r.get("cv")} for r in rs]
            if rule is not None:
                u.append({"row": "stackrule", "verdict": rule})
            return u

        def verdict(rs, rule=None):
            vs = [r.get("cv") for r in rs] + ([rule] if rule is not None else [])
            return "agreed" if vs and all(v == "agreed" for v in vs) else ("held" if "held" in vs else "unverified")

        def held_item(stack, label, hd, others):
            if hd and others:
                x = item("stacks", sorted(set(hd) | set(others)), "minor", "review",
                         "%s: the label wording for %s was not confirmed by the independent check, so it is not counted toward %s and is shown for review "
                         "only." % (label, " and ".join(hd), label), S[stack][0] if S.get(stack) else {}, needs=(), stack=label, members=sorted(set(hd) | set(others)),
                         held_members=list(hd))
                x["independent_check"] = "held"
                x["rows_used"] = used([r for r in members(stack) if r["drug"] in hd])
                out.append(x)

        sero_all = counted("serotonergic_load")
        ds = sorted({r["drug"] for r in sero_all})
        if len(ds) >= 2:
            x = item("stacks", ds, "moderate", "review", "%d medicines with serotonin-syndrome wording in their labels." % len(ds),
                     sero_all[0], needs=(), stack="serotonin", members=ds)
            x["independent_check"] = verdict(sero_all)
            x["rows_used"] = used(sero_all)
            out.append(x)
        held_item("serotonergic_load", "serotonin load", held("serotonergic_load"), ds)
        sr = self.d.get("stack_rules") or {}
        off = {k for k, v in sr.items() if v == "off"}

        def rule_row(key, row):
            return dict(row, cv=sr.get(key) or "unverified")
        cns_c = counted("cns_depressant_load")
        cns_a = [r for r in cns_c if r.get("cv") == "agreed"]
        opi = sorted({r["drug"] for r in cns_a if "opioid" in cls(r["drug"])})
        ben = sorted({r["drug"] for r in cns_a if "benzodiazepine" in cls(r["drug"])})
        if opi and ben and "cns_depressant" in off:
            opi = ben = []
        if opi and ben:
            bw = [r for r in cns_c if r["drug"] in opi + ben and r["section"] == "boxed_warning"]
            r = rule_row("cns_depressant", next((x for x in S["cns_depressant_load"] if x["section"] == "boxed_warning"), S["cns_depressant_load"][0]))
            mrows = [x for x in cns_a if x["drug"] in opi + ben]
            ok = r["cv"] == "agreed"
            x = item("stacks", opi + ben, "major" if ok else "minor",
                     "avoid or limit dose and duration; monitor breathing and sedation" if ok else "review",
                     "Opioid with a benzodiazepine: the labels carry a boxed warning for this combination." + ("" if ok else UNCHECKED), r,
                     needs=(), stack="cns_depressant", boxed_warning=bool(bw), members=opi + ben,
                     other_quotes=[src(y) for y in bw[1:3]])
            x["independent_check"] = verdict(mrows, r["cv"])
            x["rows_used"] = used(mrows, r["cv"])
            if x["independent_check"] != "agreed":
                x["grade"], x["action"] = "minor", "review"
            out.append(x)
            counted_ds = sorted({y["drug"] for y in cns_c})
        else:
            counted_ds = sorted({y["drug"] for y in cns_c})
            if len(counted_ds) >= 2:
                x = item("stacks", counted_ds, "moderate", "review", "%d medicines that depress the central nervous system." % len(counted_ds),
                         cns_c[0], needs=(), stack="cns_depressant", members=counted_ds)
                x["independent_check"] = verdict(cns_c)
                x["rows_used"] = used(cns_c)
                out.append(x)
        held_item("cns_depressant_load", "central nervous system depressants", held("cns_depressant_load"), counted_ds)
        bl = counted("bleeding_load")
        bdrugs = sorted({r["drug"] for r in bl})
        anticoag = [d for d in bdrugs if "anticoagulant" in cls(d)]
        others = [d for d in bdrugs if d not in anticoag]
        if (anticoag and others) or len(bdrugs) >= 3:
            qrow = next((r for r in bl if any(o in (r.get("quote") or "").lower() for o in bdrugs if o != r["drug"])), None)
            if qrow is None:  # no row names another member: show the row of the anticoagulant, whose own label sentence is about its own bleeding risk
                qrow = next((r for r in bl if r["drug"] in anticoag), bl[0])
            x = item("stacks", bdrugs, "moderate", "review bleeding risk",
                     "%d medicines that raise bleeding risk (an anticoagulant with another bleeding-risk medicine, or three or more)." % len(bdrugs),
                     qrow, needs=(), stack="bleeding", members=bdrugs)
            x["independent_check"] = verdict(bl)
            x["rows_used"] = used(bl)
            out.append(x)
        held_item("bleeding_load", "bleeding load", held("bleeding_load"), bdrugs)
        pk = counted("potassium_raisers")
        pdrugs = sorted({r["drug"] for r in pk})
        if len(pdrugs) >= 2 and "potassium" not in off:
            nd = [] if "potassium" in p else ["potassium"]
            g = "moderate"
            why = "%d medicines that can raise potassium." % len(pdrugs)
            rk = rule_row("potassium", S["potassium_raisers"][0])
            pka = [r for r in pk if r.get("cv") == "agreed"]
            # the grade rests on the agreed members alone: a member without the independent check is listed but does not lower the grade
            allag = len(pka) >= 2 and rk["cv"] == "agreed"
            if p.get("potassium") is not None and p["potassium"] >= 5.0:
                why += " Potassium given is %g mmol/L." % p["potassium"]
                g = "major" if allag else "minor"
                if g == "minor":
                    why += UNCHECKED
            x = item("stacks", pdrugs, g, "monitor potassium and kidney function", why, rk, needs=nd,
                     stack="potassium", members=pdrugs)
            x["independent_check"] = verdict(pk, rk["cv"])
            x["rows_used"] = used(pk, rk["cv"])
            out.append(x)
        held_item("potassium_raisers", "potassium raisers", held("potassium_raisers"), pdrugs)
        tw = counted("triple_whammy")
        roles = {}
        for r in tw:
            roles.setdefault(r["role"], set()).add(r["drug"])
        # class lists fill roles the table rows do not name
        for n in names:
            c = cls(n)
            if "ace_inhibitor" in c or "arb" in c:
                roles.setdefault("raas", set()).add(n)
            if "nsaid" in c:
                roles.setdefault("nsaid", set()).add(n)
            if "diuretic" in c:
                roles.setdefault("diuretic", set()).add(n)
        if "triple_whammy" not in off and all(roles.get(k) for k in ("raas", "nsaid", "diuretic")):
            ds = sorted(set().union(*[roles[k] for k in ("raas", "nsaid", "diuretic")]))
            nd = [] if "egfr" in p or "crcl" in p else ["eGFR or CrCl"]
            rt = rule_row("triple_whammy", S["triple_whammy"][0])
            ok = rt["cv"] == "agreed" and all(r.get("cv") == "agreed" for r in tw)
            x = item("stacks", ds, "major" if ok else "minor", "avoid the three together, or monitor kidney function closely" if ok else "review",
                     "An NSAID, an ACE inhibitor or ARB, and a diuretic together (the 'triple whammy') raise the risk of acute kidney injury." +
                     ("" if ok else UNCHECKED), rt, needs=nd, stack="triple_whammy",
                     members={k: sorted(roles[k]) for k in ("raas", "nsaid", "diuretic")})
            x["independent_check"] = verdict(tw, rt["cv"])
            x["rows_used"] = used(tw, rt["cv"])
            out.append(x)
        return self._stack_floor(out, base_alerts)

    @staticmethod
    def _stack_floor(out, base_alerts):
        """A stack item is never graded lower than the highest graded pair inside it: the pair items of the stacks. Only the grade is raised; the item keeps its own action and says which pair set the floor."""
        pairs = []
        for x in out:
            if x["grade"] in RANK and len(x["drugs"]) >= 2 and (x["grade"] not in ("contraindicated", "major") or is_agreed(x)):
                pairs.append((RANK[x["grade"]], x["grade"], frozenset(x["drugs"]), "the %s stack" % x.get("stack", "stack"), x))
        for x in out:
            mem = set(x["drugs"])
            best = None
            for r, g, ms, lab, px in pairs:
                if len(ms) >= 2 and ms < mem:
                    if best is None or r < best[0]:
                        best = (r, g, lab, px)
            if best and RANK.get(x["grade"], 9) > best[0]:
                x["why"] += " Graded %s because it holds %s, which is graded %s." % (best[1], best[2], best[1])
                x["grade"] = best[1]
                x["grade_floor"] = {"grade": best[1], "from": best[2]}  # the grade rests on that pair, not on the rows of the larger stack
                if best[1] in ("contraindicated", "major"):
                    # what the grade rests on is the agreed pair: its rows are the rows used; the rows of the other members are not graded on
                    x["rows_used"] = list(best[3].get("rows_used") or [])
                    x["independent_check"] = best[3].get("independent_check")
        return out

    # ------------------------------------------------------------------ pharmacogenomics
    def _scores(self):
        if getattr(self, "_sc", None) is None:
            self._sc = geno.Scores(self.d["diplo"])
        return self._sc

    def _vocab(self, gene):
        """The normalised phenotype words the pack knows for a gene."""
        cache = self.__dict__.setdefault("_voc", {})
        if gene not in cache:
            v = {self._norm_ph(r["phenotype"]) for k, r in self.d["diplo"].items() if k.startswith(gene + "|")}
            for key, rs in self.d["pgx_rules"].items():
                if key.startswith(gene + "|"):
                    v |= {self._norm_ph(r["phenotype"]) for r in rs}
            cache[gene] = v
        return cache[gene]

    def _dup_exact(self, gene, text):
        """A diplotype with explicit copy numbers ("*1x2/*2") -> the CPIC table row spelled that way, or None."""
        t = re.sub(r"^\s*" + re.escape(gene) + r"\s*", "", str(text or ""), flags=re.I).strip()
        parts = t.split("/")
        if len(parts) != 2:
            return None
        pp = [geno.split_part(x) for x in parts]
        if any(x[1] is None or x[2] or not x[0] for x in pp):
            return None
        names = ["%s%s" % (geno._canon(x[0]), "x%d" % x[1] if x[1] > 1 else "") for x in pp]
        d = self.d["diplo"]
        return d.get("%s|%s/%s" % (gene, names[0], names[1])) or d.get("%s|%s/%s" % (gene, names[1], names[0]))

    def _read_diplotype(self, gene, dip):
        """-> (phenotype text, score or None, row or None) or None when the diplotype cannot be read (never a guess)."""
        if geno.has_dup(dip):
            # the activity-score rule first (it holds the edge rule the table row does not); a table row only when
            # the rule has no reading and the written name is a name of the table
            r = geno.read(self._scores(), gene, dip, self.d["diplo"])
            if r is not None:
                return r[0], r[1], r[2]
            if geno.norm(dip)[1] == 0 and not re.search(r"[x×]\s*n\b", dip, re.I):
                row = self._dup_exact(gene, dip)
                if row is not None:
                    sc = row.get("activity_score") or None
                    return row["phenotype"], sc if sc and re.match(r"[\d\u2265]", sc) else None, row
            return None
        row = self.d["diplo"].get("%s|%s" % (gene, dip))
        if row is None and "/" not in dip and dip.strip():
            # a single-allele name that heads several table names ("A-" for "A- 202A_376G", "A- 680T_376G") when they all say the same
            pre = "%s|%s " % (gene, dip.strip())
            cands = [r_ for k_, r_ in self.d["diplo"].items() if k_.startswith(pre) and "/" not in k_]
            if cands and len({c_["phenotype"] for c_ in cands}) == 1:
                row = cands[0]
        if row is None and "/" in dip:
            a, b = dip.split("/", 1)
            row = self.d["diplo"].get("%s|%s/%s" % (gene, b, a))
        if row is None:
            row = self._diplo_alias(gene, dip)
        if row is None:
            return None
        sc = row.get("activity_score") or None
        return row["phenotype"], sc if sc and re.match(r"[\d\u2265]", sc) else None, row

    def readings(self, g):
        """All the readings of one genotype entry: a list of {field, label, ph, act, row, how, ok}. ph is the phenotype as the table
        names it (or as written for a phenotype field); ok is False when that field could not be read."""
        gene = g.get("gene") or ""
        out = []
        if g.get("hedged"):
            return [{"field": k, "label": g[k], "ph": None, "act": None, "row": None, "how": k, "ok": False} for k in ("diplotype", "phenotype", "result") if g.get(k)]
        res_only = bool(g.get("result")) and not g.get("diplotype") and g.get("phenotype") == g.get("result") and not gene.startswith("HLA")
        if res_only:
            # a single-allele result ("A-", "m.1555A>G") may be a name in the diplotype table before it is a phenotype word
            r = self._read_diplotype(gene, g["result"])
            if r is not None:
                return [{"field": "diplotype", "label": g["result"], "ph": r[0], "act": r[1], "row": r[2], "how": "diplotype", "ok": True}]
        if g.get("diplotype"):
            r = self._read_diplotype(gene, g["diplotype"])
            out.append({"field": "diplotype", "label": g["diplotype"], "ph": r[0] if r else None, "act": r[1] if r else None,
                        "row": r[2] if r else None, "how": "diplotype", "ok": r is not None})
        ph = g.get("phenotype")
        if ph:
            if gene.startswith("HLA"):
                # one allele and one result word, nothing else ("heterozygous", "NOT positive", "no allele detected" are not read)
                ok = bool(re.fullmatch(r"hla-[abc]\*\d{2}:\d{2,3} (positive|negative)", str(ph).strip().lower()))
            else:
                n = self._norm_ph(ph)
                voc = self._vocab(gene)
                words = {w for w in ("poor", "intermediate", "normal", "ultrarapid", "rapid", "extensive", "deficient", "decreased", "increased",
                                     "slow", "fast") if re.search(r"(?<![a-z])" + w + r"(?![a-z])", n.replace("ultrarapid", "ultra_"))
                         or (w == "ultrarapid" and "ultrarapid" in n)}
                hedged = bool(re.search(r"(?<![a-z])(to|or|and|vs|versus|not|no|ruled|excluded|negative|without|unlikely|probable)(?![a-z])", n)) or len(words) > 1 \
                    or self.not_the_patients(ph)
                ok = bool(voc) and not (hedged and n not in voc) and (n in voc or any(v.startswith(n.split()[0]) for v in voc if n.split()) and
                                    not re.search(r"\d|\*|/", n))
            out.append({"field": "phenotype", "label": ph, "ph": ph if ok else None, "act": None, "row": None, "how": "phenotype", "ok": ok})
        if not out and g.get("result") and gene.startswith("HLA") and g.get("phenotype"):
            out.append({"field": "allele", "label": g["phenotype"], "ph": g["phenotype"], "act": None, "row": None, "how": "allele", "ok": True})
        return out

    def phenotype(self, g):
        """A genotype entry -> (phenotype text, activity score or None, source row or None, how) of its first readable field."""
        for r in self.readings(g):
            if r["ok"]:
                return r["ph"], r["act"], r["row"], r["how"]
        return None, None, None, None

    REF_WORDS = {"*1", "wildtype", "wt", "normal", "reference", "ref", "wild-type"}

    @classmethod
    def _aliases(cls, part):
        t = part.strip().lower()
        out = {re.sub(r"\s+", "", t)}
        m = re.search(r"\(([^)]*)\)", t)
        if m:
            out.add(re.sub(r"\s+", "", m.group(1)))
        out.add(re.sub(r"\s+", "", re.sub(r"\([^)]*\)", "", t)))
        if "reference" in out:
            out |= cls.REF_WORDS
        return {x for x in out if x}

    def _diplo_alias(self, gene, text):
        """A diplotype as a lab writes it (a different order, a star name, "wild type", no brackets) -> the table row or None."""
        if getattr(self, "_dix", None) is None:
            idx = {}
            for k, row in self.d["diplo"].items():
                g_, _, dip = k.partition("|")
                if "/" not in dip:
                    continue
                a, b = dip.split("/", 1)
                for x in self._aliases(a):
                    for y in self._aliases(b):
                        idx.setdefault((g_, x, y), row)
                        idx.setdefault((g_, y, x), row)
            self._dix = idx
        t = re.sub(r"^\s*" + re.escape(gene) + r"\s*", "", text or "", flags=re.I)
        parts = t.split("/")
        if len(parts) != 2:
            return None
        def side(part):
            a_ = self._aliases(part)
            return a_ | ({"*1"} if a_ & self.REF_WORDS else set())  # "wild type", "wild-type", "WT", "normal" are the reference allele
        for x in side(parts[0]):
            for y in side(parts[1]):
                row = self._dix.get((gene, x, y))
                if row is not None:
                    return row
        return None

    @staticmethod
    def _norm_ph(s):
        s = (s or "").lower().replace("metaboliser", "metabolizer").strip()
        s = {"pm": "poor metabolizer", "im": "intermediate metabolizer", "nm": "normal metabolizer",
             "um": "ultrarapid metabolizer", "rm": "rapid metabolizer", "poor": "poor metabolizer",
             "intermediate": "intermediate metabolizer", "normal": "normal metabolizer",
             "ultrarapid": "ultrarapid metabolizer", "rapid": "rapid metabolizer",
             "ultra-rapid metabolizer": "ultrarapid metabolizer", "ultra rapid metabolizer": "ultrarapid metabolizer",
             "em": "normal metabolizer", "extensive": "normal metabolizer", "extensive metabolizer": "normal metabolizer",
             "extensive metabolizer (em)": "normal metabolizer", "normal metabolizer (nm)": "normal metabolizer",
             "poor metabolizer (pm)": "poor metabolizer", "intermediate metabolizer (im)": "intermediate metabolizer",
             "ultrarapid metabolizer (um)": "ultrarapid metabolizer", "rapid metabolizer (rm)": "rapid metabolizer",
             "nm metabolizer": "normal metabolizer", "pm metabolizer": "poor metabolizer", "im metabolizer": "intermediate metabolizer",
             "um metabolizer": "ultrarapid metabolizer", "em metabolizer": "normal metabolizer"}.get(s, s)
        return s

    @staticmethod
    def _ph_key(ph):
        t = Layer._norm_ph(ph)
        return re.sub(r"^(likely|possible)\s+", "", t)

    def _gene_state(self, gene, entries):
        """The readings of every entry for one gene -> ("one", reading) | ("unread", [labels]) | ("conflict", [labels]).
        Identical repeats are one result; results that disagree (also a diplotype and a phenotype of one entry), or one that cannot be read
        beside one that can, are a conflict; nothing is guessed."""
        rds, bad_dup = [], []
        for g in entries:
            rs = self.readings(g)
            ok = [r for r in rs if r["ok"]]
            bad = [r for r in rs if not r["ok"]]
            if ok and bad:
                # a diplotype with a duplication that could not be scored may hide an ultrarapid: it is not set aside
                bad = [r for r in bad if r["field"] == "diplotype" and geno.has_dup(r["label"])]
            rds.extend(ok)
            rds.extend(bad)
        if not rds:
            return "unread", ["(no result)"]
        okr = [r for r in rds if r["ok"]]
        bad = [r for r in rds if not r["ok"]]
        labels = []
        for r in rds:
            lab = "a %s" % r["field"]  # the field only: the entry as written is never echoed
            if lab not in labels:
                labels.append(lab)
        if not okr:
            return "unread", labels
        keys = {self._ph_key(r["ph"]) for r in okr}
        if bad or len(keys) > 1:
            return "conflict", labels
        best = sorted(okr, key=lambda r: (r["field"] != "diplotype", r["act"] is None))[0]
        return "one", best

    def pgx(self, cur, p):
        gens = p.get("genotypes") or []
        unread = p.get("hla_unread") or []
        out = {"status": "no_genotype_given" if not (gens or unread) else "checked", "items": [], "phenoconversion": []}
        if not (gens or unread):
            return out
        by_gene = {}
        for g in gens:
            by_gene.setdefault(g["gene"], []).append(g)
        # one reading per gene (HLA: per allele); a conflict or an unreadable result is one item and stops every other item for that gene
        state, by_gene_one = {}, {}
        for gene, es in by_gene.items():
            if gene.startswith("HLA"):
                grp = {}
                for e in es:
                    m_ = self.HLA_ALLELE.search(e.get("phenotype") or "")
                    grp.setdefault("%s*%s:%s" % (m_.group(1).upper(), m_.group(2), m_.group(3)) if m_ else "", []).append(e)
                for k, v in grp.items():
                    state[(gene, k)] = (self._gene_state(gene, v), v)
            else:
                state[(gene, "")] = (self._gene_state(gene, es), es)
        names = {m["name"] for m in cur}
        done, conflicts = set(), {}
        self._p = p
        for m in cur:
            for key, rules in self.d["pgx_rules"].items():
                gene, drug = key.split("|", 1)
                if drug != m["name"]:
                    continue
                done.add((gene, drug))
                if gene.startswith("HLA") and unread:
                    # an HLA entry whose sign cannot be read is a need on every drug the gene governs (never graded, never dropped)
                    req_ = set()
                    for r_ in rules:
                        m2_ = self.HLA_ALLELE.search(r_["phenotype"] or "")
                        if m2_:
                            req_.add("%s*%s:%s" % (m2_.group(1).upper(), m2_.group(2), m2_.group(3)))
                    un = [u for u in unread if u["allele"] is None or u["allele"] in req_ or not req_]
                    if un:
                        out["items"].append(self._unread_item(drug, gene, ["an HLA entry"], rules[0]))
                        if gene not in by_gene:
                            continue
                if gene not in by_gene:
                    out["items"].append(item("pgx", [drug], None, "needs %s result" % gene,
                                             "A CPIC guideline covers %s and %s; no %s result was given." % (drug, gene, gene),
                                             rules[0], needs=["%s genotype or phenotype" % gene], gene=gene))
                    continue
                req = set()
                if gene.startswith("HLA"):
                    for r_ in rules:
                        m_ = self.HLA_ALLELE.search(r_["phenotype"] or "")
                        if m_:
                            req.add("%s*%s:%s" % (m_.group(1).upper(), m_.group(2), m_.group(3)))
                hit = False
                for (g_, k_), (st, es) in state.items():
                    if g_ != gene:
                        continue
                    if req and k_ not in req:
                        continue  # a result for another allele says nothing about the allele the guideline names
                    hit = True
                    if st[0] == "conflict":
                        conflicts.setdefault((g_, k_), (st[1], []))[1].append((drug, rules[0]))
                    elif st[0] == "unread":
                        out["items"].append(self._unread_item(drug, gene, st[1], rules[0]))
                    else:
                        out["items"].append(self._pgx_one(m, dict(es[0], gene=gene), rules, names, out, by_gene, st[1]))
                if req and not hit:
                    out["items"].append(item("pgx", [drug], None, "needs %s result" % " / ".join(sorted("HLA-" + a for a in req)),
                                             "A CPIC guideline covers %s and %s; the result sent is for another allele, so it says nothing about it." % (
                                                 drug, " / ".join(sorted("HLA-" + a for a in req))),
                                             rules[0], needs=["%s result" % " / ".join(sorted("HLA-" + a for a in req))], gene=gene))
        for (g_, k_), (labels, drs) in sorted(conflicts.items()):
            drugs = sorted({d for d, _ in drs})
            out["items"].append(item(
                "pgx", drugs, None, "conflicting %s results: confirm the genotype" % g_,
                "The request carries %s results for %s that do not agree or cannot all be read (%s). No result was chosen and nothing is graded; "
                "confirm which result is right." % (len(labels), g_, "; ".join(labels)),
                drs[0][1], needs=["%s result confirmed (the results sent conflict)" % g_], gene=g_, conflict=True))
        out["items"].sort(key=lambda x: (RANK.get(x["grade"], 9), x["drugs"]))
        return out

    def _unread_item(self, drug, gene, labels, row):
        return item("pgx", [drug], None, "could not be read: confirm the genotype",
                    "The %s result (%s) could not be read as a diplotype or phenotype of the CPIC table, or as a duplication whose activity score can "
                    "be decided. Send a phenotype such as 'Poor Metabolizer' or a diplotype such as '*1/*4'; nothing is graded." % (gene, "; ".join(labels)),
                    row, needs=["%s genotype confirmed (could not be read)" % gene], gene=gene, unreadable=True)

    def _other_gene(self, rows, by_gene):
        """Keep the rows whose condition on another gene fits what was given. -> (rows, needs)."""
        keep, asked = [], set()
        for r in rows:
            cond = (r.get("other") or "").strip()
            if not cond:
                keep.append(r)
                continue
            gene2, _, want = cond.partition(":")
            gene2, want = gene2.strip().upper(), want.strip().lower()
            given = by_gene.get(gene2)
            if given:
                got = [self._norm_ph(self.phenotype(x)[0]) for x in given]
                if any(want == x or want.replace("hla-", "") == x.replace("hla-", "") for x in got):
                    keep.append(r)
            elif want.startswith("no ") and "result" in want:
                keep.append(r)
                asked.add(gene2)
        extra_need = []
        if not keep and rows:
            # the other gene was sent, but in a form no row matches: the rows for "No Result" of that gene stand, and the result is asked for again
            for r in rows:
                cond = (r.get("other") or "").strip()
                gene2, _, want = cond.partition(":")
                if want.strip().lower().startswith("no ") and "result" in want.strip().lower():
                    keep.append(r)
                    extra_need.append("%s genotype or phenotype (the result sent could not be matched to the guideline)" % gene2.strip().upper())
        rest_has = {(x["action"], x["population"]) for x in keep}
        need = list(extra_need)
        if len(rest_has) > 1 or any((r.get("other") or "") for r in keep):
            others = sorted({(r.get("other") or "").split(":")[0].strip().upper() for r in rows if r.get("other")} - set(by_gene))
            need = need + ["%s genotype or phenotype" % g2 for g2 in others if g2]
        return keep, need

    def _choose(self, rows, drug, gene):
        """The most cautious recognised recommendation of the rows (the general population first)."""
        scored = []
        for r in rows:
            g, a, known = self._pgx_grade2(r)
            scored.append((0 if r["population"] in ("general", "") else 1, 0 if known else 1, RANK.get(g, 9), r["action"], r, g, a))
        known = [x for x in scored if x[1] == 0] or scored
        pop = [x for x in known if x[0] == 0] or known
        pick = sorted(pop, key=lambda x: (x[2], x[3]))[0]
        return pick[4], pick[5], pick[6]

    def _pgx_grade2(self, row):
        g, a = self._pgx_grade(row)
        return g, a, (row.get("rec_class") or "other") not in ("other",)

    @staticmethod
    def _pgx_grade(row):
        """The grade of one guideline row, from its recommendation class (read once, sentence by sentence and negation-aware, when the
        pack was built) and its strength. Avoid and contraindicated need an independent check that agreed with this exact row; a row
        that was not agreed is review, at most minor. Never read from keywords of the whole text here."""
        cls = row.get("rec_class") or "other"
        st = (row.get("cpic_strength") or "").strip().lower()
        strong = st in ("strong", "moderate", "label")
        if cls == "none":
            return None, "no recommendation"
        if cls == "standard":
            return None, "standard dosing"
        if cls in ("avoid", "contraindicated", "do_not_use") and st == "optional":
            # an "avoid" the guideline itself grades Optional is a suggestion to consider an alternative, not an avoid
            g1, capped = crit_gate("moderate", row)
            return g1, "consider an alternative (the guideline's strength for this recommendation is Optional)"
        if cls in ("avoid", "contraindicated", "do_not_use"):
            g = "contraindicated" if cls in ("contraindicated", "do_not_use") else "major"
            g1, capped = crit_gate(g, row)
            if capped:
                return g1, "review the guideline recommendation (not graded: it was not confirmed by an independent check)"
            return g, "do not use (guideline, strength %s)" % (row.get("cpic_strength") or "not stated") if cls == "do_not_use" else (
                "contraindicated (label)" if cls == "contraindicated" else (
                "avoid; use the alternative the guideline names" if re.search(r"alternative|use prasugrel|use ticagrelor", row.get("action") or "", re.I) else "avoid"))
        if cls == "alternative":
            return ("moderate" if strong else "minor"), "consider an alternative (guideline strength: %s)" % (row.get("cpic_strength") or "not stated")
        if cls == "adjust":
            return ("moderate" if strong else "minor"), "adjust the dose (guideline strength: %s)" % (row.get("cpic_strength") or "not stated")
        return "minor", "review the recommendation"

    def _pgx_one(self, m, g, rules, names, out, by_gene_all, rd=None):
        ph, act, drow, how = (rd["ph"], rd["act"], rd["row"], rd["how"]) if rd else self.phenotype(g)
        gene, drug = g["gene"], m["name"]
        if ph is None:
            was = g.get("diplotype") or g.get("result") or g.get("phenotype")
            return item("pgx", [drug], None, "needs phenotype",
                        ("The %s entry %r could not be read as a diplotype of the guideline table or as a phenotype; send a phenotype such as "
                         "'Poor Metabolizer' or a diplotype such as '*1/*4'." % (gene, was)) if was else
                        "The %s entry has no usable diplotype or phenotype." % gene,
                        rules[0], needs=["%s diplotype or phenotype" % gene], gene=gene)
        eff, conv, shift = ph, None, False
        norm = self._norm_ph(ph)
        enz_gene = gene.upper()
        # phenoconversion: only wording that a published guideline states, or (as information, no shift) a strong or
        # moderate inhibitor of the same enzyme in the FDA role table
        for pc in self.d["pheno"]:
            if pc["gene"] == gene and pc["inhibitor"] in names and pc["inhibitor"] != drug and \
                    self._norm_ph(pc["before"]) in (norm, "any"):
                conv, shift = pc, "metabolizer" in pc["after"].lower()
                break
        if conv is None:
            for pc in self.d["pheno"]:
                if pc["gene"] != gene or not pc["inhibitor"].startswith("any") or \
                        drug not in ((pc.get("how") or "") + " " + (pc.get("after") or "")).lower():
                    continue
                for x in sorted(names):
                    if x == drug:
                        continue
                    for rr, role in self._roles(x):
                        if rr["enz"].upper() == enz_gene and role in ("strong inhibitor", "moderate inhibitor") and (
                                "moderate" in pc["strength"] or role == "strong inhibitor"):
                            conv = dict(pc, inhibitor=x, strength=role.split()[0])
                            break
                    if conv:
                        break
                if conv:
                    break
        if conv is None:
            for x in sorted(names):
                if x == drug:
                    continue
                for rr, role in self._roles(x):
                    if rr["enz"].upper() == enz_gene and role in ("strong inhibitor", "moderate inhibitor"):
                        conv = {"inhibitor": x, "after": None, "gene": gene, "before": ph, "strength": role.split()[0],
                                "source_url": rr["source_url"], "quote": rr["quote"], "evidence_level": rr["evidence_level"],
                                "fetched": rr["fetched"],
                                "how": "%s is a %s of %s (FDA table). An inhibitor can make the effective phenotype lower than "
                                       "the genotype shows. V6 does not compute the effective phenotype; the recommendation "
                                       "below is for the genotype given." % (x, role, gene)}
                        break
                if conv:
                    break
        sel = [r for r in rules if self._norm_ph(r["phenotype"]) == norm]
        if act is not None and sel:
            exact = [r for r in sel if (r["activity_score"] or "").strip() in (str(act), str(act).rstrip("0").rstrip("."))]
            sel = exact or sel
        if not sel:
            sel = [r for r in rules if norm and self._norm_ph(r["phenotype"]).startswith(norm.split()[0])]
        sel, other_need = self._other_gene(sel, by_gene_all)
        note = None
        worse = []
        if conv is not None:
            note = {"gene": gene, "inhibitor": conv["inhibitor"], "from": ph, "to": conv["after"],
                    "strength": conv.get("strength"), "source_url": conv.get("source_url"), "quote": conv.get("quote"),
                    "evidence_level": conv.get("evidence_level"),
                    "how": conv.get("how_to_apply") or conv.get("how")}
            out["phenoconversion"].append(note)
            if shift:
                alt = [self._norm_ph(x) for x in re.split(r" or ", conv["after"].strip())]
                alt = [a if a.endswith("metabolizer") else a + " metabolizer" for a in alt]
                worse, _ = self._other_gene([r for r in rules if self._norm_ph(r["phenotype"]) in alt], by_gene_all)
        if not sel:
            return item("pgx", [drug], None, "no guideline row for this phenotype",
                        "The CPIC guideline for %s and %s has no row for %s." % (drug, gene, ph), rules[0], needs=other_need,
                        gene=gene, phenotype=ph, phenoconversion=note)
        r, grade, action = self._choose(sel, drug, gene)
        if worse and conv is not None and shift:
            wr, wg, wa = self._choose(worse, drug, gene)
            if RANK.get(wg, 9) < RANK.get(grade, 9):
                # the shift of phenotype by an inhibitor is a class effect: the grade it can set is capped at moderate
                grade, action, r = "moderate" if wg in ("contraindicated", "major") else wg, wa, wr
        fda = [x for x in self.d["fda_bio"].get(drug, []) if gene.split("-")[0].lower() in x["biomarker"].lower()]
        new_need = []
        if grade is not None and re.search(r"na[iï]ve|new to (the )?(drug|therapy|treatment)|not (previously|yet) (used|taken|treated)", r.get("action") or "", re.I):
            # the guideline row is for a patient who is new to the drug: a patient already taking it is handled differently
            ns = self._start_state(dict(m, as_of=self._p["as_of"]))
            if ns is None and gene.startswith("HLA") and re.search(r"\*(15:02|58:01|57:01)\b", str(ph)) and str(ph).lower().endswith("positive"):
                # a positive hit with no use status is graded from the agreed row, never review-only
                action = "avoid; unless the patient has taken it for more than 3 months without a skin reaction; confirm"
            elif ns is None and gene.startswith("HLA") and re.search(r"\*31:01\b", str(ph)) and str(ph).lower().endswith("positive"):
                # HLA-A*31:01 positive with no use status follows the same rule; its row says carbamazepine-naive and alternatives available
                action = "avoid if the patient is new to the drug and alternatives are available; if already taking it, review; confirm whether the patient is new to the drug"
            elif ns is None:
                grade, action, new_need = None, "review: the guideline row is for a patient who is new to the drug", ["whether the patient is new to %s (not yet started)" % drug]
            elif ns is False:
                grade, action = "minor", "review: the patient already takes %s; the guideline row for a patient new to the drug does not apply as written" % drug
        d = item("pgx", [drug], grade, action,
                 "%s %s: %s recommendation for %s%s." % (
                     gene, ph, "label" if r.get("cpic_strength") == "label" else "CPIC", drug, (" (a published guideline records a lower effective phenotype with %s)" if shift else
                                      " (%s is co-listed; see the phenoconversion note)") % conv["inhibitor"] if conv else ""),
                 dict(r, quote=r["quote"], source_url=r["source_url"]), needs=list(other_need) + new_need, gene=gene, phenotype=ph,
                 effective_phenotype=conv["after"] if (conv and shift) else ph, activity_score=act, input_kind=how,
                 recommendation=r["action"], cpic_strength=r["cpic_strength"], guideline=r["guideline"],
                 guideline_url=r["guideline_url"], phenoconversion=note)
        if fda:
            d["label"] = {"quote": fda[0]["quote"], "source_url": fda[0]["source_url"], "evidence_level": fda[0]["evidence_level"]}
        return d

    # ------------------------------------------------------------------ timing
    def timing(self, meds, p, base_alerts):
        T = self.d["timing"]
        out = {"status": "checked" if T else "label_wording_only", "items": [], "windows_computed": False}
        if not T:
            return out
        stopped = [m for m in meds if m["stopped"]]
        ahead = [m for m in meds if m["current"]]
        base = {}
        for a in base_alerts or []:
            k = frozenset((str(a.get("name_a", "")).lower(), str(a.get("name_b", "")).lower()))
            if k not in base or RANK.get(a["grade"], 9) < RANK.get(base[k]["grade"], 9):
                base[k] = a
        found = {}

        def put(it, key):
            cur = found.get(key)
            if cur is None:
                found[key] = it
                return
            # a label wait for the pair comes before a computed window; then the higher grade
            def _lab(x):
                return "label_days" in x and x["action"] != "label wait is over"
            pi, pc = (not _lab(it)), (not _lab(cur))
            if (pi, RANK.get(it["grade"], 9)) < (pc, RANK.get(cur["grade"], 9)):
                it["other_wording"] = cur.get("other_wording", []) + [{"quote": cur.get("quote"), "source_url": cur.get("source_url")}]
                found[key] = it
            else:
                cur.setdefault("other_wording", []).append({"quote": it.get("quote"), "source_url": it.get("source_url")})

        for m_ in meds:
            if m_.get("bad_dates"):
                put(item("timing", [m_["name"]], None, "needs correct dates",
                         "%s: %s, an impossible order, so the dates were not used." % (m_["name"], m_["bad_dates"]), None,
                         needs=["correct start and stop dates of " + m_["name"]], basis="request dates", computed=False),
                    (m_["name"], "dates"))
        # a stop date still ahead is a planned stop: the planned start of the next medicine is compared with it
        stoppers = stopped + [m for m in ahead if m["stop_date"] is not None]
        for s_ in stoppers:
            for n in ahead:
                if n["name"] == s_["name"] or n["line_id"] == s_["line_id"] or s_.get("bad_dates") or n.get("bad_dates"):
                    continue
                pair = (s_["name"], n["name"])
                start = n["start_date"] or p["as_of"]
                gap = (start - s_["stop_date"]).days if s_["stop_date"] else None
                # 1. a label minimum gap between stopping one medicine and starting another (each row is one pair, with its own wait)
                for r in self._wash.get(pair, []):
                    if gap is None:
                        put(item("timing", pair, None, "needs stop date",
                                 "%s is marked stopped; the label sets a %d-day wait before %s; the stop date was not given." % (
                                     s_["name"], r["days"], n["name"]), r, needs=["stop date of " + s_["name"]],
                                 label_days=r["days"], basis="label wording", computed=False), pair)
                        continue
                    monitor = r["relation"] == "monitor"
                    agreed = r.get("cv") == "agreed"
                    g0 = {"contraindicated": "contraindicated", "not_recommended": "major", "monitor": "minor"}.get(r["relation"])
                    if gap < r["days"]:
                        began = not n["planned"] and ((n["start_date"] is not None and n["start_date"] <= p["as_of"]) or (n["start_date"] is None and n["status"] in ("active", "prn")))
                        verb = "stops" if s_["current"] else "was stopped"
                        if gap < 0:
                            why = "%s starts %d days before %s stops: the two overlap, and the label wants %d days between the stop and the start." % (
                                n["name"], -gap, s_["name"], r["days"])
                        elif began:
                            why = "%s was started %d days after %s stopped, and the label wait is %d days." % (
                                n["name"], gap, s_["name"], r["days"])
                        else:
                            why = "%s %s %d days before %s starts; the label wants %d days: still inside the wait." % (
                                s_["name"], verb, gap, n["name"], r["days"])
                        if monitor:
                            g, act = "minor", "monitor"
                        elif agreed and began:
                            g, act = g0, "already started inside the label wait: review with the prescriber (stop it, or monitor for the interaction)"
                        elif agreed:
                            g, act = g0, "do not start until the label wait is over"
                        else:
                            g, act, why = "minor", "review", _unch(why)
                        put(item("timing", pair, g, act, why, r, needs=(), days_since_stop=gap, label_days=r["days"],
                                 label_relation=r["relation"], basis="label wording", computed=False), pair)
                    else:
                        put(item("timing", pair, None, "label wait is over",
                                 "%s was stopped %d days before %s starts, beyond the %d days the label gives." % (
                                     s_["name"], gap, n["name"], r["days"]), r, needs=(), days_since_stop=gap,
                                 label_days=r["days"], basis="label wording", computed=False), pair)
                # 2. an effect that outlasts the stop date: label wording, induction offset, or five half-lives
                if s_["stop_date"] is None:
                    continue
                d = (p["as_of"] - s_["stop_date"]).days
                if d < 0:
                    continue
                rp = self.role_pair(s_, n)
                ba = base.get(frozenset(pair))
                if rp is None and ba is None:
                    continue
                row = rp[3] if rp else {}
                pg = ba["grade"] if ba else "minor"
                capped = "moderate" if pg in ("contraindicated", "major") else pg
                s_ind_enz = {enzyme_norm(rr["enz"]) for rr, ro in self._roles(s_["name"]) if ro.endswith("inducer")}
                s_inducer = bool(s_ind_enz)
                prod = n["name"] in PRODRUG_ENZ and bool(s_ind_enz & {enzyme_norm(e) for e in PRODRUG_ENZ[n["name"]]})
                if prod:
                    what = "the active metabolite of %s (a prodrug) falls back as the induction wears off, so its effect falls%s" % (
                        n["name"], " (the antiplatelet effect falls)" if n["name"] in ("clopidogrel", "prasugrel") else "")
                    act_ind = "%s: watch for reduced effect" % what
                elif s_inducer:
                    what = "the exposure of %s rises as the induction wears off" % n["name"]
                    act_ind = "%s: watch for higher levels and effects" % what
                else:
                    what = None
                got = False
                for r in T["persistence"].get(s_["name"], []):
                    win = r["high"] if r["high"] is not None else r["low"]
                    if r["kind"] != "explicit" or win is None:
                        continue
                    got = True
                    if d < win:
                        named = n["name"] in (r["quote"] or "").lower()
                        tail = "" if named else " (the label sentence gives a window for the medicine itself, not for %s: it is used here as a computed window)" % n["name"]
                        if s_inducer:
                            put(item("timing", pair, capped, act_ind,
                                     "%s was stopped %d days ago; the label sentence gives about %g days for it to persist%s: %s." % (
                                         s_["name"], d, win, tail, what),
                                     r, needs=(), days_since_stop=d, window_days=win,
                                     basis="label wording" if named else "computed: label window of another statement",
                                     computed=not named, pair_grade_if_current=pg), pair)
                        else:
                            put(item("timing", pair, capped, "treat the interaction as still active",
                                     "%s was stopped %d days ago; the label sentence gives about %g days for it to persist%s." % (
                                         s_["name"], d, win, tail),
                                     r, needs=(), days_since_stop=d, window_days=win,
                                     basis="label wording" if named else "computed: label window of another statement", computed=not named,
                                     pair_grade_if_current=pg), pair)
                for r in T["induction"].get(s_["name"], []):
                    if not r["phase"].startswith("offset") or not s_inducer:
                        continue
                    about = (r["applies_to"] or "").lower() + " " + (r["quote"] or "").lower()
                    if n["name"] in about or "enzyme activit" in about:
                        inferred = False
                    elif "contracepti" in about:
                        continue  # a statement about contraceptive effectiveness only: not read onto another medicine
                    else:
                        inferred = True  # the label sentence is about another medicine
                    got = True
                    if d < r["high_days"]:
                        if inferred:
                            put(item("timing", pair, capped, act_ind,
                                     "%s was stopped %d days ago; %g days is taken from a label sentence that is about %s, "
                                     "so it is an inferred window, not a label statement for %s: %s." % (
                                         s_["name"], d, r["high_days"], "irinotecan" if "irinotecan" in about else "another medicine",
                                         n["name"], what), r, needs=(),
                                     days_since_stop=d, window_days=r["high_days"],
                                     basis="computed: window inferred from a label sentence about another medicine", computed=True,
                                     pair_grade_if_current=pg), pair)
                        else:
                            put(item("timing", pair, capped, act_ind,
                                     "%s was stopped %d days ago; the label gives %g days for its enzyme induction to wear off: %s." % (
                                         s_["name"], d, r["high_days"], what), r, needs=(), days_since_stop=d,
                                     window_days=r["high_days"], basis="label wording", computed=False, pair_grade_if_current=pg), pair)
                if not got:
                    h = T["half_life"].get(s_["name"])
                    if h is not None:
                        out["windows_computed"] = True
                        if d < h["days_5hl"]:
                            put(item("timing", pair, capped, act_ind if s_inducer else "treat the interaction as possibly still active",
                                     "%s was stopped %d days ago; 5 half-lives of its label half-life is %.1f days (computed, not stated by the label)%s." % (
                                         s_["name"], d, h["days_5hl"], ": " + what if s_inducer else ""), h, needs=(), days_since_stop=d,
                                     window_days=h["days_5hl"], basis="computed: 5 x label half-life (INFERRED)", computed=True,
                                     pair_grade_if_current=pg), pair)
                    else:
                        put(item("timing", pair, None, "do not assume the effect has cleared",
                                 "%s was stopped %d days ago and acts on %s; no label wording or half-life is held for it." % (
                                     s_["name"], d, n["name"]), row, needs=["half-life or offset data for " + s_["name"]],
                                 days_since_stop=d, computed=False, pair_grade_if_current=pg), pair)
        # a planned start of a medicine that has a label wait after a medicine that is still current with no stop date
        for s_ in ahead:
            if s_["stop_date"] is not None or s_.get("bad_dates"):
                continue
            for n in ahead:
                if n["name"] == s_["name"] or n["line_id"] == s_["line_id"] or n.get("bad_dates"):
                    continue
                if not (n["planned"] or (n["start_date"] is not None and n["start_date"] > p["as_of"])):
                    continue
                pair = (s_["name"], n["name"])
                for r in self._wash.get(pair, []):
                    put(item("timing", pair, None, "needs a planned stop date",
                             "%s is current and %s is planned; the label wants %d days between stopping %s and starting %s; "
                             "the planned stop date of %s was not given." % (s_["name"], n["name"], r["days"], s_["name"], n["name"], s_["name"]),
                             r, needs=["planned stop date of " + s_["name"]], label_days=r["days"], label_relation=r["relation"],
                             basis="label wording", computed=False), pair)
        # stopped medicine with an effect on a current one, but no stop date
        for s_ in stopped:
            if s_["stop_date"] is not None:
                continue
            for n in ahead:
                pair = (s_["name"], n["name"])
                if n["name"] == s_["name"] or pair in found:
                    continue
                rp = self.role_pair(s_, n)
                ba = base.get(frozenset(pair))
                if (rp is not None or ba is not None) and (s_["name"] in T["persistence"] or s_["name"] in T["induction"] or
                                                           s_["name"] in T["half_life"]):
                    put(item("timing", pair, None, "needs stop date",
                             "%s is marked stopped and acts on %s; how long the effect lasts depends on the stop date, which was not given." % (
                                 s_["name"], n["name"]), rp[3] if rp else {}, needs=["stop date of " + s_["name"]], computed=False,
                             pair_grade_if_current=ba["grade"] if ba else "minor"), pair)
        # a recently stopped medicine whose base-table pair with a current or planned medicine is graded major or contraindicated:
        # the effect may persist. Never lowers or removes a base alert; the item is one step below the base grade.
        for s_ in stopped:
            if s_.get("bad_dates"):
                continue
            for n in ahead:
                if n["name"] == s_["name"] or n["line_id"] == s_["line_id"] or n.get("bad_dates"):
                    continue
                pair = (s_["name"], n["name"])
                ba = base.get(frozenset(pair))
                if ba is None or ba.get("grade") not in ("contraindicated", "major"):
                    continue
                ex = found.get(pair)
                if ex is not None and (ex["grade"] is not None or "label_days" in ex):
                    continue  # a graded or label-wait item for the pair is already there: no duplicate
                lower = "major" if ba["grade"] == "contraindicated" else "moderate"
                q = ba.get("quote") or ba.get("action_text") or ""
                row = {"quote": q, "source_url": ba.get("source_url") or ba.get("source") or "",
                       "evidence_level": ba.get("grade_basis") or "", "fetched": ba.get("source_edition") or ""}
                if str(ba.get("signed")).strip().lower() == "true" and ba.get("grade_basis") in ("regulator_source", "label_statement"):
                    row["cv"] = "agreed"  # the table's own signed alert on this pair stands as the check; unsigned alerts fall to review by the output rule
                if s_["stop_date"] is None:
                    if ex is None:
                        put(item("timing", pair, None, "needs stop date",
                                 "%s is marked stopped and the interaction table grades it %s with %s; whether the effect persists depends on the stop date, which was not given." % (
                                     s_["name"], ba["grade"], n["name"]), row, needs=["stop date of " + s_["name"]], computed=False,
                                 pair_grade_if_current=ba["grade"]), pair)
                    continue
                d = (p["as_of"] - s_["stop_date"]).days
                if d < 0:
                    continue
                wins = []
                h = T["half_life"].get(s_["name"])
                if h is not None:
                    wins.append((h["days_5hl"], "5 half-lives of its label half-life is %.1f days" % h["days_5hl"], "computed: 5 x label half-life (INFERRED)"))
                for r in T["persistence"].get(s_["name"], []):
                    w = r["high"] if r["high"] is not None else r["low"]
                    if r["kind"] == "explicit" and w is not None:
                        wins.append((w, "its label gives about %g days" % w, "label wording"))
                for r in self._wash.get(pair, []):
                    wins.append((r["days"], "its label wait is %d days" % r["days"], "label wording"))
                if s_["name"] in MECH_BASED or (s_["name"] in MECH_IF_UNKNOWN and h is None):
                    wins.append((14, "a mechanism-based or irreversible inhibitor is taken to act for 14 days", "computed: 14-day rule for mechanism-based inhibitors"))
                if not wins:
                    continue
                w = max(wins, key=lambda x: x[0])
                if d >= w[0]:
                    continue
                out["windows_computed"] = True
                put(item("timing", pair, lower, "possibly still active: confirm the stop date",
                         "possibly still active: %s was stopped %d days ago (%s); the interaction table grades the pair %s when both are current." % (
                             s_["name"], d, w[1], ba["grade"]),
                         row, needs=["confirm the stop date"], days_since_stop=d, window_days=w[0], basis=w[2],
                         computed=w[2].startswith("computed"), pair_grade_if_current=ba["grade"]), pair)
        # a current inducer that was started recently may not yet be at full effect
        for c in ahead:
            for r in T["induction"].get(c["name"], []):
                if r["phase"] not in ("onset_full", "onset_start") or c["start_date"] is None:
                    continue
                d = (p["as_of"] - c["start_date"]).days
                if 0 <= d < r["high_days"]:
                    put(item("timing", [c["name"]], None, "effect may still be building",
                             "%s was started %d days ago; the label says its enzyme induction takes up to %g days to complete (%s)." % (
                                 c["name"], d, r["high_days"], r["applies_to"][:80]), r, needs=(), days_since_start=d,
                             window_days=r["high_days"], basis="label wording", computed=False), (c["name"], "onset"))
        out["items"] = list(found.values())
        for it in out["items"]:
            # the interaction table's alert on the same pair is shown beside the item; it never sets the grade of a timing item
            if len(it["drugs"]) == 2:
                ba = base.get(frozenset(it["drugs"]))
                if ba is not None:
                    it["base_alert"] = {"grade": ba["grade"], "source": "interaction table", "alert_id": ba.get("alert_id")}
        out["items"].sort(key=lambda x: (RANK.get(x["grade"], 9), x["drugs"]))
        return out

def _op_ok(val, lo, lo_op, hi, hi_op):
    if lo is not None and not (val >= lo if lo_op == ">=" else val > lo):
        return False
    if hi is not None and not (val <= hi if hi_op == "<=" else val < hi):
        return False
    return True


def enzyme_norm(x):
    x = (x or "").upper().replace("CYP3A4/5", "CYP3A").replace("CYP3A4", "CYP3A").replace("CYP3A5", "CYP3A")
    return x.strip()


def enzyme_match(a, b):
    def n(x):
        x = (x or "").upper().replace("CYP3A4/5", "CYP3A").replace("CYP3A4", "CYP3A").replace("CYP3A5", "CYP3A")
        return x.strip()
    return n(a) == n(b)
