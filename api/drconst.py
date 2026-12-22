"""V7 integ: a Data Requisite (DR) product name resolves to its constituents, which then go through the existing layers.

Everything here is new and self-contained; api/core.py only calls three functions (see REBASE.md):
  DRConst.open(path)           -> the constituent map (a sqlite file built by tools/build_constituents.py), or None
  DRConst.split(text)          -> DR-aware split of a "A + B" line (used when the base splitter declines)
  apply(svc, item, r, ...)     -> turns a line that exactly names a DR product into one container line holding its table molecules
                                  plus one virtual line per supplement/herb/remedy constituent (read by the V5 layer as if typed)
  finish(...)                  -> the dr_lines block, the honest-gap items and the within-product pair filter

Rules (rulings D-212..D-214, 3 Dec): a name is a DR product only on an exact normalised match (strength and form may pick the variant;
two different compositions under one name is ambiguous and is never guessed). DR text that maps to nothing never raises an alert: it is
listed as "ingredient not assessed for interactions". Excipients, foods and fragrances are recorded and never checked. A homeopathic
remedy above X3 / C1 (not mother tincture Q) gets "homeopathic potency: no pharmacological interaction expected" and no pair checks.
"""
import hashlib
import os
import re
import sqlite3
import threading

from . import drname

SOURCE = "Data Requisite Oct 2026"
NO_PHARM = "homeopathic potency: no pharmacological interaction expected"
_STRIP = frozenset("tablet tablets tab tabs capsule capsules cap caps syrup suspension injection inj cream gel ointment lotion drops drop "
                   "solution oral powder sachet granules dry".split())
_SEP = re.compile(r"\s*(?:,|\+|;|&|\band\b|\bwith\b)\s*", re.I)
_PHARM_MAX = {"X": 3.0, "C": 1.0}


def light(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def pharmacological(value, scale):
    """True: can hold a pharmacological amount (mother tincture Q, up to X3, up to C1). False: above that. None: not stated."""
    if not scale:
        return None
    if scale == "Q":
        return True
    if scale in _PHARM_MAX:
        return None if value is None else value <= _PHARM_MAX[scale]
    return False  # LM (0/N series) and M (1000C steps)


class DRConst:
    def __init__(self, db, path, content_sha256):
        self.db, self.path, self.content_sha256 = db, path, content_sha256
        self._pid = os.getpid()
        self.lock = threading.Lock()
        self._cache = {}

    @classmethod
    def open(cls, path, expect_content_sha256=None):
        """None when no path is given. A pin that does not match refuses (ValueError); the file is opened read-only."""
        if not path:
            return None
        db = sqlite3.connect("file:%s?mode=ro&immutable=1" % path, uri=True, check_same_thread=False)
        meta = dict(db.execute("select key, value from meta"))
        sha = meta.get("content_sha256")
        if expect_content_sha256 and sha != expect_content_sha256:
            raise ValueError("DR constituents file content sha256 does not match the pin")
        return cls(db, path, sha)

    # ---------------------------------------------------------------- lookup
    def _q(self, sql, args=()):
        with self.lock:
            if self._pid != os.getpid():  # a forked worker never shares the parent's sqlite connection
                self._pid = os.getpid()
                self.db = sqlite3.connect("file:%s?mode=ro&immutable=1" % self.path, uri=True, check_same_thread=False)
                self.lock = threading.Lock()
            return self.db.execute(sql, args).fetchall()

    def _constituents(self, pid):
        rows = self._q("select pos, kind, target_id, name, amount_value, amount_unit, potency_value, potency_scale, match_method, confidence, raw, note "
                       "from constituent where pid=? order by pos", (pid,))
        keys = ("pos", "kind", "target_id", "name", "amount_value", "amount_unit", "potency_value", "potency_scale", "match_method", "confidence", "raw", "note")
        return [dict(zip(keys, r)) for r in rows]

    def match(self, text, form=None):
        """-> (record, why). record: {pid, kind, name, product_form, constituents, variants}; why: None | 'ambiguous' | 'none'."""
        k = light(text)
        if len(k) < 3 or k.isdigit():
            return None, "none"
        ck = (k, light(form))
        if ck in self._cache:
            return self._cache[ck]
        out = self._match(k, light(form))
        if len(self._cache) > 50000:
            self._cache.clear()
        self._cache[ck] = out
        return out

    def _match(self, k, form):
        w = [x for x in k.split() if x not in _STRIP]
        k2 = " ".join(w)
        pids = []
        for key in (k, k2):
            if not key:
                continue
            pids = [r[0] for r in self._q("select distinct pid from pkey where key=? order by pid", (key,))]
            if pids:
                matched = key
                break
        if not pids:
            return None, "none"
        prods = []
        for pid in pids:
            p = self._q("select pid, kind, name, product_form, name_norm from product where pid=?", (pid,))[0]
            prods.append({"pid": p[0], "kind": p[1], "name": p[2], "product_form": p[3] or "", "_nn": p[4] or ""})
        # fix1 (B1): every form under this key, and whether the key is the products' own full name (nothing was stripped or shortened)
        all_forms = sorted({p["product_form"] for p in prods})
        full_name = all(p["_nn"] == key for p in prods)
        if len(prods) > 1 and form:
            f = [p for p in prods if form in light(p["product_form"])]
            prods = f or prods
        sigs = {}
        for p in prods:
            p["constituents"] = self._constituents(p["pid"])
            sig = tuple((c["kind"], c["target_id"], c["name"].lower() if c["kind"] in ("unknown", "excipient", "food", "fragrance") else "", c["amount_value"],
                         c["potency_value"], c["potency_scale"]) for c in p["constituents"])
            sigs.setdefault(sig, []).append(p)
        if len(sigs) > 1:
            return None, "ambiguous"
        group = next(iter(sigs.values()))
        rec = dict(group[0])
        rec.pop("_nn", None)
        rec["variants"] = len(group)
        rec["all_forms"], rec["full_name"] = all_forms, full_name
        rec["exact_key"] = matched == k    # fix 23: the line's own words (form word kept) found the product, not the shortened key
        return rec, None

    def knows_word_as_medicine(self, word, medicated):
        """fix 5B (M1'): True when DR itself treats `word` as a medicine brand: a product whose name starts with it holds a medicated word
        (`medicated` is a regex; "Tetmosol Anti-Fungal Dusting Powder"), or DR lists a constituent whose name starts with it ("nizoral dimethicone")."""
        w = light(word)
        if len(w) < 3 or not w.isalpha():
            return False
        key = ("kw", w)
        if key in self._cache:
            return self._cache[key]
        hit = False
        for (n,) in self._q("select name from product where name_norm like ? limit 200", (w + " %",)):
            if medicated.search(n or ""):
                hit = True
                break
        if not hit:
            hit = bool(self._q("select 1 from constituent where name like ? limit 1", (w + "%",)))
        self._cache[key] = hit
        return hit

    def split(self, text):
        """A line 'A + B' where at least one part exactly names a DR product -> [{'text','ok','dr'}], else None."""
        if not text or not _SEP.search(text):
            return None
        parts = [p.strip(" -.") for p in _SEP.split(text) if p and p.strip(" -.")]
        if len(parts) < 2 or light(text) == "" or self.match(text)[0] is not None:
            return None
        out, hit = [], False
        for p in parts:
            rec, _ = self.match(p)
            hit = hit or rec is not None
            out.append({"text": p, "dr": rec is not None})
        return out if hit else None


# ---------------------------------------------------------------- applying a match to a line
# words that are table molecule names or aliases but only describe a product (capsule shell, flavour, base, skin-care class)
_NAME_STOP = frozenset("gelatin water surgical skincare mouthwash facewash lubricating hyperpigmentation nutritional amber indigo carbohydrate".split())


def name_mismatch(rec, tokens, names=None):
    """fix1 (B3): a DR product whose NAME holds a table molecule name or alias that none of its own constituents carries (DR data error:
    "Voglibose M" = metformin + vildagliptin, "Diltiazem 25mg" = carvedilol). -> the token, or None. tokens: single words (molecule names
    and preferred aliases); names: mol_id -> name."""
    words = set(re.findall(r"[a-z]+", (rec.get("name") or "").lower())) & tokens
    words -= _NAME_STOP
    if not words:
        return None
    hay = []
    for c in rec.get("constituents") or ():
        hay.append(" ".join(str(c.get(k) or "") for k in ("target_id", "name", "raw")).lower())
        if c.get("kind") == "molecule" and names:
            try:
                hay.append((names.get(int(c["target_id"])) or "").lower())
            except (TypeError, ValueError):
                pass
    for w in sorted(words):
        if not any(w in h for h in hay):
            return w
    return None


def _vtext(c):
    """the words the V5 layer is given for a constituent, as if the generic had been typed"""
    if c["kind"] == "v5_substance":
        return c["target_id"].replace("_", " ")
    if c["kind"] in ("v5_remedy", "homeopathic"):
        t = c["target_id"].split(":", 1)[-1] if ":" in c["target_id"] else (c["target_id"] or c["name"])
        if c["kind"] == "homeopathic" and c.get("potency_scale") == "Q":
            return "%s mother tincture" % t
        if c["kind"] == "homeopathic" and c.get("potency_value") is not None and c.get("potency_scale") in ("X", "C"):
            return "%s %d%s" % (t, int(c["potency_value"]), c["potency_scale"])
        return t
    return c["name"]


def _table_mol(res, text):
    """fix1 (B4/B5): the table molecule a constituent word stands for when it is a table molecule name or an unambiguous alias with pair rows
    (melatonin, ginseng, caffeine, St John's wort ...), else None. The same read a typed generic gets."""
    v = getattr(res, "alias", {}).get(light(text))
    if v and v[0] and len(v[0]) == 1 and res.has_pairs(v[0][0]):
        return int(v[0][0])
    return None


_SOY = re.compile(r"\b(?:soy|soya|soyabean|soybean|soybeans)\b")


def _food_route(name):
    """fix1 (B4): a food constituent with a pharmacologically active counterpart is checked, not recorded only. -> (layer, word) or None.
    Green coffee carries caffeine (table); grapefruit and soy go to the supplement layer (a gap is listed when it holds no facts)."""
    n = light(name)
    if re.search(r"\bcoffee\b", n) and "decaf" not in n:
        return "table", "caffeine"
    if "grapefruit" in n:
        return "v5", "grapefruit"
    if _SOY.search(n) and not re.search(r"\b(?:oil|sauce|lecithin)\b", n):
        return "v5", "soy"
    return None


def _amount(c):
    if c.get("amount_value") is None:
        return None
    v = c["amount_value"]
    return "%s%s" % (("%g" % v), c.get("amount_unit") or "")


_CHECKABLE = ("molecule", "v5_substance", "v5_remedy", "homeopathic")


def _is_checkable(c):
    return c.get("kind") in _CHECKABLE and bool(c.get("target_id") or c.get("name"))


def otc_constituents(svc, rec):
    """7.0.1: the constituents to plan for an OTC product -> (list, info). The active the product NAME states is read (api/drname.py) and set
    against DR's list: name and DR agree -> union; DR lacks the named active -> it is added (source product_name); DR's checkable actives share
    nothing with the name's stated actives -> the name only. Fillers (excipient-like molecules) are recorded, never checked, unless the name states them."""
    cons = [dict(c) for c in rec["constituents"]]
    info = {"name_read": [], "contradiction": None}
    try:
        rd = drname.reader(svc)
        named = rd.read(rec.get("name") or "")
    except Exception:
        return cons, info
    name_ids = set()
    for n in named:
        name_ids |= rd.ident(n)
    for c in cons:
        if c["kind"] == "molecule" and drname.is_filler(c["name"]) and not (rd.ident(c) & name_ids):
            c["filler_mol"] = int(c["target_id"])   # fix round 1: a filler that holds table rows is listed as not assessed (never a silent hidden pair)
            c["kind"], c["target_id"], c["note"] = "excipient", "", None
    dr_ch = [c for c in cons if _is_checkable(c)]
    dr_ids = set()
    for c in dr_ch:
        dr_ids |= rd.ident(c)
    # fix round 1 (gate B2): union, never replace: DR's actives are kept and the actives the name states are added
    for n in named:
        # fix round 1 (B2): a named table molecule is covered only by the same molecule (or the same substance read from DR), never by a shared
        # word or a shared V5 substance: "Potassium Citrate" is not covered by DR's "Potassium"
        if n["kind"] == "molecule":
            covered = ("m", int(n["target_id"])) in dr_ids
        else:
            covered = bool(rd.ident(n) & dr_ids)
        if not covered:
            cons.append(n)
            info["name_read"].append(n["name"])
            dr_ids |= rd.ident(n)
    return cons, info


def name_contradicts(svc, rec):
    """7.0.1: a DR DRUG product whose NAME states a table molecule that none of DR's own constituents carries ("Ross Zinc 25mg Tablet" = hydroxyzine).
    Same test as for an OTC product, for the molecules and aliases the name states as whole words. -> True when the base reading must stand."""
    try:
        rd = drname.reader(svc)
        named = [n for n in rd.read(rec.get("name") or "") if n["kind"] == "molecule"]
        dr_ch = [c for c in rec["constituents"] if _is_checkable(c)]
        if not named or not dr_ch:
            return False
        nid, did = set(), set()
        for n in named:
            nid |= rd.ident(n)
        for c in dr_ch:
            did |= rd.ident(c)
        return not (nid & did)
    except Exception:
        return False


def _typed_reaches(svc, res, rec, c, mol):
    """fix round 1 (B1): would the words that state this active, typed alone, resolve to the table molecule? The words are the phrase the product
    NAME reads it from when it does (milk thistle), else DR's own raw text."""
    try:
        texts = []
        try:
            rd = drname.reader(svc)
            cid = rd.ident(c)
            for n in rd.read(rec.get("name") or ""):
                if (n["kind"] == "molecule" and int(n["target_id"]) == int(mol)) or (rd.ident(n) & cid):
                    texts.append(n["raw"])
        except Exception:
            pass
        if not texts:
            texts = [c.get("raw"), c.get("name")]
        for t in texts:
            if not t:
                continue
            rr = res.resolve(t)
            if rr.get("status") == "resolved" and any(int(i["mol_id"]) == int(mol) for i in rr.get("ingredients") or ()):
                return True
        return False
    except Exception:
        return True


def apply(svc, it, r, rec, items, vcount):
    """it: the parsed item; r: the base resolver answer; rec: the DR record. Returns (r2, virtual_items, plan).
    r2 replaces r (same line_id): status resolved, ingredients = the table molecules among the constituents (plus the base ones when the
    base read was a brand read). virtual_items: one item per constituent the V5 layer should read. plan: what happened to each constituent."""
    res = svc.resolver
    names = getattr(res, "names", {})
    facts = set(getattr(svc.products, "facts", None) or ()) if svc.products is not None else set()
    base_ings = r.get("ingredients") or [] if r.get("status") == "resolved" else []
    keep_base = bool(base_ings)  # the base read is never dropped: a brand read is kept whole, a weak (token) read keeps only molecules with table rows
    weak = {i.get("match") for i in base_ings} - {"brand", "brand_name", "formulary_code", "combination"}
    ings, seen, plan, virt = [], set(), [], []
    lid = it["line_id"]
    n = 0
    cons, otc_info = (otc_constituents(svc, rec) if rec.get("kind") == "otc" else (rec["constituents"], None))
    for c in cons:
        p = {"name": c["name"], "kind": c["kind"], "target_id": c["target_id"], "amount": _amount(c), "potency": None,
             "match_method": c["match_method"], "confidence": c["confidence"], "raw": c["raw"], "checked": None, "note": None}
        if c.get("potency_scale"):
            p["potency"] = "%s%s" % (("%g" % c["potency_value"]) if c.get("potency_value") is not None else "", c["potency_scale"])
        if c.get("source"):
            p["source"] = c["source"]
        kind, tid = c["kind"], c["target_id"]
        mol = None
        extra_mol = None
        if kind == "molecule":
            mol = int(tid)
        elif kind == "homeopathic":
            ph = pharmacological(c.get("potency_value"), c.get("potency_scale"))
            if ph is None:
                p["checked"], p["note"] = "not_assessed", "homeopathic potency not stated: ingredient not assessed for interactions: %s" % c["name"]
            elif ph is False:
                p["checked"], p["note"] = "no_pharmacological_interaction_expected", NO_PHARM
            elif tid.startswith("mol:"):
                mol = int(tid[4:])
            else:
                # fix1 (B5): a mother tincture (Q) or low potency of a herb is checked as the source herb: the table and the supplement layer
                herb = tid.split(":", 1)[-1] if tid else c["name"]
                hm = _table_mol(res, herb)
                if hm is None and herb != c["name"]:
                    hm = _table_mol(res, c["name"])
                hk = (svc.products.substance_keys(herb) & facts) if svc.products is not None else set()
                if hm is None and not hk:
                    p["checked"], p["note"] = "not_assessed", "ingredient not assessed for interactions: %s (%s; no interaction facts in any layer)" % (
                        c["name"], "source herb not identified" if not tid else "homeopathic low potency / mother tincture of a herb")
                elif not hk:
                    mol = hm                 # the table is the only layer with facts for this herb
                else:
                    extra_mol = hm           # both layers: the supplement layer reads the line, the table row is added beside it
                    if not tid:
                        tid = "substance:" + herb
                        c = dict(c, target_id=tid)
        elif kind == "food" and _food_route(c["name"]):
            lay, word = _food_route(c["name"])
            if lay == "table":
                mol = _table_mol(res, word)
                if mol is None:
                    p["checked"], p["note"] = "not_assessed", "ingredient not assessed for interactions: %s (no table molecule)" % c["name"]
                else:
                    p["note"] = None
            else:
                kind, tid = "v5_substance", word
                c = dict(c, kind="v5_substance", target_id=word)
        elif kind in ("excipient", "food", "fragrance"):
            p["checked"], p["note"] = "recorded_not_checked", None
            if c.get("filler_mol") is not None:
                p["filler_mol"] = c["filler_mol"]
        elif kind == "unknown":
            p["checked"], p["note"] = "not_assessed", "ingredient not assessed for interactions: %s" % c["name"]
        elif kind == "v5_substance":
            extra_mol = _table_mol(res, tid.replace("_", " "))   # fix1 (B4): also read as the typed generic: the table has rows for it too
        if mol is not None:
            if mol not in seen:
                seen.add(mol)
                ings.append({"mol_id": mol, "name": names.get(mol, c["name"]), "match": "dr_constituent", "has_pairs": res.has_pairs(mol),
                             "mol_status": getattr(res, "status", {}).get(mol, ""), "dr_amount": _amount(c)})
            p["checked"] = "table_molecule"
            if rec.get("kind") == "otc" and not _typed_reaches(svc, res, rec, c, mol):
                p["unreached"] = mol   # fix round 1 (B1): the typed words of this active do not resolve to the molecule: no alert against the partners = a gap
            if not res.has_pairs(mol):
                nk = svc.products.substance_keys(names.get(mol, c["name"])) if svc.products is not None else set()
                if not (nk & facts):
                    p["note"] = "ingredient not assessed for interactions: %s (no interaction facts in any layer)" % names.get(mol, c["name"])
        elif p["checked"] is None and (kind in ("v5_substance", "v5_remedy") or (kind == "homeopathic" and tid)):
            if extra_mol is not None:
                p["table_mol"] = extra_mol
                if extra_mol not in seen:
                    seen.add(extra_mol)
                    ings.append({"mol_id": extra_mol, "name": names.get(extra_mol, c["name"]), "match": "dr_constituent", "has_pairs": True,
                                 "mol_status": getattr(res, "status", {}).get(extra_mol, ""), "dr_amount": _amount(c)})
            n += 1
            vid = "%s.c%d" % (lid, n)
            while vid in vcount["used"]:
                vid += "_"
            vcount["used"].add(vid)
            text = _vtext(c)
            vi = dict(it)
            vi.update(line_id=vid, text=text, code=None, form=None, route=None, dose=None, daily_dose=None, dose_unit=None, dr_virtual=lid)
            for k in ("generic_name", "brand_name"):
                vi.pop(k, None)
            virt.append(vi)
            p["checked"], p["line_id"] = "v5_pending", vid
            p["substance_key"] = tid.split(":", 1)[-1]
        plan.append(p)
    if r.get("status") != "resolved" and (it.get("text") or "").strip():
        # the base layers (V5) read an unresolved line from its own words ("inferred"); keep that read beside the DR one so no alert it gave is lost
        n += 1
        vid = "%s.t%d" % (lid, n)
        while vid in vcount["used"]:
            vid += "_"
        vcount["used"].add(vid)
        vi = dict(it)
        vi.update(line_id=vid, code=None, dose=None, daily_dose=None, dose_unit=None, dr_virtual=lid)
        virt.append(vi)
    if keep_base:
        for i in base_ings:
            if int(i["mol_id"]) not in seen and (not weak or i.get("has_pairs")):
                seen.add(int(i["mol_id"]))
                ings.append(dict(i, dr_kept_base=True))
    r2 = dict(r)
    r2.pop("candidate_sets", None)
    r2.update(status="resolved", ingredients=ings, unresolved_reason=None)
    r2.pop("unchecked_parts", None)
    r2["dr"] = {"source": SOURCE, "product_id": rec["pid"], "product_name": rec["name"], "product_kind": rec["kind"], "variants": rec["variants"],
                "match": "exact_name", "constituents": plan}
    _dr_form(svc, r2, rec)
    kb = [i["name"] for i in ings if i.get("dr_kept_base")]
    if kb:
        r2["dr"]["kept_from_base_read"] = kb  # molecules the base resolver read from the words of the line, kept so no alert is lost
    if not ings:
        r2["dr_nomol"] = True
    if otc_info is not None:
        if otc_info["name_read"]:
            r2["dr"]["name_read"] = otc_info["name_read"]
        if otc_info["contradiction"]:
            r2["dr"]["name_contradiction"] = otc_info["contradiction"]
        # a product with no checkable active stays as the base read it (unresolved, as in 6.0.2); the caller reads this flag
        r2["dr_checkable"] = (any(i.get("has_pairs") or i.get("dr_kept_base") for i in ings)
                              or any(q["checked"] == "table_molecule" and not q.get("note") for q in plan)
                              or any(q["checked"] == "v5_pending" and (q.get("substance_key") in facts or q["kind"] in ("homeopathic", "v5_remedy")) for q in plan)
                              or any(q["checked"] == "no_pharmacological_interaction_expected" for q in plan))
    return r2, virt, plan


_SKIN_FORM = re.compile(r"\b(?:soap|face ?wash|body ?wash|shampoo|conditioner|cleanser|scrub|sunscreen|serum|toner|moisturi[sz]er|lotion|cream|gel|ointment|"
                        r"balm|mask|face pack|talc|hair oil|massage oil|wipes?|roll ?on|deodorant|lip)\b")


_ORAL_NAME = re.compile(r"\b(?:gelly|jelly|liquid|suspension|syrup|mps|tablet|tablets|tab|capsule|capsules|cap|oral|sachet|granules|chewable|lozenge)\b")


def _dr_form(svc, r2, rec):
    """The DR product form is structured product data (like a formulary form), but it is only COPIED onto a line that has none when the line
    names the product in full (the typed name is the product's own full name) AND every record under that name has a local form (cream, gel,
    ointment, eye drop ... or an OTC skin-care form). A bare brand ("Zocon", "Recoflam") that fits a Gel as well as a Tablet or Injection, or
    only a brand's skin product while its tablets sit under other names, stays formless: the line is then checked as a systemic medicine
    (fix1, B1; the form is never guessed). The base local rule still decides as always."""
    if r2.get("form") or r2.get("route") or getattr(svc, "_classify", None) is None:
        return
    if not rec.get("full_name"):
        return
    if _ORAL_NAME.search(light(rec.get("name"))):
        return   # 7.0.1 guard (gate B1): a name with an oral or systemic word never takes a DR local form (oral jellies and antacid liquids are filed as Gel)
    forms = rec.get("all_forms") or []
    if not forms or any(not (f or "").strip() for f in forms):
        return
    try:
        cls = [svc._classify(f, None, ()) for f in forms]
    except Exception:
        return
    pf = (rec.get("product_form") or "").strip()
    if all(c.get("local") for c in cls):
        r2["form"], r2["form_source"] = pf.lower(), "formulary_exact"
    elif rec.get("kind") == "otc" and all(_SKIN_FORM.search(light(f)) for f in forms):
        r2["route"], r2["form_source"] = "topical", "formulary_exact"


_OWN = re.compile(r"^(.*)\.[ct]\d+_*$")


def _facts_vs_partners(svc, p, lines):
    """fix round 1 (B1): does the V5 pack hold a fact for this constituent's substance against a molecule on another line of the request?
    True when it cannot tell (stub layers)."""
    try:
        facts = getattr(svc.products, "facts", None)
        if not isinstance(facts, dict):
            return True
        key = p.get("substance_key")
        fl = facts.get(key)
        if not fl:
            return False
        m = _OWN.match(p.get("line_id") or "")
        own = m.group(1) if m else None
        others = set()
        for lid, ln in lines.items():
            if own is not None and (lid == own or str(lid).startswith(own + ".")):
                continue
            for ing in ln.get("ingredients") or ():
                for mm in ing.get("mols") or ():
                    others.add(int(mm["mol_id"]))
        return any(set(f.get("partner_mols") or ()) & others for f in fl)
    except Exception:
        return True


def fill(plan, v5, requested, svc):
    """After the layers ran: settle every v5_pending constituent from what the V5 layer actually did with its line."""
    lines = {}
    if isinstance(v5, dict) and v5.get("status") == "checked":
        lines = {ln.get("line_id"): ln for ln in v5.get("lines") or ()}
    for p in plan:
        if p["checked"] != "v5_pending":
            continue
        ln = lines.get(p["line_id"])
        if not requested or ln is None:
            if p.get("table_mol") is not None:
                p["checked"] = "table_molecule"   # fix1: the table read still stands
                continue
            p["checked"] = "not_assessed"
            p["note"] = "ingredient not assessed for interactions: %s (the supplement layer was not requested; send options.v5)" % p["name"]
            continue
        cov = [x.get("coverage") for x in ln.get("ingredients") or ()]
        if "checked" not in cov and "checked_facts_only" in cov and p.get("table_mol") is None and not _facts_vs_partners(svc, p, lines):
            # fix round 1 (B1): a supplement read only as a V5 substance with no fact against any partner present is as silent as the typed
            # generic would be: the gap is listed, never a clean answer
            p["checked"] = "not_assessed"
            p["note"] = "ingredient not assessed for interactions: %s" % p["name"]
        elif any(c in ("checked", "checked_facts_only") for c in cov):
            p["checked"] = "v5_substance"
        elif p.get("table_mol") is not None:
            p["checked"] = "table_molecule"
        elif ln.get("class") == "homoeopathic" and ln.get("answer") in ("A1",):
            p["checked"], p["note"] = "no_pharmacological_interaction_expected", NO_PHARM
        else:
            p["checked"] = "not_assessed"
            p["note"] = "ingredient not assessed for interactions: %s" % p["name"]


def public_plan(plan):
    out = []
    for p in plan:
        q = {k: p[k] for k in ("name", "kind", "target_id", "amount", "potency", "match_method", "confidence", "raw", "checked", "note", "source") if k in p}
        if p.get("line_id"):
            q["line_id"] = p["line_id"]
        out.append(q)
    return out


def within(out, groups):
    """Interaction records between two lines of the SAME product are the product's own makeup, not an interaction between medicines:
    they are removed from the lists and counted. groups: line_id -> product key. Returns how many were moved."""
    moved = []

    def walk(o):
        if isinstance(o, dict):
            for k, v in list(o.items()):
                if isinstance(v, list) and v and all(isinstance(x, dict) for x in v) and any("line_a" in x and "line_b" in x for x in v):
                    keep = []
                    for x in v:
                        a, b = x.get("line_a"), x.get("line_b")
                        if a is not None and b is not None and a != b and groups.get(a) is not None and groups.get(a) == groups.get(b):
                            moved.append({"list": k, "line_a": a, "line_b": b, "name_a": x.get("name_a"), "name_b": x.get("name_b"), "grade": x.get("grade")})
                        else:
                            keep.append(x)
                    o[k] = keep
                else:
                    walk(v)
        elif isinstance(o, list):
            for x in o:
                walk(x)
    walk(out)
    return moved


def virtual_r(it):
    """the answer slot of a constituent line: it is read by the V5 layer only, never listed as resolved or unresolved, never an engine line"""
    return {"input": it.get("text") or "", "status": "unresolved", "ingredients": [], "form": None, "route": None, "form_source": "none",
            "unresolved_reason": "dr_constituent", "candidate_sets": [], "line_id": it["line_id"], "item_status": it.get("status"),
            "start": it.get("start"), "stop": it.get("stop"), "form_known": None, "local_kind": None, "dr_virtual": it["dr_virtual"]}


_POT_TXT = re.compile(r"^(\d+(?:\.\d+)?)([A-Z]+)$")


def _dilution_above_6x(plan):
    """True when the product's checkable content is homeopathic only and every potency is above 6X / 3C (M and LM too)"""
    homeo = [p for p in plan if p.get("kind") == "homeopathic"]
    if not homeo or any(p.get("kind") in ("molecule", "v5_substance", "v5_remedy") and p.get("checked") not in ("recorded_not_checked",) for p in plan):
        return False
    for p in homeo:
        m = _POT_TXT.match(p.get("potency") or "")
        if not m:
            return False
        v, sc = float(m.group(1)), m.group(2)
        if not ((sc == "X" and v > 6) or (sc == "C" and v > 3) or sc in ("M", "LM")):
            return False
    return True


def finish(svc, out, resolved, items, req, nodata, alerts):
    """After every layer ran. Settles the V5-read constituents, lists the honest gaps, adds dr_lines and moves within-product pairs."""
    conts = [r for r in resolved if r.get("dr")]
    for r in resolved:
        r.pop("dr_nomol", None)
        r.pop("dr_checkable", None)
    if not conts:
        return alerts
    groups, dr_lines = {}, []
    for r in conts:
        d = r["dr"]
        plan = d["constituents"]
        fill(plan, out.get("v5"), req.get("v5"), svc)
        keep_pairs = bool(d.get("pairs_among_constituents_kept"))   # V7 asm: base split the line and alerted on the pairs: they stay
        if not keep_pairs:
            groups[r["line_id"]] = r["line_id"]
        for p in plan:
            if p.get("line_id") and not keep_pairs:
                groups[p["line_id"]] = r["line_id"]
            if p["checked"] in ("not_assessed", "no_pharmacological_interaction_expected") or (p["checked"] == "table_molecule" and p.get("note")):
                if any(x.get("line_id") == r["line_id"] and x.get("name") == p["name"] and x.get("reason") == p["note"] for x in nodata):
                    continue
                nodata.append({"line_id": r["line_id"], "text": d["product_name"], "mol_id": int(p["target_id"]) if p["kind"] == "molecule" else None,
                               "name": p["name"], "reason": p["note"], "source": SOURCE})
        if d.get("product_kind") == "otc" and _dilution_above_6x(plan):
            # 7.0.1: a homeopathic dilution above 6X / 3C gives no ethanol warning (the V5 layer reads the product's own words as a second line)
            shadow = {v["line_id"] for v in items if v.get("dr_virtual") == r["line_id"] and ".t" in v["line_id"]} | {r["line_id"]}
            v5 = out.get("v5")
            if shadow and isinstance(v5, dict) and v5.get("alcohol"):
                kept = [x for x in v5["alcohol"] if x.get("line_id") not in shadow]
                if len(kept) != len(v5["alcohol"]):
                    v5["alcohol"] = kept
                    d["ethanol_note"] = "homeopathic dilution above 6X / 3C: no ethanol warning is given"
        hit = set()
        for a in alerts or ():
            for k in ("mol_a", "mol_b"):
                if a.get(k) is not None:
                    hit.add(int(a[k]))
        for p in plan:
            if p.get("unreached") is not None and p["checked"] == "table_molecule" and not p.get("note") and int(p["unreached"]) not in hit:
                p["note"] = "ingredient not assessed for interactions: %s (no interaction fact against the other medicines on the request)" % p["name"]
                nodata.append({"line_id": r["line_id"], "text": d["product_name"], "mol_id": int(p["unreached"]), "name": p["name"], "reason": p["note"],
                               "source": SOURCE})
        if len(resolved) > 1 or len(items) > 1:
            for p in plan:
                fm = p.get("filler_mol")
                try:
                    has = fm is not None and svc.resolver.has_pairs(fm)
                except Exception:
                    has = False
                if has and not any(x.get("line_id") == r["line_id"] and x.get("name") == p["name"] for x in nodata):
                    nodata.append({"line_id": r["line_id"], "text": d["product_name"], "mol_id": int(fm), "name": p["name"],
                                   "reason": "ingredient not assessed for interactions: %s (listed as a filler; the table holds interaction rows for it)" % p["name"],
                                   "source": SOURCE})
        d["constituents"] = public_plan(plan)
        left = [p["name"] for p in plan if p["checked"] == "not_assessed"]
        d["n_constituents"] = len(plan)
        d["n_checked"] = sum(1 for p in plan if p["checked"] in ("table_molecule", "v5_substance"))
        d["not_assessed"] = left
        if not plan:
            d["notes"] = ["Data Requisite lists no constituents for this product: nothing was checked"]
            nodata.append({"line_id": r["line_id"], "text": d["product_name"], "mol_id": None, "name": d["product_name"],
                           "reason": "ingredient not assessed for interactions: no constituents listed by Data Requisite", "source": SOURCE})
        dr_lines.append(dict(d, line_id=r["line_id"], input=r.get("input")))
    out["dr_lines"] = dr_lines
    moved = within(out, groups)
    if moved:
        out["dr_within_product"] = {"note": "pairs between two constituents of the same product are the product's own makeup and are not interactions between medicines",
                                    "n": len(moved), "pairs": moved[:50]}
    return out["alerts"]
