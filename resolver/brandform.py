"""Strength-tolerant brand reading, and the "not checked" notes that keep a partial read from being silent.

Two general rules, no list of brands:

1. A line whose brand name is held (brand rows, or the brand part of a formulary item's text) is read as that product
   even when the older tiers could not: the written strength, pack words, a doubled form word, a product description
   after the name, or a generic composition written beside the name never leave a known brand unread.  The products of
   exactly that name are narrowed by form and then by strength; with no product of the written strength the nearest one
   of the same form is read and the line says `strength_not_matched`.  Products that still differ are all checked
   (`sources_disagree`) when they share a drug; products with no drug in common stay could-not-check.
2. A read that is visibly short of the line says so: more strengths than ingredients, a name that promises more
   ingredients than were read, a variant letter that adds nothing over the plain brand, a formulary composition with a
   part that maps to no molecule.

Pure stdlib, deterministic.
"""
import csv
import re

from . import normalise as N

STRENGTH_NOT_MATCHED = "strength_not_matched"
FORM_NOT_MATCHED = "form_not_matched"
NO_INGREDIENT = "strength_without_ingredient"
NAME_PROMISES = "combination_name_ingredient_missing"
VARIANT_SAME = "variant_ingredient_not_recorded"
UNMAPPED = "combination_component_unresolved"
TAIL = "not_checkable_component"
STRENGTH_MATCHED = "strength_matched"          # internal: never part of an answer
OTHER_RECORD = "not_in_every_product"

_AMOUNT = r"\d+(?:\.\d+)?(?:,\d{3})*"
_UNIT = (r"(?:mg|mcg|[µμu]g|gms?|g|ml|iu|i\.u\.?|units?|u|meq|mmol|cu|k|"
         r"(?:million|billion|lakhs?|lacs?)(?:\s*(?:spores?|cfu))?|spores?|cfu)(?![a-z])")
_PCT = r"(?:%(?:\s*(?:w\s*/\s*[wv]|v\s*/\s*v|[wv]\s*/?\s*$))?)"      # the last: a strength field cut short ("5% w/")
_PER = (r"(?:\s*(?:/|per(?![a-z]))\s*(?:\d+(?:\.\d+)?\s*)?(?:ml|g|gm|spray|dose|puff|actuation|vial|tab(?:let)?|cap)"
        r"(?:\.\d+)?(?![a-z]))?")
_ONE = r"(?<![a-z0-9.])(" + _AMOUNT + r")\s*(?:(" + _UNIT + r")|(" + _PCT + r"))" + _PER
_STR = re.compile(_ONE)
_CHAIN_PART = r"(?<![a-z0-9.])" + _AMOUNT + r"\s*(?:" + _UNIT + r"|" + _PCT + r")" + _PER
_CHAIN = re.compile(_CHAIN_PART + r"(?:\s*\+\s*" + _CHAIN_PART + r")+")
_BARE_CHAIN = re.compile(r"(?<![a-z0-9.])\d+(?:\.\d+)?(?:\s*[+/]\s*\d+(?:\.\d+)?)+(?![a-z0-9.])")
_PACK = re.compile(r"\(\s*\d+\s*[*x]\s*\d+\s*(?:ml\s*)?\)|\(\s*\d+(?:\.\d+)?\s*ml\s*each\s*\)"
                   r"|(?<![a-z0-9])\d+\s*'?s(?![a-z0-9])")
_CUT_DESC = re.compile(r"\s\|\s|\s{3,}|\s(?=(?:for|with|provides|relieves)\s)|\s(?=\d+(?:\.\d+)?\s*ml\s+contains?\s)")
_STRIP = re.compile(r"(?<![a-z0-9])(?:7|10|14|15|20|30)\s*'?s(?![a-z0-9])")
_NAME_MASS = r"\d+(?:\.\d+)?\s*(?:mg|mcg)(?![a-z])"
_NAME_CHAIN = re.compile(r"(?<![a-z0-9.])" + _NAME_MASS + r"(?:\s*[+/]\s*" + _NAME_MASS + r")+")
_GLUED_PACK = re.compile(r"(?<![a-z0-9])\d+(?:ml|gm|mg)(?=[a-z]{4,})")      # "100MLCITRALKA"

_FORMS = {
    "tab": "tab", "tabs": "tab", "tablet": "tab", "tablets": "tab", "tabl": "tab", "caplet": "tab",
    "dispersible": "tab", "chewable": "tab",
    "cap": "cap", "caps": "cap", "capsule": "cap", "capsules": "cap", "softgel": "cap",
    "syp": "liq", "syrup": "liq", "syr": "liq", "susp": "liq", "suspension": "liq", "solution": "liq", "soln": "liq",
    "solu": "liq", "liquid": "liq", "linctus": "liq", "elixir": "liq",
    "drops": "drops", "drop": "drops",
    "inj": "inj", "injection": "inj", "infusion": "inj", "vial": "inj", "ampoule": "inj", "amp": "inj", "vaccine": "inj",
    "pen": "inj", "penfill": "inj", "cartridge": "inj", "refil": "inj", "refill": "inj", "flextouch": "inj",
    "solostar": "inj", "pfs": "inj",
    "gel": "gel", "cream": "cream", "crema": "cream", "oint": "oint", "ointment": "oint", "lotion": "lotion", "liniment": "liniment",
    "spray": "spray", "sray": "spray", "powder": "powder", "sachet": "powder", "granules": "powder",
    "respules": "neb", "respule": "neb", "resp": "neb", "neb": "neb", "nebuliser": "neb", "inhaler": "inhaler",
    "rotacap": "inhaler", "rotacaps": "inhaler", "soap": "soap", "shampoo": "shampoo", "wash": "wash",
    "facewash": "wash", "gargle": "gargle", "mouthwash": "gargle", "serum": "serum", "patch": "patch",
    "lozenge": "lozenge", "lozenges": "lozenge", "paint": "paint", "respicaps": "inhaler",
}
_SITES = frozenset(("eye", "ear", "nasal", "oral", "mouth", "vaginal", "flex", "touch", "sugar", "free", "sf"))
_FLAVOUR = frozenset(("mint", "orange", "flavour", "flavor", "mango"))
_DESCRIPTORS = frozenset(("probiotic", "supplement", "saline", "relief", "daily"))
_PROMISE = {"trio": 3, "triple": 3}
_VARIANT = frozenset(("d", "plus", "trio", "sp", "mf", "cv"))
_NUM = re.compile(r"\d+(?:\.\d+)?\Z")
# forms that are the same way in: only among these may a product of another form answer for a line
_NEAR_FORMS = (frozenset(("tab", "cap")), frozenset(("liq", "drops", "powder")), frozenset(("spray", "drops")),
               frozenset(("gel", "cream", "oint", "lotion")))
_SALTS = frozenset("""sodium potassium calcium hydrochloride hcl maleate tartrate citrate oxalate fumarate besylate succinate
    propeanate propionate furoate trihydrate dihydrate""".split())


def _value(amount, unit, pct):
    v = float(amount.replace(",", ""))
    if pct:
        return ("%", v)
    u = unit.replace(" ", "")
    if u in ("mg",):
        return ("m", v)
    if u in ("g", "gm", "gms"):
        return ("m", v * 1000)
    if u in ("mcg", "µg", "μg", "ug"):
        return ("m", v / 1000)
    if u == "k":
        return ("?", v * 1000)
    if u == "ml":
        return ("v", v)
    return ("?", v)


def strengths_in(folded):
    """-> list of (dimension, value) written in already folded text; bare numbers are not included."""
    return [_value(a, u, p) for a, u, p in _STR.findall(folded)]


def chain_length(folded):
    """The number of strengths in the longest '+'-joined chain of the line (0: the line states no chain)."""
    t = _PACK.sub(" ", folded)
    best = 0
    for m in _CHAIN.finditer(t):
        best = max(best, len(_STR.findall(m.group(0))))
    return best


class Line:
    """A written line, or a product name, taken apart: name words, form class, sites, strengths."""
    __slots__ = ("words", "form", "values", "tail", "text", "mid")

    def __init__(self, folded, cut=True):
        t = re.sub(r"\bmouth\s+wash\b", "mouthwash", folded)
        self.tail = ""
        if cut:
            m = _CUT_DESC.search(t)
            if m and N.light(t[:m.start()]):
                t, self.tail = t[:m.start()], t[m.end():]
        self.text = t
        t = _PACK.sub(" ", _GLUED_PACK.sub(" ", t))
        # a "+" with no name word after it is the word "plus" ("Ascoril D + Syp")
        t = re.sub(r"(?<=[a-z0-9])\s*\+(?=\s*(?:$|(?:syp|syrup|syr|tab|tablet|cap|capsule|susp|inj)\b))", " plus", t)
        values = []

        def take(m):
            values.append(_value(m.group(1), m.group(2), m.group(3)))
            return " "
        t = _STR.sub(take, t)

        def bare(m):
            values.extend(("?", float(x)) for x in re.findall(r"\d+(?:\.\d+)?", m.group(0)))
            return " "
        t = _BARE_CHAIN.sub(bare, t)
        t = re.sub(r"[+/,;&]", " + ", t)
        toks = [x for x in re.sub(r"(?<!\d)\.|\.(?!\d)|[^\w.+]+|_", " ", t).split()]
        words, forms, self.mid = [], [], None
        for x in toks:
            if x in _FORMS:
                forms.append(_FORMS[x])
                if self.mid is None and words:
                    self.mid = len(words)
            elif x in _SITES or (forms and x in _FLAVOUR):
                continue
            elif _NUM.match(x):
                values.append(("?", float(x)))
            elif re.match(r"\d+k\Z", x):
                values.append(("?", float(x[:-1]) * 1000))
            elif re.match(r"\d+(?:mg|mcg|ml|g|gm|iu)\Z", x):
                continue
            else:
                words.append(x)
        while words and words[-1] == "+":
            words.pop()
            if self.mid is not None:
                self.mid = min(self.mid, len(words))
        while words and words[0] == "+":
            words.pop(0)
        half = len(words) // 2
        if half and len(words) == 2 * half and words[:half] == words[half:]:
            words = words[:half]                    # the strength field repeats the name ("Hifenac MR Tab Hifenac MR Tab")
        self.words = words
        self.values = values
        if "inj" in forms:
            self.form = "inj"
        elif "neb" in forms:
            self.form = "neb"
        elif "drops" in forms:
            self.form = "drops"
        else:
            self.form = forms[0] if forms else None
        if self.form is None and _STRIP.search(self.text):
            self.form = "tab"                       # a count per strip ("10s") and no form word: a solid oral pack


def _key(words):
    return " ".join(w for w in words if w != "+")


def _match(line_values, row_values):
    """3 the same strengths, 2 every written strength is the product's, 1 every product strength is written, 0 none."""
    def has(v, pool):
        return any(abs(v[1] - w[1]) < 1e-6 * max(1.0, v[1]) and (v[0] == w[0] or "?" in (v[0], w[0])) for w in pool)
    wanted = [v for v in line_values if v[0] != "v"]
    held = [v for v in row_values if v[0] != "v"]
    if not wanted or not held:
        return 0
    a = all(has(v, held) for v in wanted)
    b = all(has(w, wanted) for w in held)
    return 3 if a and b else 2 if a else 1 if b else 0


class BrandForm:
    """Mixed into the Resolver: reads the tables the resolver has already loaded."""

    def _bf_index(self):
        """name key -> [(mols, form class, strengths, unmapped parts)] over brand rows and formulary brand texts."""
        if getattr(self, "_bfi", None) is not None:
            return self._bfi
        if getattr(self, "_bf_busy", False):         # a nested warm() while the unmapped parts are read below
            return {}
        self._bf_busy = True
        self._ensure_brands()
        if not self._ing_loaded:
            self._load_ingredients()
        strength = {}
        header, rows = self._table("brand_ingredients")
        if "strength_text" in header:
            ip, isx = header.index("product_id"), header.index("strength_text")
            for r in rows:
                if r[isx] and r[isx] != "None":
                    strength.setdefault(int(r[ip]), []).append(r[isx])
        index = {}
        for i, k in enumerate(self._bkey):
            index.setdefault(k, []).append(i)
        out, chains = {}, {}
        h, brows = self._table("brands")
        ip, ib, jf = h.index("product_id"), h.index("brand_name"), h.index("form")
        for r in brows:
            pid = int(r[ip])
            m = _NAME_CHAIN.search(N.fold(r[ib]))
            if m:
                chains[pid] = len(re.findall(_NAME_MASS, m.group(0)))
            line = Line(N.fold(r[ib]), cut=False)
            key = _key(line.words)
            if not key:
                continue
            form = line.form or _FORMS.get(r[jf].strip().lower())
            values = list(line.values)
            for s in strength.get(pid, ()):
                values.extend(strengths_in(N.fold(s)))
            out.setdefault(key, []).append((("p", pid), form, tuple(values), ()))
        for items in self.item_text.values():
            for it in items:
                name = self._bf_brand_part(it)
                if not name or not it.mols:
                    continue
                line = Line(N.fold(name), cut=False)
                key = _key(line.words)
                if not key:
                    continue
                form = line.form or _FORMS.get((it.form or "").split(" ")[-1])
                values = list(line.values) + strengths_in(N.fold(it.text))
                out.setdefault(key, []).append((("i", it.mols), form, tuple(values), self._bf_unmapped(it)))
        compact, squeezed = {}, {}
        for key in out:
            if " " in key:
                c = key.replace(" ", "")
                compact.setdefault(c, set()).add(key)
                squeezed.setdefault(re.sub(r"([a-z])\1+", r"\1", key), set()).add(key)
        self._bf_compact, self._bf_squeezed = compact, squeezed
        self._bfi, self._bf_chains = out, chains
        self._bf_near_molecule()
        self._bf_busy = False
        return out

    def _bf_brand_part(self, it):
        """The brand of a formulary item text written "<composition>-<BRAND ...>" (or "... - <BRAND>"), else None."""
        text, generic = it.text, N.light(it.generic)
        cuts = [i for i, c in enumerate(text) if c == "-"]
        for i in cuts:
            if generic and N.light(text[:i]) == generic:
                return re.sub(r"(?i)^\s*(?:syrup|tablet)?\s*-?\s*\d+\s*ml\s*-", "", text[i + 1:])
        for i in cuts:
            head = text[:i]
            if "+" in head or N.light(head) in self.alias or (generic and N.light(head).startswith(generic + " ")):
                rest = re.sub(r"(?i)^(?:\s*(?:syrup|insulin|\d+\s*(?:mg|ml|mcg|iu)(?:/\d*ml)?)\s*-)+", "", text[i + 1:])
                return rest
        return None

    def _bf_unmapped(self, it):
        """Parts of a formulary item's generic text that none of its molecules answers for."""
        if it.reason not in ("combination_component_unresolved", "unresolved"):
            return ()
        text = re.sub(r"-\s*\d[^-]*$", "", it.generic)
        out = []
        for part in self._split_parts(N.strip_text(N.fold(text))):
            if not N.light(part) or N.droppable(part):
                continue
            m, why, _ = self._part(part, own=True)
            if why or not m or not set(m) <= set(it.mols):
                out.append(part.strip())
        return tuple(out)

    def _bf_mols(self, ref):
        return self._pid_mols(ref[1]) if ref[0] == "p" else ref[1]

    def _bf_near_molecule(self):
        """A written name -> the molecules whose own name it is with one letter dropped or two swapped, or with the
        numbers of the name moved or lost."""
        if getattr(self, "_bfn", None) is None:
            out = {}
            for m, name in self.names.items():
                n = N.light(name)
                if not n:
                    continue
                made = {n[:i] + n[i + 1:] for i in range(len(n))}
                made.update(n[:i] + n[i + 1] + n[i] + n[i + 2:] for i in range(len(n) - 1))
                if any(c.isdigit() for c in n):
                    k = _key(Line(n, cut=False).words)
                    made.add(k)
                    made.update(k[:i] + k[i + 1:] for i in range(len(k)))
                for x in made - {n, ""}:
                    out.setdefault(" ".join(x.split()), set()).add(m)
            self._bfn = out
        return self._bfn

    def _bf_looks_damaged(self, line, mols):
        """True when the name as written is one letter from a molecule's name and what would be read holds any other
        drug: such a line is never newly read through a brand."""
        near = self._bf_near_molecule()
        plain = N.light(N.strip_text(line.text))
        whole = N.light(line.text)
        names = {_key(line.words), " ".join(t for t in plain.split() if t not in N.STRIP_TOKENS and not t.isdigit()),
                 whole, " ".join(t for t in whole.split() if t not in N.STRIP_TOKENS)}
        return any(near.get(x) and not set(mols) <= near[x] for x in names if x)

    # ------------------------------------------------------------------ one brand name
    def _bf_rows(self, words, form):
        """-> (name key, rows, how) for the name words, by the closest spelling of the name that has products."""
        index = self._bf_index()
        key = _key(words)
        tries = [(key, None)]
        plain = [w for w in words if w not in _DESCRIPTORS]
        if len(plain) < len(words):
            tries.append((_key(plain), None))
        mods = N.RELEASE_MODIFIERS - {"od"}
        for k, how in tries:
            if k in index:
                return k, index[k], how
        if len(key) >= 4 and " " in key or (form and len(key) >= 8):
            near = self._bf_compact.get(key.replace(" ", ""), set())
            if len(near) == 1 and key not in self.alias:
                k = next(iter(near))
                return k, index[k], None
        if len(words) >= 2 and key:
            near = self._bf_squeezed.get(re.sub(r"([a-z])\1+", r"\1", key), set())
            if len(near) == 1 and key not in self.alias:
                k = next(iter(near))
                return k, index[k], "spelling"
        if not any(w in mods for w in words) and form:
            more = [k for k in (key + " " + m for m in sorted(mods)) if k in index]
            if more:
                return key, [r for k in more for r in index[k]], None
        return None

    def _bf_pick(self, rows, form, values, ambiguous=None):
        """Narrows the products of one name by form, then strength.  -> (mols, refs, unmapped, flags) or None.
        Products of the name that hold different ingredients, none at the written strength, are never picked between:
        None, with their ingredient sets added to `ambiguous`."""
        rows = [r for r in rows if self._bf_mols(r[0])]
        if not rows:
            return None
        flags = set()
        if form:
            same = [r for r in rows if r[1] == form]
            if not same and form in ("gel", "cream", "oint", "spray", "lotion", "powder", "liq", "drops", "neb"):
                same = [r for r in rows if r[1] is None]
            if not same:
                near = next((g for g in _NEAR_FORMS if form in g), frozenset())
                same = [r for r in rows if r[1] in near]
                if not same or len({self._bf_mols(r[0]) for r in rows}) != 1:
                    return None
                flags.add(FORM_NOT_MATCHED)
            rows = same
        wanted = [v for v in values if v[0] != "v"]
        if wanted:
            score = [(_match(wanted, r[2]), r) for r in rows]
            best = max(s for s, _ in score)
            if best:
                chosen = [r for s, r in score if s == best]
                got = set().union(*[set(self._bf_mols(r[0])) for r in chosen])
                flags.add(STRENGTH_MATCHED)
                rows = chosen            # what other records of the name add is noted by _complete_read
            elif any([v for v in r[2] if v[0] != "v"] for r in rows):
                flags.add(STRENGTH_NOT_MATCHED)
                different = {tuple(sorted(self._bf_mols(r[0]))) for r in rows}
                if len(different) > 1:                      # never the nearest strength between them
                    if ambiguous is not None:
                        ambiguous.extend(s for s in sorted(different) if s not in ambiguous)
                    return None
        sets = {frozenset(self._bf_mols(r[0])) for r in rows}
        if len(sets) > 1:
            if not form and not wanted:
                return None
            if not frozenset.intersection(*sets):
                return None
            if not form and not all(a <= b or b <= a for a in sets for b in sets):
                return None
            flags.add("sources_disagree")
        mols = set().union(*sets)
        unmapped = []
        for r in rows:
            unmapped.extend(u for u in r[3] if u not in unmapped)
        return tuple(sorted(mols)), [r[0] for r in rows], tuple(unmapped), flags

    def _bf_brand(self, words, form, values, described=False, ambiguous=None):
        got = self._bf_rows(words, form)
        if got is None:
            return None
        key, rows, how = got
        if len(key.replace(" ", "")) < 2 or key in self.nondrug:
            return None
        described = described or key != _key(words) and any(w in _DESCRIPTORS for w in words)
        if not form and not described:
            # a bare word is not taken for a brand: the line must give a form, a strength, or be the whole name
            if not values and " " not in key:
                return None
            if key in self.alias:
                return None
        # a line with no form and no descriptive word is not read by a strength no product has, so it names no products
        picked = self._bf_pick(rows, form, values, ambiguous if form or described else None)
        if picked is None:
            return None
        mols, refs, unmapped, flags = picked
        if not form and not described and [v for v in values if v[0] != "v"] and STRENGTH_MATCHED not in flags:
            return None             # the nearest strength is read only where the line names the form
        if how == "spelling":
            flags.add("spelling")
        return key, mols, unmapped, flags

    def _bf_generic(self, words):
        """Leading words of `words` that are generic names -> (mols, words used, [words no name covers])."""
        mols, unread, i, used = [], [], 0, 0
        n = len(words)
        while i < n:
            if words[i] == "+":
                i += 1
                continue
            for j in range(min(n, i + 6), i, -1):
                seg = words[i:j]
                if "+" in seg:
                    continue
                k = " ".join(seg)
                a = self.alias.get(k)
                if a and a[0] is not None and len(k) >= 4 and all(self.has_pairs(m) or self.status.get(m) != "name_only"
                                                                 for m in a[0]):
                    mols.extend(a[0])
                    i = used = j
                    break
            else:
                if mols and words[i] in _SALTS:
                    i += 1
                    used = i
                    continue
                break
        return tuple(sorted(set(mols))), used

    def _bf_mixed(self, line, ambiguous=None):
        """A line that writes a composition AND a brand ("Escitalopram 5 Mg Nexito 5 Tab", "Magnesium+riboflavin Tab
        Magrium", "Shelcal 500 Calcium+Vitamin D3 Tab"), or a composition whose trailing brand is cut off.
        -> (mols, unchecked texts, unmapped, flags, brand) or None; brand = (words typed for the brand, the name key
        _bf_brand found, its mols), None where no brand was read."""
        words = list(line.words)
        gm, used = self._bf_generic(words)
        if gm:
            parts, rest, start = [], words[used:], used
            # further '+' parts of the composition: each one is read, or listed as not checked
            while rest and rest[0] == "+":
                more, u = self._bf_generic(rest[1:])
                if more:
                    gm = tuple(sorted(set(gm) | set(more)))
                    rest = rest[1 + u:]
                else:
                    j = 1
                    while j < len(rest) and rest[j] != "+":
                        j += 1
                    if j == len(rest):
                        break
                    parts.append(" ".join(rest[1:j]))
                    rest = rest[j:]
            rest = [w for w in rest if w != "+"]
            if not rest:
                if parts and (line.form or len(gm) >= 2):
                    return gm, parts, (), set(), None
                return None
            for a in range(len(rest)):
                for b in range(len(rest), a, -1):
                    got = self._bf_brand(rest[a:b], line.form, line.values, ambiguous=ambiguous)
                    if got and set(got[1]) & set(gm):
                        extra = [" ".join(rest[:a])] if a else []
                        return (tuple(sorted(set(gm) | set(got[1]))), parts + extra, got[2], got[3],
                                (" ".join(rest[a:b]), got[0], got[1]))
            composed = "+" in words[:start + 1] or (line.mid is not None and start >= line.mid > 0)
            if composed and (line.form or ("+" in words and len(gm) >= 2)):
                return gm, parts + [" ".join(rest)], (), set(), None
            return None
        if "+" in words:
            at = words.index("+")
            for b in range(at - 1, 0, -1):
                got = self._bf_brand(words[:b], line.form, line.values, ambiguous=ambiguous)
                if got:
                    after, used = self._bf_generic(words[b:])
                    if after and set(after) & set(got[1]):
                        left = [w for w in words[b + used:] if w != "+"]
                        return (tuple(sorted(set(got[1]) | set(after))), [" ".join(left)] if left else [],
                                got[2], got[3], (" ".join(words[:b]), got[0], got[1]))
        return None

    # ------------------------------------------------------------------ the read
    def _brand_form(self, text, r, code=None):
        """r from the older tiers; replaced when the line names a held brand they could not (wholly) read."""
        partly = r["status"] == "resolved" and any(u.get("reason") == "not_in_every_product"
                                                   for u in r.get("unchecked_parts", ()))
        if (r["status"] == "resolved" and not partly) or self._code_item(code) is not None \
                or r.get("unresolved_reason") in ("empty", "sources_disagree"):
            return r
        folded = self._unglue(N.fold(text if isinstance(text, str) else ("" if text is None else str(text))))
        if self._ruled_name(folded) or self._dosed_read(folded):
            return r
        line = Line(folded)
        if not line.words:
            return r
        mols, unchecked, unmapped, flags = None, [], (), set()
        brand, ambiguous = None, []
        if "+" not in line.words:
            got = self._bf_brand(line.words, line.form, line.values, bool(line.tail), ambiguous)
            if got:
                key, mols, unmapped, flags = got
                brand = (" ".join(line.words), key, mols)
                # a descriptive word left out of the name must not have named something ("Daily Iron")
                if any(w in _DESCRIPTORS for w in line.words) and key != _key(line.words) \
                        and key in self.alias:
                    return r
        if mols is None:
            mixed = self._bf_mixed(line, ambiguous)
            if mixed:
                mols, unchecked, unmapped, flags, brand = mixed
        if mols is None:
            if ambiguous and r["status"] != "resolved":
                had = [tuple(c["mol_ids"]) for c in r.get("candidate_sets", ())]    # an earlier reading stays listed
                out = dict(r, unresolved_reason="ambiguous_product",
                           candidate_sets=self._candidate_list(had + ambiguous))
                out.pop("candidates", None)
                return out
            return r
        if line.tail:
            named = self._named_missing(N.light(line.tail), mols)
            if named:
                mols = tuple(sorted(set(mols) | named))
                flags.add("sources_disagree")
        if partly:
            have = {i["mol_id"] for i in r["ingredients"]}
            if not have <= set(mols) or "sources_disagree" in flags:
                return r                            # a shared read is only replaced by one that settles the product
            if set(mols) > have and len([v for v in line.values if v[0] != "v"]) < 2:
                return r                            # one number never turns "in some products" into "in this one"
        if r.get("unresolved_reason") == "brand_without_ingredients" and any(unchecked):
            return r                                # the held brand without ingredients is still unread
        if self._bf_rival_stands(r, line, mols, flags):
            return r
        # the guard of every inexact brand read: a line that looks like a damaged generic of another drug is not read
        guard = self._parts_conflict if self._line_multi(folded) else self._typo_conflict
        if self._bf_looks_damaged(line, mols) or ("spelling" not in flags and guard(folded, mols, folded)):
            return r
        label = [m for m in mols if self.status.get(m) == "name_only" and not self.has_pairs(m)]
        mols = tuple(m for m in mols if m not in label)
        if not mols:
            return r
        parts = [{"text": t, "reason": TAIL} for t in unchecked if t]
        parts += [{"text": t, "reason": UNMAPPED} for t in unmapped]
        parts += [{"text": self.names.get(m, "mol:%d" % m), "reason": "name_only_no_pairs"} for m in label]
        if partly and (STRENGTH_MATCHED not in flags or not line.form):
            # no written strength confirms the product: what the older read listed as not checked stays listed
            named = {p["text"] for p in parts} | {self.names.get(m, "mol:%d" % m) for m in mols}
            parts += [u for u in r.get("unchecked_parts", ()) if u["text"] not in named]
        form, route, source = r.get("form"), r.get("route"), r.get("form_source")
        if form == "gel" and source == "line_word" and self._antacid_mols() & set(mols):
            form, route = "oral gel", route or "oral"
        res = {"input": r["input"], "status": "resolved",
               "ingredients": [{"mol_id": m, "name": self.names.get(m, "mol:%d" % m), "match": "brand",
                                "has_pairs": self.has_pairs(m), "mol_status": self.status.get(m, "")} for m in mols],
               "form": form, "route": route, "form_source": source, "unresolved_reason": None}
        if parts:
            res["unchecked_parts"] = parts
        if STRENGTH_NOT_MATCHED in flags:
            res[STRENGTH_NOT_MATCHED] = True
        if FORM_NOT_MATCHED in flags:
            res[FORM_NOT_MATCHED] = True
        if any(u["reason"] == OTHER_RECORD for u in parts):
            res["partly_checked"] = True
        if "sources_disagree" in flags or r.get("sources_disagree"):
            res["sources_disagree"] = True
        if "spelling" in flags and brand:
            typed, name, own = brand
            res["spelling_assumed"] = [
                {"typed": typed, "read_as": name, "mol_id": next((m for m in mols if m in own), mols[0]),
                 "note": "Spelling assumed: a doubled letter in the brand name. Check the name."}]
        if r.get("code_unknown"):
            res["code_unknown"] = True
        return res

    def _bf_rival_stands(self, r, line, mols, flags):
        """An older could-not-check between candidates is settled against one of them only by a line that writes a
        strength and either names the form (a product of that form) or writes a strength, with its unit, that a product
        of the name has.  A name that is itself a generic name or abbreviation of a drug the product does not hold is
        settled only by two or more strengths that the product has."""
        if r.get("unresolved_reason") != "ambiguous":
            return False
        if all(set(c["mol_ids"]) <= set(mols) for c in r.get("candidate_sets") or ()):
            return False
        wanted = [v for v in line.values if v[0] != "v"]
        matched = STRENGTH_MATCHED in flags
        if FORM_NOT_MATCHED in flags or not wanted:
            return True
        if not line.form and not (matched and all(v[0] != "?" for v in wanted)):
            return True
        key = _key(line.words)
        own = self.alias.get(key)
        if key in self._inn and (own is None or own[0] not in mols):
            return True
        return bool(own and own[0] is not None and own[0] not in mols and not (matched and len(wanted) > 1))

    # ------------------------------------------------------------------ no silent partial read
    def _bf_other_records(self, line, key, ids):
        """Ingredients that another record of this very name and form lists beside a drug that was read: the table's
        records of the product disagree, and what only one of them holds was not checked."""
        index = self._bf_index()
        keys = {key, _key([w for w in key.split() if w != "cough"])}
        wanted = [v for v in line.values if v[0] != "v"]
        close = {"liq", "gel"}
        extra = []
        for k in sorted(keys):
            for ref, form, values, _ in index.get(k, ()):
                if line.form and form and form != line.form and not (form in close and line.form in close):
                    continue
                if wanted and [v for v in values if v[0] != "v"] and not _match(wanted, values):
                    continue
                mols = set(self._bf_mols(ref))
                if mols & ids:
                    extra.extend(m for m in sorted(mols - ids) if m not in extra and self.has_pairs(m))
        return [{"text": self.names.get(m, "mol:%d" % m), "reason": OTHER_RECORD} for m in extra]

    def _complete_read(self, text, r):
        """Adds the "not checked" notes of a read that is visibly short of its line, and `strength_not_matched`."""
        if r["status"] != "resolved":
            return r
        folded = self._unglue(N.fold(text if isinstance(text, str) else ("" if text is None else str(text))))
        line = Line(folded)
        ids = {i["mol_id"] for i in r["ingredients"]}
        have = list(r.get("unchecked_parts", ()))
        # 7.0.2: `text` of a part is always something that was written (the line, a word of it, an ingredient); the sentence that says
        # what is missing goes in `detail`. A reason string never stands in `text`.
        shown = " ".join((text if isinstance(text, str) else "").split())[:200]

        def note(what, reason, text_=None):
            return {"text": text_ or shown, "reason": reason, "detail": what}
        new = []
        brand = any(i["match"] in ("brand", "brand_name", "token_longest", "formulary_code", "combination")
                    for i in r["ingredients"])
        key = _key(line.words)
        rows = self._bf_index().get(key, ()) if brand and key else ()
        if rows:
            for ref, _, _, unmapped in rows:
                if ref[0] == "i" and set(ref[1]) <= ids:
                    new.extend({"text": u, "reason": UNMAPPED} for u in unmapped)
        if brand and key:
            new.extend(self._bf_other_records(line, key, ids))
        words = key.split()
        for w in words:
            if brand and w in _PROMISE and len(ids) + len(have) < _PROMISE[w]:
                new.append(note("'%s' names %d ingredients, %d read" % (w, _PROMISE[w], len(ids)), NAME_PROMISES, w))
        if rows and len(words) > 1 and words[-1] in _VARIANT:
            base = self._bf_index().get(" ".join(words[:-1]), ())
            plain = [set(self._bf_mols(x[0])) for x in base if x[1] == line.form or not line.form]
            if any(p and ids <= p for p in plain):
                new.append(note("what '%s' adds to %s" % (words[-1].upper(), " ".join(words[:-1])), VARIANT_SAME, words[-1].upper()))
        if rows:
            wanted = [v for v in line.values if v[0] != "v"]
            own = [x for x in rows if x[0][0] == "p" and set(self._bf_mols(x[0])) == ids
                   and (not line.form or x[1] == line.form)]
            own = [x for x in own if wanted and _match(wanted, x[2])] or own
            named = min((self._bf_chains.get(x[0][1], 0) for x in own), default=0)
            if named > len(ids) + len(have):
                new.append(note("the product name states %d strengths, %d ingredients recorded" % (named, len(ids)), NO_INGREDIENT))
        stated = chain_length(folded)
        if stated > len(ids) + len(have):
            new.append(note("%d of %d stated strengths" % (stated - len(ids), stated), NO_INGREDIENT))
        flag = False
        if rows and line.values and not r.get(STRENGTH_NOT_MATCHED) \
                and all(i["match"] == "brand" for i in r["ingredients"]):
            same = [x for x in rows if not line.form or x[1] == line.form]
            held = [x for x in same if [v for v in x[2] if v[0] != "v"]]
            wanted = [v for v in line.values if v[0] != "v"]
            flag = bool(wanted and held and not any(_match(wanted, x[2]) for x in held))
        add = []
        for u in new:
            if not any(x["text"] == u["text"] and x.get("detail") == u.get("detail") for x in have + add):
                add.append(u)
        if not add and not flag:
            return r
        r = dict(r)
        if add:
            r["unchecked_parts"] = have + add
            if any(u["reason"] == OTHER_RECORD for u in add):
                r["partly_checked"] = True
        if flag:
            r[STRENGTH_NOT_MATCHED] = True
        return r
