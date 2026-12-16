"""Engine core. Grades are final in the table: never recomputed, raised or lowered here.

Design notes (decisions the interface left open):
* Class rules (class_rules.csv): a rule pair absent from pairs.csv is expanded at load time
  over molecules.csv class_tags (distinct molecules, one row per unordered pair). If several
  rules hit the same pair the highest grade wins (conservative); rule_ids lists only the rules at the winning grade.
  grade_basis = "class_rule" (or "class_rule_signed" when the rule row has signed=true);
  `signed` is True when a winning rule is signed.
  Pairs present in pairs.csv are never touched by class rules (the table wins, even 'none').
* form_condition_drug empty: the condition applies to either drug; the alert fires when at
  least one of the two lines meets it; if none meets it but one is unknown -> alert with note.
* same_line counts ingredient pairs inside one line that have a table row with an
  alertable-or-insufficient grade (grade 'none' rows are not counted).
* pairs_checked = cross-line ingredient pairs looked up (same-molecule duplicates excluded).
* Lines are identified by position; line_id is a label and must be unique (ValueError).
* Local-form rule: lines whose form/route is LOCAL (skin, eye, ear, nose,
  mouth_throat, vaginal, wound) raise no alert with any other line except pairs matched by the exception
  rules (local_form_exceptions.csv, else the principal default of five); suppressed_pairs lists the rest
  (also insufficient / form_condition_not_met, each with a reason; local_route entries carry local_kind).
  Duplicates run across local and systemic lines: systemic+systemic level 'warning', any local level 'info'.
* v1.0.1 (r20) one alert per (line pair, molecule pair after merge). Two ids are MERGED TWINS only when the table
  says so in both directions (each one's preferred_name is an alias of the other in aliases.csv) or both carry the
  same preferred_name. A one-way alias (one written text naming two products, a salt, a combination name) never
  merges. Among alerts of one key the engine keeps: the most severe grade; then signed before unsigned; then a
  specific action text before an empty/generic one; then lowest (mol_a, mol_b, line_a, line_b). The kept alert is
  unchanged (its id is its own pair row's id) plus "merged_ids": the sorted distinct ids of the group, present only
  when there are two or more. suppressed_pairs, counts and duplications are not merged.
* route_condition / dose_condition of a row are evaluated per line pair (engine.condition). Known not met: no graded
  alert; the pair goes to ungraded_pairs with state 'flagged_ungraded' (the table holds no unconditional grade).
  Cannot be evaluated: the alert stays, with condition_evaluated=false and condition_text.
* timing_ms is the only non-deterministic field; check(..., timing=False) sets it to 0.0.
"""
import csv
import functools
import json
import os
import re
import time
import unicodedata
from collections import namedtuple

from . import caps, dose_rules, predicted
from .condition import Subject, evaluate
from .emit import carry

RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}
ALERT_GRADES = frozenset(RANK)
GRADE_VOCAB = ALERT_GRADES | {"insufficient", "none"}
COND_VOCAB = frozenset({"", "solid_oral_only", "oral_only", "systemic_only", "iv_only"})
ACTION_VOCAB = frozenset({"", "avoid", "change_dose", "cap_dose", "separate_timing", "monitor", "none", "review"})
FORM_NOTE = "form unknown: alerted fail-safe"
# fix4 (D-220, clinical ruling): acenocoumarol (Acitrom and other brands) is a vitamin K antagonist like warfarin and inherits
# every warfarin row. Done in code; the table pack is frozen.
VKA_CLASS_NOTE = "applied from warfarin (same class, vitamin K antagonist)"
_VKA_SOURCE, _VKA_HEIR = "warfarin", "acenocoumarol"
# True: an own acenocoumarol row that grades a pair lower than warfarin's is replaced by the warfarin row (the brief's acceptance examples:
# fluconazole, amiodarone ... "equals the warfarin grade"). False: every own row stays (the brief's literal "keep it"): 44 pairs less.
VKA_RAISE_OWN_ROWS = True
_VKA_ORDER = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3, "insufficient": 4, "none": 5}
# 7.0.2 (change 7): every oral iron salt inherits the rows of `iron` wherever it has none of its own: the same rows, the same grade and
# (7.0.2 fix 3) the same display cap as iron's. Never the more severe of iron and ferrous sulfate. Done in code; the table pack is
# frozen. Heirs are named by their table name; a name the table does not hold is skipped.
IRON_CLASS_NOTE = "applied from iron (same class, oral iron salt)"
_IRON_SOURCES = ("iron",)
_IRON_HEIRS = ("ferrous fumarate", "ferrous gluconate", "ferrous ascorbate", "ferrous bisglycinate", "ferric pyrophosphate",
               "iron carbonyl", "iron succinyl milk protein complex", "fe heme polypeptide", "ferrous lactate",
               "ferrous asparto glycinate", "polysaccharide iron complex")
# 7.0.2 fix 8 (B3): every calcium salt inherits the rows of `calcium` the same way (same grade, same display cap, never above calcium's).
CALCIUM_CLASS_NOTE = "applied from calcium (same class, calcium salt)"
_CALCIUM_SOURCES = ("calcium",)
_CALCIUM_HEIRS = ("calcium carbonate", "calcium citrate", "calcium citrate malate", "calcium gluconate", "calcium lactate",
                  "calcium phosphate", "calcium acetate", "calcium glycerophosphate", "calcium orotate", "calcium aspartate")
# 7.0.2 fix 10 (M2a/M2b): an INHERITED pair is never contraindicated (capped at major: hard stops only by a V-signed row or the salt's own row); a calcium
# salt does not inherit the row of an IV-only partner (ceftriaxone: the precipitation is IV calcium only) and takes digoxin at most moderate.
INHERIT_GRADE_CEILING = "major"
_CALCIUM_NOT_INHERITED = ("ceftriaxone",)
_CALCIUM_PARTNER_CEILING = {"digoxin": "moderate"}
# fix 10 (M1): tocopherol and alpha tocopherol inherit the vitamin E rows (same grade, never above vitamin E's).
VITE_CLASS_NOTE = "applied from vitamin E (same substance family, tocopherol)"
_VITE_SOURCES = ("vitamin e",)
_VITE_HEIRS = ("tocopherol", "alpha tocopherol")
# 7.0.3 fix 16 (C4): oral zinc salts inherit the rows of `zinc` (same rule: own rows kept, never above the parent, capped at major). Zinc oxide, chloride,
# pyrithione and zinc-DTPA are not heirs (topical / IV products); a local line never meets a systemic pair anyway.
ZINC_CLASS_NOTE = "applied from zinc (same class, zinc salt)"
_ZINC_SOURCES = ("zinc",)
_ZINC_HEIRS = ("zinc acetate", "zinc sulfate", "zinc gluconate", "zinc citrate", "zinc picolinate", "zinc aspartate", "zinc glycinate", "zinc carbonate")
# (C5) levonorgestrel is the active enantiomer of norgestrel: a line that reads levonorgestrel takes the rows norgestrel holds where it has none.
LNG_CLASS_NOTE = "applied from norgestrel (racemate of levonorgestrel)"
_LNG_SOURCES = ("norgestrel",)
_LNG_HEIRS = ("levonorgestrel",)
LOCAL_KINDS = ("skin", "eye", "ear", "nose", "mouth_throat", "vaginal", "wound")  # closed
LOCAL_ROUTES = frozenset(LOCAL_KINDS)
UNKNOWN = "unknown"
SAME_CLASS_TOPICAL_TEXT = ("Two NSAIDs prescribed together, one of them topical. "
                          "Absorption from the skin product is low; consider whether both are needed.")

# ---- ONE token table for route AND form words. Fail safe BY CONSTRUCTION: a line is LOCAL only
# through the closed allowlists below. Any token outside them means NOT local: a known systemic
# route if the table maps it, else UNKNOWN (alert + form_note). No token is ever dropped.
# Inhaled, rectal, transdermal (incl. vaginal RING) are SYSTEMIC (057).
_TOKENS = {
    "oral": ("oral", "orally", "po", "enteral", "mouth", "os", "ng", "ngt", "og", "tube", "tablet", "tablets",
             "tab", "tabs", "capsule", "capsules", "cap", "caps", "caplet", "caplets", "pill", "pills",
             "softgel", "softgels", "syrup", "elixir", "mixture"),
    "iv": ("iv", "intravenous", "intravenously", "ivpb", "ivp"),
    "im": ("im", "intramuscular"),
    "sc": ("sc", "sq", "subcut", "subcutaneous", "subcutaneously"),
    "parenteral": ("parenteral", "injection", "inj", "injectable", "infusion", "vial", "ampoule", "ampule",
                   "vaccine", "flexpen", "penfill", "penfil", "pen"),
    "sublingual": ("sublingual", "buccal", "sl"),
    "rectal": ("rectal", "pr", "rectally", "rectum", "suppository", "enema"),
    "inhaled": ("inhaled", "inhalation", "inhal", "respiratory", "inhaler", "respules", "rotacaps"),
    "transdermal": ("transdermal", "ring"),
    # local kinds (exact words only; stems and prefixes can never produce a local kind)
    "skin": ("topical", "topically", "cutaneous", "dermal", "skin", "external", "local"),
    "eye": ("ophthalmic", "eye", "ocular", "eyedrops"),
    "ear": ("otic", "ear", "aural", "eardrops"),
    "nose": ("nasal", "nose", "intranasal"),
    "mouth_throat": ("oromucosal", "oropharyngeal", "dental", "throat", "mouthwash", "gargle", "lozenge",
                     "lozenges", "pastille", "pastilles", "troche", "troches"),
    "vaginal": ("vaginal", "pv", "vag", "vaginum", "intravaginal", "pervaginum", "vagina", "pessary"),
    "wound": ("wound", "dressing"),
}
_CANON = {w: c for c, ws in _TOKENS.items() for w in ws}
# CLOSED local ROUTE list: the only words that can make a ROUTE local (word -> kind).
_LOCAL_ROUTE_WORDS = {"topical": "skin", "local": "skin", "locally": "skin", "skin": "skin", "cutaneous": "skin",
                      "dermal": "skin", "external": "skin", "ophthalmic": "eye", "eye": "eye", "ocular": "eye",
                      "otic": "ear", "ear": "ear", "aural": "ear", "nasal": "nose", "nose": "nose",
                      "intranasal": "nose", "oromucosal": "mouth_throat", "oropharyngeal": "mouth_throat",
                      "dental": "mouth_throat", "throat": "mouth_throat", "vaginal": "vaginal", "pv": "vaginal",
                      "vag": "vaginal", "vaginum": "vaginal", "intravaginal": "vaginal",
                      "pervaginum": "vaginal", "vagina": "vaginal", "wound": "wound"}
_LOCAL_ROUTE_FILLER = frozenset({"and"})  # '/' and '-' vanish in tokenisation
# dosage forms / devices that are explicitly NOT local; a form that carries one is UNKNOWN.
_NONLOCAL_WORDS = frozenset({"patch", "film", "implant", "depot", "gum", "jelly", "wafer", "spray",
                             "xr", "sr", "er", "cr", "sol", "effervescent", "granules", "dispersible", "depo",
                             "coated", "system", "bolus", "dt", "md", "odt"})
# dosage-form NOUNS imply a route only weakly: an explicit site word beats them ('vaginal tablet').
_WEAKFORM = frozenset({"tablet", "tablets", "tab", "tabs", "capsule", "capsules", "cap", "caps", "caplet",
                       "caplets", "pill", "pills", "softgel", "softgels", "syrup", "elixir", "mixture",
                       "injection", "inj", "injectable", "infusion", "vial", "ampoule", "ampule",
                       "vaccine", "flexpen", "penfill", "penfil", "pen", "suppository", "enema",
                       "inhaler", "respules", "rotacaps"})
_STEMS = (("rect", "rectal"), ("inhal", "inhaled"), ("oro", "oral"), ("trans", "transdermal"),
          ("subcut", "sc"), ("intraven", "iv"), ("intramusc", "im"))
_SYSTEMIC = frozenset({"oral", "iv", "im", "sc", "parenteral", "sublingual", "rectal", "inhaled", "transdermal"})
_FILLER = frozenset({"route", "use", "for", "only", "per", "by", "via", "the", "of", "to", "and",
                     "application", "applied"})
_SOLID = {"tablet", "tablets", "tab", "tabs", "capsule", "capsules", "cap", "caps", "caplet",
          "caplets", "pill", "pills", "softgel", "softgels"}
_NONSOLID = {"syrup", "solution", "suspension", "liquid", "elixir", "mixture", "emulsion", "drops",
             "injection", "inj", "infusion", "vial", "ampoule", "ampule", "injectable", "vaccine",
             "cream", "ointment", "gel", "lotion", "liniment", "shampoo", "soap", "paste", "foam",
             "spray", "inhaler", "respules", "enema", "suppository", "pessary", "ophthalmic",
             "otic", "eye", "ear", "nasal", "flexpen", "penfill", "penfil", "pen", "emulgel", "dusting"}
# for the potassium chloride rows with form_condition solid_oral_only ONLY, powders, sachets, granules and ORS
# are taken as solutions, never as solid doses. Kept out of _NONSOLID so that no other row and no line's form_known
# changes (the v4.0.0 difference list stays exact).
_NONSOLID_KCL = frozenset({"powder", "powders", "sachet", "sachets", "granules", "granule", "ors", "rtd", "rehydration"})
_KCL_MOL = 630
# closed local-FORM allowlist. GENERIC words say nothing about the site (kind skin by default);
# KIND anchors name the site. A form is local only if EVERY token is generic, an anchor, a number
# or a CONDITIONAL word whose condition holds (see _local_form_kind).
_GENERIC = frozenset({"gel", "cream", "ointment", "lotion", "liniment", "paste", "emulgel", "dusting",
                      "drops", "drop", "topical", "external", "skin", "percent", "pct", "mg", "g", "gm",
                      "mcg", "ml", "iu", "w", "v"})
_GENERIC_ANCHOR = frozenset({"gel", "cream", "ointment", "lotion", "liniment", "paste", "emulgel", "dusting",
                             "topical", "external", "skin"})
_ANCHORS = {
    "eye": frozenset({"eye", "eyedrops", "ophthalmic", "ocular"}),
    "ear": frozenset({"ear", "eardrops", "otic", "aural"}),
    "nose": frozenset({"nasal", "nose", "intranasal"}),
    "mouth_throat": frozenset({"oromucosal", "oropharyngeal", "mouthwash", "gargle", "lozenge",
                               "lozenges", "pastille", "pastilles", "troche", "troches", "dental", "throat"}),
    "vaginal": frozenset({"vaginal", "pv", "vag", "vaginum", "intravaginal", "pervaginum", "vagina", "pessary"}),
    "wound": frozenset({"wound", "dressing"}),
}
_ALL_ANCHORS = frozenset().union(*_ANCHORS.values())
_NEUTRAL = frozenset({"solution", "suspension", "powder", "liquid", "emulsion"})
_VAG_UNITS = frozenset({"tablet", "tablets", "tab", "tabs", "insert", "inserts", "capsule", "capsules", "pessary"})


_PUNCT_OK = frozenset(" \t\n.,;:%-/()&+_'")
_BAD = "?"  # sentinel token: in no allowlist, so a line that carries it is never local


def _toks(s):
    """Tokens of a route/form/name string. NFKC first (fullwidth 'ｉｎｊｅｃｔｉｏｎ' -> 'injection'); then ANY
    character outside ASCII [a-z0-9] plus the listed punctuation adds the sentinel token '?' so that
    nothing written in another script (or odd symbols) can vanish and let the rest pass an allowlist."""
    s = unicodedata.normalize("NFKC", s or "").lower()
    bad = any(not (ch.isascii() and (ch.isalnum() or ch in _PUNCT_OK)) for ch in s)
    s = s.replace(".", "").replace("%", " percent ")
    s = re.sub(r"\b(trans|intra|per)[\s\-]+(?=[a-z])", r"\1", s)  # trans-dermal, intra vaginal, per rectum
    t = re.findall(r"[a-z0-9]+", s)
    if bad:
        t.append(_BAD)
    return t


def _canon(tok):
    """Canonical route of one token. Exact table words may be local; prefix/stem matches
    (intra*, per*, ...) may NEVER yield a local kind (percutaneous, intracutaneous, intraocular)."""
    c = _CANON.get(tok)
    if c:
        return c
    t = tok[5:] if tok.startswith("intra") and len(tok) > 5 else tok
    c = None
    if t.startswith("per") and len(t) > 3 and t[3:] in _CANON:
        c = _CANON[t[3:]]
    else:
        for stem, canon in _STEMS:
            if t.startswith(stem):
                c = canon
                break
    return None if c in LOCAL_ROUTES else c


def _route_hits(toks):
    """-> (hits, unknown_token_seen). Explicit site words win over dosage-form nouns."""
    strong, weak, unk = set(), set(), False
    for x in toks:
        c = _canon(x)
        if c is None:
            unk = True
        elif x in _WEAKFORM:
            weak.add(c)
        else:
            strong.add(c)
    return (strong or weak), unk


def _resolve_hits(hit):
    """One canonical route from the set of token hits; a generic 'parenteral' yields to a
    specific iv/im/sc; anything else mixed (incl. local + systemic) -> UNKNOWN (fail safe)."""
    if len(hit) == 1:
        return next(iter(hit))
    if "parenteral" in hit and len(hit - {"parenteral"}) == 1 and (hit - {"parenteral"}) <= {"iv", "im", "sc"}:
        return next(iter(hit - {"parenteral"}))
    return UNKNOWN


@functools.lru_cache(maxsize=4096)
def normalise_route(route):
    """-> canonical route, None when empty, or 'unknown'. LOCAL only when EVERY token is in the
    closed local route list (plus 'and') and they agree on one kind; a local word next to ANY
    other token (injection, tablet, unknown word, another route) -> UNKNOWN. No token is dropped."""
    all_t = _toks(route)
    if not all_t:
        return None
    words = [x for x in all_t if x not in _LOCAL_ROUTE_FILLER]
    if words and all(x in _LOCAL_ROUTE_WORDS for x in words):
        kinds = {_LOCAL_ROUTE_WORDS[x] for x in words}
        return next(iter(kinds)) if len(kinds) == 1 else UNKNOWN
    if any(x in _LOCAL_ROUTE_WORDS or _CANON.get(x) in LOCAL_ROUTES for x in all_t):
        return UNKNOWN
    hits, _ = _route_hits([x for x in all_t if x not in _FILLER])
    if not hits:
        return UNKNOWN
    return _resolve_hits(hits)


def _strip_phrases(t, phrases):
    """Remove the exact token phrase of the table's own names from token list t. A phrase that
    contains any token the tables know (route/form/dosage words) is never stripped."""
    for ph in sorted(phrases, key=lambda p: -len(_toks(p))):
        pt = _toks(ph)
        if not pt or any(_canon(x) or x in _NONSOLID or x in _SOLID or x in _GENERIC or x in _ALL_ANCHORS
                         or x in _NONLOCAL_WORDS or x in _FILLER or x in _NEUTRAL or x.isdigit()
                         or x in ("oral", "buccal", "paint", "wash", "insert", "ring", _BAD) for x in pt):
            continue
        n, i, out = len(pt), 0, []
        while i < len(t):
            if t[i:i + n] == pt:
                i += n
            else:
                out.append(t[i])
                i += 1
        t = out
    return t


def _local_form_kind(rest):
    """Allowlist test. -> local kind, 'ambiguous' (several sites), or None (not an allowlisted form)."""
    ts = set(rest)
    if not rest:
        return None
    kinds = {k for k, an in _ANCHORS.items() if ts & an}
    if "oral" in ts and ts & {"gel", "paint"}:
        if ts & {"topical", "skin", "external"}:
            return "ambiguous"  # 'oral/topical gel': two sites named
        kinds.add("mouth_throat")
    if "buccal" in ts and "paste" in ts:
        kinds.add("mouth_throat")
    if "mouth" in ts and ts & {"gel", "wash"}:  # ENGINE-FIX8: only the PHRASES 'mouth gel' / 'mouth wash'; bare 'mouth' is oral
        kinds.add("mouth_throat")
    spec = bool(kinds)
    for x in rest:
        if x in _GENERIC or x in _ALL_ANCHORS or x.isdigit():
            continue
        if x in ("solution", "suspension") and spec:
            continue
        if x == "powder" and "dusting" in ts:
            continue
        if x == "spray" and kinds and kinds <= {"nose", "mouth_throat"}:
            continue
        if x == "spray" and not kinds and ts & {"topical", "skin", "cutaneous", "external"}:
            continue  # ENGINE-FIX12 item 4: 'topical spray' / 'skin spray' = skin-local
        if x in ("tablet", "tablets", "insert", "capsule", "capsules") and "vaginal" in kinds:
            continue
        if x == "oral" and ts & {"gel", "paint"}:
            continue
        if x == "buccal" and "paste" in ts:
            continue
        if x == "paint" and kinds & {"mouth_throat"}:
            continue
        if x == "wash" and "mouth_throat" in kinds:
            continue
        if x == "mouth" and ts & {"gel", "wash"}:
            continue
        return None
    if len(kinds) > 1:
        return "ambiguous"
    if kinds:
        return next(iter(kinds))
    return "skin" if ts & _GENERIC_ANCHOR else None


def form_needs_names(form, route=None):
    """True when stripping the ingredient's own table names could change the answer."""
    t = _toks(form)
    if not t:
        return False
    blockers = [x for x in t if not (x in _GENERIC or x in _ALL_ANCHORS or x.isdigit() or x in _NEUTRAL
                                     or x in ("oral", "buccal", "paint", "wash", "insert", "tablet", "tablets",
                                              "capsule", "capsules", "spray"))]
    if not blockers:
        return False
    return True


form_needs_names = functools.lru_cache(maxsize=4096)(form_needs_names)


def _form_tokens(form, names):
    t = _toks(form)
    return _strip_phrases(t, names) if names else t


@functools.lru_cache(maxsize=4096)
def normalise_form(form, names=()):
    """-> (solid: True|False|None, implied_route: local kind | systemic route | None | 'unknown').
    `names` = the table's OWN preferred_name/aliases of the line's molecules (never request text);
    only their exact token phrase is stripped. Local only through the allowlist; 'oral gel',
    'mouth gel', 'vaginal tablet', 'nasal spray' are LOCAL kinds, 'vaginal ring' / inhaled / rectal /
    transdermal are systemic; any other word the tables do not classify -> UNKNOWN."""
    rest = _form_tokens(form, names)
    ts = set(rest)
    if not _toks(form):
        return (None, None)
    solid = True if ts & _SOLID else (False if ts & _NONSOLID else None)
    if "ring" in ts and not any(x in ("oral", "iv", "im") for x in ts):
        return (None, "transdermal")  # vaginal ring: systemic (057)
    k = _local_form_kind(rest)
    if k == "ambiguous":
        return (False if k else solid, UNKNOWN)
    if k:
        return (False, k)
    hits, _ = _route_hits(rest)
    if hits & LOCAL_ROUTES or any(_CANON.get(x) in LOCAL_ROUTES for x in rest):
        return (solid, UNKNOWN)  # a local word next to anything outside the allowlist: never local
    if hits:
        return (solid, _resolve_hits(hits))
    if any(not (x in _GENERIC or x.isdigit() or x in _NEUTRAL) for x in rest):
        return (solid, UNKNOWN)  # a non-local word the tables do not classify (patch, wafer, ...)
    return (solid, None)


@functools.lru_cache(maxsize=8192)
def classify_form(form, route=None, names=()):
    """-> {'solid': bool|None, 'route': effective route or None/'unknown', 'local': bool,
    'kind': local kind or None}. An explicit route wins over the form, but a LOCAL route must
    AGREE with the form (when one is given): the form must itself be local (same kind, or one of
    them the generic 'skin'), or carry only neutral words; otherwise UNKNOWN. No route -> implied."""
    solid, implied = normalise_form(form, names)
    if (route or "").strip():
        r = normalise_route(route)
        if r in LOCAL_ROUTES and _toks(form):
            if all(x in _GENERIC or x.isdigit() or x in _NEUTRAL for x in _form_tokens(form, names)):
                pass  # only generic/neutral words: nothing contradicts the local route
            elif r == "skin" and all(x == "spray" or x in _GENERIC or x.isdigit() or x in _NEUTRAL
                                     for x in _form_tokens(form, names)):
                pass  # ENGINE-FIX12 item 4: 'spray' with route topical/skin/cutaneous = skin-local
            elif r == "vaginal" and all(x in _GENERIC or x.isdigit() or x in _NEUTRAL or x in _VAG_UNITS
                                        for x in _form_tokens(form, names)):
                pass  # route vaginal + tablet/insert/capsule: a vaginal product (076b lists vaginal tablets as local)
            elif implied in LOCAL_ROUTES:
                if r == "skin":
                    r = implied
                elif implied != "skin" and implied != r:
                    r = UNKNOWN
            else:
                r = UNKNOWN
    else:
        r = implied
    return {"solid": solid, "route": r, "local": r in LOCAL_ROUTES, "kind": r if r in LOCAL_ROUTES else None}


_SOLID_LOCAL_WORDS = frozenset({"troche", "troches", "lozenge", "lozenges", "pastille", "pastilles"})
_ORAL_LOCAL_WORDS = _SOLID_LOCAL_WORDS | {"mouthwash"}
PRECEDENCE_NOTE = "local form, alert kept by the pair's form_condition"


def local_form_meets(cond, form, names=()):
    """Does a LOCAL-kind line still MEET a pair's form_condition (ENGINE-FIX7 item 1)? Decided from
    the form words: troche, lozenge(s), mouthwash, oral gel/paint (and 'mouth gel/paint/wash', the same
    products) are taken by mouth, so they count as ORAL (oral_only) and as systemic (systemic_only);
    only troche, lozenge(s) and pastille(s) (ENGINE-FIX7b: pastille counts like lozenge) are SOLID oral (solid_oral_only). Anything else local (skin, eye, ear,
    nose, vaginal, wound, gargle, pastille ...) and iv_only: not met."""
    ts = set(_form_tokens(form, tuple(names)))
    oral = bool(ts & _ORAL_LOCAL_WORDS or (ts & {"oral", "mouth"} and ts & {"gel", "paint", "wash"}))
    if cond in ("oral_only", "systemic_only"):
        return oral
    if cond == "solid_oral_only":
        return bool(ts & _SOLID_LOCAL_WORDS)
    return False


def form_condition_met(cond, form, route=None):
    """True / False / None (unknown -> caller alerts with form_note)."""
    c = classify_form(form, route)
    solid, r = c["solid"], c["route"]
    r_known = r not in (None, UNKNOWN)
    if cond == "oral_only":
        if not r_known or r == "sublingual":
            return None
        return r == "oral"
    if cond == "solid_oral_only":
        if solid is False:
            return False
        if r_known and r != "oral" and r != "sublingual":
            return False
        if solid is True and r == "oral":
            return True
        return None
    if cond == "iv_only":
        if not r_known or r in ("parenteral", "sublingual"):
            return None
        return r == "iv"
    if cond == "systemic_only":
        if r in LOCAL_ROUTES:
            return False
        if r in _SYSTEMIC:
            return True
        return None
    return None  # unrecognised condition: fail safe


_UNLESS_LINE = re.compile(r"flag:unless_(ors|ddci|lowdose)\b")
# the drug whose line is examined: potassium chloride; levodopa; methotrexate
_UNLESS_MOL = {"ors": 630, "ddci": 443, "lowdose": 496}
_ORS_WORDS = re.compile(r"\b(ors|oral rehydration|rehydration salts?|electral|rtd)\b", re.I)
_DDCI_WORDS = re.compile(r"\b(benserazide|madopar|prolopa|carbidopa|syndopa|sinemet|stalevo|tidomet|lecopa)\b", re.I)
_DDCI_MOL = 135  # carbidopa; benserazide is not a molecule of this table, so it is read from the written line


_MTX_WEEKLY = re.compile(r"weekly|\bonce (?:a|per|every|in a) week\b|\bper week\b|\ba week\b|\bevery week\b|"
                         r"/\s*(?:week|wk)\b|\bq\.?\s?(?:wk|week|w)\b|\bqwk\b|\bevery (?:mon|tues|wednes|thurs|fri|satur|sun)day\b|"
                         r"\bon (?:mon|tues|wednes|thurs|fri|satur|sun)days?\b", re.I)
# any daily or course token (checked on the line with its weekly wording taken out, so "every Sunday" and "a week" do not count):
# abbreviations with or without dots and a leading count (1OD, b.d., t.d.s., h.s., BDS, OAD, q6hrs, q 8 h), schedule words,
# part-of-day and meal words, hours, days, courses ("for", "x 7", "5x3", "N days")
_MTX_DAILY = re.compile(
    r"(?<![a-z])(?:\d+\s*)?(?:o\.?\s?a?\.?\s?d|b\.?\s?i?\.?\s?d\.?\s?s?|t\.?\s?d\.?\s?s|t\.?\s?i\.?\s?d|q\.?\s?d\.?\s?s?|"
    r"q\.?\s?i\.?\s?d|q\.?\s?o\.?\s?d|h\.?\s?s|q\.?\s?\d*\s?h(?:rs?|ours?)?|a\.?m|p\.?m)\.?(?![a-z])"
    r"|\b(?:daily|everyday|every\s+(?:day|other|alternate|\d|one|two|three|four|six|eight|twelve|morning|evening|night|"
    r"noon|afternoon|hour|h)|nightly|mane|nocte|morning|mornings|evening|evenings|night|nights|bedtime|bed|noon|"
    r"afternoon|dinner|lunch|breakfast|meal|meals|food|supper|twice|thrice|times?|once\s+a\s+day|per\s+day|a\s+day|"
    r"alternate|alt|other\s+day|days?|hourly|hours?|hrs?|stat|sos|prn|course|for|until|till|then|taper\w*|"
    r"initially|loading|continuous|continue)\b|/\s*(?:day|d|hr|h)\b|"
    r"\d\s*-\s*\d\s*-\s*\d\s*-\s*\d|(?<![A-Za-z0-9])x\s*\d|"
    r"(?<![A-Za-z0-9.])(?!1\s*x)\d+(?:[.,]\d+)?\s*x\s*\d|\b\d+(?:[.,]\d+)?\s*(?:days?|d|h|hrs?|hours?)\b", re.I)
_MTX_HIGH = re.compile(r"\b(?:high[- ]?dose|oncology|leucovorin|folinic|calcium folinate|intrathecal|it|infusion|"
                       r"iv|intravenous|g/m2|mg/m2|/m2|mg/kg|/kg)(?![\w])", re.I)
# a unit the low-dose read does not know (g, gm, gms, gram, mg/m2, mg/kg, per m2, sqm) is never low dose
_MTX_UNKNOWN_UNIT = re.compile(r"\d\s*(?:g|gm|gms|gr|gram|grams|grammes?)\b|/\s*(?:kg|m2|m\u00b2|sqm|sq)|"
                               r"\bper\s*(?:kg|m2|m\u00b2|sqm|sq)", re.I)
_MTX_INJ = re.compile(r"\b(?:inj\w*|vial|ampoule|ampule|syringe|pen|autoinjector|sc|im|subcut\w*)\b", re.I)
_MTX_NUM = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)?")
_MTX_MG = re.compile(r"(\d+(?:[.,]\d+)?)\s*mg\b", re.I)
# a number with its unit, and the form words, are the only things besides the name that a bare-strength line may hold
_MTX_STRENGTH = re.compile(r"(?<![\w.,/-])(\d+(?:[.,]\d+)?)(?:\s*mg)?(?![\w.,%/-])", re.I)
_MTX_FORM = re.compile(r"(?<![A-Za-z])(?:tab|tabs|tablet|tablets)(?![A-Za-z])\.?", re.I)
# The name part of a bare-strength line is ONLY a known methotrexate name: the generic, or a brand the table maps to
# methotrexate alone (closed list, read from the table's brands and brand_ingredients; a test checks it against the table)
_MTX_NAMES = frozenset((
    "aiitrex", "alltrex", "auratrex", "b trax", "beltrax", "biotrexate", "caditrex", "cytotrex",
    "davaindia methotrexate", "dermatrax", "dermotrex", "duce", "ethitrex", "extrate", "folitrax", "folitrax lp",
    "gerate", "glasitrex", "hitrex", "imotrax", "imusis", "imutaj", "imutrex", "leetrexate", "mecan", "meditrex",
    "merex", "metatrex", "meth", "methate", "methest", "metho ml", "methocel", "methocip", "methofast", "methorex",
    "methosis", "methotex", "methotin", "methotrexate", "metrex", "mevotrex", "mexate", "mext", "mtrex", "mtx",
    "mtxe", "mxte", "nanotrax", "neotrexate", "neoturn", "nidtrex", "noltrexate", "oncotrex", "oxate", "plastomet",
    "psoriax", "psorwin", "ra mex", "remtrex", "rextop", "rhutrax", "rhutrex", "roxate", "trex", "trexglo", "trexjoy",
    "trexo", "trexopar", "trexova", "unitrexate", "vibzi", "zexate",
))


def _mtx_bare_strength(text, dose):
    """Bare-strength read: True only when the line is ONE known methotrexate name (generic or table brand), one strength
    number of 2.5 to 25 (with or without mg) and form words (tab, tabs, tablet, tablets, tab.), and the dose
    field is empty, "1" or "1 tab". Any other word, number or punctuation anywhere on the line means not low dose."""
    d = (str(dose).strip().lower() if dose else "")
    if d and not re.fullmatch(r"1(?:\s+tab)?", d):
        return False
    t = str(text or "").strip()
    nums = _MTX_NUM.findall(t)
    st = list(_MTX_STRENGTH.finditer(t))
    if len(nums) != 1 or len(st) != 1:
        return False
    v = float(st[0].group(1).replace(",", "."))
    if not 2.5 <= v <= 25:
        return False
    parts = [_MTX_FORM.sub(" ", t[:st[0].start()]), _MTX_FORM.sub(" ", t[st[0].end():])]
    parts = [" ".join(x.lower().split()) for x in parts]
    if sum(1 for x in parts if x) != 1:  # the name is on one side of the strength, the other side holds nothing
        return False
    return next(x for x in parts if x) in _MTX_NAMES


def methotrexate_low_dose(text, dose=None, other=None):
    """Allow list. A methotrexate line (the dose field included) is low dose only when
    A. it has a weekly expression (weekly, once a week, every week, per week, /week, /wk, every <weekday>, on <weekday>s,
       q week, qwk), every stated strength is 30 mg or less, and it has no daily or course token of any kind (daily is
       checked before weekly: "daily for a week" and "x 7 days a week" are not low dose); or
    B. the line is one known methotrexate name (the generic or a brand the table maps to methotrexate), one strength number
       (2.5 to 25, with or without mg) and form words (tab, tabs, tablet, tablets, tab.): any other word, number or
       punctuation anywhere means not low dose; the dose field is empty, "1" or "1 tab".
    Everything else is not low dose and the folic acid alert stays. A unit g, gm, gms, mg/m2, mg/kg, high dose, oncology,
    intravenous or intrathecal wording, and an injection without weekly wording are never low dose. `other` holds the
    words the checker added (matched product, form): an injection form among them keeps the alert unless weekly."""
    t = " ".join(str(x) for x in (text, dose) if x)
    if not t.strip() or _MTX_HIGH.search(t) or _MTX_UNKNOWN_UNIT.search(t):
        return False
    # the line's route and form fields and the matched product count as part of the line for the high-dose and unit
    # checks on every path, weekly included: route iv, intravenous or intrathecal keeps the alert
    if other and (_MTX_HIGH.search(str(other)) or _MTX_UNKNOWN_UNIT.search(str(other))):
        return False
    wk = _MTX_WEEKLY.search(t)
    if wk:
        mg = [float(v.replace(",", ".")) for v in _MTX_MG.findall(t)]
        nums = [float(v.replace(",", ".")) for v in _MTX_NUM.findall(_MTX_WEEKLY.sub(" ", t))]
        if any(x > 30 for x in mg + nums):
            return False
        return not _MTX_DAILY.search(_MTX_WEEKLY.sub(" ", t))
    # the line's route and form fields and the matched product count as part of the line for the high-dose and unit checks
    # (route iv, intravenous or intrathecal keeps the alert); the same check also runs before the weekly path
    if other and (_MTX_HIGH.search(str(other)) or _MTX_UNKNOWN_UNIT.search(str(other))):
        return False
    if _MTX_INJ.search(t) or (other and _MTX_INJ.search(str(other))):  # an injection form of the matched product
        return False
    return _mtx_bare_strength(text, dose)


def line_excluded(tokens, drug_line_mols, written, dose=None):
    """table rows with an `unless_line` flag in evidence: True when the line holding the named drug is excluded:
    `ors` = an oral rehydration salt line (potassium chloride + sodium chloride + glucose or sodium citrate, the ORS
    molecule, or the words ORS / oral rehydration / Electral); `ddci` = levodopa with a decarboxylase inhibitor
    (carbidopa as an ingredient, or benserazide or a co-careldopa brand written on the line); `lowdose` =
    low-dose methotrexate (methotrexate_low_dose of the written words and the line's dose)."""
    text = " ".join(str(w) for w in (written or ()) if w)
    for kind, drug in tokens:
        if kind == "lowdose":
            # the line is what was written (first of the written words); the others are the matched product, generic and
            # form words added by the checker, which would only repeat the name and the strength
            ws = [str(w) for w in (written or ()) if w]
            if ws and methotrexate_low_dose(ws[0], dose, " ".join(ws[1:])):
                return True
            continue
        if kind == "ors":
            if 6450 in drug_line_mols or ({630, 706} <= drug_line_mols and (358 in drug_line_mols or 1260 in drug_line_mols)) \
                    or _ORS_WORDS.search(text):
                return True
        elif kind == "ddci":
            if _DDCI_MOL in drug_line_mols or _DDCI_WORDS.search(text):
                return True
    return False


def _b(v):
    """A table flag ('signed', 'review_v'): the pack holds the strings "true" / "false" and, on some rows, booleans. Only True
    or the string "true" (any case, any spacing) is true; everything else - "false", "", None, a stray value - is False, so a
    truthiness test on the result can never read the string "false" as true."""
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() == "true"


def _split(v):
    return [x for x in (v or "").split(";") if x]


def _read(table_dir, name, required=True):
    path = os.path.join(table_dir, name)
    if not os.path.exists(path):
        if required:
            raise ValueError("table folder %s lacks %s" % (table_dir, name))
        return []
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def discover_table_dir(repo_root):
    """DDI_TABLE_DIR > data/tables/CURRENT > data/tables/STAGING > newest ddi-table-v0.9-*; None if none."""
    env = os.environ.get("DDI_TABLE_DIR")
    if env and os.path.isfile(os.path.join(env, "RELEASE.json")):
        return env
    base = os.path.join(repo_root, "data", "tables")
    for ptr in ("CURRENT", "STAGING"):
        pf = os.path.join(base, ptr)
        if os.path.isfile(pf):
            with open(pf) as f:
                d = os.path.join(base, f.read().strip())
            if os.path.isfile(os.path.join(d, "RELEASE.json")):
                return d
    if os.path.isdir(base):
        cands = sorted(x for x in os.listdir(base) if x.startswith("ddi-table-v0.9-")
                       and os.path.isfile(os.path.join(base, x, "RELEASE.json")))
        if cands:
            return os.path.join(base, cands[-1])
    return None


def _bad_rows(kind, rows):
    if rows:
        raise ValueError("%s: %d bad row(s): %s%s" % (kind, len(rows), "; ".join(rows[:20]),
                                                      " ..." if len(rows) > 20 else ""))


Rule = namedtuple("Rule", "n kinds local partner note forms strength", defaults=(None, ""))
_PRODUCT_WORDS = {  # product words that name a SPECIFIC product (not just a site); each -> its word forms
    "troche": ("troche", "troches"), "troches": ("troche", "troches"),
    "lozenge": ("lozenge", "lozenges"), "lozenges": ("lozenge", "lozenges"),
    "pastille": ("pastille", "pastilles"), "pastilles": ("pastille", "pastilles"),
}
_HINTS = {"mouth": "mouth_throat", "throat": "mouth_throat", "mouth_throat": "mouth_throat", "eye": "eye",
          "ophthalmic": "eye", "ear": "ear", "otic": "ear", "nose": "nose", "nasal": "nose", "vaginal": "vaginal",
          "skin": "skin", "topical": "skin", "wound": "wound"}


def _parse_local_form(text, ctx):
    """ENGINE-FIX9: 'troche/lozenge (mouth)', 'oral gel; vaginal', 'eye drops 10%', 'vaginal; transdermal'.
    Split on ';' and '/'; a parenthesised word is a kind HINT that must agree with the product words.
    -> (parts [(kind, product_words|None)], transdermal, strength text). Unclassifiable -> ValueError."""
    hints = set()
    for h in re.findall(r"\(([^)]*)\)", text):
        hk = _HINTS.get(h.strip().lower())
        if hk is None:
            raise ValueError("%s: kind hint (%s) is not a local kind" % (ctx, h))
        hints.add(hk)
    bare = re.sub(r"\([^)]*\)", " ", text)
    strength = ", ".join(re.findall(r"\d+(?:\.\d+)?\s*%", bare))
    parts, transdermal = [], False
    for ph in (x.strip() for x in re.split(r"[;/]", bare) if x.strip()):
        rt = normalise_form(ph)[1]
        if rt in LOCAL_ROUTES:
            pw = {w for t in _toks(ph) for w in _PRODUCT_WORDS.get(t, ())}
            parts.append((rt, frozenset(pw) if pw else None))
        elif rt == "transdermal" and "ring" not in _toks(ph):
            transdermal = True
        else:
            raise ValueError("%s: local_form part %r is not a local kind or transdermal" % (ctx, ph))
    if not parts:
        raise ValueError("%s: local_form %r names no local kind" % (ctx, text))
    for hk in hints:
        for k, _ in parts:
            if k != hk:
                raise ValueError("%s: kind hint (%s) disagrees with the product words (%s)" % (ctx, hk, k))
    return parts, transdermal, strength


# ===== the V1 local rule, whole and final ==================================================
# A line is silenced as local ONLY when BOTH hold: (1) its local kind is KNOWN from the item's own structured data
# (form_source formulary_code / formulary_exact / request: form or route value in STRUCTURED_LOCAL) or from a word of
# LINE_WORDS (form_source line_word); (2) EVERY ingredient is in the ATC local set of that kind (Engine._is_local_drug).
# Everything else ALERTS. No name stripping, no tokenizer inference.
LINE_WORDS = {
    "cream": "skin", "ointment": "skin", "lotion": "skin", "shampoo": "skin", "for external use": "skin",
    "soap": "skin", "body wash": "skin", "bodywash": "skin", "face wash": "skin", "facewash": "skin",
    "hand wash": "skin", "handwash": "skin",
    "eye drops": "eye", "ophthalmic": "eye", "ear drops": "ear", "otic": "ear",
    "nasal spray": "nose", "nasal drops": "nose",
    "pessary": "vaginal", "vaginal cream": "vaginal", "vaginal tablet": "vaginal",
    "mouthwash": "mouth_throat", "gargle": "mouth_throat",
}
STRUCTURED_LOCAL = dict(LINE_WORDS)  # the enumerated local list for structured form / route values
STRUCTURED_LOCAL.update({
    "topical": "skin", "cutaneous": "skin", "skin": "skin", "external": "skin",
    "local": "skin", "locally": "skin", "on skin": "skin", "to skin": "skin",
    "on the skin": "skin", "to the skin": "skin", "local application": "skin",
    "topical application": "skin", "local use": "skin", "external use": "skin", "topical bath": "skin",
    "eye": "eye", "eye ointment": "eye", "ear": "ear", "nose": "nose", "nasal": "nose",
    "vaginal": "vaginal", "mouth wash": "mouth_throat", "oral gel": "mouth_throat", "mouth gel": "mouth_throat",
    "oromucosal": "mouth_throat", "oropharyngeal": "mouth_throat", "lozenge": "mouth_throat", "lozenges": "mouth_throat",
    "troche": "mouth_throat", "troches": "mouth_throat", "pastille": "mouth_throat", "pastilles": "mouth_throat",
    "wound": "wound",
})
_PLAIN_FORMS = frozenset({"gel", "solution", "suspension", "drops", "spray", "paste", "powder", "liquid", "foam", "emulsion", ""})
FORM_SOURCES = frozenset({"formulary_code", "formulary_exact", "request", "line_word", "none"})
APPLIES_NOTE = "Applies if the medicine is taken by mouth or injection. Ignore for skin, eye or ear products."
# r20c/r20d: a condition's own wording, naming the drug; used only when that drug's line is the unknown one (else
# APPLIES_NOTE; '' / systemic_only: always APPLIES_NOTE)
APPLIES_NOTE_BY_COND = {
    "oral_only": "Applies if {drug} is taken by mouth. Ignore if it is an injection or a skin, eye or ear product.",
    "solid_oral_only": "Applies if {drug} is taken by mouth as a tablet, capsule or lozenge. Ignore liquids and "
                       "injections of it; powders and sachets are not decided and the alert stays.",
    # the potassium chloride rows read powders, sachets, granules, ORS and liquids as non-solid (see _fcm)
    "solid_oral_only_kcl": "Applies if {drug} is taken by mouth as a tablet or capsule. Ignore liquids, powders, sachets, "
                           "granules, oral rehydration salts and injections of it.",
    "iv_only": "Applies if {drug} is given intravenously.",
}
_STRENGTH = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:%|mg|mcg|g|ml)?(?=\s|$)")


def _norm_val(v):
    t = unicodedata.normalize("NFKC", str(v or "")).lower().replace("_", " ")
    t = _STRENGTH.sub(" ", t)
    return " ".join(t.replace("-", " ").split())


def _local_vocab():
    """(line words, structured list, route-kind words) with the grading v2 additions when their flags are on."""
    from . import grading
    words, structured, rk = LINE_WORDS, STRUCTURED_LOCAL, frozenset()
    tp = grading.policy()["topical"]
    if grading.on("topical_line_words_v2"):
        words = dict(LINE_WORDS, **{k: v for k, v in tp["line_words_v2"].items()})
        structured = dict(STRUCTURED_LOCAL, **{k: v for k, v in tp["line_words_v2"].items()})
        rk = frozenset(tp["route_kind_words"])
    if grading.on("topical_route_as_form_source"):
        structured = dict(structured, **tp["routes_v2"])
    return words, structured, rk


def line_local_kind(form, route, form_source="none"):
    """The line's KNOWN local kind, or None (not known -> the line alerts). See the rule above.
    GRADING (topical_route_as_form_source): for a form word read from the text that names no kind ('drops', 'spray',
    'gel' with a route, a plain dosage form), a local route gives the kind; it is a SOURCE, not only a veto."""
    from . import grading
    src = form_source if form_source else "none"  # a missing form_source is 'none' (fail-safe, never 'request')
    if src not in FORM_SOURCES or src == "none":
        return None
    words, structured, rk = _local_vocab()
    f, r = _norm_val(form), _norm_val(route)
    if src == "line_word":
        k = words.get(f)
        if not k and r and grading.on("topical_route_as_form_source") and (f in rk or f in _PLAIN_FORMS):
            nr = normalise_route(route)
            k = structured.get(r) or (nr if nr in LOCAL_ROUTES else None)
        cands = [k] if k else []
    else:
        cands = [k for k in (structured.get(f), structured.get(r)) if k]
    if not cands or len(set(cands)) != 1:
        return None
    # a value that classifies as a SYSTEMIC route or a solid oral/injectable form contradicts the local kind, and so
    # does any form word that is neither in the list nor a plain dosage-form word ('xr', 'depo', 'patch', ...)
    if (form or "").strip() and f not in structured:
        if f not in _PLAIN_FORMS and f not in rk:
            return None
        solid, rt = normalise_form(form)
        if solid is True or rt in _SYSTEMIC:
            return None
    if (route or "").strip() and r not in structured:
        # a non-empty route outside the enumerated list contradicts the form unless it normalises to the
        # SAME local kind; injection sites, 'unknown', 'NA', '?' and every systemic route -> not local
        if normalise_route(route) != cands[0]:
            return None
    return cands[0]


_KCL_WRITTEN_NONSOLID = re.compile(r"\b(?:ors|oral rehydration|rehydration salts?|electral|rtd|liquid|syrup|solution|"
                                   r"suspension|elixir|drops|powder|powders|sachets?|granules?)\b", re.I)
# Potklor or Kesol followed by a volume (N ml), with or without a frequency, is liquid potassium chloride
_KCL_LIQUID_BRAND = re.compile(r"\b(?:potklor|kesol)\b[^0-9]{0,6}\d+(?:[.,]\d+)?\s*ml\b", re.I)
_KCL_WRITTEN_SOLID = re.compile(r"\b(?:tablets?|tabs?|capsules?|caps?|caplets?|er|sr|xl|cr|retard|durules)\b", re.I)


def _fcm(cond, form, route, er, drug=None, written=None):
    """form_condition_met for check(): a line that is local-looking or of unknown form can never make a condition
    'not met' (None -> the alert stays). drug: the molecule the condition is judged on (a potassium chloride
    powder, sachet, granule or ORS line does not meet solid_oral_only). A potassium chloride line WRITTEN as an
    oral rehydration salt or a liquid ("ORS", "Electral", "Oral rehydration salts", "Potklor Liquid") with no solid word
    does not meet it either, whatever form the table gives the line."""
    if drug == _KCL_MOL and cond == "solid_oral_only":
        ts = set(_toks(form))
        if ts & _NONSOLID_KCL and not ts & _SOLID:
            return False
        text = " ".join(str(w) for w in (written or ()) if w)
        if not ts & _SOLID and (_KCL_WRITTEN_NONSOLID.search(text) or _KCL_LIQUID_BRAND.search(text)) \
                and not _KCL_WRITTEN_SOLID.search(text):
            return False
    if er in LOCAL_ROUTES or er == UNKNOWN:
        return None
    return form_condition_met(cond, form, route)

GENERIC_MAJOR_TEXT = "Major interaction. Review before prescribing together."
DUPLICATE_THERAPY = "flag:duplicate_therapy"          # evidence token of a pair row: two medicines of one therapy
DUPLICATE_THERAPY_TEXT = "two medicines of the same therapy on one prescription (duplicate therapy)"


from . import grading as G  # noqa: E402
from . import topical_policy as TP  # noqa: E402
from . import context_rules as CR  # noqa: E402
from . import india_practice as IP  # noqa: E402
from . import fda_crosscheck as FX  # noqa: E402
from . import class_fallback as CF  # noqa: E402


class Engine:
    accepts_context = True

    def __init__(self, table_dir):
        t0 = time.perf_counter()
        self.table_dir = table_dir
        rel_path = os.path.join(table_dir, "RELEASE.json")
        if not os.path.exists(rel_path):
            raise ValueError("incomplete release (no RELEASE.json): %s" % table_dir)
        with open(rel_path, encoding="utf-8") as f:
            rel = json.load(f)
        self.table_id = rel["table_id"]
        self.refuted = bool(rel.get("refuted", False))
        mols = _read(table_dir, "molecules.csv")
        self.mol_names = {int(r["mol_id"]): r["preferred_name"] for r in mols}
        self.on_formulary = sorted(int(r["mol_id"]) for r in mols
                                   if r.get("on_formulary", "").strip().lower() == "true")
        # rows stay raw csv dicts until first looked up (lazy build keeps cold load low);
        # _rec() turns a raw row into the final record and caches it. "grade" is valid in both forms.
        self._pairs = {}
        bad = []
        pair_rows = _read(table_dir, "pairs.csv")
        # the table's own header: every column reaches the answer (engine.emit), whether or not the engine reads it
        self.pair_columns = tuple(c for c in (pair_rows[0] if pair_rows else ()) if c is not None)
        for n, r in enumerate(pair_rows, start=2):
            a, b = int(r["mol_a"]), int(r["mol_b"])
            fcd = r.get("form_condition_drug")
            if (a > b or r["grade"] not in GRADE_VOCAB or r.get("form_condition", "") not in COND_VOCAB
                    or r.get("action", "") not in ACTION_VOCAB or (fcd and not fcd.strip().isdigit())):
                bad.append("pairs.csv line %d (%s,%s) grade=%r form_condition=%r action=%r drug=%r" % (
                    n, r["mol_a"], r["mol_b"], r["grade"], r.get("form_condition"), r.get("action"), fcd))
                continue
            self._pairs[(a, b)] = r
        _bad_rows("pairs.csv invalid", bad)
        self.pairs_in_table = len(self._pairs)
        rules = _read(table_dir, "class_rules.csv", False)
        _bad_rows("class_rules.csv invalid", ["rule %s grade=%r" % (r.get("rule_id"), r.get("grade"))
                                              for r in rules if r.get("grade") not in GRADE_VOCAB])
        self.class_expanded = self._expand_class_rules(mols, rules)
        self.local_rules, self.local_rules_source = self._load_local_rules(table_dir, mols)
        self.merged = self._load_merged_ids(table_dir)
        self.vka_inherited = self._inherit_vka()
        self.iron_inherited = self._inherit_iron()
        self.calcium_inherited = self._inherit_iron(_CALCIUM_SOURCES, _CALCIUM_HEIRS, "calcium_capped")
        # a calcium salt now holds the calcium rows: the iron salts take the iron row of a calcium salt where they have none (second pass)
        self.iron_inherited.update(self._inherit_iron())
        self.vite_inherited = self._inherit_iron(_VITE_SOURCES, _VITE_HEIRS, "vite_capped")
        self.zinc_inherited = self._inherit_iron(_ZINC_SOURCES, _ZINC_HEIRS, "zinc_capped")
        self.lng_inherited = self._inherit_iron(_LNG_SOURCES, _LNG_HEIRS, "lng_capped")
        by_nm = {n.strip().lower(): m for m, n in self.mol_names.items()}
        self.family = {}   # fix 10 (M3): a salt -> its family substance; one product read under both names alerts a partner once
        for srcs_, heirs_ in ((_CALCIUM_SOURCES, _CALCIUM_HEIRS), (_IRON_SOURCES, _IRON_HEIRS), (_VITE_SOURCES, _VITE_HEIRS), (_ZINC_SOURCES, _ZINC_HEIRS)):
            if srcs_[0] in by_nm:
                for h in heirs_:
                    if h in by_nm:
                        self.family[by_nm[h]] = by_nm[srcs_[0]]
        iron_id = {n.strip().lower(): m for m, n in self.mol_names.items()}.get("iron")
        if iron_id is not None:         # an iron salt's pair mirrors iron's pair with a calcium salt, which is not capped where calcium's is not
            for nk, partner in self.iron_inherited.items():
                sk = (partner, iron_id) if partner < iron_id else (iron_id, partner)
                if nk in self.iron_capped and sk in self.calcium_uncapped:
                    self.iron_capped.discard(nk)
        self.predicted = predicted.load()  # signed limits for predicted facts (none are compiled yet)
        self.signed_set = [
            {"mol_a": int(r["mol_a"]), "mol_b": int(r["mol_b"]), "signed_grade": r["signed_grade"]}
            for r in _read(table_dir, "signed_set.csv", False)]
        self.load_ms = (time.perf_counter() - t0) * 1000.0

    def _inherit_vka(self):
        """fix4 (D-220): acenocoumarol inherits every warfarin pair row, at the same grade with the same action text and evidence,
        for each partner where the table holds no acenocoumarol row of its own.  A row of its own is kept when it is as grave as
        warfarin's or graver (aspirin: contraindicated against warfarin's major); one that grades the pair LOWER than warfarin's
        (fluconazole moderate against major, clopidogrel minor against major) is replaced by the warfarin row, because the ruling
        is that the two drugs are graded alike.  An explicit 'none' row is a reviewed statement and is kept.
        -> {pair key: (partner mol_id, 'added' | 'raised')}."""
        by_name = {n.strip().lower(): m for m, n in self.mol_names.items()}
        src, heir = by_name.get(_VKA_SOURCE), by_name.get(_VKA_HEIR)
        out = {}
        if src is None or heir is None:
            return out
        for k in sorted(self._pairs):
            if src not in k:
                continue
            partner = k[0] if k[1] == src else k[1]
            if partner == heir:
                continue
            nk = (partner, heir) if partner < heir else (heir, partner)
            row = self._pairs[k]
            own = self._pairs.get(nk)
            how = "added"
            if own is not None:
                if (not VKA_RAISE_OWN_ROWS or _VKA_ORDER.get(own["grade"], 9) <= _VKA_ORDER.get(row["grade"], 9)
                        or own["grade"] == "none"):
                    continue
                how = "raised"
            nr = dict(row)
            if "mol_a" in nr:
                nr["mol_a"], nr["mol_b"] = str(nk[0]), str(nk[1])
            nr["name_a"], nr["name_b"] = self.mol_names.get(nk[0], ""), self.mol_names.get(nk[1], "")
            self._pairs[nk] = nr
            out[nk] = (partner, how)
        return out

    def _inherit_iron(self, sources=None, heirs=None, capped_attr="iron_capped"):
        """7.0.2: each oral iron salt (_IRON_HEIRS) takes, for every partner where the table holds no row of its own, the row of
        `iron`, same grade, action text and evidence, and (fix 3) the same display cap: a pair that is capped for iron is capped
        for the heir (self.iron_capped). A row of its own is always kept, an explicit 'none' too. -> {pair key: partner mol_id}."""
        self.inherit_grade_changes = getattr(self, "inherit_grade_changes", [])
        by_name = {n.strip().lower(): m for m, n in self.mol_names.items()}
        srcs = [by_name[n] for n in (sources or _IRON_SOURCES) if n in by_name]
        out = {}
        capped = getattr(self, capped_attr, None) or set()
        setattr(self, capped_attr, capped)
        if not srcs:
            return out
        uncapped = set()
        calcium = capped_attr == "calcium_capped"
        if calcium:
            self.calcium_uncapped = uncapped
        for hn in (heirs or _IRON_HEIRS):
            heir = by_name.get(hn)
            if heir is None:
                continue
            best = {}
            for k in sorted(self._pairs):
                for src in srcs:
                    if src not in k:
                        continue
                    partner = k[0] if k[1] == src else k[1]
                    row = self._pairs[k]
                    if partner == heir or row.get("grade") == "none":
                        continue
                    if calcium and self.mol_names.get(partner, "").strip().lower() in _CALCIUM_NOT_INHERITED:
                        continue
                    if partner not in best or _VKA_ORDER.get(row["grade"], 9) < _VKA_ORDER.get(best[partner]["grade"], 9):
                        best[partner] = row
            for partner, row in best.items():
                nk = (partner, heir) if partner < heir else (heir, partner)
                if nk in self._pairs:
                    if calcium and nk in caps.ABSORPTION_PAIRS and (((partner, srcs[0]) if partner < srcs[0] else (srcs[0], partner))
                                                                     not in caps.ABSORPTION_PAIRS):
                        uncapped.add(nk)    # fix 8 (B3): a calcium salt's own pair is not capped where calcium's pair is not (calcium carbonate + levothyroxine)
                    continue
                nr = dict(row)
                if "mol_a" in nr:
                    nr["mol_a"], nr["mol_b"] = str(nk[0]), str(nk[1])
                nr["name_a"], nr["name_b"] = self.mol_names.get(nk[0], ""), self.mol_names.get(nk[1], "")
                ceil = INHERIT_GRADE_CEILING
                if calcium:
                    ceil = _CALCIUM_PARTNER_CEILING.get(self.mol_names.get(partner, "").strip().lower(), ceil)
                if _VKA_ORDER.get(nr.get("grade"), 9) < _VKA_ORDER[ceil]:
                    self.inherit_grade_changes.append((hn, self.mol_names.get(partner, ""), nr["grade"], ceil))
                    nr["grade"] = ceil
                self._pairs[nk] = nr
                out[nk] = partner
                sk = (partner, srcs[0]) if partner < srcs[0] else (srcs[0], partner)
                if sk in caps.ABSORPTION_PAIRS and sk not in getattr(self, "calcium_uncapped", ()):
                    capped.add(nk)
        return out

    def _resolve_spec(self, spec, mols, ctx="", allow_any=False, strict=True):
        """'1;2;class:maoi;atc:C07' -> frozenset of mol_ids, or None for 'any'/'*'. STRICT: an empty
        spec, a non-int id, an id not in molecules.csv, or a class:/atc: selector that resolves to
        no molecule is a load error naming the row (never a silent skip)."""
        spec = (spec or "").strip()
        if not spec:
            raise ValueError("%s: empty selector" % ctx)
        if spec.lower() == "any" and allow_any:
            return None
        if spec == "*" and not strict:
            return None
        known = {int(r["mol_id"]) for r in mols}
        out = set()
        for part in (x.strip() for x in spec.split(";") if x.strip()):
            if part in ("class:", "atc:") or part.rstrip() in ("class:", "atc:") or not part.split(":", 1)[-1].strip():
                raise ValueError("%s: empty selector %r" % (ctx, part))
            if part.startswith("class:"):
                tag = part[6:]
                hit = {int(r["mol_id"]) for r in mols if tag in _split(r.get("class_tags"))}
            elif part.startswith("atc:"):
                pre = part[4:].upper()
                hit = {int(r["mol_id"]) for r in mols
                       if any(c.upper().startswith(pre) for c in _split(r.get("atc_codes")))}
            else:
                if not (part.isascii() and part.isdigit()):
                    raise ValueError("%s: %r is not a mol_id (ASCII digits only)" % (ctx, part))
                if int(part) not in known:
                    raise ValueError("%s: mol_id %s is not in molecules.csv" % (ctx, part))
                hit = {int(part)}
            if not hit:
                raise ValueError("%s: selector %r resolves to no molecule" % (ctx, part))
            out |= hit
        if not out:
            raise ValueError("%s: empty selector" % ctx)
        return frozenset(out)

    def _load_local_rules(self, table_dir, mols):
        """-> (rules, 'file'|'default'). A rule = (n, kinds, local_ids|None, partner_ids|None, note, form_words|None).
        The table file is STRICT (ENGINE-FIX8): any malformed row is a load error naming the row."""
        path = os.path.join(table_dir, "local_form_exceptions.csv")
        names = {}
        for r in mols:
            names.setdefault(r["preferred_name"].strip().lower(), []).append(int(r["mol_id"]))

        def by_name(*ns):
            return {m for n in ns for m in names.get(n, [])}

        def by_contains(*subs):
            return {int(r["mol_id"]) for r in mols if any(x in r["preferred_name"].lower() for x in subs)}

        def by_atc(*pre):
            return {int(r["mol_id"]) for r in mols if any(c.upper().startswith(p) for c in _split(r.get("atc_codes")) for p in pre)}

        def by_tag(tag):
            return {int(r["mol_id"]) for r in mols if tag in _split(r.get("class_tags"))}
        estro = (by_atc("G03C") | by_name("estradiol", "estriol", "estrone", "estrone sulfate", "mestranol", "quinestrol", "estropipate")
                | by_contains("conjugated estrogen", "estrogens, conjugated", "esterified estrogen", "estrogens, esterified"))
        self.mol_tags = {int(r["mol_id"]): frozenset(t.strip().lower() for t in _split(r.get("class_tags"))) for r in mols}
        self.mol_atc = {int(r["mol_id"]): tuple(c.strip().upper() for c in _split(r.get("atc_codes"))) for r in mols}
        if os.path.exists(path):
            fn = "local_form_exceptions.csv"
            rows = _read(table_dir, fn)
            with open(path, newline="", encoding="utf-8-sig") as fh:
                header = [h.strip() for h in next(csv.reader(fh), [])]
            if not rows:
                raise ValueError("%s: no rows (a header-only or empty file is an error)" % fn)
            rules = []
            if "local_kind" in header:  # format A: local_kind, local_match, partner_match, note (row number = n)
                for n, r in enumerate(rows, start=1):
                    ctx = "%s row %d" % (fn, n)
                    if None in r or any(r.get(c) is None for c in ("local_kind", "local_match", "partner_match")):
                        raise ValueError("%s: short or long row (field count differs from the header) or missing column" % ctx)
                    kinds = frozenset(k.strip() for k in r["local_kind"].split(";") if k.strip())
                    bad = kinds - set(LOCAL_KINDS)
                    if bad or not kinds:
                        raise ValueError("%s: unknown or empty local_kind %s" % (ctx, sorted(bad)))
                    rules.append((n, kinds, self._resolve_spec(r["local_match"], mols, ctx),
                                  self._resolve_spec(r["partner_match"], mols, ctx, strict=False, allow_any=True),
                                  r.get("note", ""), None))
                return [Rule(*t) for t in rules], "file"
            if "drug_local" in header:
                # format B (published by the knowledge track): item, drug_local (mol_ids), local_form (';' phrases),
                # partner (mol_ids / class: / atc: or 'any'), partner_scope, note, ... Exception n = the digits of `item`
                # (b1 -> 1). Every phrase of local_form must be a LOCAL kind or 'transdermal'; at least one local kind.
                for i, r in enumerate(rows, start=1):
                    ctx = "%s row %d (item %r)" % (fn, i, r.get("item"))
                    if None in r:
                        raise ValueError("%s: row has more fields than the header (unquoted ',' in a field?)" % ctx)
                    for c in ("item", "drug_local", "local_form", "partner"):
                        if c not in header:
                            raise ValueError("%s: missing column %s" % (fn, c))
                        if r.get(c) is None or not r[c].strip():
                            raise ValueError("%s: empty or missing %s" % (ctx, c))
                    m = re.fullmatch(r"[bB]([1-9][0-9]?)", r["item"].strip())
                    if not m:
                        raise ValueError("%s: item must be b1..b99" % ctx)
                    parts, transdermal, strength = _parse_local_form(r["local_form"], ctx)
                    partner = self._resolve_spec(r["partner"], mols, ctx, allow_any=True, strict=True)
                    drug = self._resolve_spec(r["drug_local"], mols, ctx)
                    # product words match only lines carrying one of them; a bare kind word matches the whole kind
                    bare_kinds = {k for k, pw in parts if pw is None}
                    if partner is None and transdermal:
                        bare_kinds.add("skin")  # 'vaginal; transdermal' x any: a skin estrogen is transdermal = systemic
                    if bare_kinds:
                        rules.append(Rule(int(m.group(1)), frozenset(bare_kinds), drug, partner, r.get("note", ""), None, strength))
                    for k, pw in parts:
                        if pw is not None:
                            rules.append(Rule(int(m.group(1)), frozenset({k}), drug, partner, r.get("note", ""), pw, strength))
                return rules, "file"
            raise ValueError("%s: unrecognised header %s" % (fn, header))
        # lead 20:58: MAO-B included, conservative (selegiline, rasagiline, safinamide = atc N04BD*; moclobemide if present)
        maoi = (by_tag("maoi") | by_atc("N06AF", "N06AG", "N04BD") | by_name("linezolid", "selegiline", "rasagiline", "safinamide", "moclobemide", "procarbazine")
                | by_contains("methylene blue", "methylthioninium"))
        maoi -= by_name("tedizolid")  # ENGINE-FIX7b: tedizolid is never in the MAOI set, whatever tag/ATC says
        rules = [
            # PRINCIPAL DEFAULT five rules + rule 6
            (1, frozenset({"eye"}), frozenset(by_name("timolol", "betaxolol", "levobunolol", "carteolol")),
             frozenset(by_name("verapamil", "diltiazem", "digoxin") | by_atc("C07")), "eye beta-blocker x CCB/digoxin/beta-blocker", None),
            (2, frozenset({"mouth_throat", "vaginal"}), frozenset(by_name("miconazole")),
             frozenset(by_name("warfarin", "acenocoumarol")), "miconazole x coumarin", None),
            (3, frozenset({"eye"}), frozenset(by_name("brimonidine")), frozenset(maoi), "brimonidine x MAOI", None),
            (4, frozenset({"eye"}), frozenset(by_name("phenylephrine")), frozenset(maoi),
             "phenylephrine x MAOI (strength unknown to the engine: all phenylephrine eye lines)", None),
            (5, frozenset({"vaginal", "skin"}), frozenset(estro), None, "vaginal/skin estrogens: systemic (transdermal) for all pairs", None),
            # clotrimazole troches/lozenges/pastilles are swallowed enough to interact
            (6, frozenset({"mouth_throat"}), frozenset(by_name("clotrimazole")),
             frozenset(by_name("tacrolimus", "ciclosporin", "cyclosporine", "sirolimus")),
             "clotrimazole troche/lozenge/pastille x tacrolimus, ciclosporin, sirolimus",
             frozenset({"troche", "troches", "lozenge", "lozenges", "pastille", "pastilles"})),
        ]
        return [Rule(*t) for t in rules], "default"

    # NOSE and MOUTH_THROAT lines are local only for LOCALLY ACTING molecules (by ATC, below); every other
    # molecule on such a line is systemic (note "not a locally acting drug"). SKIN: explicit systemic-by-design set
    # (word -> ATC prefixes; eye/ear/wound/vaginal never; estrogens are rule 5).
    LOCAL_ATC = {  # qualifying ATC prefixes per local kind
        "skin": ("D", "M02A"), "wound": ("D",), "eye": ("S01", "S03"), "ear": ("S02", "S03"),
        "vaginal": ("G01", "G02"),
        "nose": ("R01A", "D06", "D08", "S01A", "S02A", "S03A", "B05XA03", "B05CB01"),
        "mouth_throat": ("A01", "R02", "A07AA", "A07AC", "D01AA", "D06", "D08", "N01B"),
    }
    # systemic-use subgroups, EVERY kind (F1): a molecule with ANY code here is never locally acting
    NEVER_LOCAL_ATC = ("R01B", "D01B", "D05B", "D10B", "D11AH05", "D11AH07", "D11AH08", "D11AH10", "S01EC01", "S01EC05",
                       "S01LA01", "G02AB", "G02CB", "G02CX02")
    # nose / mouth only: a molecule with ANY code in a systemic group is not locally acting
    SYSTEMIC_ATC = ("A", "B01", "C", "H", "J", "L", "M01", "N", "P", "R03", "R06", "V03")
    SYSTEMIC_ATC_EXEMPT = ("A01", "A07AA", "A07AC", "C05A", "N01B")

    def _pair_mols(self):
        pm = getattr(self, "_pair_mol_set", None)
        if pm is None or getattr(self, "_pair_mol_n", -1) != len(self._pairs):
            pm = frozenset(m for k in self._pairs for m in k)
            self._pair_mol_set, self._pair_mol_n = pm, len(self._pairs)
        return pm

    def _is_local_drug(self, mol, kind):
        """In the ATC local set for this kind (systemic subgroups removed). A molecule NAMED as the local drug by an
        exception rule (b1-b6) counts as local so the rule decides."""
        if any(kind in r.kinds and r.local and mol in r.local for r in self.local_rules):
            return True
        codes = self.mol_atc.get(mol, ())
        if any(c.startswith(self.NEVER_LOCAL_ATC) for c in codes):
            return False
        if not any(c.startswith(self.LOCAL_ATC[kind]) for c in codes):
            return False
        if kind in ("nose", "mouth_throat"):
            return not any(c.startswith(self.SYSTEMIC_ATC) and not c.startswith(self.SYSTEMIC_ATC_EXEMPT) for c in codes)
        return True

    def _override(self, kind, ings):
        for r in self.local_rules:
            if r.partner is None and kind in r.kinds and r.forms is None and (r.local is None or any(m in r.local for m in ings)):
                return r.n
        return None

    def _exception(self, kind, local_mol, partner_mol, form_tokens=frozenset()):
        for r in self.local_rules:
            if (kind in r.kinds and (r.local is None or local_mol in r.local) and (r.partner is None or partner_mol in r.partner)
                    and (r.forms is None or form_tokens & r.forms)):
                return r
        return None

    def _load_merged_ids(self, table_dir):
        """-> {mol_id: representative (lowest id of its group)} for merged twins only (see the module note)."""
        pref = {m: " ".join((n or "").lower().split()) for m, n in self.mol_names.items()}
        by_name = {}
        for m, n in pref.items():
            if n:
                by_name.setdefault(n, []).append(m)
        links = {(ms[0], m) for ms in by_name.values() for m in ms[1:]}
        one_way = set()  # (a, b): a's preferred name is an alias of b
        path = os.path.join(table_dir, "aliases.csv")
        if os.path.exists(path):
            with open(path, newline="", encoding="utf-8-sig") as f:
                rd = csv.reader(f)
                head = next(rd, [])
                ia, im = head.index("alias_light"), head.index("mol_id")
                for row in rd:
                    for a in by_name.get(row[ia], ()):
                        b = int(row[im])
                        if a != b and b in pref:
                            one_way.add((a, b))
        links |= {(a, b) for a, b in one_way if (b, a) in one_way}
        root = {}

        def find(m):
            while root.get(m, m) != m:
                m = root[m]
            return m
        for a, b in sorted(links):
            x, y = find(a), find(b)
            if x != y:
                root[max(x, y)] = min(x, y)
            root.setdefault(min(x, y), min(x, y))
        return {m: find(m) for m in root}

    def _merge_alerts(self, alerts, line_info):
        """At most one alert per (line pair, molecule pair after merge); `alerts` order is preserved for the kept ones."""
        groups = {}
        for a in alerts:
            key = (tuple(sorted((a["line_a"], a["line_b"]))),
                   tuple(sorted(self.merged.get(m, m) for m in (a["mol_a"], a["mol_b"]))))
            groups.setdefault(key, []).append(a)
        # fix 10 (M3): a salt and its own source substance (calcium + calcium carbonate) on the same line pair, against the same partner, are one
        # alert (the higher grade, then the more specific name). Two different salts (calcium carbonate + calcium phosphate) stay two.
        for key in list(groups):
            lp, (x, y) = key
            for m, o in ((x, y), (y, x)):
                src = self.family.get(m)
                if src is None or src == o:
                    continue
                tk = (lp, tuple(sorted((src, o))))
                if tk in groups and tk != key and key in groups:
                    groups[tk].extend(groups.pop(key))
                    break
        content = {d["line_id"]: (d["form_known"], d["local_kind"] or "") for d in line_info}

        def pref(a, tier=False):
            text = (a["action_text"] or "").strip()
            return (RANK[a.get("stored_grade") or a["grade"]], RANK[a["grade"]] if tier else 0, -sum(m in self.family for m in (a["mol_a"], a["mol_b"])), a["signed"] is not True, text in ("", GENERIC_MAJOR_TEXT),
                    a["mol_a"], a["mol_b"],
                    # line CONTENT before the labels: default ids follow input order, and the API's alert_id hashes these
                    content[a["line_a"]], content[a["line_b"]], a["line_a"], a["line_b"])
        out = []
        for g in groups.values():
            # FIX18 / O7: a group that holds a parent molecule and one of its heirs (iron + ferric pyrophosphate) keeps the highest-graded alert, not the
            # heir's withheld minor (ties on the stored grade were broken in the heir's favour, hiding the parent's alert)
            mols = {m for a in g for m in (a["mol_a"], a["mol_b"])}
            tier = any(self.family.get(m) in mols for m in mols)
            best = min(g, key=lambda a: pref(a, tier))
            ids = sorted({a["id"] for a in g}, key=lambda i: tuple(map(int, i.split("-"))))
            if len(ids) > 1:
                best["merged_ids"] = ids
                # the rows folded into this alert keep their own grade, text and provenance: nothing is lost
                best["merged_rows"] = sorted(
                    ({k: v for k, v in a.items() if k not in ("merged_ids", "merged_rows")} for a in g if a is not best),
                    key=lambda a: (a["mol_a"], a["mol_b"], a["line_a"], a["line_b"]))
            out.append(best)
        return out

    def _expand_class_rules(self, mols, rules):
        by_tag = {}
        for r in mols:
            for t in _split(r.get("class_tags")):
                by_tag.setdefault(t, []).append(int(r["mol_id"]))
        hits = {}  # pair -> {grade: [(rule_id, signed, action_text)]}
        for rule in rules:
            signed = str(rule.get("signed", "")).strip().lower() == "true"
            for x in by_tag.get(rule["class_a"], []):
                for y in by_tag.get(rule["class_b"], []):
                    if x == y:
                        continue
                    k = (x, y) if x < y else (y, x)
                    if k in self._pairs:
                        continue
                    hits.setdefault(k, {}).setdefault(rule["grade"], []).append(
                        (rule["rule_id"], signed, rule.get("action_text", "")))
        order = ["contraindicated", "major", "moderate", "minor", "insufficient", "none"]
        for k, by_grade in hits.items():
            g = next(x for x in order if x in by_grade)
            # only the rules at the winning grade count; lower rules' ids are not appended
            win = sorted(set(by_grade[g]))
            signed = any(w[1] for w in win)
            self._pairs[k] = {
                "grade": g, "grade_basis": "class_rule_signed" if signed else "class_rule",
                "signed": signed, "rule_ids": [w[0] for w in win], "policy_id": None, "action": "",
                "action_text": win[0][2], "text_basis": None, "mechanism": "", "evidence": [], "form_condition": "",
                "form_condition_drug": None, "review_v": False,
                "name_a": self.mol_names.get(k[0], ""), "name_b": self.mol_names.get(k[1], "")}
        return len(hits)

    def _rec(self, k):
        r = self._pairs[k]
        if "mol_a" not in r:
            return r
        a, b = k
        fcd = (r.get("form_condition_drug") or "").strip()
        ev, ri = r.get("evidence"), r.get("rule_ids")
        rec = {
            "grade": r["grade"], "grade_basis": r.get("grade_basis", ""),
            "signed": _b(r.get("signed", "")), "rule_ids": [x for x in ri.split(";") if x] if ri else [],
            "policy_id": r.get("policy_id") or None, "action": r.get("action", ""),
            "action_text": r.get("action_text", ""), "text_basis": (r.get("text_basis") or "").strip() or None,
            "mechanism": r.get("mechanism", ""), "evidence": [x for x in ev.split(";") if x] if ev else [],
            "form_condition": r.get("form_condition", ""),
            "form_condition_drug": int(fcd) if fcd else None,
            "review_v": _b(r.get("review_v", "")),
            "route_dependence": r.get("route_dependence") or "",
            "unless_line": [(m.group(1), _UNLESS_MOL[m.group(1)]) for m in _UNLESS_LINE.finditer(r.get("evidence") or "")],
            "name_a": r.get("name_a") or self.mol_names.get(a, ""),
            "name_b": r.get("name_b") or self.mol_names.get(b, ""),
            "row": r,  # the raw pairs.csv row, for emission
        }
        self._pairs[k] = rec
        return rec

    def ungraded_only_mols(self):
        """Molecules that have table rows, none of which carries a grade (every row is 'insufficient')."""
        u = getattr(self, "_ungraded_only", None)
        if u is None:
            graded, ungraded = set(), set()
            for k, r in self._pairs.items():
                (ungraded if r["grade"] == "insufficient" else graded).update(k)
            u = self._ungraded_only = frozenset(ungraded - graded)
        return u

    def _ungraded(self, k, la, lb, na, nb):
        """The UNGRADED statement for a row that carries no grade. It has no 'grade' key: it is not an alert."""
        p = self._rec(k)
        na, nb = p["name_a"] or na, p["name_b"] or nb
        mech, route = p["mechanism"] or None, p.get("route_dependence") or None
        text = "UNGRADED: %s + %s. %s" % (
            na, nb, "Recorded mechanism: %s." % mech if mech else "A table row exists but records no mechanism text.")
        if route:  # a route-only row: a source may grade one route, so "no source" would be untrue
            text += " No severity is held for this pair as a whole; it depends on the route: %s." % route
        else:
            text += " No source in this table grades the severity of this pair."
        return self._carry(k, {
            "mol_a": k[0], "mol_b": k[1], "line_a": la, "line_b": lb, "name_a": na, "name_b": nb,
            "state": "ungraded", "severity": None, "source_grades_pair": None if route else False,
            "mechanism": mech, "route_dependence": route,
            "statement": text + " This is not a graded alert and does not mean the combination is safe."})

    def _carry(self, k, record):
        """record + the provenance fields and every other column of the pair's table row, scrubbed."""
        return carry(record, self.pair_columns, self._rec(k).get("row"))

    def _condition(self, k, norm, doses, i, j, ids_of):
        """(met, condition_text) of the row's route/dose condition for lines i and j; (None, None) without one."""
        p = self._rec(k)
        row = p.get("row") or {}

        def subject_of(drug):
            for m in k:
                if " ".join((self.mol_names.get(m) or p["name_a" if m == k[0] else "name_b"]).lower().split()) != drug:
                    continue
                ix = i if m in norm[i][1] else j
                _, ings, form, route, kind, er = norm[ix]
                local = bool(kind) or er in LOCAL_ROUTES or classify_form(form, route)["local"]
                return Subject(form, route, local, doses[ix], len(ings) == 1, ids_of[m] == 1)
            return None
        return evaluate(row.get("route_condition"), row.get("dose_condition"), subject_of)

    def _flagged(self, k, la, lb, na, nb, text):
        """The statement for a pair whose row carries a condition that is known not met. No 'grade' key."""
        p = self._rec(k)
        na, nb = p["name_a"] or na, p["name_b"] or nb
        return self._carry(k, {
            "mol_a": k[0], "mol_b": k[1], "line_a": la, "line_b": lb, "name_a": na, "name_b": nb,
            "state": "flagged_ungraded", "severity": None, "source_grades_pair": None,
            "mechanism": p["mechanism"] or None, "route_dependence": p.get("route_dependence") or None,
            "condition_evaluated": True, "condition_text": text,
            "statement": "FLAGGED, NOT GRADED: %s + %s. The table's graded warning is conditional and the condition "
                         "is not met by these lines. %s This does not mean the combination is safe." % (na, nb, text)})

    def lookup(self, a, b):
        """Pair record for the unordered pair, or None."""
        k = (a, b) if a < b else (b, a)
        return self._rec(k) if k in self._pairs else None

    def check(self, lines, context=None, timing=True):
        """Lines are identified by POSITION internally; line_id is only a label and must be
        unique (ValueError otherwise). A line whose form/route is LOCAL (skin, eye, ear, nose,
        mouth_throat, vaginal, wound) raises no interaction alert with any other line, whatever the
        grade, except pairs matched by the exception rules; skipped pairs are counted in
        suppressed.local_route and listed in suppressed_pairs with the local kind."""
        t0 = time.perf_counter()
        sup = {"insufficient": 0, "form_condition_not_met": 0, "same_line": 0, "local_route": 0}
        sp = []  # suppressed_pairs
        ungraded = []  # pairs whose row carries no grade
        ids = [str(ln["line_id"]) for ln in lines]
        if len(set(ids)) != len(ids):
            dup = sorted({i for i in ids if ids.count(i) > 1})
            raise ValueError("duplicate line_id: %s" % ", ".join(dup))
        # GRADING step 1: stopped lines and carried-forward lines that no longer count take part in no pair
        if not getattr(self, "_grading_names_registered", False):
            dose_rules.register_names(self.mol_names)
            self._grading_names_registered = True
        as_of = G._date(context.get("as_of")) if isinstance(context, dict) else None
        excluded, origin, kept_notes = [], {}, {}
        kept_lines = []
        for ln in lines:
            reason, lnote = G.line_exclusion(self, ln, as_of)
            if reason:
                excluded.append({"line_id": str(ln["line_id"]), "reason": reason, "text": G.EXCLUSION_TEXT[reason]})
                continue
            kept_lines.append(ln)
            origin[str(ln["line_id"])] = G.origin_of(ln)
            if lnote:
                kept_notes[str(ln["line_id"])] = lnote
        lines = kept_lines
        ids = [str(ln["line_id"]) for ln in lines]
        no_row = []  # (i, j, x, y): pairs with no table row (GRADING: not_assessed, then class fallback)
        lx_display = {}
        norm = []
        add_only = {}
        line_ovr = []
        line_atc = []
        line_info = []
        topical = set()  # line ids that are only a local product (engine.caps)
        kept = set()  # ids of alerts a local-form exception rule or the row's own local-form condition holds
        for i, ln in enumerate(lines):
            ings = {}
            own, addm = set(), set()
            for ing in ln.get("ingredients") or []:
                m = int(ing["mol_id"])
                ings.setdefault(m, ing.get("name") or self.mol_names.get(m, ""))
                if ing.get("match") == "brand_uid_add" or (ing.get("match") == "client_catalogue_add" and ing.get("catalogue_low")):
                    addm.add(m)             # fix 17 (D1): on the line only because a LOW map row or a table brand (uid) added it
                else:
                    own.add(m)
            if addm - own:
                add_only[str(ln["line_id"])] = addm - own
            form, route = ln.get("form"), ln.get("route")
            fs = ln.get("form_source") or "none"  # only an explicit 'request' counts as structured
            lk = line_local_kind(ln.get("form_word") or form if fs == "line_word" else form, route, fs)  # KNOWN local kind or None
            c = classify_form(form, route)
            kind, ovr, atc_note = None, None, None
            if lk:
                n_o = self._override(lk, ings)  # rule with partner 'any' (rule 5): an estrogen is SYSTEMIC for the line
                if n_o is not None:
                    ovr = (lk, ids[i], "local %s form, alert kept by exception %d" % (lk, n_o))
                elif TP.reclassified_systemic(self, lk, list(ings), list(ln.get("written") or ()) + [form], route):
                    atc_note = (lk, ids[i], "local %s form, alert kept: a systemic-by-design product (transdermal, rectal, "
                                            "nasal-systemic, sublingual or oromucosal)" % lk)
                elif ings and self._local_ok(lk, [m for m in ings if not (fs == "request" and m not in self._pair_mols())]):
                    # a STRUCTURED (request) local route ignores ingredients with no pair rows at all
                    kind = lk  # BOTH conditions hold: silenced as local (unless an exception rule keeps the pair)
                else:
                    atc_note = (lk, ids[i], "local %s form, alert kept: not a locally acting drug" % lk)
                er = lk
            else:
                er = UNKNOWN if c["route"] in LOCAL_ROUTES else c["route"]  # the tokenizer never decides 'local'
            form_known = bool(lk) or er in _SYSTEMIC or (c["solid"] is not None and er != UNKNOWN)
            line_ovr.append(ovr)
            line_atc.append(atc_note)
            line_info.append({"line_id": ids[i], "form_known": form_known, "local_kind": lk if kind else None})
            norm.append((ids[i], ings, form, route, kind, er))
            if ovr is None and (form or route or not G.on("topical_cap_needs_form_or_route")) \
                    and caps.topical_line(tuple(ln.get("written") or ()) + (form,), route, list(ings)):
                topical.add(ids[i])
        pairs, checked, alerts = self._pairs, 0, []
        holders = {}
        for ix, (lid, ings, _, _, kind, _) in enumerate(norm):
            for m in ings:
                holders.setdefault(m, []).append((lid, kind is not None))
        mol_lines = {m: len(hl) for m, hl in holders.items()}
        dups = []
        for m, hl in sorted(holders.items()):
            sysl = sorted(l for l, loc in hl if not loc)
            locl = sorted(l for l, loc in hl if loc)
            name = self._dup_name(m, norm)
            if len(sysl) > 1:
                dups.append({"mol_id": m, "name": name, "line_ids": sysl, "level": "warning",
                             "message": "same ingredient on more than one systemic line"})
            if locl and sysl:
                dups.append({"mol_id": m, "name": name, "line_ids": sorted(locl + sysl), "level": "info",
                             "message": "same ingredient in a local and a systemic product"})
            elif len(locl) > 1:
                dups.append({"mol_id": m, "name": name, "line_ids": locl, "level": "info",
                             "message": "same ingredient in more than one local product"})
        # systemic NSAID line + set-aside SKIN line with an NSAID (a different molecule) -> quiet notice
        for i, (lid_s, ings_s, _, _, kind_s, _) in enumerate(norm):
            if kind_s is not None:
                continue
            ns = sorted(m for m in ings_s if self._is_nsaid(m))
            if not ns:
                continue
            for j, (lid_l, ings_l, _, _, kind_l, _) in enumerate(norm):
                if kind_l != "skin":
                    continue
                nl = sorted(m for m in ings_l if self._is_nsaid(m))
                if any(a_ != b_ for a_ in ns for b_ in nl):
                    ms_ = sorted(set(ns) | set(nl))
                    dups.append({"mol_id": ms_[0], "name": self._dup_name(ms_[0], norm), "line_ids": sorted([lid_s, lid_l]),
                                 "level": "info", "kind": "same_class_topical", "mol_ids": ms_,
                                 "message": SAME_CLASS_TOPICAL_TEXT})
        # two different molecules whose table row is flagged as one therapy given twice (two proton-pump inhibitors):
        # a duplicate-therapy finding beside whatever the interaction row says
        for i, (lid_i, ings_i, _, _, kind_i, _) in enumerate(norm):
            for lid_j, ings_j, _, _, kind_j, _ in norm[i + 1:]:
                if kind_i is not None or kind_j is not None:
                    continue
                for x, y in sorted({(min(a_, b_), max(a_, b_)) for a_ in ings_i for b_ in ings_j if a_ != b_}):
                    row = pairs.get((x, y))
                    if row is None or DUPLICATE_THERAPY not in (row.get("evidence") or ()):
                        continue
                    dups.append({"mol_id": x, "name": "%s + %s" % (self._dup_name(x, norm), self._dup_name(y, norm)),
                                 "line_ids": sorted([lid_i, lid_j]), "level": "warning", "kind": "duplicate_therapy",
                                 "mol_ids": [x, y], "message": DUPLICATE_THERAPY_TEXT})
        for lid, ings, _, _, _, _ in norm:
            ms = sorted(ings)
            for i in range(len(ms)):
                for j in range(i + 1, len(ms)):
                    p = pairs.get((ms[i], ms[j]))
                    if p is not None and p["grade"] != "none":
                        sup["same_line"] += 1
        n = len(norm)
        doses = [ln.get("dose") for ln in lines]
        for i in range(n):
            lid_i, ings_i, form_i, route_i, kind_i, er_i = norm[i]
            for j in range(i + 1, n):
                lid_j, ings_j, form_j, route_j, kind_j, er_j = norm[j]
                for x, nx in ings_i.items():
                    for y, ny in ings_j.items():
                        if x == y:
                            continue
                        checked += 1
                        ki, kj = kind_i, kind_j
                        nts = [t for t in (line_atc[i], line_atc[j]) if t]
                        k = (x, y) if x < y else (y, x)
                        p = pairs.get(k)
                        if p is None:
                            no_row.append((i, j, x, y))
                            continue
                        if p["grade"] == "none":
                            continue
                        g = p["grade"]
                        if x < y:
                            la, fa, ra, lb, fb, rb = lid_i, form_i, route_i, lid_j, form_j, route_j
                            na, nb = nx, ny
                            era, erb = er_i, er_j
                        else:
                            la, fa, ra, lb, fb, rb = lid_j, form_j, route_j, lid_i, form_i, route_i
                            na, nb = ny, nx
                            era, erb = er_j, er_i
                        absorbed = None
                        prec = False
                        if ki or kj:
                            if ki and kj:
                                n_ex = None  # local x local: silent by rule
                            elif ki:
                                n_ex = self._exception(ki, x, y, set(_toks(norm[i][2])) | set(_toks(norm[i][3])))
                            else:
                                n_ex = self._exception(kj, y, x, set(_toks(norm[j][2])) | set(_toks(norm[j][3])))
                            if n_ex is None and not (ki and kj) and g in ALERT_GRADES:
                                # ENGINE-FIX7: the pair's own form_condition beats the local rule when the
                                # line of form_condition_drug is the local line and MEETS it
                                pc = self._rec(k)
                                cond0 = pc["form_condition"]
                                if cond0:
                                    drug0 = pc["form_condition_drug"]
                                    loc_mol, loc_idx = (x, i) if ki else (y, j)
                                    if drug0 in (None, loc_mol):
                                        lf = norm[loc_idx][2]
                                        prec = local_form_meets(cond0, lf)
                            lx = None
                            if n_ex is None and not prec and not (ki and kj) and g in ALERT_GRADES:
                                lx = TP.lx_rule(self, ki or kj, x if ki else y, y if ki else x)
                            if n_ex is None and not prec and lx is None:
                                sup["local_route"] += 1
                                lk = "+".join(sorted({ki, kj} - {None}))
                                d = self._sp(k[0], k[1], la, lb, g, "local_route", lk)
                                d.update(self._condition_fields(*self._condition(k, norm, doses, i, j, mol_lines)))
                                sp.append(self._carry(k, d))
                                continue
                            if lx is not None:
                                absorbed = "local %s form, alert kept by local-product exception %s" % (ki or kj, lx[0])
                                lx_display[(k, la, lb)] = lx
                            else:
                                absorbed = (PRECEDENCE_NOTE if prec else
                                            "local %s form, alert kept by exception %d%s" % (
                                            ki or kj, n_ex.n, " (%s)" % n_ex.strength if n_ex.strength else ""))
                            nts.append((ki or kj, lid_i if ki else lid_j, absorbed))
                        if g not in ALERT_GRADES:
                            sup["insufficient"] += 1
                            cf = self._condition_fields(*self._condition(k, norm, doses, i, j, mol_lines))
                            sp.append(self._carry(k, dict(self._sp(k[0], k[1], la, lb, g, "insufficient"), **cf)))
                            ungraded.append(dict(self._ungraded(k, la, lb, na, nb), **cf))
                            continue
                        p = self._rec(k)
                        met, ctext = self._condition(k, norm, doses, i, j, mol_lines)
                        if met is False:  # never the conditional grade, never a silent drop
                            ungraded.append(self._flagged(k, la, lb, na, nb, ctext))
                            continue
                        cf = self._condition_fields(met, ctext)
                        note = None
                        ul = p.get("unless_line")
                        if ul and any(
                                line_excluded([(kd, dr)], set(ings_i if dr == x else ings_j),
                                              list(lines[i if dr == x else j].get("written") or ()) + (
                                                  [lines[i if dr == x else j].get("form"),
                                                   lines[i if dr == x else j].get("route")] if kd == "lowdose" else []),
                                              lines[i if dr == x else j].get("dose"))
                                for kd, dr in ul if dr in (x, y)):
                            sup["form_condition_not_met"] += 1
                            sp.append(self._carry(k, dict(self._sp(k[0], k[1], la, lb, g, "unless_line"), **cf)))
                            continue
                        cond = p["form_condition"]
                        if cond:
                            drug = p["form_condition_drug"]
                            wa, wb = ((lines[i].get("written"), lines[j].get("written")) if x < y
                                      else (lines[j].get("written"), lines[i].get("written")))
                            if drug == k[0]:
                                res = _fcm(cond, fa, ra, era, drug, wa)
                            elif drug == k[1]:
                                res = _fcm(cond, fb, rb, erb, drug, wb)
                            else:
                                r1, r2 = _fcm(cond, fa, ra, era), _fcm(cond, fb, rb, erb)
                                res = True if (r1 is True or r2 is True) else (None if (r1 is None or r2 is None) else False)
                            if prec:
                                res = True  # decided above from the local form words
                            elif res is False and absorbed:
                                res = None  # cannot judge a condition on a local line that is absorbed
                            if res is False:
                                sup["form_condition_not_met"] += 1
                                sp.append(self._carry(k, dict(self._sp(k[0], k[1], la, lb, g, "form_condition_not_met"), **cf)))
                                continue
                            if res is None:
                                note = FORM_NOTE
                        nts.extend(ov for ov in (line_ovr[i], line_ovr[j]) if ov)
                        if nts:  # canonical order: by kind, then line_id (never input order)
                            txt = "; ".join(t for _, _, t in sorted(set(nts)))
                            note = txt if note is None else note + "; " + txt
                        fk = line_info[i]["form_known"] and line_info[j]["form_known"]
                        if not fk:  # form not known -> the alert stays, with the soft note
                            soft = APPLIES_NOTE
                            if cond in APPLIES_NOTE_BY_COND:
                                # r20d: only a drug whose unknown line leaves the condition open may be named
                                ka = line_info[i if x < y else j]["form_known"]
                                kb = line_info[j if x < y else i]["form_known"]
                                named = None
                                if drug == k[0] and not ka:
                                    named = p["name_a"] or na
                                elif drug == k[1] and not kb:
                                    named = p["name_b"] or nb
                                elif drug is None and ka != kb:  # either drug: the known line must not meet it
                                    if _fcm(cond, *((fa, ra, era) if ka else (fb, rb, erb))) is False:
                                        named = (p["name_b"] or nb) if ka else (p["name_a"] or na)
                                if named:
                                    ck = cond + "_kcl" if (cond == "solid_oral_only" and drug == _KCL_MOL) else cond
                                    soft = APPLIES_NOTE_BY_COND[ck].format(drug=named)
                            note = soft if note is None else note + "; " + soft
                        act, atext, basis = p["action"], p["action_text"], p["text_basis"] or "table"  # the table value wins
                        miss = act in ("", "none") and g in ("contraindicated", "major")
                        if miss and g == "major" and not (atext or "").strip():
                            act, atext, basis, miss = "review", GENERIC_MAJOR_TEXT, p["text_basis"] or "generic", False  # engine fill only when the table has none
                        elif miss:
                            act = None
                        if absorbed:
                            kept.add((k, la, lb))
                        if k in self.vka_inherited:
                            note = VKA_CLASS_NOTE if note is None else note + "; " + VKA_CLASS_NOTE
                            cf = dict(cf, inherited_from=_VKA_SOURCE)
                        elif k in self.iron_inherited:
                            note = IRON_CLASS_NOTE if note is None else note + "; " + IRON_CLASS_NOTE
                            cf = dict(cf, inherited_from="iron")
                        elif k in self.calcium_inherited:
                            note = CALCIUM_CLASS_NOTE if note is None else note + "; " + CALCIUM_CLASS_NOTE
                            cf = dict(cf, inherited_from="calcium")
                        elif k in self.vite_inherited:
                            note = VITE_CLASS_NOTE if note is None else note + "; " + VITE_CLASS_NOTE
                            cf = dict(cf, inherited_from="vitamin E")
                        elif k in self.zinc_inherited:
                            note = ZINC_CLASS_NOTE if note is None else note + "; " + ZINC_CLASS_NOTE
                            cf = dict(cf, inherited_from="zinc")
                        elif k in self.lng_inherited:
                            note = LNG_CLASS_NOTE if note is None else note + "; " + LNG_CLASS_NOTE
                            cf = dict(cf, inherited_from="norgestrel")
                        alerts.append({
                            "id": "%d-%d" % k, "line_a": la, "line_b": lb, "mol_a": k[0], "mol_b": k[1],
                            "name_a": p["name_a"] or na, "name_b": p["name_b"] or nb, "grade": g,
                            "grade_basis": p["grade_basis"], "signed": p["signed"],
                            "rule_ids": list(p["rule_ids"]), "policy_id": p["policy_id"],
                            "action": act, "action_missing": miss, "action_text": atext, "text_basis": basis,
                            "mechanism": p["mechanism"], "evidence": list(p["evidence"]),
                            "form_condition": cond, "form_note": note, "form_known": fk, "review_v": p["review_v"], **cf,
                            **({"dr_overlay": p["dr"]} if "dr" in p else {})})  # DR overlay (engine.dr_overlay) only
        # GRADING steps 4-9 (Veda section 5)
        alerts = [self._carry((a["mol_a"], a["mol_b"]), a) for a in alerts]
        for a in alerts:
            G.trail(a, "4_base", None, a["grade"], a.get("grade_basis"), "table row")
            G.floor_and_regulator(self, a, None)
        kept_alerts = []
        for a in alerts:
            rec = G.owner_no_alert(self, (a["mol_a"], a["mol_b"]))
            if rec is None:
                kept_alerts.append(a)
                continue
            sup[rec["reason"]] = sup.get(rec["reason"], 0) + 1
            d = self._sp(a["mol_a"], a["mol_b"], a["line_a"], a["line_b"], a["grade"], rec["reason"])
            d["action_text"] = rec["note"]
            sp.append(self._carry((a["mol_a"], a["mol_b"]), d))
        alerts = kept_alerts
        alerts = self._dose_rules(alerts, lines, norm, sup, sp)
        by_lid = {str(ln["line_id"]): ln for ln in lines}
        regraded = []
        for a in alerts:
            g0 = a["grade"]
            CR.apply(self, a, by_lid, lines, context)
            if a["grade"] != g0:
                G.keep_signed_floor(self, a, g0)
            g1 = a["grade"]
            if IP.apply(self, a, by_lid, lines, context) == "removed":  # India-practice regrade: no alert
                rule = a.pop("_ip_removed")
                sup[IP.REASON] = sup.get(IP.REASON, 0) + 1
                d = self._sp(a["mol_a"], a["mol_b"], a["line_a"], a["line_b"], g1, IP.REASON)
                d["action_text"] = "%s: %s" % (rule["id"], rule.get("note") or "")
                sp.append(self._carry((a["mol_a"], a["mol_b"]), d))
                continue
            FX.apply(self, a, by_lid, lines, context)  # Veda's FDA cross-check: raise / lower (flag fda_crosscheck)
            regraded.append(a)
            G.overlay_tags(a)
            if G.on("display_caps_display_only"):
                a["stored_grade"] = a["grade"]
        alerts = regraded
        capped = []
        for a in alerts:
            c = self._cap(a, topical, kept)
            if c is None:  # an absorption pair with an IV-only iron product: no gut interaction
                sup["iv_only_iron"] = sup.get("iv_only_iron", 0) + 1
                sp.append(self._carry((a["mol_a"], a["mol_b"]), self._sp(a["mol_a"], a["mol_b"], a["line_a"], a["line_b"],
                                                                          a.get("stored_grade") or a["grade"], "iv_only_iron")))
                continue
            lxd = lx_display.get(((c["mol_a"], c["mol_b"]), c["line_a"], c["line_b"]))
            if lxd and lxd[1] and RANK[c["grade"]] < RANK[lxd[1]]:
                c = caps.apply(c, "local_exception_display")
                c["action_text"] = "kept by local-product exception %s; shown as information" % lxd[0]
            if lxd:
                c["local_exception"] = lxd[0]
            capped.append(c)
        if add_only:
            capped = [self._add_cap(a, add_only) for a in capped]
        alerts = self._merge_alerts(capped, line_info)
        alerts = self._grading_finish(alerts, sp, sup, origin, norm, line_info, lines, context, no_row, topical, kept_notes)
        if add_only:  # FIX18 / O6: no-row alerts (label floor, FDA add-row) are formed in _grading_finish, after the first cap; the cap is the last word
            alerts = [self._add_cap(a, add_only) for a in alerts]
        not_assessed = alerts.pop() if alerts and alerts[-1].get("_not_assessed") else None

        def merged_key(d):
            return (tuple(sorted((d["line_a"], d["line_b"]))),
                    tuple(sorted(self.merged.get(m, m) for m in (d["mol_a"], d["mol_b"]))))
        alerted = {merged_key(a) for a in alerts}  # a merged twin's graded alert covers the pair
        ungraded = sorted((d for d in ungraded if merged_key(d) not in alerted),
                          key=lambda d: (d["mol_a"], d["mol_b"], d["line_a"], d["line_b"]))
        alerts.sort(key=lambda a: (RANK[a["grade"]], a["mol_a"], a["mol_b"], a["line_a"], a["line_b"], str(a.get("id"))))
        sp.sort(key=lambda d: (d["reason"], d["mol_a"], d["mol_b"], d["line_a"], d["line_b"]))
        if G.on("insufficient_as_unknown"):
            for d in ungraded:
                if d.get("state") == "ungraded":
                    d["display"] = "unknown"
                    d["display_text"] = G.INSUFFICIENT_TEXT
        for ex in excluded:
            line_info.append({"line_id": ex["line_id"], "form_known": None, "local_kind": None, "excluded": ex["reason"]})
        grading_out = {"flags": dict(G.flags()), "excluded_lines": sorted(excluded, key=lambda d: str(d["line_id"])),
                       "not_assessed": (not_assessed or {}).get("value") or {"count": 0, "pairs": []},
                       "rules": {"approval": G.policy()["approval"], "policy_version": G.policy()["schema_version"]}}
        if kept_notes:
            grading_out["line_notes"] = [{"line_id": k, "note": v} for k, v in sorted(kept_notes.items())]
        return {"table_id": self.table_id, "alerts": alerts, "duplications": dups, "grading": grading_out,
                "lines": sorted(line_info, key=lambda d: d["line_id"]),
                "suppressed": sup, "suppressed_pairs": sp, "ungraded_pairs": ungraded, "pairs_checked": checked,
                "timing_ms": (time.perf_counter() - t0) * 1000.0 if timing else 0.0}

    def _local_ok(self, kind, ings):
        """GRADING topical_active_ingredients_only: the local rule over the ACTIVE ingredients (excipients and molecules
        with no ATC code left out); an allowlisted low-absorption topical active counts as locally acting. A product with
        no active ingredient left (a menthol/camphor rub) is local. Flag off: every ingredient must be locally acting."""
        if not G.on("topical_active_ingredients_only"):
            return bool(ings) and all(self._is_local_drug(m, kind) for m in ings)
        acts = TP.actives(self, ings)
        return all(self._is_local_drug(m, kind) or TP.allowlisted(self, m, kind) for m in acts)

    def _grading_finish(self, alerts, sp, sup, origin, norm, line_info, lines, context, no_row, topical, kept_notes):
        """GRADING: carried-forward pair rule, citations, not_assessed pairs, class fallback, three-drug rules.
        Returns the alerts plus a trailing {'_not_assessed': True, 'value': {...}} record."""
        fk_of = {d["line_id"]: d["form_known"] for d in line_info}
        cf_rule = G.on("carried_forward_pair_needs_new_line")

        def carried_only(*lids):
            return cf_rule and all(origin.get(str(l)) == "carried" for l in lids)
        out = []
        for a in alerts:
            if carried_only(a["line_a"], a["line_b"]):
                sup["carried_forward_only"] = sup.get("carried_forward_only", 0) + 1
                d = self._sp(a["mol_a"], a["mol_b"], a["line_a"], a["line_b"], a.get("stored_grade") or a["grade"],
                             "carried_forward_only")
                sp.append(self._carry((a["mol_a"], a["mol_b"]), d))
                continue
            if G.on("grade_trail"):
                a.setdefault("source_citation", G.citation_for_row(a, self.table_id))
            out.append(a)
        # not_assessed and class fallback
        ctx = CF.Ctx(self, lines, context)
        high = G.high_alert_ids(self) if G.on("not_assessed_pairs") else frozenset()
        n_na, named, fb = 0, [], {}
        for i, j, x, y in no_row:
            lid_i, lid_j = norm[i][0], norm[j][0]
            if norm[i][4] or norm[j][4]:
                continue  # a local line: not_applicable for the fallback
            if carried_only(lid_i, lid_j):
                continue
            if G.on(FX.FLAG) and not (lid_i in topical or lid_j in topical):
                # a label floor (lopinavir + domperidone) or an add-row FDA rule (finerenone) grades a pair with no table row
                kk = (x, y) if x < y else (y, x)
                lf = G.label_floor_map(self).get(kk) if G.on("label_floor") else None
                fr = None if lf is not None else FX.no_row_rule(self, x, y)
                if lf is not None or fr is not None:
                    la, lb = (lid_i, lid_j) if x < y else (lid_j, lid_i)
                    key = (tuple(sorted((la, lb))), kk)
                    if key not in fb:
                        fb[key] = self._no_row_floor_alert(kk, la, lb, lf, fr, fk_of)
                    continue
            fired = CF.fallback(self, min(x, y), max(x, y), ctx) if G.on("class_fallback") else []  # canonical order
            if fired and not (lid_i in topical or lid_j in topical):
                k = (x, y) if x < y else (y, x)
                la, lb = (lid_i, lid_j) if x < y else (lid_j, lid_i)
                key = (tuple(sorted((la, lb))), k)
                if key not in fb:
                    fb[key] = self._fallback_alert(k, la, lb, fired, norm, i, j, x, y, fk_of)
                continue
            if G.on("not_assessed_pairs"):
                n_na += 1
                if x in high or y in high:
                    k = (x, y) if x < y else (y, x)
                    named.append({"mol_a": k[0], "mol_b": k[1], "name_a": self.mol_names.get(k[0]) or "",
                                  "name_b": self.mol_names.get(k[1]) or "", "line_a": lid_i if x == k[0] else lid_j,
                                  "line_b": lid_j if x == k[0] else lid_i, "state": "not_assessed",
                                  "statement": "Not assessed: the table holds no row for this pair and no class rule applies."})
        out.extend(fb.values())
        # three-drug rules (additive, even when the pairs have rows)
        if G.on("three_drug_rules"):
            sysl = [(lid, set(ings)) for (lid, ings, _, _, kind, _) in norm if not kind and lid not in topical]
            for rule, a3, b3, c3 in CF.three_drug(self, ctx, sysl):
                if carried_only(a3[0], b3[0], c3[0]):
                    continue
                out.append(self._three_drug_alert(rule, a3, b3, c3, fk_of))
        seen, uniq = set(), []
        for d in sorted(named, key=lambda d: (d["mol_a"], d["mol_b"], d["line_a"], d["line_b"])):
            kk = (d["mol_a"], d["mol_b"], d["line_a"], d["line_b"])
            if kk not in seen:
                seen.add(kk)
                uniq.append(d)
        out.append({"_not_assessed": True, "value": {"count": n_na, "pairs": uniq[:50]}})
        return out

    def _no_row_floor_alert(self, k, la, lb, lf, fr, fk_of):
        """A contraindicated alert for a pair with no table row: a label floor (lf) or an add-row FDA cross-check rule (fr)."""
        fk = bool(fk_of.get(la)) and bool(fk_of.get(lb))
        if lf is not None:
            rid, text, basis, step = lf["rule_id"], lf["clause"], "label_floor", "5_label_floor"
            cits = [{"key": lf["rule_id"], "text": lf["clause"]}]
        else:
            rid, text, basis, step = fr["id"], fr.get("advice") or fr.get("condition"), FX.BASIS, "6_fda_crosscheck"
            cits = FX._cits(fr)
        a = {"id": "%d-%d" % k, "line_a": la, "line_b": lb, "mol_a": k[0], "mol_b": k[1],
             "name_a": self.mol_names.get(k[0]) or "", "name_b": self.mol_names.get(k[1]) or "",
             "grade": "contraindicated", "grade_basis": "label_statement", "signed": False, "rule_ids": [rid], "policy_id": None,
             "action": "avoid", "action_missing": False, "action_text": text, "text_basis": basis, "mechanism": "",
             "evidence": ["%s:%s" % (basis, rid)], "form_condition": "", "form_note": None if fk else APPLIES_NOTE,
             "form_known": fk, "review_v": None, "source_citation": {"basis": basis, "rule_id": rid, "citations": cits}}
        if lf is not None:
            a["label_clause"] = {"text": lf["clause"], "rule_id": rid}
        else:
            a["fda_crosscheck"] = {"rule_id": rid, "rc": fr["rc"], "from": "none", "to": "contraindicated"}
        a = carry(a, self.pair_columns, None)
        G.trail(a, "3_lookup", None, None, "not_assessed", "no pair row in the table")
        G.trail(a, step, None, "contraindicated", rid, text)
        a["stored_grade"] = "contraindicated"
        return a

    def _fallback_alert(self, k, la, lb, fired, norm, i, j, x, y, fk_of):
        best = fired[0]
        r = best["rule"]
        g = best["grade"]
        nx, ny = norm[i][1].get(x), norm[j][1].get(y)
        na = self.mol_names.get(k[0]) or (nx if k[0] == x else ny) or ""
        nb = self.mol_names.get(k[1]) or (ny if k[1] == y else nx) or ""
        fk = bool(fk_of.get(la)) and bool(fk_of.get(lb))
        a = {"id": "%d-%d" % k, "line_a": la, "line_b": lb, "mol_a": k[0], "mol_b": k[1], "name_a": na, "name_b": nb,
             "grade": g, "grade_basis": "class_fallback", "signed": False, "rule_ids": [r["rule_id"]], "policy_id": None,
             "action": "avoid" if g == "contraindicated" else ("review" if g == "major" else "monitor"),
             "action_missing": False, "action_text": r.get("action"), "text_basis": "class_rule", "mechanism": r.get("reason"),
             "evidence": ["class_rule:" + r["rule_id"]], "form_condition": "", "form_note": None if fk else APPLIES_NOTE,
             "form_known": fk, "review_v": None,
             "class_rule": {"rule_id": r["rule_id"], "statement": r.get("title"), "tier": best["tier"],
                            "confidence": r.get("confidence"), "direction": r.get("direction"),
                            "precipitant": best["precipitant"], "object": best["object"],
                            "context_unknown": best["context_unknown"], "status": r.get("status"),
                            "approved_by": r.get("approved_by")},
             "source_citation": {"basis": "class_fallback", "rule_id": r["rule_id"], "citations": G.public_citations(r.get("citations"))}}
        a = carry(a, self.pair_columns, None)
        G.trail(a, "3_lookup", None, None, "not_assessed", "no pair row in the table")
        G.trail(a, "3_class_fallback", None, g, r["rule_id"], "%s (tier %s)" % (r.get("title"), best["tier"]))
        if len(fired) > 1:
            a["merged_rows"] = [{"rule_id": f["rule"]["rule_id"], "tier": f["tier"], "grade": f["grade"]} for f in fired[1:]]
        a["stored_grade"] = g
        if r.get("confidence") == "low" and RANK[g] > RANK["major"]:
            a = caps.apply(a, "low_confidence_class_rule")
            a["action_text"] = r.get("action")
            G.trail(a, "8_display", g, "minor", r["rule_id"], "low-confidence class rule shown as information")
        return a

    def _three_drug_alert(self, rule, a3, b3, c3, fk_of):
        t = rule["tiers"][0]
        g = t["grade"]
        nm = lambda m: self.mol_names.get(m) or ""  # noqa: E731
        a = {"id": "%s:%d-%d-%d" % (rule["rule_id"], a3[1], b3[1], c3[1]), "kind": "three_drug",
             "line_a": a3[0], "line_b": b3[0], "line_c": c3[0], "mol_a": a3[1], "mol_b": b3[1], "mol_c": c3[1],
             "name_a": nm(a3[1]), "name_b": nm(b3[1]), "name_c": nm(c3[1]), "grade": g, "stored_grade": g,
             "grade_basis": "class_fallback", "signed": False, "rule_ids": [rule["rule_id"]], "policy_id": None,
             "action": "review", "action_missing": False, "action_text": rule.get("action"), "text_basis": "class_rule",
             "mechanism": rule.get("reason"), "evidence": ["class_rule:" + rule["rule_id"]], "form_condition": "",
             "form_note": None, "form_known": all(bool(fk_of.get(l)) for l in (a3[0], b3[0], c3[0])), "review_v": None,
             "class_rule": {"rule_id": rule["rule_id"], "statement": rule.get("title"), "tier": t["tier"],
                            "confidence": rule.get("confidence"), "direction": "three-drug", "status": rule.get("status"),
                            "approved_by": rule.get("approved_by")},
             "source_citation": {"basis": "class_fallback", "rule_id": rule["rule_id"], "citations": G.public_citations(rule.get("citations"))}}
        a = carry(a, self.pair_columns, None)
        G.trail(a, "6_three_drug", None, g, rule["rule_id"], rule.get("title"))
        return a

    NSAID_ATC = ("M01AA", "M01AB", "M01AC", "M01AE", "M01AG", "M01AH", "M02AA")

    def _is_nsaid(self, mol):
        """NSAID class from the TABLE only: ATC M01AA/AB/AC/AE/AG/AH or M02AA (M01AX holds non-NSAIDs). The class tag
        'nsaid' counts ONLY for a molecule with no ATC code at all."""
        codes = self.mol_atc.get(mol, ())
        if codes:
            return any(c.startswith(self.NSAID_ATC) for c in codes)
        return "nsaid" in getattr(self, "mol_tags", {}).get(mol, ())

    def _dose_rules(self, alerts, lines, norm, sup, sp):
        """D-228 (engine/dose_rules.py): the shown grade of four pairs follows the dose written on the lines. The table
        row is not changed. A pair with no dose on the line keeps the higher grade of its branches; a branch with no
        alert lists the pair in suppressed_pairs."""
        if not any((a["mol_a"], a["mol_b"]) in dose_rules.PAIRS for a in alerts):
            return alerts
        by_lid = {str(ln["line_id"]): ln for ln in lines}
        asa_total = dose_rules.aspirin_daily_total(lines)
        out = []
        for a in alerts:
            k = (a["mol_a"], a["mol_b"])
            if k not in dose_rules.PAIRS:
                out.append(a)
                continue
            by_mol = {k[0]: by_lid[str(a["line_a"])], k[1]: by_lid[str(a["line_b"])]}
            grade, text = dose_rules.decide(k, by_mol, asa_total)
            if grade is None:
                key = dose_rules.NO_ALERT_REASON
                sup[key] = sup.get(key, 0) + 1
                d = self._sp(k[0], k[1], a["line_a"], a["line_b"], a["grade"], key)
                d["action_text"] = text
                d["grade_basis"], d["decision"] = dose_rules.BASIS, dose_rules.DECISION
                sp.append(self._carry(k, d))
                continue
            g0 = a["grade"]
            a = dict(a, grade=grade, grade_basis=dose_rules.BASIS, decision=dose_rules.DECISION, signed=True,
                     action_text=text, text_basis="clinician_signed")
            G.trail(a, "6_context", g0, grade, "D-228", "signed dose rule")
            if a.get("action") in (None, "", "none", "avoid", "cap_dose") and grade != "contraindicated":
                a["action"] = "review" if grade == "major" else "monitor"
            elif grade == "contraindicated":
                a["action"] = "avoid"
            a["action_missing"] = False
            out.append(a)
        return out

    @staticmethod
    def _add_cap(a, add_only):
        """fix 17 (D1): a molecule that is on a line only because a LOW catalogue row or a table brand (uid) added it never gives a contraindicated alert by itself: major."""
        if a.get("grade") != "contraindicated" or "mol_a" not in a:   # not an alert, or the not_assessed record, or a three-drug alert
            return a
        if a["mol_a"] in add_only.get(str(a["line_a"]), ()) or a["mol_b"] in add_only.get(str(a["line_b"]), ()):
            out = dict(a, grade="major", grade_basis="catalogue_add_capped", action="review",
                       form_note=((a.get("form_note") + "; ") if a.get("form_note") else "") + "an ingredient added from the client catalogue (low row) or a table brand: shown at most as major")
            if "grade_trail" in out:
                out["grade_trail"] = list(out["grade_trail"])
            if out.get("stored_grade") == "contraindicated":
                out["stored_grade"] = "major"      # a cap, not a display tier: the merge must not rank it as contraindicated
            return G.trail(out, "8_catalogue_add_cap", a["grade"], "major", "catalogue_add_capped", "molecule added only from a low catalogue row or a table brand")
        return a

    def _cap(self, a, topical, kept):
        if a["grade"] not in caps.ABOVE_MINOR:
            return a
        k = (a["mol_a"], a["mol_b"])
        if (k in caps.ABSORPTION_PAIRS and k not in self.calcium_uncapped) or k in self.iron_capped or k in self.calcium_capped or k in self.zinc_capped:
            it = G.absorption_map(self).get(k) if G.on("absorption_per_pair_intervals") else None
            iv = G.iv_iron_ids(self)
            if G.on("iv_iron_gate") and (k[0] in iv or k[1] in iv):
                return None
            if it is None:
                return caps.apply(a, "absorption")
            pg = str(it["proposed_grade"]).split()[0]
            text = ("%s. %s" % (it["interval"][0].upper() + it["interval"][1:], it.get("note") or "")).strip()
            if pg == "none":
                return None
            if not it["separation_fixes"]:
                out = dict(a, action_text=(a.get("action_text") or "") + (" " if a.get("action_text") else "") +
                           "Separating the doses does not fix this pair: " + it["interval"], interval=it["interval"])
                return G.trail(out, "8_display", a["grade"], a["grade"], "VR-E6", "no separation cap (separation does not work)")
            show = pg if RANK.get(pg, 3) >= RANK[a["grade"]] else a["grade"]  # a cap never raises
            out = dict(a)
            out["cap"] = {"rule": "absorption_interval", "grade_before": a["grade"], "action_before": a.get("action"),
                          "action_text_before": a.get("action_text"), "source": "absorption_interval_review"}  # link in upgrade_data.json
            out.update(grade=show, action="separate_timing", action_text="Separate doses: " + text, interval=it["interval"],
                       action_missing=False)
            return G.trail(out, "8_display", a["grade"], show, "VR-E6", "per-pair absorption interval (display only)")
        if not (a["line_a"] in topical or a["line_b"] in topical) or (k, a["line_a"], a["line_b"]) in kept:
            return a
        if self._exception_pair(k[0], k[1]):
            return a
        risk = caps.systemic_risk(a, self.mol_atc.get(k[0], ()), self.mol_atc.get(k[1], ()))
        if risk is None:
            return a
        return G.trail(caps.apply(a, "topical", risk), "8_display", a["grade"], "minor", "VR-E7", "topical cap (display only): " + risk)

    def _exception_pair(self, x, y):
        """True when a local-form exception rule names these two medicines, whatever the form: never capped."""
        return any(r.local is not None and r.partner is not None
                   and ((x in r.local and y in r.partner) or (y in r.local and x in r.partner))
                   for r in self.local_rules)

    @staticmethod
    def _condition_fields(met, text):
        """{} for a row without a condition (carry() then sets both to null)."""
        return {} if text is None else {"condition_evaluated": met is not None, "condition_text": text}

    @staticmethod
    def _sp(a, b, la, lb, grade, reason, local_kind=None):
        return {"mol_a": a, "mol_b": b, "line_a": la, "line_b": lb, "grade": grade, "reason": reason,
                "local_kind": local_kind}

    def _dup_name(self, m, norm):
        if self.mol_names.get(m):
            return self.mol_names[m]
        names = sorted(ings[m] for _, ings, _, _, _, _ in norm if m in ings and ings[m])
        return names[0] if names else ""


def load(table_dir):
    return Engine(table_dir)
