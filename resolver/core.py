"""Drug-line resolver: reads ONE table folder (DDI-TABLE-SCHEMA-v1) and resolves text to molecules.

Pure stdlib, no network, no model.  Output is deterministic (ingredients sorted by mol_id).
Tier order and every deviation are documented in docs/product/resolver.md.
"""
import csv
import gc
import io
import json
import re
from bisect import bisect_left, bisect_right
from pathlib import Path

from . import normalise as N
from .fuzzy import FuzzyIndex, bounded_lev, stem

TIERS = ("formulary_code", "exact_alias", "brand", "confirmed_fix", "interaction_link",
         "combination", "token_longest", "fuzzy")
_SEP = re.compile(r"\s*(?:\+|&|,|(?<!\d)/|/(?!\d)|;|\s+and\s+)\s*")   # "30/70" is not a split
_PAREN = re.compile(r"\([^()]*\)")
SALT_WORDS = frozenset({
    "sodium", "potassium", "calcium", "magnesium", "hydrochloride", "dihydrochloride", "hcl", "hydrobromide",
    "mesylate", "mesilate", "sulfate", "sulphate", "phosphate", "maleate", "tartrate", "bitartrate", "citrate",
    "acetate", "succinate", "besylate", "besilate", "tosylate", "oxalate", "fumarate", "nitrate", "lactate",
    "gluconate", "diethylamine", "dihydrate", "trihydrate", "monohydrate", "anhydrous"})
SKIN_ONLY_TERMS = ("methyl salicylate", "menthol", "linseed oil", "linseed", "flaxseed oil", "benzyl nicotinate",
                   "capsaicin", "camphor", "oil of wintergreen", "wintergreen oil")
_AMBIG = "ambiguous"
_PREFIX_CAP = 2000
_FUZZY_MAX_KEY = 48
_BRAND_ROW = re.compile(
    r'^(\d+),(?:"(?:[^"]|"")*"|[^,"\n]*),([^,"\n]*),([^,"\n]*,[^,"\n]*)$', re.M)
_PAIR_ROW = re.compile(r'^(\d+),(\d+),[^\n]*$', re.M)
_ING_ROW = re.compile(r'^(\d+),(\d+),[^\n]*$', re.M)


# ---------------------------------------------------------------- file reading
def _quoted_lines(body):
    """Lines of body that contain a double quote (found with str.find, no regex scan)."""
    out, pos = [], body.find('"')
    while pos != -1:
        s = body.rfind("\n", 0, pos) + 1
        e = body.find("\n", pos)
        e = len(body) if e == -1 else e
        out.append(body[s:e])
        pos = body.find('"', e)
    return out


def _open_rows(path, required):
    """-> (header list, rows as tuples/lists of str).

    Fast path: one regex pass over quote-free lines (C speed), csv for the few lines with quotes.
    Any irregularity (CR, blank or short lines, quoted fields spanning lines) -> whole file via csv.
    """
    p = Path(path)
    if not p.exists():
        if required:
            raise ValueError("table incomplete, missing %s" % p.name)
        return [], []
    text = p.read_text(encoding="utf-8-sig")
    if not text.strip():
        return [], []
    head, _, body = text.partition("\n")
    header = [h.strip() for h in next(csv.reader([head.rstrip("\r")]))]
    n = len(header)
    expect = body.count("\n") + (1 if body and not body.endswith("\n") else 0)
    if "\r" not in body and body:
        pat = re.compile("^" + ",".join(['([^,"\\n]*)'] * n) + "$", re.M)
        rows = pat.findall(body)
        if n == 1:
            rows = [(x,) for x in rows]
        qlines = _quoted_lines(body)
        if all(l.count('"') % 2 == 0 for l in qlines):
            rows.extend(r + [""] * (n - len(r)) if len(r) < n else r
                        for r in (next(csv.reader([l]), []) for l in qlines))
            if len(rows) == expect:
                return header, rows
    rows = [r for r in csv.reader(io.StringIO(body)) if r]
    return header, [r + [""] * (n - len(r)) if len(r) < n else r for r in rows]


def _dicts(path, required):
    header, rows = _open_rows(path, required)
    return [{h: r[i].strip() for i, h in enumerate(header)} for r in rows]


def _pointer(path):
    """STAGING / CURRENT pointer file (one line: a table_id) -> sibling table folder."""
    return path.parent / path.read_text(encoding="utf-8").strip().splitlines()[0].strip()


def _mols(cell):
    return tuple(sorted({int(x) for x in cell.replace(",", ";").split(";") if x.strip()}))


class _Item:
    __slots__ = ("code", "text", "form", "route", "mols", "reason")


class _Hit:
    __slots__ = ("mols", "tier", "item", "brand", "extras")

    def __init__(self, mols, tier, item=None, brand=None, extras=None):
        self.mols, self.tier, self.item, self.brand, self.extras = mols, tier, item, brand, extras or {}


class Resolver:
    def __init__(self):
        self.table_id = None
        self.release = {}
        self.names = {}
        self.alias = {}       # key -> (mols tuple | None if ambiguous, tier)
        self.link = {}        # key -> mols tuple | None
        self._word_order = None
        self.item_code = {}   # casefolded code -> _Item
        self.item_text = {}   # key -> [_Item]
        self.nondrug = set()
        self.status = {}
        self._src = None      # ddipack source when the table is a .ddipack
        self._dir = None
        self._brands_ready = False
        self._pair_mols = None
        self._pairs_ready = False
        self._fzp = None
        self._skin = None
        self._bkey = []       # brand rows, parallel lists
        self._bpid = []
        self._bform = []
        self._brand_idx = {}  # key -> row index of the first row with that key
        self.brand_dup = {}   # key -> [row indexes] when the key occurs more than once
        self._ing_loaded = False
        self._ing_pid = []    # brand_ingredients, sorted by product_id
        self._ing_mol = []
        self._tl = None
        self._max_ngram = 1
        self._fz = None
        self._sorted_brand = None

    # ------------------------------------------------------------------ build
    # ------------------------------------------------------------------ table access
    def _table(self, name, required=False):
        """-> (header, rows) of one table file, from the folder or from the .ddipack."""
        if self._src is not None:
            cols = self._src.columns(name + ".csv") if name + ".csv" in self._src.names() or name in self._src.names() \
                else None
            if cols is None:
                if required:
                    raise ValueError("table incomplete, missing %s" % name)
                return [], []
            return list(cols), [tuple(str(r[c]) for c in cols) for r in self._src.rows(name)]
        return _open_rows(self._dir / (name + ".csv"), required)

    def _dicts_of(self, name, required=False):
        header, rows = self._table(name, required)
        return [{h: r[i].strip() for i, h in enumerate(header)} for r in rows]

    def _build(self, d):
        p = Path(d)
        if p.is_file() and p.suffix != ".ddipack":
            p = _pointer(p)
        if p.is_file():
            import ddipack                    # pack-v1: one indexed file instead of a folder
            self._src = ddipack.source(str(p), verify=False)
            if hasattr(self._src, "verify"):
                self._src.verify(full=False)  # file sha vs sidecar: cheap corruption check
            rel = self._src.release
        else:
            self._dir = p
            relp = p / "RELEASE.json"
            if not relp.exists():
                raise ValueError("table incomplete: RELEASE.json missing in %s" % p)
            rel = json.loads(relp.read_text(encoding="utf-8"))
        self.release = rel
        self.table_id = rel.get("table_id") or p.name
        for r in self._dicts_of("molecules", True):
            m = int(r["mol_id"])
            self.names[m] = r.get("preferred_name", "")
            self.status[m] = r.get("status", "")
        self._build_aliases()
        lk = {}
        for r in self._dicts_of("interaction_links"):
            lk.setdefault(N.light(r["from_name_light"]), set()).add(int(r["to_mol_id"]))
        for key, s in lk.items():
            self.link[key] = tuple(sorted(s)) if len(s) == 1 else None
        self.nondrug = {N.light(r["term_light"]) for r in self._dicts_of("non_drug_terms")} - {""}
        self._build_items()

    @staticmethod
    def _keys_ok(keys):
        """True when the table's *_light keys already equal our LIGHT rule (sampled)."""
        return all(N.light(k) == k for k in keys[::499])

    def _build_aliases(self):
        header, rows = self._table("aliases", True)
        ia, im, ik = header.index("alias_light"), header.index("mol_id"), header.index("kind")
        keys = [r[ia] for r in rows]
        if not self._keys_ok(keys):
            keys = [N.light(k) for k in keys]
        single, multi = {}, {}
        for key, r in zip(keys, rows):
            if not key:
                continue
            e = (int(r[im]), r[ik].strip() == "confirmed_fix")
            first = single.get(key)
            if first is None:
                single[key] = e
            elif first != e:
                lst = multi.get(key)
                if lst is None:
                    multi[key] = [first, e]
                else:
                    lst.append(e)
        self.alias = {k: ((m,), "confirmed_fix" if fix else "exact_alias") for k, (m, fix) in single.items()}
        for key, lst in multi.items():
            allm = {m for m, _ in lst}
            fix = {m for m, f in lst if f}
            if fix:
                self.alias[key] = (tuple(sorted(fix)), "confirmed_fix")
            elif len(allm) == 1:
                self.alias[key] = ((next(iter(allm)),), "exact_alias")
            else:
                self.alias[key] = (None, "exact_alias")

    def _build_items(self):
        for r in self._dicts_of("formulary_items"):
            it = _Item()
            it.code = r.get("item_code", "")
            it.text = r.get("item_text", "")
            it.form = N.canonical_form(r.get("form"))
            it.route = N.canonical_route(r.get("route"))
            it.mols = _mols(r.get("mol_ids", ""))
            it.reason = r.get("unresolved_reason", "")
            if it.code:
                self.item_code.setdefault(it.code.casefold(), it)
            key = N.light(r.get("item_light") or it.text)
            if key:
                self.item_text.setdefault(key, []).append(it)

    def _fast_text(self, name):
        """Folder tables only: (header, body) of a big csv for the regex fast paths, else None."""
        if self._src is not None:
            return None
        path = self._dir / (name + ".csv")
        if not path.exists():
            return None
        text = path.read_text(encoding="utf-8-sig")
        head, _, body = text.partition("\n")
        if "\r" in body:
            return None
        return [h.strip() for h in next(csv.reader([head]))], body

    @staticmethod
    def _complete(rows, body):
        return len(rows) == body.count("\n") + (1 if body and not body.endswith("\n") else 0)

    def _ensure_brands(self):
        if self._brands_ready:
            return
        self._brands_ready = True
        keys = pids = forms = None
        ft = self._fast_text("brands")
        if ft and ft[0][:5] == ["product_id", "brand_name", "brand_light", "form", "route"]:
            rows = _BRAND_ROW.findall(ft[1])    # one C-speed pass; brand_name may be quoted
            if self._complete(rows, ft[1]):
                if rows:
                    pid_col, key_col, forms = zip(*rows)
                    keys, pids = list(key_col), list(map(int, pid_col))
                else:
                    keys, pids, forms = [], [], []
        if keys is None:                          # generic path (pack, odd layout)
            h2, rows2 = self._table("brands")
            if not rows2:
                return
            cols = list(zip(*rows2))
            keys = list(cols[h2.index("brand_light")])
            pids = list(map(int, cols[h2.index("product_id")]))
            fcol = list(cols[h2.index("form")]) if "form" in h2 else [""] * len(keys)
            rcol = list(cols[h2.index("route")]) if "route" in h2 else [""] * len(keys)
            forms = [f + "," + r for f, r in zip(fcol, rcol)]
        if not self._keys_ok(keys):
            keys = [N.light(k) for k in keys]
        n = len(keys)
        self._bkey, self._bpid, self._bform = keys, pids, forms
        idx = dict(zip(keys, range(n)))                  # last occurrence wins here ...
        if len(idx) != n:                                # ... so find duplicates explicitly
            dup = {}
            for i, k in enumerate(keys):
                if idx[k] != i or k in dup:
                    dup.setdefault(k, []).append(i)
            for k, lst in dup.items():
                idx[k] = lst[0]
            self.brand_dup = dup
        self._brand_idx = idx

    @property
    def brand_idx(self):
        self._ensure_brands()
        return self._brand_idx

    def _load_ingredients(self):
        """brand_ingredients -> two sorted parallel lists (lazy: first brand hit or warm())."""
        self._ing_loaded = True
        rows = None
        ft = self._fast_text("brand_ingredients")
        if ft and ft[0][:2] == ["product_id", "mol_id"]:
            rows = _ING_ROW.findall(ft[1])
            if not self._complete(rows, ft[1]):
                rows = None
        if rows is None:
            ih, irows = self._table("brand_ingredients")
            if not irows:
                return
            rows = [(r[ih.index("product_id")], r[ih.index("mol_id")]) for r in irows]
        pids = list(map(int, [r[0] for r in rows]))
        mols = list(map(int, [r[1] for r in rows]))
        if pids != sorted(pids):
            order = sorted(range(len(pids)), key=lambda i: (pids[i], mols[i]))
            pids, mols = [pids[i] for i in order], [mols[i] for i in order]
        self._ing_pid, self._ing_mol = pids, mols

    def _ensure_pairs(self):
        """Set of molecule ids that appear in pairs.csv (None when the table has no pairs file)."""
        if self._pairs_ready:
            return
        self._pairs_ready = True
        rows = None
        ft = self._fast_text("pairs")
        if ft and ft[0][:2] == ["mol_a", "mol_b"]:
            rows = _PAIR_ROW.findall(ft[1])
            if not self._complete(rows, ft[1]):
                rows = None
        if rows is None:
            ph, prows = self._table("pairs")
            if not ph:
                return                      # no pairs table: has_pairs is True for everything
            rows = [(r[ph.index("mol_a")], r[ph.index("mol_b")]) for r in prows]
        s = set()
        for a, b in rows:
            s.add(int(a))
            s.add(int(b))
        self._pair_mols = s

    def has_pairs(self, mol):
        self._ensure_pairs()
        return True if self._pair_mols is None else mol in self._pair_mols

    def _brand_mols(self, i):
        if not self._ing_loaded:
            self._load_ingredients()
        pid = self._bpid[i]
        lo = bisect_left(self._ing_pid, pid)
        hi = bisect_right(self._ing_pid, pid)
        return tuple(sorted(set(self._ing_mol[lo:hi])))

    def _brand_rec(self, key):
        """-> (mols|None if ambiguous, form, route) or None if the key is not a brand / has no ingredients."""
        i = self.brand_idx.get(key)
        if i is None:
            return None
        rows = self.brand_dup.get(key, (i,))
        sets = {self._brand_mols(j) for j in rows}
        sets.discard(())
        if not sets:
            return None
        fr = [self._bform[j].partition(",") for j in rows]
        forms = {N.canonical_form(x[0]) for x in fr}
        routes = {N.canonical_route(x[2]) for x in fr}
        return (next(iter(sets)) if len(sets) == 1 else None,
                next(iter(forms)) if len(forms) == 1 else None,
                next(iter(routes)) if len(routes) == 1 else None)

    def warm(self):
        """Build the lazy indexes now (ingredients, fuzzy, brand-prefix, token keys); else built on first use."""
        was = gc.isenabled()
        gc.disable()
        try:
            return self._warm()
        finally:
            if was:
                gc.enable()
            gc.freeze()

    def _warm(self):
        self._ensure_brands()
        self._ensure_pairs()
        if not self._ing_loaded:
            self._load_ingredients()
        if self._fz is None:
            smap = {}
            for k in set(self.alias) | set(self.brand_idx) | self.nondrug:
                if len(k) <= _FUZZY_MAX_KEY:           # long chemical names are never typed with typos
                    smap.setdefault(stem(k) or k, []).append(k)
            self._stem_keys = smap
            self._fz = FuzzyIndex(smap)
            self._fz.build_all()
        if self._sorted_brand is None:
            self._sorted_brand = sorted(self.brand_idx)
        self._tl_keys()
        return self

    # ------------------------------------------------------------------ lookups
    @staticmethod
    def _salt_parent(v):
        """Key without leading/trailing salt words ("cefoperazone sodium" -> "cefoperazone"), else None."""
        toks = v.split()
        i, j = 0, len(toks)
        while i < j and toks[i] in SALT_WORDS:
            i += 1
        while j > i and toks[j - 1] in SALT_WORDS:
            j -= 1
        if (i == 0 and j == len(toks)) or i >= j:
            return None
        parent = " ".join(toks[i:j])
        return parent if len(parent) >= 4 else None

    def _salt_ok(self, full, parent):
        """Strip to the parent only when the full name is no alias, or its molecule(s) have no pairs while the parent has."""
        if full is None:
            return True
        if full[0] is None or full[0] == parent[0]:
            return False                  # ambiguous full name / same molecule: the exact tiers decide
        return (not any(self.has_pairs(m) for m in full[0])) and any(self.has_pairs(m) for m in parent[0])

    def _nearest_with_pairs(self, q):
        """The one molecule WITH pair rows whose alias is within the fuzzy thresholds of q, else None."""
        if self._fzp is None:
            keys = [k for k, (ms, _) in self.alias.items()
                    if ms is not None and len(ms) == 1 and len(k) <= _FUZZY_MAX_KEY and self.has_pairs(ms[0])]
            self._fzp = FuzzyIndex(keys)
        for cand in dict.fromkeys([q, N.stripped(q)]):
            if not cand:
                continue
            _, keys = self._fzp.nearest(cand)
            if keys:
                mols = {self.alias[k][0] for k in keys}
                return next(iter(mols))[0] if len(mols) == 1 else None
        return None

    def _upgrade(self, h, v):
        """Misspelled name landed on a molecule with no pair rows: prefer the one near candidate that has some."""
        if (h is None or len(h.mols) != 1 or h.tier not in ("formulary_code", "exact_alias")
                or self.has_pairs(h.mols[0]) or self.status.get(h.mols[0]) != "name_only"):
            return h                      # only local unanchored names (the misspelling case) are upgraded
        cand = self._nearest_with_pairs(v)
        if cand is None or cand == h.mols[0]:
            return h
        return _Hit((cand,), "fuzzy", item=h.item, extras={cand: {"match": "fuzzy", "fuzzy_from_no_data_mol": h.mols[0]}})

    def _exact(self, v, st):
        """Exact tiers for one key: formulary text, salt parent, alias, interaction link, brand."""
        items = self.item_text.get(v)
        if items:
            sets = {i.mols for i in items if i.mols}
            if len(sets) == 1:
                it = next(i for i in items if i.mols)
                return self._upgrade(_Hit(it.mols, "formulary_code", item=it), v)
            if len(sets) > 1:               # the formulary itself disagrees: terminal, never fall through
                return _Hit(None, "ambiguous")
            elif st.get("item") is None:
                st["item"] = items[0]
        a = self.alias.get(v)
        parent = self._salt_parent(v)
        if parent is not None and v not in self.link:   # an explicit V link beats the salt rule
            # salt words stripped: the parent molecule is looked up FIRST
            pa = self.alias.get(parent)
            if pa and pa[0] is not None and self._salt_ok(a, pa):
                h = _Hit(pa[0], pa[1], extras={m: {"salt_stripped": True} for m in pa[0]})
                return self._upgrade(h, parent) if pa[1] == "exact_alias" else h
        if a:
            if a[0] is None:
                st["ambiguous"] = True
            else:
                return self._upgrade(_Hit(a[0], a[1]), v)
        l = self.link.get(v, 0)
        if l != 0:
            if l is None:
                st["ambiguous"] = True
            else:
                return _Hit(l, "interaction_link")
        b = self._brand_rec(v) if v in self.brand_idx else None
        if b is None and v in self.brand_idx:
            st["brand_no_ing"] = True            # the brand row exists but the table lists no ingredients
        if b:
            if b[0] is None:
                st["ambiguous"] = True
            else:
                return _Hit(b[0], "brand", brand=b)
        return None

    def _exact_variants(self, vs, st):
        for v in vs:
            h = self._exact(v, st)
            if h:
                return h
        return None

    def _brand_prefix(self, vs):
        """Brand family: query is a whole-word prefix of brand names.  Resolves to the smallest
        member ingredient set when every member contains it (Crocin -> paracetamol), else None."""
        self.warm()
        sb = self._sorted_brand
        for v in vs[1:] if len(vs) > 1 else vs:
            if len(v) < 4 or v in self.nondrug:
                continue
            lo = bisect_left(sb, v)
            fam = []
            while lo < len(sb) and len(fam) <= _PREFIX_CAP:
                k = sb[lo]
                if k == v or k.startswith(v + " "):
                    fam.append(k)
                elif not k.startswith(v):
                    break
                lo += 1
            if not fam or len(fam) > _PREFIX_CAP:
                continue
            recs = [self._brand_rec(k) for k in fam]
            recs = [r for r in recs if r is not None]
            if not recs or any(r[0] is None for r in recs):
                continue
            sets = {r[0] for r in recs}
            core = min(sets, key=lambda s: (len(s), s))
            if all(set(core) <= set(s) for s in sets):
                forms = {r[1] for r in recs}
                routes = {r[2] for r in recs}
                return _Hit(core, "brand", brand=(core, next(iter(forms)) if len(forms) == 1 else None,
                                                  next(iter(routes)) if len(routes) == 1 else None))
        return None

    def _part(self, folded_part):
        """Resolve one combination part -> (mols | None, reason, extras)."""
        vs = N.variants(folded_part)
        if not vs:
            return (), None, {}       # nothing in this part (e.g. just "tab"): ignore it
        pst = {}
        h = self._exact_variants(vs, pst)
        if h:
            if h.mols and "(" in folded_part and all(self.status.get(m) == "name_only" and not self.has_pairs(m)
                                                     for m in h.mols):
                alt = self._alt_alias(folded_part, vs)      # a name_only label with bracketed INNs: use the INNs
                if alt and any(self.has_pairs(m) for m in alt):
                    return alt, None, {}
            return (h.mols, None, h.extras) if h.mols else (None, _AMBIG, {})
        if pst.get("brand_no_ing"):
            return None, "brand_without_ingredients", {}
        if any(v in self.nondrug for v in vs):
            return None, "non_drug", {}
        bp = self._brand_prefix(vs)
        if bp is not None:
            return bp.mols, None, {}
        alt = self._alt_alias(folded_part, vs)
        if alt:
            return alt, None, {}
        toks = N.stripped(folded_part).split()
        if len(toks) >= 2 and toks[-1] in N.FDC_SUFFIXES:
            base = N.variants(" ".join(toks[:-1]))
            if self._exact_variants(base, {}):
                return None, _AMBIG, {}        # base known, FDC suffix adds unnamed ingredient(s)
            if any(v in self.nondrug for v in base):
                return None, "non_drug", {}
            return None, "no_match", {}
        return None, _AMBIG if pst.get("ambiguous") else "no_match", {}

    @staticmethod
    def _split_parts(nostr):
        """Split on + & , / ; and, but never inside brackets and never at a digit/digit slash (30/70)."""
        masked = nostr
        while True:
            m = _PAREN.sub(lambda x: re.sub(r"[+&,/;]", "\x00", x.group(0)), masked)
            if m == masked:
                break
            masked = m
        return [p.replace("\x00", ",") for p in _SEP.split(masked)]

    def _combination(self, folded):
        nostr = N.strip_text(folded)
        parts = self._split_parts(nostr)
        toks = N.stripped(nostr).split()
        suffix_line = len(toks) >= 2 and toks[-1] in N.FDC_SUFFIXES
        if len([x for x in parts if N.light(x)]) < 2 and not suffix_line:
            return None
        mols, reasons, extras = set(), [], {}
        for part in parts:
            m, why, ex = self._part(part)
            if why:
                reasons.append(why)
            else:
                mols.update(m)
                extras.update(ex)
        if reasons:
            for pick in (_AMBIG, "brand_without_ingredients", "no_match", "non_drug"):
                if pick in reasons:
                    return (None, pick, {})
        return (tuple(sorted(mols)), None, extras) if mols else None

    def _tl_keys(self):
        if self._tl is None:
            keys = set(self.alias) | set(self.brand_idx)
            self._tl = {k for k in keys if " " in k or len(k) >= 4}
            self._max_ngram = min(max([k.count(" ") + 1 for k in self._tl] or [1]), 8)
        return self._tl

    def _token_longest(self, v):
        self._tl_keys()
        toks = v.split()
        n, i, found, ok = len(toks), 0, [], True
        while i < n:
            for L in range(min(self._max_ngram, n - i), 0, -1):
                key = " ".join(toks[i:i + L])
                if key in self._tl:
                    found.append(key)
                    i += L
                    break
            else:
                t = toks[i]
                if not (any(c.isdigit() for c in t) or t in N.NOISE):
                    ok = False
                i += 1
        if not found or not ok:
            return None
        mols = set()
        for key in found:
            a = self.alias.get(key)
            m = a[0] if a is not None else (self._brand_rec(key) or (None,))[0]
            if m is None:
                return (None, _AMBIG)
            mols.update(m)
        return (tuple(sorted(mols)), None)

    _GENERIC_SUFFIX = frozenset({"forte", "plus", "ds", "dt", "xl", "kid", "junior", "mr", "sr"})

    def _fuzzy_ok(self, q, stem_key):
        """Fuzzy matching is for generic names only: a stem counts when one of its keys is an alias or a
        non-drug term.  Brand-only neighbours are never a match (round 4); see _suggest."""
        return any(k in self.alias or k in self.nondrug for k in self._stem_keys[stem_key])

    def _suggest(self, vs):
        """Up to 3 near brand/alias names for an unresolved line.  Display only, never used for checking."""
        self.warm()
        for v in vs:
            q = stem(v) or v
            _, stems = self._fz.nearest(q)
            if stems:
                return sorted({k for s in stems for k in self._stem_keys[s]})[:3]
        return []

    def _fuzzy(self, vs):
        self.warm()
        qs = []
        for v in vs:
            q = stem(v) or v          # the index holds form-stripped stems
            if q not in qs:
                qs.append(q)
        for q in qs:
            _, stems = self._fz.nearest(q, accept=lambda s, q=q: self._fuzzy_ok(q, s))
            if not stems:
                continue
            keys = [k for s in stems for k in self._stem_keys[s]]
            res = set()
            for k in keys:
                if k in self.alias:
                    res.add(self.alias[k][0] if self.alias[k][0] is not None else _AMBIG)
                elif k in self.brand_idx:
                    r = self._brand_rec(k)
                    res.add(r[0] if r and r[0] is not None else _AMBIG)
                else:
                    res.add("non_drug")
            if len(res) == 1:
                r = next(iter(res))
                if r in (_AMBIG, "non_drug"):
                    return (None, r)
                return (r, None)
            return (None, _AMBIG)
        return None

    # ------------------------------------------------------------------ public
    def _skin_mols(self):
        if self._skin is None:
            s = set()
            for t in SKIN_ONLY_TERMS:
                a = self.alias.get(t)
                if a and a[0]:
                    s.update(a[0])
            self._skin = s
        return self._skin

    def resolve(self, text, code=None, form=None, route=None):
        s = text if isinstance(text, str) else ("" if text is None else str(text))
        folded = N.fold(s)
        ftoks = N.light(folded).split()
        st = {}
        mols, tier, reason, brand, item, extras = (), None, None, None, None, {}
        pf = N.parse_form(ftoks)
        if code is not None and str(code).strip():
            item = self.item_code.get(str(code).strip().casefold())
        if item is not None and item.mols:
            mols, tier = item.mols, "formulary_code"
        else:
            vs = N.variants(folded)
            if not vs:
                reason = "empty"
            elif not N.stripped(folded):          # only form / packaging / strength words ("Cream", "Amp", "Tab")
                reason = "non_drug" if any(v in self.nondrug for v in vs) else "empty"
            else:
                h = self._exact_variants(vs, st)
                if h is not None and h.mols is None:
                    reason = _AMBIG
                elif h:
                    mols, tier, brand, extras = h.mols, h.tier, h.brand, h.extras
                    item = h.item or item
                    if "(" in folded and h.tier == "exact_alias" and all(
                            self.status.get(m) == "name_only" and not self.has_pairs(m) for m in mols):
                        alt = self._alt_alias(folded, vs)       # name_only label with bracketed INNs: use the INNs
                        if alt and any(self.has_pairs(m) for m in alt):
                            mols, tier = alt, "token_longest"
                else:
                    item = item or st.get("item")
                    got = (_AMBIG if st.get("ambiguous") else "brand_without_ingredients" if st.get("brand_no_ing")
                           else self._deep(folded, vs, st)) \
                        if N.stripped(folded) else ("non_drug" if any(v in self.nondrug for v in vs) else "empty")
                    if isinstance(got, tuple):
                        mols, brand, extras = got[0]
                        tier = got[1]
                    else:
                        reason = got
        if not mols and item is not None and item.reason == "non_drug" and reason in (None, "no_match", "empty"):
            reason = "non_drug"
        rule_form = None
        if mols:
            skin = self._skin_mols() & set(mols)
            if pf is None and skin and 2 * len(skin) >= len(mols):
                rule_form = "topical"            # NO form word, and the combination is mostly skin-only ingredients
        if form is not None and N.canonical_form(form):
            out_form, form_source = N.canonical_form(form), "request"
        elif item is not None and item.form:
            out_form, form_source = item.form, "formulary_item"
        elif brand is not None and brand[1]:
            out_form, form_source = brand[1], "brand"
        elif rule_form:
            out_form, form_source = rule_form, "ingredient_rule"
        elif pf:
            out_form, form_source = pf, "text"
        else:
            out_form, form_source = None, None
        if route is not None and N.canonical_route(route):
            out_route = N.canonical_route(route)
        elif item is not None and item.route:
            out_route = item.route
        elif brand is not None and brand[2]:
            out_route = brand[2]
        elif form_source == "ingredient_rule":
            out_route = out_form
        else:
            out_route = N.parse_route(ftoks, pf)
        if out_route in ("topical", None) and out_form in ("nasal", "ophthalmic", "otic") and form_source != "request":
            out_route = out_form                 # site words win over the table's generic "topical"
        if out_route is None and out_form in ("topical", "ophthalmic", "otic", "nasal"):
            out_route = out_form if out_form != "topical" else "topical"
        if mols:
            ings = []
            for m in mols:
                e = dict(extras.get(m, ()))
                ing = {"mol_id": m, "name": self.names.get(m, "mol:%d" % m),
                       "match": e.pop("match", tier), "has_pairs": self.has_pairs(m),
                       "mol_status": self.status.get(m, "")}
                ing.update(e)
                ings.append(ing)
            return {"input": text, "status": "resolved", "ingredients": ings,
                    "form": out_form, "route": out_route, "form_source": form_source,
                    "unresolved_reason": None}
        out = {"input": text, "status": "unresolved", "ingredients": [],
               "form": out_form, "route": out_route, "form_source": form_source,
               "unresolved_reason": reason or "no_match"}
        if out["unresolved_reason"] == "no_match":
            vs = N.variants(folded)
            sug = self._suggest(vs) if vs and N.stripped(folded) else []
            if sug:
                out["suggestions"] = sug          # display only: NEVER used to check interactions
        return out

    def _alt_alias(self, folded, vs):
        """Two exact-alias fallbacks that need no table row: (1) the words in brackets are an INN
        ("Insulin Soluble(Human Insulin, Regular Insulin)" -> human insulin); (2) the same words in another
        order ("Isophane Insulin" = "insulin isophane"), only for 2+ words and a unique molecule."""
        found = []
        for inner in re.findall(r"\(([^)]*)\)", folded):
            for piece in re.split(r"[,;/]| and ", inner):
                k = N.stripped(piece)
                h = self.alias.get(k) if k else None
                if h and h[0]:
                    found.extend(m for m in h[0] if m not in found)
        if found:
            return tuple(found)
        if self._word_order is None:
            wo = {}
            for k, h in self.alias.items():
                ws = k.split()
                if len(ws) >= 2 and h[0]:
                    wo.setdefault(" ".join(sorted(ws)), set()).update(h[0])
            self._word_order = wo
        for v in vs:
            ws = v.split()
            if len(ws) >= 2:
                ms = self._word_order.get(" ".join(sorted(ws)))
                if ms and len(ms) == 1:
                    return tuple(ms)
        return None

    def _deep(self, folded, vs, st):
        """Tiers after the exact group.  Returns (((mols, brand_rec|None, extras), tier)) or a reason str."""
        if any(v in self.nondrug for v in vs):
            return "non_drug"
        h = self._brand_prefix(vs)
        if h is not None:
            return ((h.mols, h.brand, {}), "brand")
        comb = self._combination(folded)
        if comb is not None and comb[1] == _AMBIG:
            return _AMBIG                       # FDC suffix: never guess the second ingredient
        if comb is not None and comb[1] is None:
            return ((comb[0], None, comb[2]), "combination")
        tl = self._token_longest(N.stripped(folded))
        if tl is not None:
            return ((tl[0], None, {}), "token_longest") if tl[1] is None else tl[1]
        if comb is None:                        # a failed combination is never rescued by one part's bracket
            alt = self._alt_alias(folded, vs)
            if alt:
                return ((alt, None, {}), "token_longest")
        fz = self._fuzzy(vs)
        if fz is not None:
            return ((fz[0], None, {}), "fuzzy") if fz[1] is None else fz[1]
        if st.get("ambiguous"):
            return _AMBIG
        return comb[1] if comb is not None else "no_match"


def load(table_dir, warm=False):
    """Load a table folder.  Eager: everything except brand_ingredients.csv and the fuzzy /
    brand-prefix / token indexes, which build on first use (or all at once with warm=True)."""
    was = gc.isenabled()
    gc.disable()                      # millions of small objects: no collector passes while loading
    try:
        r = Resolver()
        r._build(table_dir)
        if warm:
            r.warm()
    finally:
        if was:
            gc.enable()
    gc.freeze()                       # long-lived tables stay out of later collections
    return r
