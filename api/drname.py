"""V7.0.1: read the active a DR product NAME states (OTC, supplement, Ayurvedic, homeopathic products).

DR often lists only fillers for such a product while the name states the active ("Solgar Methylcobalamin 1000mcg"), and sometimes lists a
wrong active ("Ross Zinc 25mg" = hydroxyzine). The name is read with whole words / whole phrases only (never substrings) against:
the table molecule names and aliases, the V5 substances, the AYUSH synonym map (high and medium confidence, rows with a target) and the
homeopathic remedy map. Returns constituent-shaped dicts with source "product_name"."""
import csv
import os
import re

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA = os.path.join(_HERE, "data")


def light(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


# words that are table aliases but only describe a product (form, base, flavour, class); never read as the active
STOP = frozenset("""pineapple mango banana apple cherry grape berry peach coconut cocoa mocha aluminium aluminum tablet tablets tab tabs capsule capsules cap caps syrup suspension injection cream gel gelly jelly ointment lotion drops drop solution oral
powder sachet granules dry liquid softgel soft veg veggie vegetarian oil extract plus forte advance advanced max ultra pro sugar free sugarfree water milk salt
soap wash face body hair skin care natural organic pure herbal ayurvedic homeopathy homoeopathy homeopathic dilution dilutions tincture mother drink bar
strawberry watermelon orange mint lemon mango chocolate vanilla flavour flavor for with and the of in per mg mcg gm gram iu ml bp usp ip dose high strength
cold flu pain relief kids junior adult men women energy health immune support daily complex formula tonic juice gelatin surgical lubricating nutritional
alcohol ethanol spirit amber indigo carbohydrate skincare mouthwash facewash hyperpigmentation sublingual chewable lozenge nuggets pellet pellets vegicap sustained release
lean honey clam gold thyroid care daily health kit active pansy mica aqua""".split())
MIN_LEN = 4
KEEP_SHORT = frozenset("b1 b2 b3 b5 b6 b7 b9 b12 d3 k1 k2 e400 coq10 dhea gaba nac msm ala".split())
_STR = re.compile(r"^\d+(?:\.\d+)?(?:mg|mcg|gm|g|iu|gdu|ml|ug|%)?$")
_POT = re.compile(r"(?<![a-z0-9])(\d{1,5})\s*(ch|c|x|d|lm|m)(?![a-z0-9])")
_Q = re.compile(r"(?<![a-z0-9])(?:q|mother tincture|mt)(?![a-z0-9])")

# multi-word fillers are matched as whole normalised names, single words too
FILLER_NAMES = frozenset({
    "water", "purified water", "glycerin", "glycerine", "mannitol", "sorbitol", "xylitol", "silicon dioxide", "colloidal silicon dioxide", "silica",
    "cellulose", "microcrystalline cellulose", "starch", "maize starch", "corn starch", "lactose", "sucrose", "sugar", "dextrose", "talc", "talcum",
    "magnesium stearate", "stearic acid", "gelatin", "beeswax", "sunflower oil", "soybean oil", "palm oil", "coconut oil", "castor oil", "olive oil",
    "brown rice preparation", "titanium dioxide", "propylene glycol", "sodium benzoate", "methylparaben", "propylparaben", "calcium stearate",
    "povidone", "croscarmellose sodium", "hypromellose", "carnauba wax", "shellac", "vanillin", "ethyl vanillin", "maltodextrin", "acacia", "gum acacia",
    "xanthan gum", "pectin", "carrageenan", "agar", "iron oxide", "caramel", "sodium lauryl sulfate", "polysorbate 80", "liquid paraffin",
    "white soft paraffin", "petrolatum", "lanolin", "mineral oil", "dicalcium phosphate", "sodium chloride", "ethanol", "alcohol", "sodium carboxymethylcellulose",
})


def is_filler(name):
    return light(name) in FILLER_NAMES


def parse_potency(text):
    """-> (value, scale) from a product name: '30C', '200 CH', '6X', '3D' (decimal = X), '10M', 'Q'; (None, None) when not stated"""
    t = light(text)
    m = _POT.search(t)
    if m:
        v, s = int(m.group(1)), m.group(2)
        return float(v), {"ch": "C", "c": "C", "x": "X", "d": "X", "lm": "LM", "m": "M"}[s]
    if _Q.search(t):
        return 0.0, "Q"
    return None, None


class NameReader:
    def __init__(self, svc):
        self.svc = svc
        res = svc.resolver
        self.res = res
        self.names = getattr(res, "names", {}) or {}
        self.alias = getattr(res, "alias", {}) or {}
        self.P = svc.products
        self.facts = set(getattr(self.P, "facts", None) or ()) if self.P is not None else set()
        self.subs = list(getattr(self.P, "substances", None) or ()) if self.P is not None else []
        self.nm = {}
        for m, n in self.names.items():
            k = light(n)
            if k:
                self.nm.setdefault(k, set()).add(int(m))
        self.ayush = {}
        self.remedy = {}
        self._cache = {}
        self._load()

    def _load(self):
        p = os.environ.get("DDI_AYUSH_SYNONYMS") or os.path.join(_DATA, "ayush_synonyms.csv")
        if os.path.exists(p):
            for x in csv.DictReader(open(p, newline="", encoding="utf-8")):
                if x["confidence"] in ("high", "medium") and x["target_pack"] in ("table_v1.1.9z2", "supp_v5") and x["target_id"]:
                    self.ayush.setdefault(light(x["token"]), []).append(("m", int(x["target_id"])) if x["target_pack"].startswith("table") else ("s", x["target_id"]))
        p = os.environ.get("DDI_HOMEO_REMEDIES") or os.path.join(_DATA, "homeo_remedies.csv")
        if os.path.exists(p):
            for x in csv.DictReader(open(p, newline="", encoding="utf-8")):
                k = light(x["remedy"])
                if k:
                    tid = x["target_id"] if x["target_pack"].startswith("table") and x["target_id"].isdigit() else None
                    self.remedy[k] = {"remedy": k, "v5": x["v5_remedy"], "mol": int(tid) if tid else None, "substance": light(x["source_substance"])}
        for k, v in (getattr(self.P, "remedies", None) or {}).items():
            self.remedy.setdefault(light(k), {"remedy": light(v.get("name") or k), "v5": "remedy:" + light(v.get("name") or k), "mol": None, "substance": light(v.get("substance"))})

    # ------------------------------------------------------------ one gram
    def _v5_keys(self, gram):
        """V5 substance keys whose pattern matches the whole gram (never a part of a word or of a longer phrase)"""
        out = set()
        if self.subs:
            for k, rxs in self.subs:
                for rx in rxs:
                    for m in rx.finditer(gram):
                        if m.start() == 0 and m.end() == len(gram):   # the pattern must cover the whole word or phrase
                            out.add(k)
        elif self.P is not None:
            out |= set(self.P.substance_keys(gram))   # stub layers without the pattern list
        return out

    def _gram(self, g):
        """-> list of ('m', mol_id) | ('s', key) | ('r', remedy) for one whole word/phrase, [] when it is not an active"""
        if g in self._cache:
            return self._cache[g]
        out = []
        words = g.split()
        if g and not all(w in STOP for w in words) and (len(g) >= MIN_LEN or g in KEEP_SHORT) and not _STR.match(g):
            for t in self.ayush.get(g, ()):
                out.append(t)
            a = self.alias.get(g)
            if a and a[0] and len(a[0]) == 1 and (len(words) > 1 or len(g) >= 5 or g in self.nm or g in KEEP_SHORT):   # fix round 1: a short single-word alias is not read unless it is a molecule name
                out.append(("m", int(a[0][0])))
            elif g in self.nm and len(self.nm[g]) == 1:
                out.append(("m", next(iter(self.nm[g]))))
            for k in sorted(self._v5_keys(g)):
                out.append(("s", k))
            r = self.remedy.get(g)
            if r:
                out.append(("r", g))
        self._cache[g] = out
        return out

    # ------------------------------------------------------------ whole name
    def read(self, name):
        """-> list of constituent-shaped dicts (source product_name). Longest phrase first; matched words are consumed."""
        w = light(name).split()
        used = [False] * len(w)
        # 7.0.2 fix 3: a claim word ("Sulphate Free", "Paraben-Free", "Sugar Free") states what the product does NOT hold: the word before
        # "free" is never an ingredient read from the name
        for i in range(len(w) - 1):
            if w[i + 1] == "free":
                used[i] = used[i + 1] = True
        found, seen, spans = [], set(), []
        pot = parse_potency(name)
        homeo_ctx = pot != (None, None) or bool(re.search(r"\b(?:homoeo\w*|homeo\w*|dilution|mother tincture|globules|biochemic)\b", light(name)))
        for n in (4, 3, 2, 1):
            for i in range(0, len(w) - n + 1):
                if any(used[i:i + n]):
                    continue
                g = " ".join(w[i:i + n])
                hits = self._gram(g)
                if not hits:
                    continue
                if homeo_ctx and ("r", g) in hits:
                    hits = [("r", g)]   # a remedy named with a potency or "dilution" is the remedy, not the source herb or molecule
                for h in hits:
                    if h not in seen:
                        seen.add(h)
                        found.append((g, h))
                for j in range(i, i + n):
                    used[j] = True
                spans.append((i, n))
        # fix round 1 (B2): a longer phrase can swallow a second named active ("glucosamine sulphate potassium chloride" is one alias for glucosamine
        # only). Phrases of two or more words inside a consumed phrase are read too, so every named active is read; single words never are
        # ("potassium citrate" stays potassium citrate, never also "potassium").
        for (si, sn) in spans:
            for n in (3, 2):
                if n >= sn:
                    continue
                for i in range(si, si + sn - n + 1):
                    g = " ".join(w[i:i + n])
                    for h in self._gram(g):
                        if h[0] in ("m", "s") and h not in seen:
                            seen.add(h)
                            found.append((g, h))
        return [self._cons(g, h, pot) for g, h in found]

    def _cons(self, g, h, pot):
        base = {"pos": 0, "amount_value": None, "amount_unit": None, "potency_value": None, "potency_scale": None, "match_method": "product_name",
                "confidence": "medium", "raw": g, "note": None, "source": "product_name"}
        t, v = h
        if t == "m":
            return dict(base, kind="molecule", target_id=str(v), name=self.names.get(v, g))
        if t == "s":
            return dict(base, kind="v5_substance", target_id=v, name=v)
        r = self.remedy[v]
        c = dict(base, kind="homeopathic", name=r["remedy"], potency_value=pot[0], potency_scale=pot[1])
        c["target_id"] = ("mol:%d" % r["mol"]) if r["mol"] is not None else (r["v5"] or "remedy:" + r["remedy"])
        return c

    # ------------------------------------------------------------ identity (does the DR constituent state the same thing as the name?)
    _GENERIC = frozenset("vitamin vitamins acid extract powder preparation allergenic tincture mother dilution remedy substance mineral herb".split())

    def _words(self, text):
        return {("w", w) for w in light(text).replace("_", " ").split() if len(w) >= 5 and w not in STOP and w not in self._GENERIC}

    def ident(self, c):
        ids = self._ident(c)
        ids |= self._words(c.get("name") or "")
        ids |= self._words(str(c.get("target_id") or "").split(":", 1)[-1] if c.get("kind") != "molecule" else self.names.get(int(c["target_id"]), "") if str(c.get("target_id") or "").isdigit() else "")
        return ids

    def _ident(self, c):
        ids = set()
        k, tid, nm = c.get("kind"), str(c.get("target_id") or ""), c.get("name") or ""
        mols = set()
        if k == "molecule" and tid.isdigit():
            mols.add(int(tid))
        elif k == "homeopathic" and tid.startswith("mol:"):
            mols.add(int(tid[4:]))
        for m in mols:
            ids.add(("m", m))
            for kk in self._v5_keys(light(self.names.get(m, nm))):
                ids.add(("s", kk))
        if k == "v5_substance":
            ids.add(("s", tid))
            for m in self.nm.get(light(tid.replace("_", " ")), ()):
                ids.add(("m", m))
            a = self.alias.get(light(tid.replace("_", " ")))
            if a and a[0] and len(a[0]) == 1:
                ids.add(("m", int(a[0][0])))
        if k in ("v5_remedy", "homeopathic") and not mols:
            base = tid.split(":", 1)[-1] if tid else nm
            for w in (light(nm), light(base)):
                a = self.alias.get(w)
                if a and a[0] and len(a[0]) == 1:
                    ids.add(("m", int(a[0][0])))
            ids.add(("r", light(base)))
            ids.add(("r", light(nm)))
            for kk in self._v5_keys(light(base)) | self._v5_keys(light(nm)):
                ids.add(("s", kk))
            if tid.startswith("substance:"):
                ids.add(("s", tid.split(":", 1)[1]))
            r = self.remedy.get(light(nm)) or self.remedy.get(light(base))
            if r:
                ids.add(("r", r["remedy"]))
                for kk in self._v5_keys(r["substance"]):
                    ids.add(("s", kk))
                if r["mol"] is not None:
                    ids.add(("m", r["mol"]))
        return ids


def reader(svc):
    r = getattr(svc, "_dr_namereader", None)
    if r is None:
        r = NameReader(svc)
        try:
            svc._dr_namereader = r
        except Exception:
            pass
    return r
