"""7.0.2: read every line the EMR can send. Helpers for api/core.py (no grade or pair row is touched here).

1. ClientCatalogue: an optional, pinned TSV (env DDI_CLIENT_CATALOGUE, pin DDI_CLIENT_CATALOGUE_SHA256) that maps a EMR catalogue
   code or a product text to its ingredients. Read before the existing tiers; absent -> nothing here runs.
2. Not a medicine: kind=non_medicine rows, and (without the map) obvious cosmetics and devices on which no active was read.
3. Stem retry: a no_match line is retried on its stem (pack size, form word, descriptor, flavour, variant word taken off).
4. "|" titles: only the text before the first "|" is read, and such a line is never split.
5. Flavour words are never ingredients; a form word that no product of the brand carries gives ambiguous_product.
"""
import csv
import hashlib
import io
import os
import re

ENV_PATH, ENV_PIN = "DDI_CLIENT_CATALOGUE", "DDI_CLIENT_CATALOGUE_SHA256"
COLUMNS = ("key_type", "key", "kind", "ingredients", "form", "route", "source", "evidence", "confidence")
KINDS = ("medicine", "supplement", "vaccine", "non_medicine")
PLACEHOLDER_UIDS = frozenset(("other_medicine", "other_kx_medicine"))
MATCH = "client_catalogue"


# 13 Dec (fix 13, R-B): map rows the checker never reads (a wrong row stays in the map file until the map lane corrects it; no map edit here).
# "Baidyanath (Noida) Isabgol Husk": the row lists giloy + papaya + dextromethorphan + cetirizine; the line is a psyllium husk.
DISTRUSTED_CODES = frozenset(("mmEqApQwzt6k49L2SiFC",
                              "MSVkrVV9nQtXsrVEr6OV",     # fix 17 (D3): Himalayan Organics Multivitamin: the row lists sildenafil
                              "Fgq0CcbXTrnyf8pMIQDN"))   # fix 17 (D6): Hexilak Ultra Gel: LOW row lists ondansetron (Hexilak is onion extract + heparin)
# fix 17: rows keyed by text that the checker never reads (reason per row; for the map lane)
DISTRUSTED_TEXTS = frozenset((
    "himalayan organics multivitamin with probiotics for energy & digestion | tablet",   # D3: sildenafil on a multivitamin
    "hexilak ultra gel",                                                                  # D6: LOW row: ondansetron + ascorbic acid on an onion-extract gel
    "tab urimax",                                                                         # D6: LOW row: tamsulosin + solifenacin; plain Urimax is tamsulosin
))


class CatalogueRefused(Exception):
    pass


# ---------------------------------------------------------------- text helpers
_BAR = re.compile(r"[|｜]")
# fix 3 (m2): only a pack count is stripped ("10s", "(1 * 10)"), and a net weight or volume in gm/gms/ltr/l; a number followed by mg, g, mcg, ml, iu or
# % is a STRENGTH and is never taken for a pack size ("Ceftriaxone 2g" is not "Ceftriaxone 1g")
_PACK_TAIL = re.compile(
    r"(?:\s*[\(\[]\s*\d+\s*[*xX×]\s*\d+\s*[\)\]]"                               # (1 * 10)
    r"|\s+\d+\s*'?\s*s"                                                                # 10s, 15's
    r"|\s+\d+(?:\.\d+)?\s*(?:gm|gms|ltr)"                                              # 55gm
    r"|\s+\d+(?:\.\d+)?(?:gm|gms|ltr))\s*$", re.I)


def bar_cut(s):
    """The text before the first "|" (a shop title: "Name | claims | pack"). Returns s when nothing is left before the bar."""
    if not isinstance(s, str) or not _BAR.search(s):
        return s
    head = _BAR.split(s, 1)[0].strip()
    return head if head else s


def has_bar(s):
    return isinstance(s, str) and bool(_BAR.search(s))


def norm_text(s):
    """lowercase, collapse whitespace, strip trailing pack sizes ("10s", "(1 * 10)", "10ml", "55gm")."""
    t = " ".join((s or "").lower().split())
    for _ in range(3):
        n = _PACK_TAIL.sub("", t).strip()
        if n == t:
            break
        t = n
    return t


class ClientCatalogue:
    """The client catalogue map. Lookup: code (exact), then normalised text (exact)."""

    def __init__(self, rows, content_sha256, path=None):
        self.content_sha256, self.path = content_sha256, path
        self.by_code, self.by_text, self.n = {}, {}, 0
        for r in rows:
            kt, key = (r.get("key_type") or "").strip().lower(), (r.get("key") or "").strip()
            if not key or kt not in ("code", "text") or (kt == "code" and key in DISTRUSTED_CODES) or (kt == "text" and norm_text(key) in DISTRUSTED_TEXTS):
                continue
            r = {k: (r.get(k) or "").strip() for k in COLUMNS}
            r["key_type"], r["confidence"] = kt, (r["confidence"] or "low").lower()   # fix 3 (m1): a blank confidence is low, never high
            if r["kind"] not in KINDS:
                continue
            (self.by_code if kt == "code" else self.by_text).setdefault(key if kt == "code" else norm_text(key), r)
            self.n += 1

    @classmethod
    def open(cls, path=None, expect_sha=None, no_pin=False):
        """-> ClientCatalogue, or None when no file is named (then answers are exactly as without it). Refuses (raises) on a file
        that is missing or does not carry the pinned sha256, and on a file with no pin unless no_pin."""
        path = path or os.environ.get(ENV_PATH) or None
        expect_sha = (expect_sha or os.environ.get(ENV_PIN) or "").strip().lower() or None
        if not path:
            if expect_sha:
                raise ValueError("a client catalogue pin is given but no catalogue file: give --client-catalogue (or %s)" % ENV_PATH)
            return None
        if not expect_sha and not no_pin:
            raise CatalogueRefused("no pin for the client catalogue: give --client-catalogue-expect-sha256 (or %s), "
                                   "or --no-pin-i-know for staging only" % ENV_PIN)
        try:
            raw = open(path, "rb").read()
        except OSError as e:
            raise CatalogueRefused("client catalogue %s cannot be read: %s" % (os.path.basename(path), e.__class__.__name__))
        sha = hashlib.sha256(raw).hexdigest()
        if expect_sha and sha != expect_sha:
            raise CatalogueRefused("client catalogue sha256 %s is not the expected %s" % (sha, expect_sha))
        text = raw.decode("utf-8-sig")
        rd = csv.DictReader(io.StringIO(text), delimiter="\t", quoting=csv.QUOTE_NONE)
        if not rd.fieldnames or not {"key_type", "key", "kind", "ingredients"} <= set(rd.fieldnames):
            raise CatalogueRefused("client catalogue %s has no key_type/key/kind/ingredients header" % os.path.basename(path))
        return cls(rd, sha, path)

    def _with_text_row(self, row, it):
        """fix 9: a uid can only help. When the line's text also names a row, that row's ingredients are added to the uid row's (the uid row
        first), so a line sent with a uid and a text never reads less than the same text sent alone. A non-medicine row is never merged."""
        if row["kind"] == "non_medicine":
            return row
        for k in ("text", "brand_name"):
            v = it.get(k)
            if isinstance(v, str) and v.strip():
                t = self.by_text.get(norm_text(v)) or self.by_text.get(" ".join(v.lower().split()))
                if t is not None and t is not row and t["kind"] != "non_medicine" and t["ingredients"].strip():
                    have = [x.strip() for x in row["ingredients"].split("+") if x.strip()]
                    seen = {x.lower() for x in have}
                    add = [x.strip() for x in t["ingredients"].split("+") if x.strip() and x.strip().lower() not in seen]
                    conf = "high" if "high" in (row["confidence"], t["confidence"]) else row["confidence"]
                    return dict(row, ingredients=" + ".join(have + add), confidence=conf)
        return row

    def lookup(self, it):
        """-> (row, via) for a request line, or (None, None). via: 'code' | 'text'."""
        for k in ("code", "uid", "drug_code"):
            v = it.get(k)
            if isinstance(v, str) and v.strip() and v.strip() not in PLACEHOLDER_UIDS:
                row = self.by_code.get(v.strip())
                if row is not None:
                    return self._with_text_row(row, it), "code"
        for k in ("text", "brand_name"):
            v = it.get(k)
            if isinstance(v, str) and v.strip():
                key = norm_text(v)
                row = self.by_text.get(key) or self.by_text.get(" ".join(v.lower().split()))
                if row is not None:
                    return row, "text"
        return None, None

    def info(self):
        return {"file": os.path.basename(self.path or ""), "content_sha256": self.content_sha256, "rows": self.n}


# ---------------------------------------------------------------- not a medicine
_NM = [
    ("cosmetic", re.compile(r"(?<![a-z])(?:sun\s*screen|sunblock|sun\s*block|spf\s*\d+|moisturi[sz]er|moisturi[sz]ing|cleanser|shampoo|"
                            r"conditioner|face\s*wash|facewash|body\s*wash|hand\s*wash|soap|toner|face\s*mask|face\s*pack|body\s*scrub|"
                            r"face\s*scrub|deodorant|hair\s*oil|hair\s*mask|lip\s*balm|body\s*lotion|day\s*cream|night\s*cream)(?![a-z])", re.I)),
    ("cosmetic", re.compile(r"(?<![a-z])serum(?![a-z])", re.I)),     # only with a skin or hair word, below
    ("device", re.compile(r"(?<![a-z])(?:(?:knee|ankle|elbow|wrist|shoulder|back|neck|thumb|calf|thigh|hand|abdominal|lumbar|tennis\s+elbow)\s+"
                          r"(?:brace|support|guard|wrap|sleeve|belt)|brace|stockings?|(?:rib|lumbar|abdominal|back|cervical|surgical|"
                          r"knee|hernia)\s+belt|cervical\s+collar|glucometer|glucose\s+(?:test\s+)?strips?|test\s+strips?|blood\s+glucose\s+"
                          r"(?:monitor|meter)|respirometer|thermometer|oximeter|bp\s+monitor|nebuli[sz]er\s+(?:machine|kit)|"
                          r"splint|walker|crutch(?:es)?|lancets?|syringe\s+(?:pump|filter)|diapers?|sanitary\s+(?:pads?|napkins?)|"
                          r"compression\s+(?:stocking|sock)s?)(?![a-z])", re.I)),
]
_SKIN_HAIR = re.compile(r"(?<![a-z])(?:skin|hair|face|facial|dark\s+spots?|brighten\w*|glow\w*|anti[\s-]?ageing|anti[\s-]?aging|"
                        r"wrinkle\w*|pigmentation|acne\s+scar\w*|under\s*eye)(?![a-z])", re.I)


# fix 3/5B (M1'): the name rule never applies to a text that names a medicine: a medicated word ANYWHERE in the title, before or after a "|"
# (anti-dandruff, antifungal, anti-scabies, lice, acne, pimple, psoriasis, eczema, a % strength, medicated, minoxidil, ketoconazole ...).
# The caller also tests the resolver (a brand it calls ambiguous or knows as a medicine) and every table molecule name in the title.
MEDICATED = re.compile(r"(?<![a-z])(?:anti[\s-]?dandruff|dandruff|anti[\s-]?fungal|anti[\s-]?scabies|scabies|lice|acne|pimples?|psoriasis|eczema|"
                       r"medicated|minoxidil|ketoconazole|antiseptic|anti[\s-]?bacterial|salicylic|azelaic|benzoyl|triclosan|zinc\s+pyrithione|"
                       r"coal\s+tar|ciclopirox)(?![a-z])|\d\s*%", re.I)


def names_medicated(text):
    """True when the title holds a medicated word (anywhere, also after a "|")."""
    return isinstance(text, str) and bool(MEDICATED.search(text))


def is_device(text):
    """True when the (bar-cut) text is a device (brace, stocking, strip ...), never a medicine brand."""
    t = bar_cut(text) if isinstance(text, str) else ""
    return any(kind == "device" and rx.search(t) for kind, rx in _NM)


def non_medicine_rule(text):
    """'non_medicine' when the (bar-cut) text is an obvious cosmetic or a device, else None. Called only for a line on which no
    active ingredient was read; a line that reads as a medicine never gets here."""
    if not isinstance(text, str) or not text.strip():
        return None
    t = bar_cut(text)
    for kind, rx in _NM:
        if rx.search(t):
            if rx.pattern.startswith("(?<![a-z])serum") and not _SKIN_HAIR.search(t):
                continue
            return "non_medicine"
    return None


# ---------------------------------------------------------------- stem retry
FORM_CANON = {
    "tab": "tablet", "tabs": "tablet", "tablet": "tablet", "tablets": "tablet", "captab": "tablet",
    "cap": "capsule", "caps": "capsule", "capsule": "capsule", "capsules": "capsule",
    "syp": "syrup", "syrup": "syrup", "susp": "suspension", "suspension": "suspension",
    "inj": "injection", "injection": "injection", "gel": "gel", "cream": "cream", "crm": "cream",
    "oint": "ointment", "ointment": "ointment", "pow": "powder", "powder": "powder", "drops": "drops", "drop": "drops",
    "sachet": "sachet", "spray": "spray", "lotion": "lotion", "gargle": "gargle", "mouthwash": "gargle",
    "lozenge": "lozenge", "lozenges": "lozenge",
}
# fix 26 (7.0.5): form words the first reading does not know. They are used ONLY by the stem retry (stem_parts), never by FORM_CANON's other
# callers, so a line that reads today is read as before. word(s) -> the form given to the engine ("" = no value is right: the word is
# dropped and stays in stem_retry.dropped). Patch words give "patch" (grading_policy.json decides which transdermal drugs act on the whole
# body; other patches stay local), suppository words "suppository", pens / cartridges / syringes / implants / depots "injection",
# inhaled words "inhaler" (read as inhaled, never as skin or nose), S/L "sublingual", N/S "nasal spray". NOT "tds": three times a day.
_XF = {}
for _ws, _f in (
    ("patch patches plaster plasters transdermal tts", "patch"),
    ("transdermal patch|transdermal patches|transdermal system|transdermal therapeutic system|therapeutic system|td system|td patch", "patch"),
    ("suppository suppositories supp supps", "suppository"),
    ("respule respules nebule nebules neb nebs nebulisation nebulization nebuliser nebulizer rotacap rotacaps respicap respicaps transcap "
     "transcaps dpi mdi", "inhaler"),
    ("nebulisation solution|nebulization solution|nebuliser solution|nebulizer solution|respiratory solution|inhalation capsule|"
     "inhalation capsules|inhalation solution", "inhaler"),
    ("pfs pen pens penfill flexpen kwikpen solostar cartridge cartridges cart carts syringe syringes implant implants depot", "injection"),
    ("pre-filled syringe|prefilled syringe|pre-filled pen|prefilled pen|pre filled syringe|pre filled pen|pre-filled pens|prefilled pens", "injection"),
    ("s/l", "sublingual"),
    ("n/s", "nasal spray"),
    ("gum|chewing gum|film|oral film|films|enema|enemas|pessary|pessaries", ""),
):
    for _w in (_ws.split("|") if "|" in _ws else _ws.split()):
        _XF[tuple(_w.split())] = _f
_XMAX = max(len(k) for k in _XF)
# instruction words: taken off in the stem retry (the dose written on the line is not part of the product)
_INSTR = frozenset(("hs", "bd", "bid", "tid", "qid", "qd", "qds", "tds", "sos", "stat", "prn", "od"))   # "od" is taken off only after a number

_INSTR_PHRASE = (("once", "a", "day"), ("once", "daily"), ("twice", "a", "day"), ("twice", "daily"), ("three", "times", "a", "day"),
                 ("at", "night"), ("at", "bedtime"), ("after", "food"), ("before", "food"), ("after", "meals"), ("before", "meals"),
                 ("empty", "stomach"), ("when", "required"), ("if", "needed"), ("as", "needed"), ("as", "required"))
_NUM = re.compile(r"\d")


def _instr_len(low, i):
    """Number of words at low[i:] that are an instruction ("for 5 days", "x 5 days", "HS", "once a day", "at night" ...), else 0."""
    n = len(low)
    if i >= n:
        return 0
    w = low[i]
    for ph in _INSTR_PHRASE:
        if tuple(low[i:i + len(ph)]) == ph:
            return len(ph)
    m = re.fullmatch(r"(?:for|x|\u00d7)", w)
    if m and i + 1 < n:
        if re.fullmatch(r"\d+", low[i + 1]) and i + 2 < n and re.fullmatch(r"(?:days?|d|weeks?|wks?|months?|doses?|times?)", low[i + 2]):
            return 3
        if re.fullmatch(r"\d+(?:days?|d|weeks?|wks?|months?)", low[i + 1]):
            return 2
    if re.fullmatch(r"x\d+(?:days?|d|weeks?|wks?)?", w) or re.fullmatch(r"\d+\s*(?:days?|d|weeks?|wks?)", w):
        return 1
    if w == "od":
        return 1 if (i > 0 and (_NUM.search(low[i - 1]) or low[i - 1] in ("mg", "mcg", "g", "gm", "ml", "iu"))) or _instr_len(low, i + 1) else 0
    if w in _INSTR:
        return 1
    if re.fullmatch(r"\d+(?:/\d+)?-\d+(?:/\d+)?-\d+(?:/\d+)?(?:-\d+)?", w):
        return 1
    return 0
CONFLICT_FORMS = {"gargle": "gargle", "lozenge": "lozenge"}    # a form word no syrup or tablet of the brand can satisfy
FLAVOURS = frozenset(("orange", "mint", "lemon", "strawberry", "mango", "pineapple", "cola"))
DESCRIPTORS = frozenset(("antacid", "antigas", "chewable"))
DESCRIPTOR_PHRASES = (("pain", "relief"), ("sugar", "free"))
ACTIV = frozenset(("activ", "active"))
VARIANTS = frozenset(("forte", "plus", "d", "m", "xt", "ls", "cr", "sr", "od", "mr"))
# listed as NOT adding an ingredient to the plain brand (a strength or a release type); the others (plus, d, m, xt, ls) may add one
NON_ADDING = frozenset(("forte", "cr", "sr", "od", "mr"))
_STEM_PACK = re.compile(r"[\(\[]\s*\d+\s*[*xX×]\s*\d+\s*[\)\]]|(?<![a-z0-9.])\d+\s*'?\s*s(?![a-z0-9])|"
                        r"(?<![a-z0-9.])\d+(?:\.\d+)?\s*(?:ml|gm|gms|g|ltr|l)(?![a-z0-9])", re.I)
MAX_CANDIDATES = 8


def _words(text):
    t = _STEM_PACK.sub(" ", text or "")
    return [w for w in re.split(r"[\s,;]+", t.strip()) if w.strip(" .()[]")]


def _lw(w):
    return w.strip(" .()[]").lower()


def stem_parts(text):
    """-> dict(brand=[words kept], form=canonical form word or None, dropped=[words], activ=[...], variants=[trailing variant words]) or
    None when nothing was taken off."""
    ws = _words(bar_cut(text))
    low = [_lw(w) for w in ws]
    keep, dropped, form, activ, i = [], [], None, [], 0
    while i < len(ws):
        w = low[i]
        if i + 1 < len(ws) and (w, low[i + 1]) in DESCRIPTOR_PHRASES:
            dropped.append(ws[i] + " " + ws[i + 1])
            i += 2
            continue
        k = _instr_len(low, i) if keep else 0
        if k:                                          # fix 26: an instruction ("HS", "for 5 days") is not part of the product
            dropped.append(" ".join(ws[i:i + k]))
            i += k
            continue
        xl = next((n for n in range(min(_XMAX, len(ws) - i), 0, -1) if tuple(low[i:i + n]) in _XF), 0) if keep else 0
        if xl and w not in FORM_CANON:                 # fix 26: a form word the first reading does not know
            if form is None and _XF[tuple(low[i:i + xl])]:
                form = _XF[tuple(low[i:i + xl])]
            dropped.append(" ".join(ws[i:i + xl]))
            i += xl
            continue
        if w in FORM_CANON and not (keep == [] and i + 1 == len(ws)):     # a lone form word is not a brand
            if form is None:
                form = FORM_CANON[w]
            dropped.append(ws[i])
        elif w in FLAVOURS or w in DESCRIPTORS:
            dropped.append(ws[i])
        elif w in ACTIV and keep:
            activ.append(ws[i])
            keep.append(ws[i])
        else:
            keep.append(ws[i])
        i += 1
    lk = [_lw(w) for w in keep]
    j = 0
    while keep and j < len(lk):                        # fix 26: a text of nothing but form and instruction words has no brand
        step = next((n for n in range(min(_XMAX, len(lk) - j), 0, -1) if tuple(lk[j:j + n]) in _XF), 0) or _instr_len(lk, j)
        if not step:
            break
        j += step
    if keep and j >= len(lk):
        keep = []
    return {"brand": keep, "form": form, "dropped": dropped, "activ": activ}


def stem_candidates(text):
    """-> [(candidate text, form to give the resolver or None, stripped form word, dropped variant words, dropped words)] best first."""
    p = stem_parts(text)
    if not p["brand"]:
        return []
    out, seen = [], set()
    orig = " ".join(bar_cut(text or "").lower().split())

    def add(words, with_form, variants=()):
        t = " ".join(words).strip()
        if not t:
            return
        cand = (t + " " + p["form"]) if (with_form and p["form"]) else t
        key = (cand.lower(), None if with_form else p["form"])
        if key in seen or cand.lower() == orig:
            return
        seen.add(key)
        out.append((cand, None if with_form else p["form"], p["form"], tuple(variants), tuple(p["dropped"])))

    shapes = [list(p["brand"])]
    if p["activ"]:
        shapes.append([w for w in p["brand"] if _lw(w) not in ACTIV])
    for words in shapes:
        add(words, True)
        if p["form"]:
            add(words, False)
    for words in shapes:                               # then the variant word(s) off the end (or anywhere after the first word)
        ws = list(words)
        dv = []
        while len(ws) > 1 and _lw(ws[-1]) in VARIANTS:
            dv.insert(0, _lw(ws.pop()))
        if dv:
            add(ws, True, dv)
            if p["form"]:
                add(ws, False, dv)
    return out[:MAX_CANDIDATES]


_FILLER = frozenset(("vitamin", "vit", "and", "with", "plus", "mineral", "minerals", "complex", "of", "the", "for", "w", "in"))
_VITLETTER = re.compile(r"[a-k]\d{0,2}\Z")


def prefix_candidates(text):
    """Brand prefixes of a long title ("Shelcal 500 Calcium+Vitamin D3 Tablet" -> "Shelcal 500"): [(prefix, rest words)]; the caller keeps
    one only when the rest is nothing but words the prefix's own ingredients (or vitamin letters) account for."""
    ws = _words(bar_cut(text))
    out = []
    for n in range(min(len(ws) - 1, 3), 0, -1):
        pre, rest = ws[:n], ws[n:]
        if re.fullmatch(r"\d+(?:\.\d+)?", _lw(pre[0])) or not re.search(r"[a-z]", _lw(pre[0])):
            continue
        out.append((" ".join(pre), rest))
    return out


def rest_covered(rest, ingredient_names):
    """True when every word of `rest` is a form/descriptor/flavour/pack/filler word, a number, a vitamin letter, or a word of an ingredient name."""
    have = set()
    for n in ingredient_names:
        have.update(re.findall(r"[a-z0-9]+", (n or "").lower()))
    for chunk in rest:
        for w in re.findall(r"[a-z0-9]+", chunk.lower()):
            if (w in FORM_CANON or w in FLAVOURS or w in DESCRIPTORS or w in ACTIV or w in _FILLER or w in have
                    or re.fullmatch(r"\d+(?:\.\d+)?(?:mg|mcg|iu|ml|gm|g)?", w) or _VITLETTER.fullmatch(w)):
                continue
            return False
    return True


# ---------------------------------------------------------------- flavour words are never ingredients
def drop_flavour_ingredients(r, text):
    """A resolved read that took a flavour word of the text as an ingredient ("Limcee Chewable Tablet Orange" -> orange allergenic extract)
    loses that ingredient when another one remains. -> (r, [dropped names])."""
    try:
        ings = r.get("ingredients") or []
        if r.get("status") != "resolved" or len(ings) < 2 or not isinstance(text, str):
            return r, []
        words = set(re.findall(r"[a-z]+", text.lower())) & FLAVOURS
        if not words:
            return r, []
        keep, drop = [], []
        for i in ings:
            nm = set(re.findall(r"[a-z]+", str(i.get("name") or "").lower()))
            if nm & words and i.get("match") in ("token_longest", "fuzzy", "spelling_assumed", "brand", "brand_name"):
                drop.append(i)
            else:
                keep.append(i)
        if not drop or not keep:
            return r, []
        r = dict(r, ingredients=keep)
        return r, [str(i.get("name")) for i in drop]
    except Exception:
        return r, []


# ---------------------------------------------------------------- fix 6: the catalogue never removes what the checker read
_EXC_WORD = re.compile(r"\b(water|aqua|aloe|flavou?r\w*|fragrance|parfum|perfume|colou?r\w*|paraffin|flaxseed|linseed|vaseline|petrolatum|base)\b", re.I)
_EXC_FRUIT = re.compile(r"\b(orange|lemon|lime|mango|strawberry|grape|apple|pineapple|banana|cherry|raspberry|peach|fruit|citrus)\b.*\b(extract|juice|pulp|peel|oil|flavou?r)\b"
                        r"|\b(extract|juice|pulp|peel|oil|flavou?r)\b.*\b(orange|lemon|lime|mango|strawberry|grape|apple|pineapple|banana|cherry|raspberry|peach|fruit|citrus)\b", re.I)


def is_excipient(name):
    """True for an excipient / flavour / base / cosmetic word: water, aloe, a flavour or fruit extract, a paraffin base, a fragrance, a colour,
    or a name the KB triage classed excipient_or_base / cosmetic_only. A catalogue row never ADDS such a name to a line the checker read."""
    from . import p702_excipients
    n = " ".join(str(name or "").lower().split())
    if not n:
        return True
    return n in p702_excipients.NAMES or bool(_EXC_WORD.search(n) or _EXC_FRUIT.search(n))


def row_parts(ingredients):
    return [p.strip() for p in str(ingredients or "").split("+") if p.strip()]
