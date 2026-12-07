"""Line rules of the V5 layer: product keys, homoeopathy, cosmetic and device lines, product warnings.

Pure text rules, no data and no table. The cosmetic and device rules are inferred design choices, not a regulatory
classification. "Not a medicine" never means that a product is safe.
"""
import re
import unicodedata

# ---- product keys
_UNIT = r"(?:mg|mcg|µg|μg|ug|g|gm|gms|ml|iu|k|%|units?)"
_STRENGTH_TOKEN = re.compile(r"(?:\d+(?:\.\d+)?%s?(?:/\d*(?:\.\d+)?(?:mg|g|gm|ml)?)?|%s|\+|/)" % (_UNIT, _UNIT))
_HAS_UNIT = re.compile(r"(?:\d(?:mg|mcg|µg|μg|ug|g|gm|ml|iu|k|%)(?![a-z])|(?<![a-z0-9])(?:mg|mcg|µg|ug|gm|ml|iu|%))")


def key(text):
    """A product string -> comparison key. Words, numbers, decimals, "+", "/" and "%" are kept."""
    t = unicodedata.normalize("NFKC", text or "").casefold()
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)
    t = re.sub(r"[^a-z0-9%+/.µμ]+", " ", t)
    t = re.sub(r"\+", " + ", t)
    return " ".join(t.split())


def key_choices(text):
    """-> [(key, strength words dropped)]: the whole string, then the string without strength words written after it."""
    k = key(text)
    out = [(k, "")]
    w = k.split()
    for n in range(len(w) - 1, 0, -1):
        if not _STRENGTH_TOKEN.fullmatch(w[n]):
            break
        tail = " ".join(w[n:])
        if _HAS_UNIT.search(tail):
            out.append((" ".join(w[:n]), tail))
    return out


# ---- homoeopathy
MAKERS = re.compile(r"\b(sbl|schwabe|bakson'?s?|reckeweg|allen|b ?jain|bjain|medisynth|bhargava)\b")
HOMEO_WORDS = re.compile(r"\b(homoeopath\w*|homeopath\w*|mother tincture|biochemic|bio ?chemic|bio ?combination|"
                         r"tissue salts?)\b")
_COSMETIC_OVERRIDE = re.compile(r"\b(shampoo|conditioner|soap|face ?wash|body ?wash|hair oil|toothpaste|lip balm|"
                                r"sunscreen|moisturi[sz]\w*)\b")
_P_DEC = re.compile(r"(?<![a-z0-9.])(\d{1,3})x(?![a-z0-9])(?! ?\d)")
_P_D = re.compile(r"(?<![a-z0-9])d ?(\d{1,3})(?![a-z0-9])")
_P_CEN = re.compile(r"(?<![a-z0-9.])(\d{1,4})(?:c| ?ch| ?ck)(?![a-z0-9])")  # "30 CH" is never "times"; a bare "C" must be attached
_P_M = re.compile(r"(?<![a-z0-9.])(\d{1,3})m(?![a-z0-9])")
_P_CM = re.compile(r"(?<![a-z0-9])(cm|mm)(?![a-z0-9])")
_P_LM = re.compile(r"(?<![a-z0-9])(?:lm ?\d{1,3}|\d{1,3} ?lm|0/\d{1,3})(?![a-z0-9])")
_P_Q = re.compile(r"(?<![a-z0-9])(?:q|mt|mother tincture)(?![a-z0-9])|[øɸ]")
_P_BARE = re.compile(r"(?<![a-z0-9.])(6|12|30|200|1000)(?![a-z0-9.%])(?! ?(?:ml|mg|g|gm|s)\b)")
_NXM = re.compile(r"(?<![a-z0-9.])\d{1,4} ?x ?\d")
_FORMULA = re.compile(r"(?<![a-z0-9])r ?(\d{1,3})(?![a-z0-9])")
_SOLID = re.compile(r"\b(globules?|pills?|pellets?|tablets?|tabs?|biochemic)\b")
_LIQUID = re.compile(r"\b(dilution|drops?|liquid|tonic|syrup|solution|tincture)\b")
# topical by route/form, not by the bare words "gel" or "spray" (Mucaine, Digene gel and oral or sublingual
# sprays are oral). Strong words name a skin or local form on their own; gel/spray count only with a skin or local word.
_TOPICAL_STRONG = re.compile(r"\b(external|cream|ointment|lotion|topical|paint|shampoo|liniment|vaginal|pessar\w+|ovules?|"
                             r"dermal|transdermal|skin|scalp|ear drops?|eye drops?|eye gel|ophthalmic|otic)\b", re.I)
_TOPICAL_WEAK = re.compile(r"\b(gel|spray|foam|paste)\b", re.I)
_TOPICAL_LOCAL_WORD = re.compile(r"\b(skin|scalp|hair|acne|wound|burn|rash|joint|muscle|pain relief|sore|itch|dermat\w*|"
                                 r"nasal|nose|eye|ear|vaginal|rectal|piles|topical|external|apply|application)\b", re.I)
_ORAL_WORD = re.compile(r"\b(oral|sublingual|mouth|buccal|antacid|stomach|gastric|tablet|capsule|syrup)\b", re.I)


def is_topical(text, form=None, route=None):
    """True when the line is a skin or local product by its form, route or words. A bare "gel" or "spray" is not
    topical; with a skin/local word it is; with an oral word it is oral."""
    t = " ".join(x for x in (text, form, route) if x)
    r = (route or "").lower()
    if r in ("topical", "cutaneous", "skin", "dermal", "transdermal", "vaginal", "ophthalmic", "otic", "ocular"):
        return True
    if r in ("oral", "sublingual", "buccal"):
        return False
    if _TOPICAL_STRONG.search(t):
        return True
    if _TOPICAL_WEAK.search(t) and not _ORAL_WORD.search(t) and _TOPICAL_LOCAL_WORD.search(t):
        return True
    return False


class _Topical:
    """Old API kept for callers: TOPICAL.search(text) -> truthy when is_topical(text)."""
    @staticmethod
    def search(text):
        return is_topical(text)


TOPICAL = _Topical()
_TOPICAL = TOPICAL


# a line that carries a frequency or a dose word is a prescription for a substance, not a dilution
_DOSE_WORD = re.compile(r"\b(?:od|bd|bid|tds|tid|qds|qid|hs|sos|prn|stat|tab|tabs|cap|caps|mg|ml)\b|\d ?(?:mg|ml)\b|"
                        r"\bx ?\d* ?days?\b|\b\d+ ?days?\b")


def _potencies(t, maker, remedy):
    """-> list of (token, class) with class "ultra" or "low". A potency is a number with its scale attached (30C, 6X, 1M,
    D30, LM6, Q); none is read when the line carries a frequency or dose word."""
    if _DOSE_WORD.search(t):
        return []
    out = []
    for rx, factor in ((_P_DEC, 1), (_P_D, 1), (_P_CEN, 2)):
        if rx is _P_D and not remedy:
            continue  # "D3" is a vitamin unless a remedy is named
        for m in rx.finditer(t):
            e = int(m.group(1)) * factor
            out.append((m.group(0).strip(), "ultra" if e >= 24 else "low"))
    if remedy or maker:
        for m in _P_M.finditer(t):
            out.append((m.group(0).strip(), "ultra"))
        if remedy:
            out += [(m.group(0), "ultra") for m in _P_CM.finditer(t)]
        out += [(m.group(0).strip(), "low") for m in _P_LM.finditer(t)]
        out += [("Q", "low") for _ in _P_Q.finditer(t)][:1]
    if not out and maker and remedy:
        # a bare number is never an explicit potency: "inferred_*" classes can never give A1
        out += [(m.group(1) + " (read as centesimal, inferred)", "inferred_ultra") for m in _P_BARE.finditer(t)
                if int(m.group(1)) >= 12]
        out += [(m.group(1) + " (read as centesimal, inferred)", "inferred_low") for m in _P_BARE.finditer(t)
                if int(m.group(1)) < 12]
    return out


_HAS_DOSE = re.compile(r"\d ?(?:mg|mcg|µg|μg|ug|g|gm|ml|iu|units?|%)(?![a-z])")


# an explicit potency is a number with its scale attached (30C, 200CH, 6X, 1M, LM6) or Q / MT; "100 x TDS",
# "40 x BD", "30 C" are not ("x" is "times" in a prescription)
_EXPLICIT_POT = re.compile(r"(?<![a-z0-9.])(\d{1,4})(ch|ck|c|x|m)(?![a-z0-9])|(?<![a-z0-9])(?:lm ?\d{1,3})(?![a-z0-9])|"
                           r"(?<![a-z0-9])(q|mt|mother tincture)(?![a-z0-9])|[øɸ]")


_EXPLICIT_D = re.compile(r"(?<![a-z0-9])d(\d{1,3})(?![a-z0-9])")


def explicit_potencies(t, remedy=False):
    """-> [(token, class)] of the explicit potencies in normalised text t. "D30" (decimal) counts only beside a named
    remedy ("D3" is otherwise a vitamin)."""
    out = []
    if remedy:
        out += [(m.group(0), "ultra" if int(m.group(1)) >= 24 else "low") for m in _EXPLICIT_D.finditer(t)]
    for m in _EXPLICIT_POT.finditer(t):
        tok = m.group(0).strip()
        if m.group(1):
            n, scale = int(m.group(1)), m.group(2)
            e = n if scale == "x" else 1000 if scale == "m" else n * 2
            out.append((tok, "ultra" if e >= 24 else "low"))
        elif m.group(3) or tok in ("ø", "ɸ"):
            out.append(("Q", "low"))
        else:
            out.append((tok, "low"))
    return out


def homeo_explicit(text, remedies, products):
    """the homoeopathy read of a line the table already reads as a medicine. Only when the line names a
    homoeopathic remedy, maker or word (or a listed homoeopathic product) AND carries an explicit potency written with
    its scale attached (30C, 200CH, 6X, 1M, Q, MT), with no pharmaceutical strength: "Hypericum 30C", "Belladonna 200CH
    SBL". "Phenytoin 100 x TDS", "Enoxaparin 40 x BD", "Insulin 30 C", "Dolo 650 30X" stay medicines. -> dict or None."""
    t = homeo_text(text)
    for alias, p in products.items():
        if re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(alias), t):
            return homeo(text, remedies, products)
    if _HAS_DOSE.search(t) or _DOSE_WORD.search(t):
        return None
    found, spans = [], []
    for alias in sorted(remedies, key=len, reverse=True):
        for m in re.finditer(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(alias), t):
            if not any(a < m.end() and m.start() < b for a, b in spans):
                spans.append(m.span())
                if remedies[alias] not in found:
                    found.append(remedies[alias])
    if not (found or MAKERS.search(t) or HOMEO_WORDS.search(t)):
        return None
    pots = explicit_potencies(t, bool(found))
    if not pots:
        return None
    return {"text": t, "product": None, "remedies": found, "potencies": pots, "formula": False,
            "topical": bool(_TOPICAL.search(t)), "solid": bool(_SOLID.search(t)), "liquid": bool(_LIQUID.search(t)),
            "alcohol_free": "alcohol free" in t}


def homeo_text(text):
    t = unicodedata.normalize("NFKC", text or "").casefold()
    return " ".join(re.sub(r"[^a-z0-9/.%øɸ]+", " ", t).split())


def homeo(text, remedies, products):
    """-> None (not recognised as homoeopathic) or a dict read of the line. remedies: {alias: record};
    products: {key: manufacturer record}."""
    t = homeo_text(text)
    for alias, p in products.items():
        if re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(alias), t):
            return {"text": t, "product": p, "remedies": [], "potencies": [], "topical": bool(_TOPICAL.search(t)),
                    "solid": bool(_SOLID.search(t))}
    found, spans = [], []
    for alias in sorted(remedies, key=len, reverse=True):
        for m in re.finditer(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(alias), t):
            if not any(a < m.end() and m.start() < b for a, b in spans):
                spans.append(m.span())
                if remedies[alias] not in found:
                    found.append(remedies[alias])
    maker, word = bool(MAKERS.search(t)), bool(HOMEO_WORDS.search(t))
    pots = _potencies(t, maker, bool(found))
    formula = _FORMULA.search(t) if maker else None
    if _COSMETIC_OVERRIDE.search(t) and not pots and not word:
        return None
    biochem = bool(re.search(r"\b(bio ?combination|five phos)\b", t))
    recognised = (word and (pots or found or biochem or "tincture" in t or "homoeopath" in t or "homeopath" in t)) \
        or (maker and (pots or found or formula)) or (found and (pots or _NXM.search(t))) or (biochem and (pots or word))
    if not recognised:
        return None
    return {"text": t, "product": None, "remedies": found, "potencies": pots, "formula": bool(formula) or biochem,
            "topical": bool(_TOPICAL.search(t)), "solid": bool(_SOLID.search(t)),
            "liquid": bool(_LIQUID.search(t)), "alcohol_free": "alcohol free" in t}


# ---- cosmetic and device lines
_SALINE = re.compile(r"\b(saline|sodium chloride)\b.*\b(nasal|nose)\b|\b(nasal|nose)\b.*\b(saline|sodium chloride)\b")
_STEROID_FREE = re.compile(r"\bsteroid[- ]free\b")
_DRUG_WORDS = re.compile(
    r"\b(ketoconazole|clotrimazole|miconazole|terbinafine|luliconazole|itraconazole|steroid|clobetasol|mometasone|"
    r"betamethasone|hydrocortisone|fluticasone|antibiotic|mupirocin|fusidic|clindamycin|erythromycin|neomycin|"
    r"minoxidil|adapalene|tretinoin|isotretinoin|lidocaine|lignocaine|prilocaine|diclofenac|ketoprofen|piroxicam|"
    r"aceclofenac|ibuprofen|nimesulide|heparin|estrogen|estradiol|estriol|nicotine|povidone|permethrin|"
    r"oxymetazoline|xylometazoline|nifedipine|formoterol|budesonide|salbutamol|tiotropium|monosulfiram|tetmosol|"
    r"benzyl benzoate|gamma benzene|lindane|sulfur ointment|tacrolimus|pimecrolimus|fentanyl|nitroglycerin|glyceryl trinitrate|"
    r"enoxaparin|insulin|timolol)\b")
_DOSE = re.compile(r"\b\d+(?:\.\d+)? ?(?:mg|mcg|iu|units?)\b")
_MDI = re.compile(r"\b\d+ ?(?:mcg )?mdi\b")
_ACTIVE = re.compile(
    r"\b(salicylic|saslic|glycolic|mandelic|azelaic|lactic acid|urea|benzoyl peroxide|retinol|retinoid|kojic|arbutin|"
    r"tranexamic|tx|hydroquinone|melasma|pigment\w*|depigment\w*|brightening|lightening|anti ?acne|acne|anti ?dandruff|"
    r"dandruff|anti ?hair ?fall|hair ?fall|regrowth|hair growth|anti ?itch|itch|calamine|scar\w*|antiseptic|medicated|"
    r"anti ?lice|lice|anti ?fungal|fungal|mouth ?wash|hf|af|mx|lozenges?|ear drops|eye drops|diaper rash|vaporub|"
    r"vapou?r rub|magnesium sul(?:ph|f)ate|paste)\b")
_COSMETIC = re.compile(
    r"\b(sunscreen|sun screen|spf ?\d*|moisturi[sz]\w*|emollient|paraffin|ceramide|cleanser|face ?wash|body ?wash|"
    r"shampoo|conditioner|soap|syndet|lip balm|hair colou?r)\b")
_DEVICE = re.compile(
    r"\b(brace|binder|belt|corset|splint|sling|collar|stockings?|crepe bandage|bandage|cast|padding|tape|plaster|"
    r"syringe|gloves?|finger cot|spacer|\w*haler device|device|cpap|bipap|spirometer|sensor|footwear|slippers?|insole|"
    r"pillow|hot water bag|k ?y jelly|lubricant jelly|lubricating jelly)\b")
_DEVICE_DRUGGED = re.compile(r"\b(medicated|drug[- ]eluting|patch)\b")
_NOT_PRODUCT = re.compile(r"\b(steam inhalation|ice pack|slab application|oxygen|o2 therapy|nasal prongs)\b|^other$")
_IV = re.compile(r"\b(ns|dns|rl|iv fluid|normal saline)\b.*\b\d+ ?ml\b|\b\d+ ?ml\b.*\bbag\b")
_FORM = re.compile(r"\b(cream|gel|lotion|ointment|solution|serum|drops|patch|tts|jelly)\b")

NOT_MEDICINE = "not a medicine: not checked for interactions"
NOT_READ_MED = "medicine, not read: not checked"
UNKNOWN_MED = "unknown: may contain a medicine; check composition"
AS_MEDICINE = "read as medicine"


def remedy_on_cosmetic(text, remedies):
    """A homoeopathic maker or remedy named on a cosmetic product without potency: never "not a medicine"."""
    t = homeo_text(text)
    return bool(_COSMETIC_OVERRIDE.search(t) and MAKERS.search(t) and any(
        re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(a), t) for a in remedies))


def cosmetic(text, drug_recognised, borderline=False, triage_class=None):
    """-> None (the line is not a cosmetic, device or procedure line) or "N", "U" or "M"."""
    t = " ".join(re.sub(r"[^a-z0-9+%-]+", " ", unicodedata.normalize("NFKC", text or "").casefold()).split())
    t2 = t.replace("-", " ")
    marked = triage_class in ("cosmetic_skincare", "device_or_consumable") or bool(
        _COSMETIC.search(t2) or _DEVICE.search(t2) or _NOT_PRODUCT.search(t2) or _ACTIVE.search(t2)
        or _SALINE.search(t2) or _IV.search(t2) or _MDI.search(t2) or _FORM.search(t2))
    if not marked:
        return None
    free = _STEROID_FREE.search(t)
    drug_text = _STEROID_FREE.sub(" ", t)
    if _SALINE.search(t2) and not _DRUG_WORDS.search(drug_text):
        return "N"
    # a written dose of a drug (mg, mcg, IU, units) never makes a line "not a medicine"
    if _DOSE.search(t2) and not _COSMETIC.search(t2):
        return "M" if (drug_recognised and not free) else "U"
    if _DRUG_WORDS.search(drug_text) or _MDI.search(t2) or (drug_recognised and not free):
        return "M"
    if free or _NOT_PRODUCT.search(t2) or _IV.search(t2) or _ACTIVE.search(t2) or borderline:
        return "U"
    if _COSMETIC.search(t2):
        return "N"
    if _DEVICE.search(t2) and not _DEVICE_DRUGGED.search(t2):
        return "N"
    return "U"


# ---- product warnings (one per line, never a pair)
# metal wording is a contamination warning; shankh, mandur, pishti, praval are calcium/iron preparations
# and get a calcium/iron note, not the metal warning. Aconitum: the species decides.
_METAL_SPECIFIC = re.compile(
    r"(?<![a-z])(?:yashada|yasad|jasad|ras ?sindoor|ras ?sindur|rasasindura|makaradhwaja?|makardhwaj|kajjali|hingula?|"
    r"parada|abhrak|tamra|naga(?!\s*(?:keshar|kesar|kesara|bala|phani))|vanga|hartal|haratala|manahshila|manashila|"
    r"manah ?sila|swarna ?makshik|svarna ?makshik|swarna|loha|rajata)(?![a-z])")
_METAL_GENERIC = re.compile(r"(?<![a-z])(?:bhasma|bhasm)(?![a-z])")
_MINERAL = re.compile(r"(?<![a-z])(?:pishti|mandur|mandoor|shankh(?!a? ?pushpi)a?|praval|pravala|mukta|kapardika|"
                      r"godanti|tankan|tankana|kamdudha|kamadudha|kamdhudha)(?![a-z])")
_ACONITE_LOW = re.compile(r"(?<![a-z])(?:aconitum\s+(?:heterophyllum|palmatum)|ativisha?|ativish|atees|prativisha?|"
                          r"bikhma)(?![a-z])")
_ACONITE = re.compile(r"(?<![a-z])(?:aconit[a-z]*|vatsanabh[a-z]*|vatsnabh[a-z]*|bach ?nag|mitha ?vish[a-z]*|"
                      r"meetha ?vish|vish ?nag)(?![a-z])")
METAL_TEXT = "may contain mercury, lead or arsenic (contamination reported in published tests)"
RASA_TEXT = ("classical rasa preparation; these usually contain processed mercury, lead or arsenic; check the label")
RASA_BASIS = "INFERRED from name"
# clinical decision (Chandraprabha Vati): iron, may carry other metals; not a mercurial rasa
METAL_NOTE_TEXT = "may contain processed iron or other metals; check the label"
METAL_NOTE_BASIS = "INFERRED from name"
MINERAL_TEXT = ("calcium, iron or borax preparation (shankh, mandur, pishti, praval, tankan, plain kamdudha): counts as "
                "calcium or iron intake; not a metal warning")
_HOMEO_METAL = re.compile(r"(?<![a-z])(?:arsenicum|mercurius|plumbum)(?![a-z])")
ACONITE_TEXT = "contains aconite: cardiotoxic alkaloids; check processing and dose"
ACONITE_LOW_TEXT = "contains a low-toxicity Aconitum species"


def name_regex(name):
    """A formulation name -> a regex on normalised text; spaces in the name may be missing, doubled or written where
    the name has none ("Smriti Sagar Ras" for smritisagar). The whole name must match, end to end."""
    letters = re.sub(r"[^a-z0-9]+", "", unicodedata.normalize("NFKC", name).casefold())
    return re.compile(r"(?<![a-z0-9])" + r"\s*".join(re.escape(c) for c in letters) + r"(?![a-z0-9])")


def _plain(x):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKC", x).casefold()).split())


def homeo_metal_words(text):
    """a homoeopathic Arsenicum, Mercurius or Plumbum below 12C (or Q, or no potency written) carries the metal
    warning; at 12C or more (explicit potency with its scale) it does not."""
    t = homeo_text(text)
    hit = sorted({m.group(0) for m in _HOMEO_METAL.finditer(t)})
    if not hit:
        return []
    classes = [c for _, c in _potencies(t, True, True)]
    if classes and all(c == "ultra" for c in classes):
        return []
    return hit


def warnings(texts, named=()):
    """texts: the line's own text and its ingredient names. named: [(kind, compiled name regex, record)] from the pack.
    -> [(type, message, matched words, basis records)]. Types: metal_containing and aconite are major/review;
    mineral_note and aconite_low_toxicity are notes."""
    low = [unicodedata.normalize("NFKC", x).casefold() for x in texts if x]
    plain = [_plain(x) for x in texts if x]
    out = []

    def found(rx, xs=low):
        return sorted({m.group(0) for x in xs for m in rx.finditer(x)})

    def named_hit(kind):
        hit, basis = set(), []
        for k, nrx, rec in named:
            if k == kind:
                h = {m.group(0) for x in plain for m in nrx.finditer(x)}
                if h:
                    hit |= h
                    basis.append(rec)
        return sorted(hit), basis

    # metal
    spec, gen, mineral = found(_METAL_SPECIFIC), found(_METAL_GENERIC), found(_MINERAL)
    nm, basis = named_hit("metal_containing")
    rn, rbasis = named_hit("rasa_name")
    mn, mbasis = named_hit("metal_note")
    hit = sorted(set(spec) | set(nm))
    if gen and not mineral:
        hit = sorted(set(hit) | set(gen))
    if hit:
        out.append(("metal_containing", METAL_TEXT, hit, basis))
    elif rn:
        out.append(("rasa_name", RASA_TEXT, rn, rbasis))
    elif mn:
        out.append(("metal_note", METAL_NOTE_TEXT, mn, mbasis))
    elif mineral:
        out.append(("mineral_note", MINERAL_TEXT, sorted(set(mineral) | set(gen)), []))
    # aconite: remove the low-toxicity species first; what is left decides
    low_hits = found(_ACONITE_LOW)
    rest = [_ACONITE_LOW.sub(" ", x) for x in low]
    hi = found(_ACONITE, rest)
    an, abasis = named_hit("aconite")
    hi = sorted(set(hi) | set(an))
    if hi:
        out.append(("aconite", ACONITE_TEXT, hi, abasis))
    elif low_hits:
        out.append(("aconite_low_toxicity", ACONITE_LOW_TEXT, low_hits, []))
    return out
