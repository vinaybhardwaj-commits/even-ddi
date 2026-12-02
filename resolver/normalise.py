"""Normalisation for the resolver (one implementation, documented in docs/product/resolver.md).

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
    "dispersible": "dispersible", "chewable": "chewable", "chew": "chewable",
    "syp": "syrup", "syrup": "syrup", "syr": "syrup",
    "susp": "suspension", "suspension": "suspension",
    "soln": "solution", "solution": "solution",
    "elixir": "elixir",
    "drops": "drops", "drop": "drops",
    "inj": "injection", "injection": "injection", "injections": "injection",
    "infusion": "injection", "vial": "injection", "ampoule": "injection", "amp": "injection",
    "cream": "topical", "gel": "topical", "oint": "topical", "ointment": "topical",
    "lotion": "topical", "liniment": "topical", "paste": "topical", "paint": "topical",
    "spray": "spray", "inhaler": "inhaler", "powder": "powder", "sachet": "sachet", "granules": "granules", "linctus": "syrup",
    "mouthwash": "mouth wash", "wash": "wash", "gargle": "gargle", "lozenge": "lozenge", "lozenges": "lozenge",
    "toothpaste": "toothpaste", "shampoo": "shampoo", "soap": "soap",
}
# words that put a drops/solution/ointment line on the eye or the ear
_EYE = {"eye", "ophthalmic", "opthalmic", "ophthalmology"}
_EAR = {"ear", "otic"}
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


def parse_route(tokens, form):
    for t in tokens:
        if t in ROUTE_TOKENS:
            return ROUTE_TOKENS[t]
    if form in _SITE_ROUTE:
        return _SITE_ROUTE[form]
    if form:
        head = form.split()[0]
        if head in ("eye", "ear", "nasal", "vaginal") and len(form.split()) > 1:
            return {"eye": "ophthalmic", "ear": "otic"}.get(head, head)
    return "oral" if form in _ORAL_IMPLIED else None


def canonical_form(value):
    """Form string from a request/table cell -> canonical token if recognisable, else light text."""
    if value is None:
        return None
    lt = light(str(value))
    if not lt:
        return None
    if lt in _SITE_FORMS:
        return _SITE_FORMS[lt]
    return parse_form(lt.split()) or lt


def canonical_route(value):
    if value is None:
        return None
    lt = light(str(value))
    if not lt or lt in UNKNOWN_ROUTES:
        return None
    for t in lt.split():
        if t in ROUTE_TOKENS:
            return ROUTE_TOKENS[t]
    return lt
