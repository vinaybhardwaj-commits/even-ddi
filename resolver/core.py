"""Drug-line resolver: reads ONE table folder (DDI-TABLE-SCHEMA-v1) and resolves text to molecules.

Pure stdlib, no network, no model.  Output is deterministic (ingredients sorted by mol_id).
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
ANTACID_TERMS = ("aluminium hydroxide", "aluminum hydroxide", "magnesium hydroxide", "magaldrate", "oxetacaine",
                 "oxethazaine", "simethicone", "sucralfate")
LOCAL_ROUTES = {"topical", "ophthalmic", "otic", "nasal", "vaginal"}
LOCAL_FORMS = {"topical", "ophthalmic", "otic", "nasal", "vaginal", "cream", "ointment", "lotion", "paste", "liniment"}


def _is_local(form, route):
    if route in LOCAL_ROUTES or form in LOCAL_FORMS:
        return True
    return bool(form) and form.split()[0] in ("eye", "ear", "nasal", "vaginal") and len(form.split()) > 1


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
    __slots__ = ("code", "text", "form", "route", "mols", "reason", "generic", "pc")


class _Hit:
    __slots__ = ("mols", "tier", "item", "brand", "extras", "full")

    def __init__(self, mols, tier, item=None, brand=None, extras=None):
        self.mols, self.tier, self.item, self.brand, self.extras = mols, tier, item, brand, extras or {}
        self.full = False


_COMBO_SEP = re.compile(r"\+|&|,|\band\b")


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
        self._antacid = None
        self._istripped = None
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
        self._inn = set()
        for key, r in zip(keys, rows):
            if not key or N.form_only(key):
                continue                  # res11c D1: a form word (cream, gel, tablet ...) is never an alias on its own
            if r[ik].strip() in ("preferred", "rxnorm"):
                self._inn.add(key)        # res11d (142.1): the molecule's own INN / RxNorm name, not an abbreviation / synonym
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
            it.generic = r.get("generic_text", "")
            it.pc = None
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
    def _ingredient_word(self, w):
        a = self.alias.get(w)
        return bool(a and a[0] and any(self.has_pairs(m) for m in a[0]))

    def _salt_words(self):
        """The hand list minus every word that is itself an ingredient of this table (an alias key of a
        molecule: calcium, magnesium, potassium, zinc ...).  Checked against the molecules at load, not by a list."""
        if getattr(self, "_sw", None) is None:
            self._sw = frozenset(w for w in SALT_WORDS if not self._ingredient_word(w))
        return self._sw

    def _salt_parent(self, v):
        """Key without leading/trailing salt words ("cefoperazone sodium" -> "cefoperazone"), else None."""
        toks = v.split()
        sw = self._salt_words()
        i, j = 0, len(toks)
        while i < j and toks[i] in sw:
            i += 1
        while j > i and toks[j - 1] in sw:
            j -= 1
        if (i == 0 and j == len(toks)) or i >= j:
            return None
        parent = " ".join(toks[i:j])
        if N.form_only(parent):
            return None                   # res11c D1: nothing but salt + form words remain: never a molecule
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
        return h                          # a fuzzy neighbour is NEVER a molecule for checking

    def _item_bad(self, it):
        """Why a formulary item's molecule set must not be used as-is, else None:
        'name_only_no_pairs' (C3: every molecule is an unanchored label without pair rows) or
        'partial' (C2: the table itself says some components are unresolved)."""
        if not it.mols:
            return None
        if all(self.status.get(m) == "name_only" and not self.has_pairs(m) for m in it.mols):
            return "name_only_no_pairs"
        if it.reason == "combination_component_unresolved":
            return "partial" if self._item_pc(it)[0] else None
        return None

    def _item_pc(self, it):
        """-> (partial, dropped parts) for an item whose table reason is combination_component_unresolved.
        Parts of the generic text that are only formulation / salt / packaging / supplement words are dropped (listed);
        the item stays partial when any other part does not resolve to molecules of the item's own set."""
        if it.pc is None:
            it.pc = (True, [])                 # re-entrancy guard while the parts resolve
            dropped, partial = [], False
            parts = [x for x in self._split_parts(N.strip_text(N.fold(it.generic))) if N.light(x)]
            if not parts:
                partial = True
            for part in parts:
                ex = None
                if N.droppable(part):
                    h = self._exact_variants(N.variants(part), {})
                    if not h or (h.mols and all(self.status.get(m) == "name_only" and not self.has_pairs(m)
                                                for m in h.mols)):
                        dropped.append(part.strip())
                        continue
                m, why, _ = self._part(part)
                if why or not m or not set(m) <= set(it.mols):
                    partial = True
            it.pc = (partial, dropped)
        return it.pc

    # ------------------------------------------------------------------ sources that disagree
    def _brand_sets(self, key):
        """Distinct non-empty ingredient sets of the brand rows whose key is exactly `key`."""
        if key not in self.brand_idx:
            return []
        rows = self.brand_dup.get(key, (self.brand_idx[key],))
        return sorted({self._brand_mols(j) for j in rows} - {()})

    def _family_sets(self, key):
        """Ingredient sets of the brand rows for an item's own name (exact key, then the variant-word family,
        narrowed by the item's form word)."""
        self.warm()
        self._ensure_vindex()
        toks = key.split()
        rows = list(self.brand_dup.get(key, ())) or ([self.brand_idx[key]] if key in self.brand_idx else [])
        q = self._vtoks(toks)
        if q:
            rows = rows or (self._vidx.get(q, []) + self._vidx_bare.get(tuple(t for t in q if t not in N.RELEASE_MODIFIERS), []))
        sets, _ = self._fam_sets(rows, N.parse_form(list(toks)))
        return sorted(sets)

    def _shadow_union(self, st, mols):
        """A formulary item that matched the line but is not usable on its own (partial
        combination) names molecules the brand set lacks -> the sources disagree: the line checks the UNION of both
        and is flagged (sources_disagree).  -> union tuple, or None when they agree."""
        u = set(mols)
        for _kind, im in st.get("shadow", ()):
            if any(m not in mols for m in im):
                u.update(im)
        return tuple(sorted(u)) if u != set(mols) else None

    def _item_hit(self, it, st, v):
        """Usable formulary item matched by text or code -> _Hit.  when the same table's brand rows for
        that name carry molecules the item lacks, the item's set stays and the brand's extra molecules with pair rows
        are listed unchecked; an item set without any pair rows against a brand set with pair rows is ambiguous."""
        h = self._upgrade(_Hit(it.mols, "formulary_code", item=it), v)
        if h is None or not h.mols:
            return h
        extra = self._item_vs_brand(it)
        if not extra:
            return h
        h.mols = tuple(sorted(set(h.mols) | set(extra)))       # union of item and brand sets, flagged
        h.extras = dict(h.extras, _disagree=True)
        return h

    def _item_vs_brand(self, it):
        """Molecules the same table's brand rows for the item's name carry and the item lacks (None when they agree)."""
        key = N.light(it.text)
        if not key:
            return None
        sets = self._family_sets(key)
        if not sets or it.mols in sets:
            return None                     # no brand rows, or some brand row of that name agrees with the item
        extra = sorted({m for s_ in sets for m in s_ if m not in it.mols})
        if not extra:
            return None
        return tuple(extra)

    def _line_multi(self, folded):
        return len([x for x in self._split_parts(N.strip_text(folded)) if N.light(x)]) >= 2

    def _cover(self, folded, mols):
        """A multi-part line resolved through one source (token_longest) -> (mols plus any molecule a part
        resolves to that the source left out, [parts nothing resolved, each with its reason])."""
        out, unchecked = set(mols), []
        for part in self._split_parts(N.strip_text(folded)):
            if not N.light(part):
                continue
            m, why, ex = self._part(part)
            if why:
                unchecked.append({"text": part.strip(), "reason": why})
            elif m:
                out.update(m)
        return tuple(sorted(out)), unchecked

    def _exact(self, v, st):
        """Exact tiers for one key: formulary text, salt parent, alias, interaction link, brand."""
        items = self.item_text.get(v)
        shared_amb = False
        if items:
            sets = {i.mols for i in items if i.mols}
            line = st.get("line")
            shared = line is not None and v != line and len(self._item_stripped().get(v, ())) > 1
            if shared:                       # a short key shared by different products (PREDMET eye / tab): not an item match
                sets = set()
                shared_amb = True
            if len(sets) == 1:
                it = next(i for i in items if i.mols)
                bad = self._item_bad(it)
                if bad is None:
                    return self._item_hit(it, st, v)
                st.setdefault("shadow", []).append((bad, it.mols))      # not a usable resolution
                if st.get("item") is None:
                    st["item"] = it
            if len(sets) > 1:               # the formulary itself disagrees: terminal, never fall through
                return _Hit(None, "ambiguous")
            elif st.get("item") is None:
                st["item"] = items[0]
        a = self.alias.get(v)
        parent = self._salt_parent(v)
        if parent is not None and v not in self.link and not st.get("multi"):
            # the salt strip is for ONE component; a multi-part line is split first (_combination)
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
                st.setdefault("amb_sets", []).extend(self._brand_sets(v))    # kept for later variants
            else:
                # the same table's formulary item(s) with this brand stem disagree with the brand rows
                # on the ingredient set -> ambiguous, unless the line is that item's exact text / code (handled above).
                isets = self._item_good().get(v, ())
                if isets and any(m != b[0] for m in isets):
                    # brand rows vs the formulary item disagree -> check the union, flag the line
                    return _Hit(tuple(sorted(set(b[0]).union(*isets))), "brand", brand=b, extras={"_disagree": True})
                un = self._shadow_union(st, b[0])
                if un:
                    return _Hit(un, "brand", brand=b, extras={"_disagree": True})
                return _Hit(b[0], "brand", brand=b)
        if shared_amb:
            return _Hit(None, "ambiguous")
        return None

    def _named_missing(self, folded, mols):
        """res11c D2: molecules the line text names exactly (word-bounded, one molecule, with pair rows, not a form word)
        that the chosen brand's ingredient set lacks.  The line and the brand disagree: the caller adds them and flags."""
        toks = N.light(N.strip_text(folded)).split()
        out = set()
        n = len(toks)
        for i in range(n):
            for j in range(min(n, i + 4), i, -1):
                key = " ".join(toks[i:j])
                if N.form_only(key):
                    continue
                a = self.alias.get(key)
                if a and a[0] is not None and len(a[0]) == 1 and a[0][0] not in mols and self.has_pairs(a[0][0]):
                    out.add(a[0][0])
        return out

    def _exact_variants(self, vs, st):
        line = st.get("line")
        whole = line if line is not None else vs[0]
        wholes = {whole, vs[0]} | ({vs[1]} if len(vs) > 1 and vs[1].replace(" ", "") == vs[0].replace(" ", "") else set())
        for v in vs:
            h = self._exact(v, st)
            if h:
                h.full = (v == line)          # the matched key IS the whole line: only then may it supply a form
                if h.mols and h.tier in ("exact_alias", "interaction_link", "formulary_code", "brand") and (
                        v not in wholes or (h.tier == "exact_alias" and v not in self._inn)):
                    # res11d (A/B/C): a stripped variant must not silently become another molecule / product
                    cf = self._stripped_conflict(whole, v, h, st.get("strip"), v not in wholes)
                    if cf:
                        st.setdefault("candidates", []).extend(cf)
                        return _Hit(None, "ambiguous")
                if h.mols and st.get("ambiguous") and h.tier != "ambiguous":
                    # a longer variant of the line was ambiguous (brand rows / alias disagree) and a shorter
                    # variant now resolves: the sources disagree, so the line is ambiguous, never the shorter key's set
                    prior = [s_ for s_ in st.get("amb_sets", ()) if s_ != h.mols]
                    st.setdefault("candidates", []).extend([tuple(h.mols)] + prior[:5])
                    return _Hit(None, "ambiguous")
                return h
        return None

    # ------------------------------------------------------------------ brand families (C2)
    _NUMTOK = re.compile(r"^\d+(?:mg|mcg|g|ml|iu|u|l|kg|gm|gms|meq|mmol)?$|^(?:mg|mcg|g|ml|iu|u|l|kg|gm|gms|meq|mmol)$")
    _DROP = frozenset(N.FORM_TOKENS) | frozenset(N.ROUTE_TOKENS) | frozenset(N.FREQ_TOKENS) | N._EYE | N._EAR

    def _vtoks(self, toks):
        """Brand-family key tokens: strengths, numbers, form / route / frequency words dropped; variant words
        (mr, cv, ct, h, s, d, p, plus, forte, gold, spas, ...) KEPT."""
        out = []
        for i, t in enumerate(toks):
            if t in self._DROP or t.isdigit():
                continue
            if self._NUMTOK.match(t):
                if t in ("g", "l", "u") and not (i and any(c.isdigit() for c in toks[i - 1])):
                    pass                    # res11d (C): a bare 'G' / 'L' / 'U' is a variant word of the name, not a unit
                else:
                    continue
            out.append(t)
        return tuple(out)

    def _ensure_vindex(self):
        if getattr(self, "_vidx", None) is not None:
            return
        self._ing_loaded or self._load_ingredients()
        full, bare = {}, {}
        mods = N.RELEASE_MODIFIERS
        for i, k in enumerate(self._bkey):
            q = self._vtoks(k.split())
            if not q:
                continue
            full.setdefault(q, []).append(i)
            qb = tuple(t for t in q if t not in mods)
            if qb and qb != q:
                bare.setdefault(qb, []).append(i)
        self._vidx, self._vidx_bare = full, bare

    _NUM = re.compile(r"\d+(?:\.\d+)?")

    def _fam_sets(self, rows, pf=None, nums=None):
        """rows -> (list of distinct non-empty ingredient sets, rows used).  A form word in the line narrows the
        rows when at least one row has that form; so do the line's numbers (res11d: 'Larinate 200 Kit' picks the
        200 sibling) when at least one row's name carries all of them."""
        if nums:
            keep = [j for j in rows if nums <= set(self._NUM.findall(self._bkey[j]))]
            if keep:
                rows = keep
        if pf:
            keep = [j for j in rows if N.canonical_form(self._bform[j].partition(",")[0]) == pf]
            if keep:
                rows = keep
        sets = {}
        for j in rows:
            m = self._brand_mols(j)
            if m:
                sets.setdefault(m, j)
        return sets, rows

    def _fam_hit(self, rows, st, pf=None, key=None, nums=None, guard=False):
        rows0 = rows
        sets, rows = self._fam_sets(rows, pf, nums)
        if not sets:
            return None
        if guard and len(sets) == 1:       # r11d guard: a family that holds siblings with different ingredient sets is never narrowed to one
            full = {self._brand_mols(j) for j in rows0}          # an ingredient-less sibling row counts as a different set
            if len(full) > 1:
                st.setdefault("candidates", []).extend(sorted(m for m in full if m)[:6])
                return _Hit(None, "ambiguous")
        if len(sets) == 1:
            core = next(iter(sets))
            isets = self._item_good().get(key, ()) if key else ()
            if isets and any(m != core for m in isets):       # union of both, flagged
                return _Hit(tuple(sorted(set(core).union(*isets))), "brand",
                            brand=(core, None, None), extras={"_disagree": True})
            fr = [self._bform[j].partition(",") for j in rows]
            forms = {N.canonical_form(x[0]) for x in fr}
            routes = {N.canonical_route(x[2]) for x in fr}
            return _Hit(core, "brand", brand=(core, next(iter(forms)) if len(forms) == 1 else None,
                                              next(iter(routes)) if len(routes) == 1 else None))
        st.setdefault("candidates", []).extend(sorted(sets)[:6])
        return _Hit(None, "ambiguous")

    def _form_picks_base(self, toks, base, pf):
        """res11d (C): the line names a form ('Amlozaar TAB') and a row of the exact stem has that form: the line is that
        row's own name, so longer siblings ('Amlozaar-H') are no candidates.  A bare stem ('Dristan') picks nothing."""
        if not pf or not any(t in N.FORM_TOKENS for t in toks) or " ".join(toks) not in self.item_text:
            return False            # only a line that IS a formulary item's text ("AMLOZAAR TAB"); "Tab Cefisun" is a bare stem
        return any(N.canonical_form(self._bform[j].partition(",")[0]) == pf for j in base)

    def _siblings(self, qb, have):
        """res11d (C): brand rows whose name starts with the stem's words and then carries MORE variant words
        ('dristan' -> 'dristan expectorant'); rows already in `have` are skipped.  -> (rows, overflow)."""
        sb = self._sorted_brand
        key = " ".join(qb)
        lo = bisect_left(sb, key)
        out, seen = [], set(have)
        n = len(qb)
        while lo < len(sb):
            k = sb[lo]
            if k == key or k.startswith(key + " "):
                q2 = self._vtoks(k.split())
                if len(q2) > n and q2[:n] == qb:
                    for j in [self._brand_idx[k]] + list(self.brand_dup.get(k, ())[1:]):
                        if j not in seen:
                            seen.add(j)
                            out.append(j)
                    if len(out) > _PREFIX_CAP:
                        return out, True
            elif not k.startswith(key):
                break
            lo += 1
        return out, False

    def _line_nums(self, toks):
        return set(self._NUM.findall(" ".join(toks)))

    def _stripped_conflict(self, whole, v, h, strip=None, stripped=True):
        """res11d (A/B/C): the matched key `v` is a STRIPPED variant of the line (strength / form / release words
        removed).  The line's own words, variant words kept, may name a brand family whose ingredient sets do not
        agree with the hit.  -> the candidate sets (list of tuples) when they conflict, else None.
        alias hit: a family set that lacks the alias molecule(s) conflicts; item / brand hit: a set that is not
        inside the hit's set conflicts."""
        self.warm()
        self._ensure_vindex()
        toks = whole.split()
        q = self._vtoks(strip.split() if strip else toks)       # strengths ("0.03% w/v") out, variant words kept
        qb = tuple(t for t in q if t not in N.RELEASE_MODIFIERS)
        if not qb or " ".join(qb) in self.nondrug:
            return None
        if q != qb:
            rows = list(self._vidx.get(q) or (self._vidx.get(qb, []) + self._vidx_bare.get(qb, [])))
        else:
            rows = self._vidx.get(q, []) + self._vidx_bare.get(q, [])
        alias_hit = h.tier in ("exact_alias", "interaction_link")
        short_abbr = alias_hit and len(v.replace(" ", "")) <= 4 and v not in self._inn
        if short_abbr and stripped:
            # an abbreviation of <= 4 letters never resolves from a line that also carries a form word,
            # a strength or a brand position: could-not-check, the family sets listed as candidates
            cand = [tuple(sorted(h.mols))]
            if q:
                fr = list(self._vidx.get(q, [])) + list(self._vidx_bare.get(qb, []))
                sets0, _ = self._fam_sets(fr)
                cand += sorted(sets0)[:5]
            return cand
        if alias_hit and len(v.replace(" ", "")) <= 4 and q == qb:
            sib, over = self._siblings(qb, rows)
            if over:
                return [tuple(h.mols)]
            rows = rows + sib
        pf = N.parse_form([t for t in toks if t not in N.RELEASE_MODIFIERS])
        if alias_hit and v in self._inn and pf and any(t in N.FORM_TOKENS for t in toks) and not any(
                N.canonical_form(self._bform[j].partition(",")[0]) == pf for j in rows):
            return None          # the line names a form no brand of that name has: it is the plain molecule name + a form
        sets, _ = self._fam_sets(rows, pf, self._line_nums(toks)) if rows else ([], rows)
        if alias_hit and v not in self._inn:
            sets = list(sets) + [m for m in self._item_good().get(v, ())]       # a formulary stem with other ingredients
        H = set(h.mols)
        bad = [s_ for s_ in sets if ((not H <= set(s_)) if alias_hit else (not set(s_) <= H))]
        if not bad:
            return None
        return [tuple(sorted(H))] + sorted(bad)[:5]

    def _brand_prefix(self, vs, st=None, line_toks=None):
        st = st if st is not None else {}
        h = self._brand_prefix0(vs, st, line_toks)
        if h is not None and h.mols and h.tier == "brand":
            un = self._shadow_union(st, h.mols)
            if un:
                h.mols = un
                h.extras = dict(h.extras, _disagree=True)
        return h

    def _brand_prefix0(self, vs, st=None, line_toks=None):
        """Brand family.  The line's variant words (MR, CV, CT, H, S, D, P, PLUS, FORTE, GOLD, SPAS ...) are KEPT:
        rows with that exact variant key are used; when the family's rows disagree on the ingredient set the line is
        ambiguous (candidates recorded in st), never collapsed to a common subset (C2)."""
        self.warm()
        self._ensure_vindex()
        st = st if st is not None else {}
        toks = line_toks if line_toks is not None else vs[0].split()
        pf = N.parse_form(list(toks))
        pfx = N.parse_form([t for t in toks if t not in N.RELEASE_MODIFIERS])   # res11d: MR / XL alone imply no form for narrowing
        q = self._vtoks(toks)
        qb = tuple(t for t in q if t not in N.RELEASE_MODIFIERS)
        if not qb or len(" ".join(qb)) < 4 or " ".join(qb) in self.nondrug:
            return None
        nums = self._line_nums(toks)
        if q != qb:                                 # the line carries a release/variant word (MR, XR ...)
            rows = self._vidx.get(q)
            if rows:
                return self._fam_hit(rows, st, pfx, " ".join(q), nums)      # rows with exactly that variant
            base = self._vidx.get(qb, []) + self._vidx_bare.get(qb, [])
            if base:                                    # the word is on no row: it was dropped, so the family must agree
                fpb = self._form_picks_base(toks, base, pfx)
                sib, over = ([], False) if fpb else self._siblings(qb, base)
                if over:
                    return _Hit(None, "ambiguous")
                return self._fam_hit(base + sib, st, pfx, " ".join(qb), nums, not fpb)
        else:
            base = self._vidx.get(q, []) + self._vidx_bare.get(q, [])
            if base:
                fpb = self._form_picks_base(toks, base, pfx)
                sib, over = ([], False) if fpb else self._siblings(q, base)   # res11d (C)
                if over:
                    return _Hit(None, "ambiguous")
                return self._fam_hit(base + sib, st, pfx, " ".join(q), nums, not fpb)
        # whole-word prefix family: the line is the start of longer brand keys (all sets must agree)
        sb = self._sorted_brand
        key = " ".join(qb)
        lo = bisect_left(sb, key)
        fam = []
        while lo < len(sb) and len(fam) <= _PREFIX_CAP:
            k = sb[lo]
            if k == key or k.startswith(key + " "):
                fam.append(self._brand_idx[k])
                fam.extend(self.brand_dup.get(k, ())[1:])
            elif not k.startswith(key):
                break
            lo += 1
        if not fam or len(fam) > _PREFIX_CAP:
            return None
        return self._fam_hit(fam, st, pfx, key, nums, True)

    def _part(self, folded_part):
        """Resolve one combination part -> (mols | None, reason, extras)."""
        vs = N.variants(folded_part)
        if not vs:
            return (), None, {}       # nothing in this part (e.g. just "tab"): ignore it
        pst = {"strip": N.light(N.strip_text(folded_part))}
        h = self._exact_variants(vs, pst)
        if N.droppable(folded_part) and (not h or (h.mols and all(
                self.status.get(m) == "name_only" and not self.has_pairs(m) for m in h.mols))):
            return (), None, {"_dropped": [folded_part.strip()]}       # not a checkable component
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
        bp = self._brand_prefix(vs, pst)
        if bp is not None and bp.mols:
            return bp.mols, None, bp.extras
        alt = self._alt_alias(folded_part, vs)
        if alt:
            return alt, None, {}
        if bp is not None or pst.get("shadow"):
            return None, (_AMBIG if (bp is not None or any(k == "partial" for k, _ in pst["shadow"]))
                          else "name_only_no_pairs"), {}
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
        mols, reasons, extras, dropped, unch, dis = set(), [], {}, [], [], False
        for part in parts:
            m, why, ex = self._part(part)
            if why:
                reasons.append(why)
            else:
                mols.update(m)
                dropped.extend(ex.get("_dropped", ()))
                unch.extend(ex.get("_unchecked", ()))
                dis = dis or bool(ex.get("_disagree"))
                extras.update({k: v for k, v in ex.items() if k not in ("_dropped", "_unchecked", "_disagree")})
        if reasons:
            for pick in (_AMBIG, "brand_without_ingredients", "no_match", "non_drug"):
                if pick in reasons:
                    return (None, pick, {})
        if mols and dropped:
            extras["_dropped"] = dropped
        if mols and unch:
            extras["_unchecked"] = unch
        if mols and dis:
            extras["_disagree"] = True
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
                if not ((any(c.isdigit() for c in t) and not re.search(r"[a-z]{3,}\d|\d[a-z]{4,}", t)) or t in N.NOISE):
                    ok = False      # res11d (H3): a name-like token with digits ('vitipnb12') is no strength: not droppable
                i += 1
        if not found or not ok:
            return None
        if "insulin" in found and len(found) > 1:      # the bare word next to a named insulin adds nothing
            def _is_ins(k):
                a = self.alias.get(k)
                m = a[0] if a is not None else (self._brand_rec(k) or (None,))[0]
                return bool(m) and all("insulin" in self.names.get(x, "").lower() for x in m)
            if any(k != "insulin" and _is_ins(k) for k in found):
                found = [k for k in found if k != "insulin"]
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
        non-drug term.  Brand-only neighbours are never a match; see _suggest."""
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
                return (r, None)           # callers use only the reason: no molecule from fuzzy
            return (None, _AMBIG)
        return None

    # ------------------------------------------------------------------ public
    def _antacid_mols(self):
        if self._antacid is None:
            s = set()
            for t in ANTACID_TERMS:
                a = self.alias.get(t)
                if a and a[0]:
                    s.update(a[0])
            self._antacid = s
        return self._antacid

    def _item_stripped(self):
        """stripped(item text) -> set of molecule tuples, to catch a short key shared by different products."""
        if self._istripped is None:
            d = {}
            for items in self.item_text.values():
                for it in items:
                    k = N.stripped(N.fold(it.text))
                    if k and it.mols:
                        d.setdefault(k, set()).add(it.mols)
            self._istripped = d
        return self._istripped

    def _item_good(self):
        """stripped(item text) -> molecule tuples of the items whose set is usable (not a shadow label / partial)."""
        if getattr(self, "_igood", None) is None:
            d = {}
            for items in self.item_text.values():
                for it in items:
                    k = N.stripped(N.fold(it.text))
                    if k and it.mols and self._item_bad(it) is None:
                        d.setdefault(k, set()).add(it.mols)
            self._igood = d
        return self._igood

    _GLUED = re.compile(r"([a-z]{3,})(\d+(?:[.,]\d+)?(?:mg|mcg|gm|g|ml|iu|u|l|kg|%)?)(?![a-z0-9])")

    def _vocab(self):
        if getattr(self, "_voc", None) is None:
            v = set()
            for k in self.alias:
                v.update(k.split())
            self._voc = v
        return self._voc

    def _unglue(self, folded):
        """res11d (H1): a number glued to a name ('Sodium Bicarbonate500mg', 'Zinc Sulphate650') is split off BEFORE any
        salt handling, when the part before it is a word of some molecule name and the whole token is not a name itself."""
        if not re.search(r"[a-z]\d", folded):
            return folded
        voc = self._vocab()

        def fix(m):
            w, n = m.group(1), m.group(2)
            if (w + n) in voc or (w + n) in self.alias or w not in voc:
                return m.group(0)
            return w + " " + n
        return self._GLUED.sub(fix, folded)

    def resolve(self, text, code=None, form=None, route=None):
        s = text if isinstance(text, str) else ("" if text is None else str(text))
        folded = self._unglue(N.fold(s))
        ftoks = N.light(folded).split()
        st = {"line": N.light(folded), "multi": self._line_multi(folded), "strip": N.light(N.strip_text(folded))}
        mols, tier, reason, brand, item, extras = (), None, None, None, None, {}
        full = False
        pf = N.parse_form(ftoks)
        lw_state, lw_phrase = N.line_word_form(ftoks)
        if code is not None and str(code).strip():
            item = self.item_code.get(str(code).strip().casefold())
        cbad = self._item_bad(item) if item is not None else None
        if item is not None and item.mols and cbad is None:
            mols, tier = item.mols, "formulary_code"
            full = True
            conflict = self._item_vs_brand(item)          # union with the brand rows' molecules
            if conflict:
                mols = tuple(sorted(set(mols) | set(conflict)))
                extras = {"_disagree": True}
        elif cbad is not None and not (text or "").strip():
            # a code whose molecule set is a typo label (C3) or a partial combination (C2) is not a resolution
            reason = _AMBIG if cbad == "partial" else "name_only_no_pairs"
            if cbad == "partial":
                st["candidates"] = [item.mols]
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
                    full = h.full
                    if tier == "brand":
                        named = self._named_missing(folded, mols)       # res11c D2
                        if named:
                            mols = tuple(sorted(set(mols) | set(named)))
                            extras = dict(extras, _disagree=True)
                    if h.tier == "exact_alias" and all(self.status.get(m) == "name_only" and not self.has_pairs(m)
                                                       for m in mols) and _COMBO_SEP.search(folded):
                        # a name_only label with no pair rows reached by combination text must not hide
                        # anchored molecules: use the split parts when ALL resolve to anchored molecules, else not checked
                        sp = self._combination(folded)
                        if sp and sp[1] is None and sp[0] and all(
                                self.status.get(m) != "name_only" or self.has_pairs(m) for m in sp[0]):
                            mols, tier, extras, full = sp[0], "token_longest", sp[2], False
                        else:
                            mols, tier, reason, extras = (), None, "name_only_no_pairs", {}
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
        # form/route come ONLY from (i) a formulary item matched by code or by its exact full
        # text, (ii) the request's own fields, (iii) words in the line.  Brand rows and stripped-variant matches
        # identify ingredients only.
        by_code = code is not None and bool(str(code).strip()) and item is not None and bool(item.mols)
        item_src = "formulary_code" if by_code else ("formulary_exact" if (full and item is not None) else None)
        i_form = item.form if item_src else None
        i_route = item.route if item_src else None
        if form is not None and N.canonical_form(form):
            out_form, form_source = N.canonical_form(form), "request"
        elif i_form:
            out_form, form_source = i_form, item_src
        elif lw_state == "ok":
            out_form, form_source = lw_phrase, "line_word"      # the exact matched list phrase
        elif lw_state == "ambiguous":
            out_form, form_source = None, "none"                 # F3: two phrases / a second form or route word
        elif pf:
            out_form, form_source = pf, "line_word"
        else:
            out_form, form_source = None, "none"
        if mols and out_form == "gel" and form_source == "line_word" and self._antacid_mols() & set(mols):
            out_form = "oral gel"                # antacid gels (aluminium/magnesium hydroxide ...) are swallowed
        junk_route = route is not None and bool(str(route).strip()) and not N.canonical_route(route) \
            and not N.light(str(route)) and str(route).strip().lower() not in N.UNKNOWN_ROUTES
        if route is not None and N.canonical_route(route):
            out_route = N.canonical_route(route)
        elif junk_route:
            out_route = str(route).strip()      # E1: '?' and other junk is passed on as given, never replaced by a local guess
        elif i_route:
            out_route = i_route
        elif lw_state == "ambiguous":
            out_route = None             # an ambiguous line yields no route from its own words either
        else:
            out_route = N.parse_route(ftoks, out_form if (form_source == "line_word" and lw_state != "ok") else pf)
        if form_source == "none":
            if route is not None and (N.canonical_route(route) or junk_route):
                form_source = "request"
            elif i_route:
                form_source = item_src
        if junk_route and form_source in ("line_word", "none"):
            form_source = "request"                # the client spoke: a junk route gives the engine no known local kind
            out_form = out_form if form_source == "request" and form is not None else None
        if out_route in ("topical", None) and out_form in ("nasal", "ophthalmic", "otic") and form_source != "request":
            out_route = out_form                 # site words win over the table's generic "topical"
        if out_route is None and out_form in ("topical", "ophthalmic", "otic", "nasal"):
            out_route = out_form if out_form != "topical" else "topical"
        if form_source == "none":
            out_route = None                 # no known form -> no route derived from the line's own words
        unchecked = []
        extras = dict(extras or {})
        disagree = bool(extras.pop("_disagree", False))
        unchecked.extend({"text": t, "reason": "not_checkable_component"} for t in extras.pop("_dropped", ()))
        unchecked.extend(u for u in extras.pop("_unchecked", ()) if not any(x["text"] == u["text"] for x in unchecked))
        if mols and item is not None and tier == "formulary_code" and item.reason == "combination_component_unresolved":
            unchecked.extend({"text": t, "reason": "not_checkable_component"} for t in self._item_pc(item)[1]
                             if not any(u["text"] == t for u in unchecked))
        if mols:
            # a label with no pair rows is never a result; a partial result keeps its checkable
            # molecules and lists each label as a could-not-check part, with its reason, in the same line
            lab = [m for m in mols if self.status.get(m) == "name_only" and not self.has_pairs(m)]
            if lab and len(lab) == len(mols):
                mols, extras = (), {}
                reason = "non_drug" if ((item is not None and item.reason == "non_drug")
                                        or any(v in self.nondrug for v in N.variants(folded))) else "name_only_no_pairs"
            elif lab:
                unchecked.extend({"text": self.names.get(m, "mol:%d" % m), "reason": "name_only_no_pairs"} for m in lab)
                mols = tuple(m for m in mols if m not in lab)
        if mols:
            ings = []
            for m in mols:
                e = dict(extras.get(m, ()))
                ing = {"mol_id": m, "name": self.names.get(m, "mol:%d" % m),
                       "match": e.pop("match", tier), "has_pairs": self.has_pairs(m),
                       "mol_status": self.status.get(m, "")}
                ing.update(e)
                ings.append(ing)
            res = {"input": text, "status": "resolved", "ingredients": ings,
                   "form": out_form, "route": out_route, "form_source": form_source,
                   "unresolved_reason": None}
            if unchecked:
                res["unchecked_parts"] = unchecked
            if disagree:
                res["sources_disagree"] = True
            return res
        out = {"input": text, "status": "unresolved", "ingredients": [],
               "form": out_form, "route": out_route, "form_source": form_source,
               "unresolved_reason": reason or "no_match"}
        if st.get("candidates") and out["unresolved_reason"] == _AMBIG:
            seen = []
            for c in st["candidates"]:
                if c not in seen:
                    seen.append(c)
            out["candidates"] = [[self.names.get(m, "mol:%d" % m) for m in c] for c in seen[:6]]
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
        h = self._brand_prefix(vs, st)
        if h is not None and h.mols:
            return ((h.mols, h.brand, h.extras), "brand")
        fam_amb = h is not None                 # the brand family disagrees: only an explicit generic parse may still win
        comb = self._combination(folded)
        if comb is not None and comb[1] == _AMBIG:
            return _AMBIG                       # FDC suffix: never guess the second ingredient
        if comb is not None and comb[1] is None:
            return ((comb[0], None, comb[2]), "combination")
        tl = self._token_longest(N.stripped(folded))
        if tl is not None:
            if tl[1] is not None:
                return tl[1]
            if st.get("multi"):                  # parts token_longest did not use are never dropped silently
                cm, unch = self._cover(folded, tl[0])
                return ((cm, None, {"_unchecked": unch} if unch else {}), "token_longest")
            return ((tl[0], None, {}), "token_longest")
        if comb is None:                        # a failed combination is never rescued by one part's bracket
            alt = self._alt_alias(folded, vs)
            if alt:
                return ((alt, None, {}), "token_longest")
        if fam_amb or st.get("ambiguous"):
            return _AMBIG
        fz = self._fuzzy(vs)                    # a fuzzy neighbour is a suggestion, never a molecule
        if fz is not None and fz[1] is not None:
            return fz[1]
        sh = st.get("shadow")
        if sh:
            return _AMBIG if any(k == "partial" for k, _ in sh) else "name_only_no_pairs"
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
