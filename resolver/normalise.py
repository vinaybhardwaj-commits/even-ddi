"""Normalisation for the resolver (one implementation).

LIGHT normalisation (= the schema's ``alias_light``): Unicode NFKD, drop combining marks,
casefold, every run of non-letter/non-digit characters becomes one space, trim.  Letters of any
script are kept (the real table keeps e.g. greek beta in chemical names).
Strings that are already light (the usual case for table keys) take a fast path unchanged.

Full normalisation (``variants``) additionally removes strengths (500 mg, 125mg/5ml, 0.1%),
frequency tokens (bd, tds, 1-0-1, x 5 days), form tokens (tab, syrup, inj ...) and release
modifiers (sr, er, xl ...).  It yields up to three keys, most specific first:
  v1 light(text)                       v2 stripped of strength/frequency/form tokens
  v3 v2 without bare number tokens (e.g. "dolo 650" -> "dolo").
"""
import re
import unicodedata

_NON_ALNUM = re.compile(r"[\W_]+")
_LIGHT_OK = re.compile(r"[^\W_]+(?: [^\W_]+)*")


def fold(s):
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c)).casefold()


def light(s):
    if _LIGHT_OK.fullmatch(s) and s == s.casefold() and unicodedata.is_normalized("NFKD", s):
        return s
    return _NON_ALNUM.sub(" ", fold(s)).strip()


_UNIT = r"(?:mg|mcg|[µμu]g|gms?|g|kg|ml|l|iu|units?|u|meq|mmol|ppm)"
_STRENGTH = re.compile(
    r"(?<![a-z0-9])\d+(?:[.,]\d+)*\s*(?:%|" + _UNIT + r"\b)"
    r"(?:\s*/\s*\d*(?:[.,]\d+)?\s*(?:" + _UNIT + r"|doses?|actuations?|puffs?|tab|cap)\b)?"
    r"(?:\s*w\s*/\s*[wv]\b)?")
_FREQ = re.compile(
    r"(?<![a-z0-9])\d(?:\s*-\s*\d){1,3}(?![a-z0-9])"
    r"|\b(?:x|for)\s*\d+\s*(?:days?|d|weeks?|wks?|months?)\b"
    r"|\b\d+\s*(?:days?|weeks?)\b")

FORM_TOKENS = {
    "tab": "tablet", "tabs": "tablet", "tablet": "tablet", "tablets": "tablet", "tabl": "tablet",
    "cap": "capsule", "caps": "capsule", "capsule": "capsule", "capsules": "capsule",
    "caplet": "caplet", "caplets": "caplet",
    "softgel": "capsule", "softgels": "capsule", "gelcap": "capsule", "gelcaps": "capsule", "liquigel": "capsule", "liquigels": "capsule", "liqui": "capsule", "emulgel": "gel",
    "dispersible": "dispersible", "chewable": "chewable", "chew": "chewable",
    "syp": "syrup", "syrup": "syrup", "syr": "syrup",
    "susp": "suspension", "suspension": "suspension",
    "soln": "solution", "solution": "solution",
    "elixir": "elixir",
    "drops": "drops", "drop": "drops",
    "inj": "injection", "injection": "injection", "injections": "injection",
    "infusion": "injection", "vial": "injection", "ampoule": "injection", "amp": "injection",
    "cream": "topical", "gel": "gel", "oint": "topical", "ointment": "topical",
    "lotion": "topical", "liniment": "topical", "paste": "topical", "paint": "topical",
    "spray": "spray", "inhaler": "inhaler", "powder": "powder", "sachet": "sachet", "granules": "granules", "linctus": "syrup",
    "mouthwash": "mouth wash", "wash": "wash", "gargle": "gargle", "lozenge": "lozenge", "lozenges": "lozenge",
    "troche": "lozenge", "troches": "lozenge",
    "toothpaste": "toothpaste", "shampoo": "shampoo", "soap": "soap",
}
# words that put a drops/solution/ointment line on the eye or the ear
_EYE = {"eye", "ophthalmic", "opthalmic", "ophthalmology"}
_EAR = {"ear", "otic"}
_SKIN_WORDS = {"topical", "skin", "external", "cutaneous", "dermal", "local", "scalp"}
_NOSE = {"nasal", "nose", "nostril"}
_VAG = {"vaginal", "vag", "pessary"}
# table `form` cells that are really a site
_SITE_FORMS = {"eye": "ophthalmic", "ear": "otic", "nasal": "nasal", "ophthalmic": "ophthalmic", "otic": "otic"}
# release-form words: imply a solid oral tablet when no other form word is given
RELEASE_FORMS = {"mr", "sr", "er", "xr", "cr", "xl", "dr", "la", "pr", "odt"}
# when several form tokens occur, these qualify "tablet" and win
INJECTION_WORDS = {"inj", "injection", "injections", "infusion", "iv", "im", "sc", "vial", "amp", "ampoule"}
_FORM_PRIORITY = ("dispersible", "chewable", "caplet")

ROUTE_TOKENS = {
    "oral": "oral", "po": "oral", "iv": "iv", "im": "im", "sc": "sc", "subcut": "sc",
    "topical": "topical", "local": "topical", "ophthalmic": "ophthalmic", "eye": "ophthalmic",
    "ear": "otic", "otic": "otic", "nasal": "nasal", "vaginal": "vaginal", "pv": "vaginal",
    "rectal": "rectal", "inhaled": "inhaled", "inhalation": "inhaled", "inhal": "inhaled",
    "intravenous": "iv", "intramuscular": "im", "subcutaneous": "sc", "sublingual": "sublingual",
}
# table route words that do not name one interface route (iv|im unknown) -> null
UNKNOWN_ROUTES = {"parenteral", "injectable"}
_SITE_ROUTE = {"injection": "parenteral", "topical": "topical", "ophthalmic": "ophthalmic", "otic": "otic", "nasal": "nasal"}
_ORAL_IMPLIED = {"tablet", "capsule", "caplet", "dispersible", "chewable", "syrup", "elixir", "suspension",
                 "drops", "granules", "sachet", "oral gel"}

RELEASE_MODIFIERS = {"mr", "sr", "er", "xr", "cr", "xl", "od", "dr", "odt", "la", "pr"}
FREQ_TOKENS = {"od", "bd", "bid", "tds", "tid", "qid", "qds", "qd", "sos", "prn", "stat", "hs",
               "daily", "weekly", "monthly", "once", "twice", "thrice", "nocte", "mane", "bedtime"}
STRIP_TOKENS = (frozenset(FORM_TOKENS) | RELEASE_MODIFIERS | FREQ_TOKENS | frozenset(ROUTE_TOKENS)
                | frozenset(_EYE) | frozenset(_EAR) | {"s"})   # "s": stray plural / truncated SR

# FDC suffixes that signal a second, unnamed ingredient (spec section 5).
FDC_SUFFIXES = frozenset({"av", "h", "ls", "d", "dsr", "cv"})

# Tokens that may remain unmatched around a token-longest hit without changing the ingredients.
NOISE = frozenset({
    "forte", "ds", "prolonged", "release", "extended", "modified", "sustained", "retard",
    "junior", "jr", "kid", "kids", "adult", "paed", "paediatric", "pediatric", "infant",
    "ip", "bp", "usp", "ep", "of", "the", "for", "a", "an", "and", "with", "in", "oral",
    "iv", "im", "sc", "topical", "film", "coated", "enteric", "plain", "mg", "ml",
}) | RELEASE_MODIFIERS


_NOISE_PHRASE = re.compile(
    r"\b(?:after|before|with|without|on)\s+(?:food|meals?|breakfast|lunch|dinner)\b"
    r"|\bempty\s+stomach\b|\bat\s+(?:night|bedtime)\b|\bif\s+(?:required|needed)\b"
    r"|\b(?:qty|quantity|dose|dosage)\s*:?\s*\d+\b|\b(?:no|nos)\.?\s*\d+\b")
_BRACKET_STRENGTH = re.compile(r"\(\s*(?:[\d.,\s+/%-]|mg|mcg|g|ml|iu|units?|u)+\)")
_BRACKET = re.compile(r"\([^)]*\)")
_DIGIT_LETTER = re.compile(r"(?<=\d)(?=[a-z])|(?<=[a-z])(?=\d)")


def strip_text(folded):
    """Remove strength, frequency and instruction noise from already folded text (punctuation kept)."""
    t = re.sub(r"\bmouth\s+wash\b", "mouthwash", folded)
    t = _BRACKET_STRENGTH.sub(" ", t)
    t = _STRENGTH.sub(" ", t)
    return _NOISE_PHRASE.sub(" ", _FREQ.sub(" ", t))


def stripped(folded):
    """v2: light text without strength/frequency phrases, form tokens and release modifiers."""
    return " ".join(t for t in light(strip_text(folded)).split() if t not in STRIP_TOKENS)


def variants(folded):
    """Candidate keys for a folded string, most specific first, no empties, no duplicates."""
    v1 = light(folded)
    v2 = stripped(folded)
    v3 = " ".join(t for t in v2.split() if not t.isdigit())
    v1s = " ".join(light(re.sub(r"(?<=\d)(?=[a-z])", " ", v1)).split())     # "40iu" -> "40 iu"
    v4 = stripped(_BRACKET.sub(" ", folded)) if "(" in folded else ""         # bracket contents dropped
    out = []
    for v in (v1, v1s, v2, v3, v4):
        if v and v not in out:
            out.append(v)
    return out


def parse_form(tokens):
    forms = [FORM_TOKENS[t] for t in tokens if t in FORM_TOKENS]
    ts = set(tokens)
    if ts & INJECTION_WORDS or ("for" in ts and "injection" in ts):
        return "injection"               # an injection word ANYWHERE beats solution / drops
    if "oral" in ts and "gel" in ts:
        return "oral gel"
    if "mouth" in ts and "wash" in ts or "mouthwash" in ts:
        return "mouth wash"
    for site, words in (("eye", _EYE), ("ear", _EAR), ("nasal", _NOSE), ("vaginal", _VAG)):
        if ts & words:
            raw = [t for t in tokens if t in FORM_TOKENS]
            if raw:                      # the kind word is kept: "nasal spray", "eye drops", "vaginal cream"
                w = {"drop": "drops", "gtt": "drops", "tab": "tablet", "cap": "capsule"}.get(raw[0], raw[0])
                return site + " " + w
    if "gel" in forms and ts & _SKIN_WORDS:
        return "topical"
    for p in _FORM_PRIORITY:
        if p in forms:
            return p
    if forms:
        return forms[0]
    if "odt" in ts:
        return "dispersible"
    if ts & RELEASE_FORMS:
        return "tablet"             # Metformin MR / SR / XL ... : a release tablet
    return None


# the line-word list.  A line carries a KNOWN local form only when it has
# exactly ONE list phrase and NO other form / route token; the exact matched phrase is the form handed to the engine.
LIST_PHRASES = {
    ("cream",): "cream", ("ointment",): "ointment", ("lotion",): "lotion", ("shampoo",): "shampoo",
    ("soap",): "soap", ("body", "wash"): "body wash", ("bodywash",): "bodywash",
    ("face", "wash"): "face wash", ("facewash",): "facewash",
    ("hand", "wash"): "hand wash", ("handwash",): "handwash",
    ("eye", "drops"): "eye drops", ("eye", "drop"): "eye drops", ("ophthalmic",): "ophthalmic",
    ("ear", "drops"): "ear drops", ("ear", "drop"): "ear drops", ("otic",): "otic",
    ("nasal", "spray"): "nasal spray", ("nasal", "drops"): "nasal drops", ("nasal", "drop"): "nasal drops",
    ("pessary",): "pessary", ("pessaries",): "pessary",
    ("vaginal", "cream"): "vaginal cream", ("vaginal", "tablet"): "vaginal tablet", ("vaginal", "tablets"): "vaginal tablet",
    ("vaginal", "tab"): "vaginal tablet", ("vaginal", "tabs"): "vaginal tablet",
    ("mouthwash",): "mouthwash", ("gargle",): "gargle", ("for", "external", "use"): "for external use",
}
_PHRASE_KINDS = {"cream": "skin", "ointment": "skin", "lotion": "skin", "shampoo": "skin", "for external use": "skin",
                 "soap": "skin", "body wash": "skin", "bodywash": "skin", "face wash": "skin", "facewash": "skin",
                 "hand wash": "skin", "handwash": "skin",
                 "eye drops": "eye", "ophthalmic": "eye", "ear drops": "ear", "otic": "ear", "nasal spray": "nose",
                 "nasal drops": "nose", "pessary": "vaginal", "vaginal cream": "vaginal", "vaginal tablet": "vaginal",
                 "mouthwash": "mouth", "gargle": "mouth"}
_OTHER_FORM_ROUTE = (frozenset(FORM_TOKENS) | frozenset(ROUTE_TOKENS) | INJECTION_WORDS | _EYE | _EAR | _NOSE | _VAG
                     | _SKIN_WORDS | RELEASE_MODIFIERS
                     | {"tablet", "tablets", "capsule", "capsules", "syrup", "suspension", "oral", "po", "injection",
                        "infusion", "sachet", "granules", "mouth", "wash", "throat", "intravenous", "intramuscular",
                        "subcutaneous", "sublingual", "buccal", "rectal", "suppository", "pv", "pr", "inhaler", "patch"})
# GRADING topical_line_words_v2 (Veda upgrade, 14 Dec 2026): more local form words, read only while the flag is on
LIST_PHRASES_V2 = {
    ("gel",): "gel", ("wash",): "wash", ("paint",): "paint", ("mouth", "paint"): "mouth paint", ("serum",): "serum",
    ("vaginal", "capsule"): "vaginal capsule", ("vaginal", "capsules"): "vaginal capsule", ("vaginal", "cap"): "vaginal capsule",
    ("eye", "gel"): "eye gel", ("dusting", "powder"): "dusting powder", ("rectal", "gel"): "rectal gel",
}
_PHRASE_KINDS_V2 = {"gel": "skin", "wash": "skin", "paint": "skin", "mouth paint": "mouth", "serum": "skin",
                    "vaginal capsule": "vaginal", "eye gel": "eye", "dusting powder": "skin", "rectal gel": "skin"}
_PHRASE_MAX = max(len(k) for k in list(LIST_PHRASES) + list(LIST_PHRASES_V2))



def _v2():
    try:
        from engine import grading
        return grading.on("topical_line_words_v2")
    except Exception:
        return False


def _phrase_kind(p):
    return _PHRASE_KINDS.get(p) or (_PHRASE_KINDS_V2.get(p) if _v2() else None)

# The form vocabulary.  A key made only of these words is never an alias, and a salt-stripped
# remainder made only of them is not a molecule.
FORM_WORDS = (frozenset(FORM_TOKENS) | frozenset(k[0] for k in LIST_PHRASES if len(k) == 1)
              | {"suppository", "suppositories", "patch", "patches", "pessaries", "pessary", "film", "implant",
                 "enema", "foam", "dressing", "plaster", "spray", "tablets", "capsules", "eye", "ear", "nasal",
                 "vaginal", "oral", "external", "use", "for", "mouth", "of", "the"})


def form_only(key):
    """True when every word of the (light) key is a form word: 'cream', 'eye drops', 'gel'."""
    toks = key.split()
    return bool(toks) and all(t in FORM_WORDS for t in toks)


def list_phrases(tokens, v2=None):
    """-> (matched phrases in order, leftover tokens).  Longest phrase first, no overlap."""
    found, left, i, n = [], [], 0, len(tokens)
    v2 = _v2() if v2 is None else v2
    while i < n:
        for L in range(_PHRASE_MAX, 0, -1):
            key = tuple(tokens[i:i + L])
            ph = (LIST_PHRASES.get(key) or (LIST_PHRASES_V2.get(key) if v2 else None)) if i + L <= n else None
            if ph:
                found.append(ph)
                i += L
                break
        else:
            left.append(tokens[i])
            i += 1
    return found, left


def line_word_form(tokens):
    """GRADING topical_line_words_v2: the v2 words only ADD a known local form; a line the v1 list already reads
    (or one where a v2 word sits beside another form/route token, e.g. 'oral gel', 'mouth wash') keeps the v1 reading."""
    old = _line_word_form(tokens, False)
    if not _v2() or old[0] != "none":
        return old
    new = _line_word_form(tokens, True)
    return new if new[0] == "ok" else old


def _line_word_form(tokens, v2):
    """-> ('ok', phrase) for exactly ONE list phrase and no other form/route token; ('ambiguous', None) when the line has
    a list phrase (or two site kinds) together with another form/route/list token; ('none', None) when it has no list
    phrase and no site word."""
    found, left = list_phrases(tokens, v2)
    other = [t for t in left if t in _OTHER_FORM_ROUTE]
    if len(found) == 1 and not other:
        return "ok", found[0]
    if found and all(_phrase_kind(p) == "skin" for p in found) and all(t in _SKIN_WORDS for t in other):
        return "ok", found[0]
    if found:
        return "ambiguous", None
    sites = {k for k, w in (("eye", _EYE), ("ear", _EAR), ("nose", _NOSE), ("vag", _VAG)) if set(tokens) & w}
    if len(sites) > 1:
        return "ambiguous", None
    return "none", None


def parse_route(tokens, form):
    for t in tokens:
        if t in ROUTE_TOKENS:
            return ROUTE_TOKENS[t]
    if "troche" in tokens or "troches" in tokens:
        return "oral"                    # a troche is taken by mouth
    if form in _SITE_ROUTE:
        return _SITE_ROUTE[form]
    if form:
        head = form.split()[0]
        if head in ("eye", "ear", "nasal", "vaginal") and len(form.split()) > 1:
            return {"eye": "ophthalmic", "ear": "otic"}.get(head, head)
    return "oral" if form in _ORAL_IMPLIED else None


# the whole-value local list.  A multi-token form/route value that would map to a LOCAL kind
# is canonicalised only when the WHOLE value (case/space-insensitive) is a listed local value; otherwise it is passed
# through unchanged (the engine then knows no local kind and alerts).  Never a first-token rewrite.
LOCAL_WHOLE = frozenset({
    "cream", "ointment", "lotion", "shampoo", "for external use", "soap", "body wash", "bodywash", "face wash",
    "facewash", "hand wash", "handwash", "eye drops", "eye drop", "ophthalmic", "ear drops",
    "ear drop", "otic", "nasal spray", "nasal drops", "nasal drop", "pessary", "vaginal cream", "vaginal tablet",
    "vaginal tablets", "vaginal tab", "mouthwash", "mouth wash", "gargle", "topical", "cutaneous", "skin", "external",
    "eye", "eye ointment", "ear", "nose", "nasal", "vaginal", "oral gel", "mouth gel", "oromucosal", "oropharyngeal",
    "lozenge", "lozenges", "troche", "troches", "pastille", "pastilles", "wound", "local", "oint", "gel"})
_LOCAL_RESULTS = frozenset({"topical", "ophthalmic", "otic", "nasal", "vaginal", "shampoo", "mouth wash", "gargle",
                            "lozenge", "toothpaste", "soap", "oral gel", "gel", "spray", "wash"})


def _local_result(r):
    return r in _LOCAL_RESULTS or (r or "").split(" ")[0] in ("eye", "ear", "nasal", "vaginal")


def canonical_form(value):
    """Form string from a request/table cell -> canonical token if recognisable, else light text."""
    if value is None:
        return None
    lt = light(str(value))
    if not lt:
        return None
    if lt in _SITE_FORMS:
        return _SITE_FORMS[lt]
    r = parse_form(lt.split()) or lt
    if len(lt.split()) > 1 and lt not in LOCAL_WHOLE and _local_result(r):
        return lt                     # E1: a structured multi-word value is local only when wholly a listed local value
    return r


# The enumerated structured-route list.  A client's structured route is known
# only if the WHOLE string (case-insensitive, runs of spaces collapsed; nothing else stripped) is a key here.  A
# client's route field is often free text, so the list is the spellings
# seen in client data.  Values -> the interface route kind; anything else is unknown.
ENUM_ROUTES = {
    # systemic
    "oral": "oral", "per oral": "oral", "per os": "oral", "po": "oral", "by mouth": "oral",
    "iv": "iv", "intravenous": "iv", "im": "im", "intramuscular": "im", "sc": "sc", "subcutaneous": "sc",
    "sublingual": "sublingual", "rectal": "rectal", "per rectal": "rectal", "inhaled": "inhaled",
    "inhalation": "inhaled",
    # local
    "topical": "topical", "ophthalmic": "ophthalmic", "otic": "otic", "nasal": "nasal", "intranasal": "nasal",
    "per nasal": "nasal", "vaginal": "vaginal", "per vaginal": "vaginal",
    # More spellings seen in client lines.  Local ones map to the usual kind: skin unless
    # the words say mouth / throat.
    "inhalational": "inhaled", "s.c": "sc", "s.c.": "sc", "i.v": "iv", "i.v.": "iv", "i.m": "im", "i.m.": "im",
    "intra muscular": "im", "intramuscular-deltoid": "im", "intra muscular-deltoid": "im",
    "intramuscular deltoid": "im", "intra muscular deltoid": "im",
    "topical application": "topical", "topical full face": "topical", "local": "topical", "local application": "topical",
    "locally": "topical", "on skin": "topical", "on the skin": "topical", "to skin": "topical", "to the skin": "topical",
    "local use": "topical", "for local use": "topical", "apply locally": "topical",
    "external use": "topical", "for external use only": "topical",
    "topical use": "topical", "topical use only": "topical", "topical bath": "topical",
    "external use only": "topical", "on the wound": "topical",
    "gargle and spit": "gargle", "topical gargle and spit": "gargle",
}

# A "route" that is really a timing note is NO route (never systemic by guess).  Only these phrases are
# removed; what is left of the string is read as before ("oral, after meals" keeps "oral").
_TIMING_NOTE = re.compile(
    r"\b(?:(?:before|after|with|during|between)\s+(?:food|meals?|breakfast|lunch|dinner|eating)|on an empty stomach"
    r"|empty stomach)\b")


def _without_timing(value):
    """(text with timing phrases removed and separators trimmed, whether any was removed)."""
    t = " ".join(str(value).lower().split())
    u = _TIMING_NOTE.sub(" ", t)
    if u == t:
        return t, False
    return " ".join(u.replace(",", " ").replace(";", " ").split()), True


ENUM_ROUTES_V2 = {
    "local on the skin": "topical", "local on skin": "topical", "topical local application": "topical",
    "apply on affected area": "topical", "apply on the affected area": "topical", "apply locally on affected area": "topical",
    "bath daily": "topical", "external application": "topical", "for external application": "topical",
}


def enum_route(value):
    """Whole-string, case-insensitive match against ENUM_ROUTES -> route kind, else None (unknown; never fuzzy)."""
    if value is None:
        return None
    key = " ".join(str(value).lower().split())
    got = ENUM_ROUTES.get(key)
    if got is None and key in ENUM_ROUTES_V2:
        try:
            from engine import grading
            if grading.on("topical_route_as_form_source"):
                return ENUM_ROUTES_V2[key]
        except Exception:
            return None
    return got


def _enum_skin_route(value):
    """True when value is a comma/semicolon-separated combination of enumerated topical routes or an enumerated
    topical route with trailing/embedded frequency words (e.g. 'LOCALLY,ON SKIN', 'Topical bath daily')."""
    raw = str(value).lower()
    parts = [p.strip() for p in re.split(r"[,;]+", raw) if p.strip()]
    if not parts:
        return False
    for p in parts:
        norm = " ".join(p.split())
        if ENUM_ROUTES.get(norm) == "topical":
            continue
        stripped_freq = " ".join(t for t in norm.split() if t not in FREQ_TOKENS)
        if stripped_freq and ENUM_ROUTES.get(stripped_freq) == "topical":
            continue
        return False
    return True


def canonical_route(value):
    if value is None:
        return None
    e = enum_route(value)
    if e:
        return e
    if _enum_skin_route(value):
        return "topical"
    rest, had_timing = _without_timing(value)
    if had_timing:
        return canonical_route(rest) if rest else None     # a timing note alone is no route
    lt = light(str(value))
    if not lt or lt in UNKNOWN_ROUTES:
        return None
    toks = lt.split()
    for t in toks:
        if t in ROUTE_TOKENS:
            r = ROUTE_TOKENS[t]
            if len(toks) > 1 and lt not in LOCAL_WHOLE and _local_result(r):
                return lt             # E1: 'local infiltration', 'eye injection' ... pass through unchanged
            return r
    return lt


# ONE FIXED LIST of words that are formulation words, salts, packaging text or vehicle /
# supplement words.  A combination part made only of these (plus strengths and form words) is not a checkable component:
# it is dropped from the molecule set and reported in `unchecked_parts` (reason not_checkable_component).
DROP_WORDS = frozenset({
    # formulation words
    "liposomal", "liposome", "lipid", "complex", "lyophilised", "lyophilized", "lypholised", "lypholized",
    "lyophilisate", "emulsion", "suspension", "dispersible", "hydrated", "dihydrate", "trihydrate", "anhydrous",
    # salts
    "hydrobromide", "hydrochloride", "hydrocholire", "hcl", "sodium", "potassium", "sulphate", "sulfate", "maleate",
    "mesylate", "besylate", "tartrate", "succinate", "fumarate", "phosphate", "acetate", "citrate",
    # vehicle / supplement words
    "mineral", "minerals", "multimineral", "multiminerals", "vitamin", "vitamins", "multivitamin", "multivitamins",
    "vitamine", "vit", "min", "haemoglobin", "hemoglobin", "aloe", "aloevera", "vera", "chlorbutol", "b", "complex",
    "trace", "elements", "antioxidants", "natural", "herbs", "extract",
    # packaging text
    "tablet", "tablets", "tab", "cap", "capsule", "inj", "injection", "syrup", "s",
})


def droppable(part):
    """True when a folded combination part is only formulation / salt / packaging / supplement words (+ numbers)."""
    toks = [t for t in light(strip_text(part)).split() if not any(c.isdigit() for c in t)]
    return bool(toks) and all(t in DROP_WORDS for t in toks)


# The brand STEM.  Both the input and every brand product name are normalised the same way:
# lower case, '+' and the word 'plus' are one token, punctuation dropped, spaces collapsed, strength / pack text the
# parser already recognises removed, then ONE trailing form word (or its short form) stripped.  What is left is the stem.
# Nothing else is dropped: P, PT, D, DSR, H, AM, MR, XT, SR, ER, OD, DS, Forte, Z, plus ... are part of the stem.
STEM_FORM_WORDS = frozenset({
    "tab", "tabs", "tablet", "tablets", "cap", "caps", "capsule", "capsules", "syp", "syrup", "inj", "injection",
    "gel", "cream", "drops", "susp", "suspension", "ointment", "lotion", "sachet", "powder"})


def brand_stem(text):
    """-> stem string ('' when nothing is left).  Same function for the input line and for every product name."""
    t = strip_text(fold(text or "")).replace("+", " plus ")
    toks = light(t).split()
    if toks and toks[-1] in STEM_FORM_WORDS:
        toks.pop()
    return " ".join(toks)
