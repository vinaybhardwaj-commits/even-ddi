"""7.0.5 fix 25: report every reading conflict (D-232, D-238, D-239). Information only.

Whenever any source names a different active molecule from the one the checker read for a line, the line's `resolved[]` entry carries
`brand_conflict`, naming every source and what it lists. Nothing else in the answer changes: no reading, grade, status, alert, pair or
unresolved entry depends on it. Over-reporting is not a defect (D-239). No model and no network at run time.

The sources, all looked at: the client catalogue row, the Data Requisite (DR) product the text names, the DR products of the line's brand
family (only when no single DR product was found), and every name field of the request that the reading did not come from.
`annotate(service, legacy_text, item, r)` is the only entry point; api/core.py calls it at the two places that called
`Resolver.brand_conflict` before.
"""
import logging
import os
import re
import threading

from . import drconst, pulse702 as p702

log = logging.getLogger("ddi.conflict")

_DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resolver", "data", "same_active.tsv")
light = drconst.light

# ---- form classes (a line and a DR product are compared inside the same class)
FORMS = {"inj": "injection inj vial ampoule amp infusion injectable prefilled pfs iv im".split(),
         "inh": "inhaler respules respule rotacap rotacaps respicaps transcaps inhalation nebuliser".split(),
         "vag": "pessary pessaries vaginal suppository suppositories enema".split(),
         "drop": "eye ear nasal drops drop ophthalmic nose".split(),
         "top": "cream crm gel emulgel ointment oint lotion spray liniment soap shampoo wash facewash bodywash paint patch serum roll emollient balm foam scalp sunscreen cleanser moisturiser moisturizer".split(),
         "sol": "tablet tablets tab tabs capsule capsules cap caps softgel softgels captab".split(),
         "pow": "powder sachet sachets granules pdr".split(),
         "liq": "syrup syp suspension susp liquid solution elixir linctus sol soln oral".split()}
_ORD = ("inj", "inh", "vag", "drop", "top", "sol", "pow", "liq")
_FORMWORDS = {w for v in FORMS.values() for w in v}
_UNIT = frozenset("mg mcg gm g ml iu kg cc l lac million u meq mmol s x ug k w v".split())
_DROP = _FORMWORDS | frozenset("dry soft gelatin film coated strip strips bottle tube pack pcs nos of ip bp usp unit units kit new with for and the per "
                               "local application non aqueous aqueos topical".split())
# a brand word that is a variant or a common word, never enough alone to name a brand family
_VARIANT = frozenset("forte plus gold max active extra super ultra new advance advanced total daily junior kid kids adult men women fast relief natural "
                     "care pain heart bone joint skin hair night day pro duo neo mini lite light soft pure fresh strong original classic premium "
                     "complete complex combo pack herbal baby acne folate zinc iron calcium omega vitamin moist".split())
_GENERIC_EXTRA = frozenset("vitamin acid sodium potassium hydrochloride extract oil salt salts sulphate sulfate phosphate citrate acetate furoate "
                           "diethylamine peptide collagen".split())
_CUT = re.compile(r"\s+(?:with|for|to|contains|containing)\s+|[|(,]", re.I)
_EQ = re.compile(r"\b(eq to|equivalent to|elemental|ip|bp|usp|b p|i p)\b")
_MAX_FAMILY = 60          # DR products of one brand family compared at most
_MAX_PART = 60           # a written part longer than this is not read through the resolver (shown by its written name)
_MAX_PARTS_CAT = 40      # parts of one catalogue row that are read
_MAX_UNMAPPED = 40        # parts of one DR product that DR did not map and that are read through the resolver (the rest is shown by its written name)
_FAMILY_SQL = ("select distinct p.pid,p.name,p.product_form from pkey k join product p on p.pid=k.pid "
               "where k.key=? or (k.key>=? and k.key<?) limit 800")


def _words(s):
    return re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", light(s)).split()


def _fcl(s):
    w = set(_words(s))
    for k in _ORD:
        if w & set(FORMS[k]):
            return k
    return None


_FOLD = None
_FOLD_LOCK = threading.Lock()


def _load_fold():
    """resolver/data/same_active.tsv -> ([(group, regex)], excipient regex). Used for this comparison only; it touches no reading."""
    global _FOLD
    if _FOLD is not None:
        return _FOLD
    with _FOLD_LOCK:
        if _FOLD is None:
            groups, exc = [], []
            with open(_DATA, encoding="utf-8") as f:
                next(f, None)
                for ln in f:
                    ln = ln.rstrip("\n")
                    if not ln.strip() or ln.startswith("#"):
                        continue
                    g, _, pat = ln.partition("\t")
                    if g == "-excipient":
                        exc.append(pat)
                    else:
                        groups.append((g, re.compile(pat, re.I)))
            _FOLD = (groups, re.compile(r"^(?:%s)$" % "|".join(exc), re.I) if exc else None)
    return _FOLD


_ISX, _KEY, _MISS = {}, {}, object()


def _copy(x):
    """a copy of a cached answer (lists, dicts, strings, numbers, booleans), so no caller can change what is cached"""
    if isinstance(x, dict):
        return {k: _copy(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_copy(v) for v in x]
    return x


def _isx(n):
    v = _ISX.get(n)
    if v is None:
        v = bool(p702.is_excipient(n)) or bool(_load_fold()[1] and _load_fold()[1].match(n or ""))
        if len(_ISX) > 50000:
            _ISX.clear()
        _ISX[n] = v
    return v


def _key(n):
    v = _KEY.get(n)
    if v is None:
        v = light(n)
        for g, rx in _load_fold()[0]:
            if rx.search(n):
                v = g
                break
        if len(_KEY) > 50000:
            _KEY.clear()
        _KEY[n] = v
    return v


_SALT = set("""sodium potassium calcium magnesium zinc hydrochloride hydrobromide chloride bromide sulfate sulphate
phosphate acetate citrate maleate tartrate succinate fumarate gluconate lactate carbonate oxide hydroxide acid
extract methyl ethyl vitamin preparation oil leaf flower fruit root seed whole salt salts allergenic source
unspecified human recombinant inactivated vaccine anhydrous conjugated esters""".split())


def _nin(name, txt):
    """True when EVERY distinctive word (5+ letters) of `name` appears in the written text `txt`, each by its stem: the
    word less its last three letters, never shorter than seven. A True here SUPPRESSES a dispute, so one shared prefix
    must never be enough - `hydroxyzine` in the text may not vouch for a reading of hydroxychloroquine, nor
    `prednisone` for prednisolone. Salt and filler words are ignored unless the name is nothing else (D-238, D-239:
    reporting one conflict too many is not a defect; vouching for a wrong reading is)."""
    w = [x for x in light(name).split() if len(x) > 4]
    d = [x for x in w if x not in _SALT] or w
    return bool(d) and all(x[:max(7, len(x) - 3)] in txt for x in d)


class Conflict:
    def __init__(self, svc):
        self.svc, self.R, self.drc, self.cat = svc, svc.resolver, svc.drc, svc.client_cat
        self.red = getattr(self.R, "mol_redirect", None) or {}
        self.gen = (set(svc._dr_nametokens()) | {light(n) for n in self.R.names.values() if re.fullmatch(r"[a-z]{4,}", light(n))} | _GENERIC_EXTRA)
        self._txt_cache, self._comp_cache, self._out_cache = {}, {}, {}
        _load_fold()

    # ---------------------------------------------------------------- reading a written name
    def _read(self, field, s):
        """{mol_id: name} the resolver reads from `s` on its own (None when it reads nothing). Cached."""
        k = (field, s)
        if k in self._txt_cache:
            return self._txt_cache[k]
        out = None
        try:
            r = self.R.resolve_fields(None, generic_name=s) if field == "generic" else self.R.resolve(s)
            if r.get("status") == "resolved":
                rr = self.R.redirect_mols(dict(r)) if hasattr(self.R, "redirect_mols") else r
                out = {int(i["mol_id"]): i["name"] for i in rr.get("ingredients") or [] if not p702.is_excipient(i.get("name"))}
        except Exception:
            out = None
        if len(self._txt_cache) > 20000:
            self._txt_cache.clear()
        self._txt_cache[k] = out
        return out

    def _fast(self, s):
        """{mol_id: name} read from a written name by the resolver's own generic-name part reader (the '+' list reader; no fuzzy search, so it
        takes about 0.2 ms). None when it reads nothing. Used for the parts of a DR composition and of a catalogue row."""
        k = ("fast", s)
        if k in self._txt_cache:
            return self._txt_cache[k]
        out = None
        try:
            fn = getattr(self.R, "_generic_parts", None)
            if fn is None:
                return self._read("generic", s)
            mols = fn(s)[0]
            ids = {}
            for m in mols:
                m = self.red.get(int(m), int(m))
                st = getattr(self.R, "status", {}).get(m)
                if st == "name_only" and not (self.R.has_pairs(m) if hasattr(self.R, "has_pairs") else False):
                    continue                  # a label, not a reading
                ids[m] = self.R.names.get(m, str(m))
            out = {m: n for m, n in ids.items() if not p702.is_excipient(n)} or None
        except Exception:
            out = None
        if len(self._txt_cache) > 20000:
            self._txt_cache.clear()
        self._txt_cache[k] = out
        return out

    def _set(self, ids):
        """{mol_id: name} -> {key: (mol_id, name)} without excipients."""
        return {_key(n): (m, n) for m, n in ids.items() if not _isx(n)}

    # ---------------------------------------------------------------- the sources
    def _dr_comp(self, pid):
        """-> (O {key: (mol_id|None, name)}, written text, only_excipients [names]). Cached per product."""
        if pid in self._comp_cache:
            return self._comp_cache[pid]
        o, raw, only, n_read = {}, [], {}, 0
        for q in self.drc._constituents(pid):
            raw += [q["name"] or "", q["raw"] or ""]
            n = q["name"] or ""
            if q["kind"] in ("excipient", "food", "fragrance"):
                if n:
                    only[light(n)] = (None, n)
                continue
            if q["kind"] == "molecule" or (q["kind"] == "homeopathic" and str(q["target_id"]).startswith("mol:")):
                m = int(str(q["target_id"]).split(":")[-1])
                m = self.red.get(m, m)
                n = self.R.names.get(m, n)
                if not _isx(n):
                    o[_key(n)] = (m, n)
                elif n:
                    only[light(n)] = (None, n)
            elif n:
                if _isx(n):
                    only[light(n)] = (None, n)
                    continue
                got = None
                if n_read < _MAX_UNMAPPED and len(n) <= _MAX_PART:
                    n_read += 1
                    part = _EQ.sub(" ", (q["raw"] or n).lower())
                    got = (self._fast(part) if len(part) <= _MAX_PART else None) or self._fast(n)
                if got:
                    for m, x in got.items():
                        if not _isx(x):
                            o[_key(x)] = (m, x)
                else:
                    o[_key(n)] = (None, n)      # DR's written name: support for a read molecule it names, never "not read"
        if not o and only:
            o = dict(only)                       # a composition of only excipients is still a source: it lists what it lists
        out = (o, light(" ".join(raw)), None)
        if len(self._comp_cache) > 40000:
            self._comp_cache.clear()
        self._comp_cache[pid] = out
        return out

    @staticmethod
    def _diff(R, O, txt):
        ex = [v for k, v in R.items() if k not in O and v[0] not in {x[0] for x in O.values() if x[0] is not None} and not _nin(v[1], txt)]
        rn = light(" ".join(v[1] for v in R.values()))
        rm = {v[0] for v in R.values()}
        mi = [v for k, v in O.items() if v[0] is not None and k not in R and v[0] not in rm and not _nin(v[1], rn)]
        return ex, mi

    def _brand(self, text, dr=False):
        head = _CUT.split(text)[0] if dr else text.split("|")[0]
        w = _words(head)
        keep = []
        for i, x in enumerate(w):
            if x.isdigit():
                continue
            if x in _UNIT and i and w[i - 1].isdigit():
                continue
            keep.append((x, "f" if x in _DROP else "g" if x in self.gen else "b"))
        while keep and keep[0][1] == "f":
            keep.pop(0)
        if not keep:
            return []
        if dr:
            return [x for x, k in keep if k != "f"]
        if keep[0][1] == "g":                    # a molecule name leads: the brand is the trailing run of words
            return self._trail(keep)
        run = []
        for x, k in keep:
            if k == "b":
                run.append(x)
            elif k == "g":
                break
        return run

    @staticmethod
    def _trail(keep):
        run = []
        for x, k in reversed(keep):
            if k == "b":
                run.insert(0, x)
            elif k == "f" and not run:
                continue
            else:
                break
        return run

    def _brand_runs(self, text):
        """the line's leading brand words, then (when they differ) its trailing run, for the case a misspelt generic leads the line"""
        head = text.split("|")[0]
        lead = self._brand(text)
        w = _words(head)
        keep = []
        for i, x in enumerate(w):
            if x.isdigit() or (x in _UNIT and i and w[i - 1].isdigit()):
                continue
            keep.append((x, "f" if x in _DROP else "g" if x in self.gen else "b"))
        trail = self._trail(keep)
        return lead, ([trail] if trail and trail != lead else [])

    def _family(self, text):
        f = _fcl(text.split("|")[0])
        lead, more = self._brand_runs(text)
        for b in ([lead] if lead else []) + more:
            for n in range(len(b), 0, -1):
                q = b[:n]
                if n == 1 and (len(q[0]) < 4 or q[0] in _VARIANT):
                    break
                rows = self.drc._q(_FAMILY_SQL, (q[0], q[0] + " ", q[0] + " \x7f"))
                m = [r for r in rows if self._brand(r[1], True) == q]
                if m:
                    same = [r for r in m if f and _fcl(r[1] + " " + (r[2] or "")) == f]
                    return {"brand": " ".join(q), "same_form": bool(same) or not f, "rows": same or m}
        return None

    def _sources(self, it, text, R):
        """-> [{source, name, lists, ex, mi, + extras}] (every source looked at)."""
        out = self._stored(it, text, R)
        if not out and it.get("split_text"):
            # a line cut out of a longer title (a fragment) that no catalogue row or DR product describes: the whole title is looked up
            out = self._stored(it, it["split_text"], R)
        seen = set()
        name_fields = any((it.get(f) or "").strip() for f in ("generic_name", "brand_name"))
        for field, src, how in (("generic_name", "request_generic", "generic"), ("brand_name", "request_brand", "text"), ("text", "request_text", "text")):
            s = (it.get(field) or "").strip()
            if not s or (field == "text" and not name_fields) or light(s) in seen:
                continue            # only text sent: the reading came from it, there is no other name field to compare
            seen.add(light(s))
            got = self._read(how, s)
            O = self._set(got) if got else {}
            if O:
                ex, mi = self._diff(R, O, light(s))
                out.append({"source": src, "name": s[:80], "lists": [v[1] for v in O.values()], "ex": ex, "mi": mi})
        return out

    def _stored(self, it, text, R):
        """the client catalogue row and the DR product / brand family of `text`"""
        out = []
        if self.cat is not None:
            row, _via = self.cat.lookup(dict(it, text=text))
            if row and row["kind"] != "non_medicine" and (row["ingredients"] or "").strip():
                ing = row["ingredients"]
                O = {}
                for k, part in enumerate(x.strip() for x in ing.split("+") if x.strip()):
                    g = self._fast(part) if k < _MAX_PARTS_CAT and len(part) <= 2 * _MAX_PART else None
                    if g:
                        O.update(self._set(g))
                    elif not _isx(part):
                        O[_key(part)] = (None, part)       # shown by its written name; support for a read molecule it names, never "not read"
                if O:
                    ex, mi = self._diff(R, O, light(ing))
                    out.append({"source": "client_catalogue", "name": row.get("key") or text[:80], "lists": [v[1] for v in O.values()], "ex": ex, "mi": mi,
                                "confidence": row["confidence"], "basis": row["source"]})
        if self.drc is not None:
            ff = _fcl(text.split("|")[0])
            rec, _why = self.drc.match(text)
            done = False
            if rec and (not ff or _fcl(rec["name"] + " " + (rec["product_form"] or "")) in (ff, None)):
                O, tx, _ = self._dr_comp(rec["pid"])
                if O:
                    ex, mi = self._diff(R, O, tx)
                    out.append({"source": "dr_product", "name": rec["name"], "lists": [v[1] for v in O.values()], "ex": ex, "mi": mi})
                    done = True
            if not done:
                fam = self._family(text)
                if fam:
                    best = None
                    for pid, n, _f in fam["rows"][:_MAX_FAMILY]:
                        O, tx, _ = self._dr_comp(pid)
                        if not O:
                            continue
                        ex, mi = self._diff(R, O, tx)
                        k = (len(ex) + len(mi), len(ex))
                        if best is None or k < best[0]:
                            best = (k, n, ex, mi, [v[1] for v in O.values()])
                        if k[0] == 0:
                            break
                    if best:
                        out.append({"source": "dr_brand_family", "name": best[1], "lists": best[4], "ex": best[2], "mi": best[3],
                                    "same_form": fam["same_form"], "n_products": len(fam["rows"]), "family": fam["brand"]})
        return out

    # ---------------------------------------------------------------- the answer
    def build(self, it, r, legacy):
        """-> the `brand_conflict` object, or None. `legacy` is the brand_conflicts.tsv object (kept with its five keys), or None."""
        ings = [i for i in (r.get("ingredients") or []) if isinstance(i, dict) and i.get("mol_id") is not None]
        text = (it.get("text") or it.get("brand_name") or it.get("generic_name") or "").strip()
        ck = (text, it.get("split_text") or "", it.get("generic_name") or "", it.get("brand_name") or "", it.get("code") or "", it.get("uid") or "",
              it.get("drug_code") or "", tuple((i["mol_id"], i.get("name")) for i in ings), r.get("resolved_by"), bool(r.get("dr")))
        hit = self._out_cache.get(ck, _MISS)
        if hit is _MISS:
            R = {}
            for i in ings:
                n = str(i.get("name") or "")
                if n and not _isx(n):
                    R[_key(n)] = (int(i["mol_id"]), n)
            hit = self._compute(it, r, text, R, ings)
            if len(self._out_cache) > 20000:
                self._out_cache.clear()
            self._out_cache[ck] = hit
        found = _copy(hit)
        if legacy is not None:
            extra = found or {"disputed": [], "not_read": [], "sources": []}
            return dict(legacy, disputed=extra["disputed"], not_read=extra["not_read"], sources=extra["sources"])
        return found

    def _compute(self, it, r, text, R, ings):
        if not R or not text:
            return None
        srcs = self._sources(it, text, R)
        disputed, not_read = {}, {}
        for s in srcs:
            for m, n in s["ex"]:
                disputed.setdefault((m, n), []).append(s["source"])
            for m, n in s["mi"]:
                not_read.setdefault((m, n), []).append(s["source"])
        if not disputed and not not_read:
            return None
        hp = getattr(self.R, "has_pairs", None)
        d = [{"name": n, "mol_id": m, "has_pairs": bool(hp(m)) if hp else None, "not_listed_by": by_} for (m, n), by_ in disputed.items()]
        nr = [{"name": n, "mol_id": m, "has_pairs": bool(hp(m)) if hp else None, "listed_by": by_} for (m, n), by_ in not_read.items()]
        sources = []
        for s in srcs:
            e = {"source": s["source"], "name": s["name"], "lists": s["lists"], "agrees": not (s["ex"] or s["mi"])}
            for k in ("confidence", "basis", "same_form", "n_products"):
                if k in s:
                    e[k] = s[k]
            sources.append(e)
        read = [n for _m, n in R.values()]
        dr = next((s["lists"] for s in srcs if s["source"] == "dr_product"), None) or next((s["lists"] for s in srcs if s["source"] == "dr_brand_family"), [])
        lead, more = self._brand_runs(text)
        brand = " ".join(lead or (more[0] if more else [])) or light(text.split("|")[0])
        used = "dr" if r.get("dr") and ings and all(str(i.get("match") or "").startswith("dr") for i in ings) else "table"
        who = sorted({s["source"] for s in srcs if s["ex"] or s["mi"]})
        parts = []
        if d:
            parts.append("%s not listed by those sources" % " + ".join(x["name"] for x in d))
        if nr:
            parts.append("%s listed by them but not read" % " + ".join(x["name"] for x in nr))
        note = ("The checker read %s for this line, but %s %s (%s). The reading is not changed; check which product the prescriber meant." % (
            " + ".join(read), " and ".join(x.replace("_", " ") for x in who), "does not agree" if len(who) == 1 else "do not agree", "; ".join(parts)))
        return {"brand": brand, "table_reading": read, "dr_composition": list(dr), "reading_used": used, "note": note,
                "disputed": d, "not_read": nr, "sources": sources}


def annotate(svc, legacy_text, it, r):
    """Set r["brand_conflict"] (and only that) on a resolved line. A failure leaves the line as the old code answered it and sets
    brand_conflict_checked: false, so a comparison that did not run never looks like one that found nothing."""
    bc = getattr(svc.resolver, "brand_conflict", None)
    old = bc(legacy_text, r) if bc is not None else None
    try:
        c = getattr(svc, "_conflict_obj", None)
        if c is None:
            c = svc._conflict_obj = Conflict(svc)
        new = c.build(it, r, old)
    except Exception as e:                          # shown on the line and in the log (the type only: no text, no patient data)
        log.warning("brand_conflict comparison failed: %s", e.__class__.__name__)
        r["brand_conflict_checked"] = False
        new = old
    if new is not None:
        r["brand_conflict"] = new
    return r
