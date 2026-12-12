"""Display caps applied to an interaction alert after the table has graded it. The table is not changed.

absorption  The listed pairs interact only in the gut (chelation, binding, stomach pH): at most minor,
            "separate doses by 2 h". A pair for which separating the doses does not manage the interaction is not listed.
topical     One side is only a local product (gel, cream, ointment, spray, lotion, patch, eye, ear or nose drops,
            mouthwash; not a product made to act on the whole body, see below) and the risk is a whole-body one (two NSAIDs, bleeding with an antithrombotic, QT, serotonin,
            potassium, kidney): at most minor. A pair held by a local-form exception rule of the table keeps its grade.
A capped record says what it was in "cap". A cap never raises a grade.
"""
import re

MINOR = "minor"
ABOVE_MINOR = frozenset(("contraindicated", "major", "moderate"))
TOPICAL_TEXT = "note: topical, low systemic exposure"
ABSORPTION_TEXT = "separate doses by 2 h"

# 7.0.2: 277-6028 (doxycycline + ferrous ascorbate) is no longer listed: every oral iron salt shows doxycycline at the grade ferrous sulfate does.
# table mol id pairs, each read by hand from the row's own mechanism or action text
ABSORPTION_PAIRS = frozenset(tuple(int(x) for x in p.split("-")) for p in """
36-603 36-891 120-721 120-6181 121-393 121-759 121-951 121-967 121-1391 121-1639 121-6028
177-237 177-341 177-386 177-503 177-761 277-723 316-431 316-994 347-723 415-6181 451-2803
460-759 460-1780 462-603 462-713 464-759 464-1780 498-544 516-1004 516-6028 554-723 556-723 603-6416
723-810 723-1639 723-6167 759-1541 759-2302 759-4407 759-6028 891-1004 891-1115 951-1004 951-1780
954-1780 955-1780 956-1780 1004-1376 1004-1391 1004-6028 1207-1391 1207-6028 1391-1418 1391-1780
1418-6028 1541-1780 1780-2302 1780-6028
""".split())

# ---- is this line only a local product?
# as amended by a line written in a local form is local.  Only an ACTIVE drug of a product made
# to act on the whole body takes that away.  Co-ingredients and their codes never do (linseed or flaxseed oil carry a
# laxative code), so nothing here is decided by ATC codes.
_LOCAL_FORM = re.compile(r"\b(?:gel|emulgel|cream|ointment|oint|spray|lotion|patch|patches|mouth ?wash|"
                         r"(?:eye|ear|nasal|nose)(?: ?(?:and|or|/) ?(?:eye|ear|nasal|nose))? ?drops?|eyedrops?|eardrops?)\b")
_SKIN_FORM = re.compile(r"\b(?:gel|emulgel|cream|ointment|oint|spray|lotion|patch|patches|transdermal)\b")
_NASAL = re.compile(r"\b(?:nasal|nose)\b")
# a swallowed or otherwise non-local product, whatever else the line says
_NOT_LOCAL = re.compile(r"\b(?:oral|orally|sublingual|buccal|inhal\w*|rotacaps?|respules?|tablets?|tabs?|"
                        r"capsules?|caps?|soft ?gel\w*|syrup|sachet|granules|injection|inj)\b")
# "suspension" and "sl" mean a swallowed or under-the-tongue product only where no eye, ear, nose or skin form is written
_SUSPENSION = re.compile(r"\b(?:suspension|susp)\b")
_EYE_EAR_NOSE = re.compile(r"\b(?:eye|ear|nasal|nose|ophthalmic|eyedrops?|eardrops?)\b")
_SL = re.compile(r"\bsl\b")
_SL_SKIN = re.compile(r"\b(?:gel|cream|ointment|oint|lotion)\b")
# made for delivery through the skin into the whole body, so a patch, gel, cream, ointment, lotion or spray of
# one is NOT local.  Table mol ids.  Ruled: fentanyl, buprenorphine, nicotine, estradiol, testosterone, rivastigmine,
# rotigotine, clonidine, glyceryl trinitrate (nitroglycerin), scopolamine, granisetron.
SKIN_SYSTEMIC = frozenset((322, 111, 538, 294, 741, 1466, 1779, 194, 363, 693, 975))
# the same principle, not named in (it can only keep the table's grade): selegiline, methylphenidate, oxybutynin,
# ethinyl estradiol, norethindrone, norelgestromin patches or gels
SKIN_SYSTEMIC_MORE = frozenset((694, 502, 1044, 300, 549, 1685))
# not through the skin and not named in; kept as before so no whole-body nasal spray is lowered: sumatriptan,
# zolmitriptan, midazolam, tapentadol, desmopressin, calcitonin (two ids), ketamine, esketamine, butorphanol, oxytocin
NASAL_SYSTEMIC = frozenset((1131, 1439, 512, 1824, 234, 1104, 5935, 430, 4987, 115, 568))


def topical_line(texts, route, mol_ids):
    """texts: what is written about the line (its text, name fields, form); route: the line's route words.
    mol_ids: the line's ingredients."""
    t = " ".join(str(x) for x in texts if x).lower().replace("_", " ")
    r = str(route or "").lower().strip()
    on_skin_route = r in ("topical", "cutaneous")
    if not (_LOCAL_FORM.search(t) or on_skin_route) or not mol_ids:
        return False
    if _NOT_LOCAL.search(t) or _NOT_LOCAL.search(r):
        return False
    if _SUSPENSION.search(t) and not _EYE_EAR_NOSE.search(t):
        return False
    if _SL.search(t + " " + r) and not _SL_SKIN.search(t):
        return False
    mols = {int(m) for m in mol_ids}
    if (_SKIN_FORM.search(t) or on_skin_route) and mols & (SKIN_SYSTEMIC | SKIN_SYSTEMIC_MORE):
        return False
    if _NASAL.search(t + " " + r) and mols & NASAL_SYSTEMIC:
        return False
    return True


# ---- is the risk of the pair a whole-body one?
_NSAID = ("M01AA", "M01AB", "M01AC", "M01AE", "M01AG", "M01AH", "M02AA", "N02BA")
_ANTITHROMBOTIC = ("B01A",)
_KIDNEY_PARTNER = ("C03", "C09", "J01GB", "J05AF07", "L04AD")
_POTASSIUM = ("A12B", "C03D", "C09A", "C09B", "C09C", "C09D")
_TEXT = (
    ("qt", re.compile(r"\bqt\b|qt[- ]prolong|qtc|torsade", re.I)),
    ("serotonin", re.compile(r"serotonin", re.I)),
    ("potassium", re.compile(r"hyperkal|hypokal|potassium", re.I)),
    ("nephrotoxicity", re.compile(r"nephrotox|kidney (?:injury|damage|harm|failure|toxicity)|"
                                  r"renal (?:injury|impairment|failure|toxicity|damage)", re.I)),
)
_BLEED = re.compile(r"bleed|ha?emorrhag|\binr\b|anticoagul", re.I)


def systemic_risk(alert, codes_a, codes_b):
    """-> the name of the whole-body risk of the pair, or None."""
    def has(codes, prefixes):
        return any(c.startswith(prefixes) for c in codes)

    def both(p, q):
        return (has(codes_a, p) and has(codes_b, q)) or (has(codes_b, p) and has(codes_a, q))
    if both(_NSAID, _NSAID):
        return "two NSAIDs"
    fields = alert.get("table_fields") or {}
    text = " ".join(str(x or "") for x in (alert.get("mechanism"), alert.get("action_text")))
    if both(_ANTITHROMBOTIC, _NSAID) or ((has(codes_a, _ANTITHROMBOTIC) or has(codes_b, _ANTITHROMBOTIC))
                                         and _BLEED.search(text)):
        return "antithrombotic bleeding"
    if fields.get("qt_category_a") and fields.get("qt_category_b"):
        return "qt"
    for name, rx in _TEXT:
        if rx.search(text):
            return name
    if both(_NSAID, _KIDNEY_PARTNER):
        return "nephrotoxicity"
    if both(_POTASSIUM, _POTASSIUM):
        return "potassium"
    return None


def apply(alert, rule, risk=None):
    """The capped copy of an alert above minor."""
    out = dict(alert)
    out["cap"] = {"rule": rule, "grade_before": alert["grade"], "action_before": alert.get("action"),
                  "action_text_before": alert.get("action_text")}
    if risk:
        out["cap"]["risk"] = risk
    out["grade"] = MINOR
    out["action_missing"] = False
    if rule == "topical":
        out["action"], out["action_text"] = "none", TOPICAL_TEXT
    else:
        out["action"], out["action_text"] = "separate_timing", ABSORPTION_TEXT
        before = (alert.get("action_text") or "").strip()
        if alert.get("action") == "separate_timing" and before:  # the row's own interval may be longer than 2 h
            out["action_text"] = "%s (table: %s)" % (ABSORPTION_TEXT, before)
    return out
