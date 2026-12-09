#!/usr/bin/env python3
"""Build one read-only SQLite data pack (.ddipack-style) from one Data Requisite drop.

    python3 -I build_drpack.py <drop_dir_or_csv ...> <out_dir> [--period YYYYMM]
                               [--table-pack PATH] [--code-dir DIR]

Inputs are CSV files (drug parts, OTC/FMCG, image-url lists). Files are classified by header, so
the same command rebuilds every future drop. Output: <out_dir>/ddi-drdata-<YYYYMM>-<hash8>.ddipack
plus <pack>.sha256 and <pack>.build.json (stats, timings; not part of the content hash).

hash8 = first 8 hex digits of a content sha256 over the canonical rows of every data table (sorted by
key), the source-file digests and the build identity (parser version, table pack, salt word list).
It does not depend on the order of the input files, the row order inside the CSVs, timestamps or SQLite page
layout (source file byte hashes are stored in source_files but are not part of the content hash).

Data Requisite's own words are stored verbatim. No severity or grade is assigned here.
"""
import argparse
import csv
import glob
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
import unicodedata

SCHEMA_VERSION = "ddidrdata-1"
PARSER_VERSION = "1.0"
DEFAULT_CODE = os.path.expanduser("~/v6/v601/merge/out/code")
DEFAULT_TABLE_PACK_GLOB = os.path.expanduser("~/v6/v601/merge/out/assets/ddi-table-*.ddipack")
SEVERITIES = {"life-threatening": "Life-threatening", "severe": "Severe", "moderate": "Moderate", "mild": "Mild"}
PLACEHOLDER = "image_not_available"

# ----------------------------------------------------------------------------- code reuse
_LOADED = {}


def load_code(code_dir=None):
    """Import ddipack.canon (hash functions) and resolver.normalise/core (light(), salt words) from the
    read-only checker code. Falls back to identical local copies when the code is not found."""
    key = code_dir or DEFAULT_CODE
    if key in _LOADED:
        return _LOADED[key]
    mods = {"canon": None, "N": None, "salts": None, "spell": None, "code_dir": None}
    if os.path.isdir(key):
        if key not in sys.path:
            sys.path.insert(0, key)
        try:
            from ddipack import canon
            mods["canon"] = canon
        except Exception:
            pass
        try:
            from resolver import normalise as N
            mods["N"] = N
        except Exception:
            pass
        try:
            from resolver import core
            mods["salts"] = frozenset(core.SALT_WORDS) | frozenset(core._SUB_SALT) | frozenset(core._SUB_HYDRATE)
            mods["spell"] = dict(core._SPELL)
        except Exception:
            pass
        mods["code_dir"] = key
    _LOADED[key] = mods
    return mods


_LOCAL_SALTS = frozenset("""sodium potassium calcium magnesium hydrochloride dihydrochloride hcl hydrobromide mesylate mesilate
 sulfate sulphate phosphate maleate tartrate bitartrate citrate acetate succinate besylate besilate tosylate oxalate fumarate
 nitrate lactate gluconate diethylamine dihydrate trihydrate monohydrate anhydrous hydroxide oxide carbonate bicarbonate
 chloride bromide iodide hydrate hydrated hemihydrate sesquihydrate tetrahydrate pentahydrate heptahydrate dried micronised
 micronized""".split())
_LOCAL_SPELL = {"aluminium": "aluminum", "sulphate": "sulfate", "ferrous": "iron", "ferric": "iron", "tricholine": "choline"}
EXTRA_SPELL = {"sulphite": "sulfite", "sulphide": "sulfide", "sulphur": "sulfur", "sulphonate": "sulfonate"}
HYDRATES = frozenset("hydrate hydrated hemihydrate sesquihydrate monohydrate dihydrate trihydrate tetrahydrate pentahydrate "
                     "heptahydrate anhydrous dried micronised micronized".split())
ION_WORDS = frozenset({"sodium", "potassium", "calcium", "magnesium"})
NOISE_TOKENS = frozenset("ip bp usp ep nf jp elemental natural micronized micronised purified".split())

_NON_ALNUM = re.compile(r"[\W_]+")


def _local_light(s):
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    return _NON_ALNUM.sub(" ", s).strip()


def get_light(code_dir=None):
    N = load_code(code_dir)["N"]
    return N.light if N is not None else _local_light


def sha256_file(path, bufsize=1 << 22):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(bufsize)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


# local copy of ddipack.canon (used only when the checker code cannot be imported)
def _line(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n"


def _table_digest(name, columns, rows):
    h = hashlib.sha256()
    h.update(_line([name, list(columns)]))
    for r in rows:
        h.update(_line(list(r)))
    return h.hexdigest()


def _overall_digest(table_id, digests):
    h = hashlib.sha256()
    h.update(("ddipack-content-1\n" + table_id + "\n").encode("utf-8"))
    for k in sorted(digests):
        h.update(("%s\t%s\n" % (k, digests[k])).encode("utf-8"))
    return h.hexdigest()


def canon_fns(code_dir=None):
    c = load_code(code_dir)["canon"]
    if c is not None:
        return c.table_digest, c.overall_digest
    return _table_digest, _overall_digest


# ----------------------------------------------------------------------------- composition
def _top_level_split(s, sep="+"):
    """Split on `sep` outside parentheses."""
    out, depth, cur = [], 0, []
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return [p.strip() for p in out if p.strip()]


def _final_group(part):
    """(name, inner) when `part` ends in a balanced (...) group, else (part, None)."""
    part = part.strip()
    if not part.endswith(")"):
        return part, None
    depth = 0
    for i in range(len(part) - 1, -1, -1):
        if part[i] == ")":
            depth += 1
        elif part[i] == "(":
            depth -= 1
            if depth == 0:
                return part[:i].strip(), part[i + 1:-1].strip()
    return part, None


_STRENGTH = re.compile(r"^\s*(?P<v>\d+(?:[.,]\d+)*)(?:\s*(?:-|to)\s*\d+(?:[.,]\d+)*)?\s*(?P<u>.*?)\s*$", re.I | re.S)


def parse_strength(s):
    """'5mg' -> (5.0,'mg'); '0.75% w/v' -> (0.75,'% w/v'); '500mg/5ml' -> (500.0,'mg/5ml'); 'NA' -> (None,'')."""
    if s is None:
        return None, ""
    s = s.strip()
    if not s or s.upper() in ("NA", "N/A", "NIL", "-"):
        return None, ""
    m = _STRENGTH.match(s)
    if not m:
        return None, re.sub(r"\s+", " ", s)
    num = m.group("v")
    try:
        val = float(num.replace(",", "")) if re.fullmatch(r"\d{1,3}(?:,\d{2,3})+", num) else float(num.replace(",", "."))
    except ValueError:
        val = None
    return val, re.sub(r"\s+", " ", m.group("u"))


def parse_composition(text):
    """'Aspirin (75mg) + Clopidogrel (75mg)' ->
    [{'position':1,'raw':'Aspirin','strength_raw':'75mg','strength_value':75.0,'strength_unit':'mg'}, ...]"""
    out = []
    for i, part in enumerate(_top_level_split(text or ""), 1):
        name, inner = _final_group(part)
        if inner is not None and not name:      # the whole part was one bracket
            name, inner = inner, None
        val, unit = parse_strength(inner)
        out.append({"position": i, "raw": name, "strength_raw": inner or "", "strength_value": val, "strength_unit": unit})
    return out


# ----------------------------------------------------------------------------- interactions
_SEV = r"(?:Life-threatening|Severe|Moderate|Mild)"
_HA = re.compile(r"^\s*-?\s*(?P<partner>.{1,240}?)\s*\((?P<route>[^()]{0,60})\)\s*:\s*(?P<sev>" + _SEV + r")\s*(?:<p>|$)\s*", re.S | re.I)
_HB = re.compile(r"^\s*(?P<a>[^|:]{1,240}?)\s+&\s+(?P<b>[^|:]{1,240}?)\s*:\s*<p>\s*", re.S)
_TRAIL_P = re.compile(r"(?:\s*<p>\s*)+$")
_ENTRY_SPLIT = re.compile(r"\s\|\s")


def _clean_route(r):
    r = r.strip()
    r = re.sub(r"\s*route\s*$", "", r, flags=re.I).strip()
    return "" if r.lower() in ("none", "na", "n/a", "") else r.lower()


def parse_interactions(text, product_name="", light=_local_light):
    """Split the 'drug-drug Interaction' cell into entries.

    Formats seen in the Oct 2026 drop:
      partner_route_severity   '-Ranolazine (Oral Route): Life-threatening <p> advice <p> | -Next ...'
      brand_pair               'BrandA 5mg Tablet & BrandB Syrup : <p> advice | BrandA & BrandC : <p> advice'
    A fragment that matches neither header and follows an entry is a continuation of that entry's advice (an
    advice text that contains ' | '). A leading fragment that matches nothing is kept as format 'unparsed'.
    Returns (entries, n_unparsed); every entry is a dict with partner_raw, route, severity, advice, entry_format, pair_raw."""
    entries = []
    if not text or not text.strip():
        return entries, 0
    pn = light(product_name or "")
    frags = []
    for frag in _ENTRY_SPLIT.split(text):
        if not frag.strip():
            continue
        head = frag[:600]
        ma = _HA.match(head)
        mb = None if ma else _HB.match(head)
        if ma or mb:
            frags.append([frag, ma, mb])
        elif frags:
            frags[-1][0] += " | " + frag
        else:
            frags.append([frag, None, None])
    n_unparsed = 0
    for frag, ma, mb in frags:
        if ma:
            adv = _TRAIL_P.sub("", frag[ma.end():]).strip()
            entries.append({"partner_raw": ma.group("partner").strip(), "route": _clean_route(ma.group("route")),
                            "severity": SEVERITIES[ma.group("sev").lower()], "advice": adv,
                            "entry_format": "partner_route_severity", "pair_raw": ""})
        elif mb:
            a, b = mb.group("a").strip(), mb.group("b").strip()
            adv = _TRAIL_P.sub("", frag[mb.end():]).strip()
            la, lb = light(a), light(b)
            partner = a if (pn and pn == lb) else b
            entries.append({"partner_raw": partner, "route": "", "severity": "", "advice": adv,
                            "entry_format": "brand_pair", "pair_raw": a + " & " + b})
        else:
            n_unparsed += 1
            entries.append({"partner_raw": "", "route": "", "severity": "", "advice": _TRAIL_P.sub("", frag).strip(),
                            "entry_format": "unparsed", "pair_raw": ""})
    return entries, n_unparsed


# ----------------------------------------------------------------------------- safety / fact box
SAFETY_COLUMNS = (("alcoholInteraction", "alcohol"), ("pregnancyInteraction", "pregnancy"),
                  ("lactationInteraction", "lactation"), ("drivingInteraction", "driving"),
                  ("kidneyInteraction", "kidney"), ("liverInteraction", "liver"))
DOMAIN_MAP = {"alcohol": "alcohol", "pregnancy": "pregnancy", "breast feeding": "lactation", "breastfeeding": "lactation",
              "lactation": "lactation", "driving": "driving", "kidney": "kidney", "liver": "liver"}
_SAFE_HDR = re.compile(r"^\s*-\s*(?P<dom>[A-Za-z][A-Za-z /]{0,40}?)\s*:\s*(?P<cat>[A-Za-z][A-Za-z /]{0,60}?)\s*(?:<p>|<BR>|$)\s*", re.S)
_SAFE_SPLIT = re.compile(r"\s\|\s(?=\s*-\s*[A-Za-z][A-Za-z /]{0,40}?\s*:)")


def parse_safety_advise(text):
    """'- Alcohol : UNSAFE <p> text | - Pregnancy : CAUTION <p> text' -> ([(domain, category, text)], n_unparsed)."""
    out, bad = [], 0
    if not text or not text.strip():
        return out, 0
    for frag in _SAFE_SPLIT.split(text):
        if not frag.strip():
            continue
        m = _SAFE_HDR.match(frag[:300])
        if not m:
            bad += 1
            continue
        dom = m.group("dom").strip().lower()
        txt = _TRAIL_P.sub("", frag[m.end():]).strip()
        out.append((DOMAIN_MAP.get(dom, dom), m.group("cat").strip(), txt))
    return out, bad


def parse_fact_box(text):
    """'Habit Forming :: No|Therapeutic Class :: RESPIRATORY' -> [(key, value)]"""
    out = []
    for part in (text or "").split("|"):
        if "::" in part:
            k, v = part.split("::", 1)
            if k.strip():
                out.append((k.strip(), v.strip()))
        elif part.strip():
            out.append(("unparsed", part.strip()))
    return out


# ----------------------------------------------------------------------------- resolver
class Resolver:
    """Salt-aware ingredient / partner resolver over the table pack's molecules + aliases (+ brands)."""

    def __init__(self, aliases, preferred, brands=None, brand_mols=None, light=_local_light, salts=None, spell=None, N=None,
                 has_pairs=None):
        self.light = light
        self.has_pairs = frozenset(has_pairs or ())   # molecules that carry pair rows in the table pack
        self.N = N
        self.alias = {}          # key -> set(mol_id)
        for k, m in aliases:
            self.alias.setdefault(k, set()).add(int(m))
        self.pref = {}           # key -> set(mol_id) whose preferred name is key
        for m, name in preferred:
            k = light(name)
            self.alias.setdefault(k, set()).add(int(m))
            self.pref.setdefault(k, set()).add(int(m))
        self.salts = frozenset(salts) if salts else _LOCAL_SALTS
        self.salts = self.salts | _LOCAL_SALTS
        sp = dict(_LOCAL_SPELL)
        sp.update(EXTRA_SPELL)
        if spell:
            sp.update(spell)
        self.spell = sp
        self.brands = brands or {}          # brand key -> set(product_id)
        self.brand_mols = brand_mols or {}  # product_id -> frozenset(mol_id)
        self._cache = {}

    @classmethod
    def from_table_pack(cls, path, code_dir=None):
        mods = load_code(code_dir)
        light = get_light(code_dir)
        db = sqlite3.connect("file:%s?mode=ro&immutable=1" % os.path.abspath(path), uri=True)
        try:
            aliases = db.execute("SELECT alias_light, mol_id FROM aliases").fetchall()
            pref = db.execute("SELECT mol_id, preferred_name FROM molecules").fetchall()
            brands, bm = {}, {}
            try:
                for pid, bl in db.execute("SELECT product_id, brand_light FROM brands"):
                    brands.setdefault(bl, set()).add(pid)
                tmp = {}
                for pid, mid in db.execute("SELECT product_id, mol_id FROM brand_ingredients"):
                    tmp.setdefault(pid, set()).add(mid)
                bm = {k: frozenset(v) for k, v in tmp.items()}
            except sqlite3.DatabaseError:
                pass
            meta = dict(db.execute("SELECT key, value FROM pack_meta").fetchall()) if _has_table(db, "pack_meta") else {}
            paired = set()
            if _has_table(db, "pairs"):
                for a, b in db.execute("SELECT mol_a, mol_b FROM pairs"):
                    paired.add(a)
                    paired.add(b)
        finally:
            db.close()
        r = cls(aliases, pref, brands, bm, light=light, salts=mods["salts"], spell=mods["spell"], N=mods["N"], has_pairs=paired)
        r.table_pack_meta = meta
        return r

    # candidates in order of trust
    def _candidates(self, raw):
        light = self.light
        k0 = light(raw)
        seen, cands = set(), []

        def add(k, how):
            if k and k not in seen:
                seen.add(k)
                cands.append((k, how))

        add(k0, "exact")
        toks = k0.split()
        sp = [self.spell.get(t, t) for t in toks]
        add(" ".join(sp), "spelling")
        nn = [t for t in sp if t not in NOISE_TOKENS]
        add(" ".join(nn), "noise")
        base = re.sub(r"\([^()]*\)", " ", raw)
        if base != raw:
            add(" ".join(self.spell.get(t, t) for t in light(base).split() if t not in NOISE_TOKENS), "paren")
            for inner in re.findall(r"\(([^()]*)\)", raw):
                add(" ".join(self.spell.get(t, t) for t in light(inner).split() if t not in NOISE_TOKENS), "paren_inner")
        return cands

    def _lookup(self, key):
        mols = self.alias.get(key)
        if not mols:
            return None, None
        if len(mols) == 1:
            return next(iter(mols)), "ok"
        pm = self.pref.get(key)
        if pm and len(pm) == 1:
            return next(iter(pm)), "ok"
        return None, "ambiguous"

    def _salt_windows(self, toks):
        """Yield remainders after stripping salt tokens from the ends, fewest removed first, right strip first."""
        n = len(toks)
        sw = self.salts
        res = []
        for removed in range(1, n):
            for left in range(0, removed + 1):
                right = removed - left
                i, j = left, n - right
                if i >= j:
                    continue
                if all(t in sw for t in toks[:i]) and all(t in sw for t in toks[j:]):
                    res.append((" ".join(toks[i:j]), toks[:i] + toks[j:]))
        # right-strip-first for equal removal: (left small first means right strip large first)
        return res

    def resolve(self, raw):
        """-> (mol_id | None, method). method in exact, spelling, noise, paren, paren_inner, salt, ambiguous, unresolved, empty."""
        raw = raw or ""
        hit = self._cache.get(raw)
        if hit is not None:
            return hit
        if not self.light(raw):
            res = (None, "empty")
            self._cache[raw] = res
            return res
        amb = False
        res = None
        cands = self._candidates(raw)
        for key, how in cands:
            m, st = self._lookup(key)
            if m is not None:
                res = (m, how)
                break
            amb = amb or st == "ambiguous"
        if res is None:
            for key, how in cands:
                for rem, removed in self._salt_windows(key.split()):
                    if len(rem) < 4 or rem in self.salts:
                        continue
                    if rem in ION_WORDS and not all(t in HYDRATES for t in removed):
                        continue
                    m, st = self._lookup(rem)
                    if m is not None:
                        res = (m, "salt")
                        break
                    amb = amb or st == "ambiguous"
                if res:
                    break
        if res is not None and self.has_pairs and res[0] not in self.has_pairs and res[1] != "salt":
            # the salt form has no pair rows but its parent has (same rule as the checker's resolver): use the parent
            for key, how in cands:
                for rem, removed in self._salt_windows(key.split()):
                    if len(rem) < 4 or rem in self.salts:
                        continue
                    m2, _ = self._lookup(rem)
                    if m2 is not None and m2 != res[0] and m2 in self.has_pairs:
                        res = (m2, "salt_parent")
                        break
                if res[1] == "salt_parent":
                    break
        if res is None:
            res = (None, "ambiguous" if amb else "unresolved")
        self._cache[raw] = res
        return res

    def resolve_brand(self, name):
        """Single-molecule brand name -> (mol_id, 'brand'); combinations / unknown -> (None, why)."""
        N = self.N
        keys = [self.light(name)]
        if N is not None:
            try:
                keys = N.variants(N.fold(name))
            except Exception:
                pass
        for k in keys:
            pids = self.brands.get(k)
            if not pids:
                continue
            sets = {self.brand_mols.get(p, frozenset()) for p in pids}
            if len(sets) == 1:
                s = next(iter(sets))
                if len(s) == 1:
                    return next(iter(s)), "brand"
                return None, "brand_combination"
            return None, "brand_multi"
        return None, "brand_unknown"


def _has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


# ----------------------------------------------------------------------------- input discovery
MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}


def find_csvs(inputs):
    files = []
    for p in inputs:
        p = os.path.expanduser(p)
        if os.path.isdir(p):
            cands = sorted(glob.glob(os.path.join(p, "*.csv")))
            sub = os.path.join(p, "csv")
            if os.path.isdir(sub):
                cands += sorted(glob.glob(os.path.join(sub, "*.csv")))
            files += cands
        elif os.path.isfile(p):
            files.append(p)
        else:
            raise SystemExit("input not found: %s" % p)
    seen, out = set(), []
    for f in files:
        rp = os.path.realpath(f)
        if rp not in seen:
            seen.add(rp)
            out.append(f)
    if not out:
        raise SystemExit("no CSV files found in inputs")
    return out


def infer_period(inputs, files):
    for p in inputs:
        if os.path.isdir(os.path.expanduser(p)):
            pf = os.path.join(os.path.expanduser(p), "PERIOD")
            if os.path.isfile(pf):
                s = re.sub(r"\D", "", open(pf, encoding="utf-8").read())
                if len(s) == 6:
                    return s
    text = " ".join(list(inputs) + files).lower()
    m = re.search(r"(20\d\d)[-_ ]?(0[1-9]|1[0-2])(?!\d)", text)
    if m:
        return m.group(1) + m.group(2)
    m = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[-_ ]+(20\d\d)", text)
    if m:
        return "%s%02d" % (m.group(2), MONTHS[m.group(1)])
    raise SystemExit("cannot infer the drop period; pass --period YYYYMM or put a PERIOD file in the drop directory")


def classify(header):
    h = {c.strip().lower() for c in header}
    if "composition" in h and "product id" in h:
        return "drugs"
    if "key ingredients" in h and "product id" in h:
        return "otc"
    if "product id" in h and "image_urls" in h:
        return "images"
    return None


def read_header(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        return next(csv.reader(f), [])


# ----------------------------------------------------------------------------- schema
SCHEMA = {
    "products": ("product_id TEXT PRIMARY KEY, source_file TEXT NOT NULL, name TEXT NOT NULL, name_norm TEXT NOT NULL, "
                 "marketer TEXT NOT NULL, composition TEXT NOT NULL, medicine_type TEXT NOT NULL, product_form TEXT NOT NULL, "
                 "packaging_detail TEXT NOT NULL, package TEXT NOT NULL, qty TEXT NOT NULL, mrp_text TEXT NOT NULL, mrp REAL, "
                 "prescription_required TEXT NOT NULL, habit_forming TEXT NOT NULL, primary_use TEXT NOT NULL, "
                 "how_to_use TEXT NOT NULL, storage TEXT NOT NULL, country_of_origin TEXT NOT NULL, n_ingredients INTEGER NOT NULL, "
                 "n_interactions INTEGER NOT NULL", "product_id"),
    "product_ingredients": ("product_id TEXT NOT NULL, position INTEGER NOT NULL, raw TEXT NOT NULL, molecule_id INTEGER, "
                            "resolve_method TEXT NOT NULL, strength_raw TEXT NOT NULL, strength_value REAL, strength_unit TEXT NOT NULL, "
                            "PRIMARY KEY (product_id, position)", "product_id, position"),
    "product_classes": ("product_id TEXT NOT NULL, position INTEGER NOT NULL, class_type TEXT NOT NULL, class_name TEXT NOT NULL, "
                        "PRIMARY KEY (product_id, position)", "product_id, position"),
    "product_safety": ("product_id TEXT NOT NULL, position INTEGER NOT NULL, domain TEXT NOT NULL, category TEXT NOT NULL, "
                       "text TEXT NOT NULL, PRIMARY KEY (product_id, position)", "product_id, position"),
    "product_interactions": ("product_id TEXT NOT NULL, entry_ix INTEGER NOT NULL, partner_raw TEXT NOT NULL, partner_molecule_id INTEGER, "
                             "partner_method TEXT NOT NULL, route TEXT NOT NULL, severity TEXT NOT NULL, advice TEXT NOT NULL, "
                             "entry_format TEXT NOT NULL, pair_raw TEXT NOT NULL, PRIMARY KEY (product_id, entry_ix)",
                             "product_id, entry_ix"),
    "otc_products": ("id TEXT PRIMARY KEY, source_file TEXT NOT NULL, name TEXT NOT NULL, name_norm TEXT NOT NULL, "
                     "category_raw TEXT NOT NULL, cat_l1 TEXT NOT NULL, cat_l2 TEXT NOT NULL, cat_l3 TEXT NOT NULL, "
                     "marketer TEXT NOT NULL, product_type TEXT NOT NULL, packaging TEXT NOT NULL, package TEXT NOT NULL, "
                     "qty TEXT NOT NULL, product_form TEXT NOT NULL, price_text TEXT NOT NULL, price REAL, "
                     "key_ingredients_raw TEXT NOT NULL, directions_for_use TEXT NOT NULL, safety_information TEXT NOT NULL, "
                     "country_of_origin TEXT NOT NULL", "id"),
    "otc_ingredients": ("product_id TEXT NOT NULL, position INTEGER NOT NULL, raw TEXT NOT NULL, normalised TEXT NOT NULL, "
                        "PRIMARY KEY (product_id, position)", "product_id, position"),
    "images": ("product_id TEXT PRIMARY KEY, kind TEXT NOT NULL, n_urls INTEGER NOT NULL, urls TEXT NOT NULL", "product_id"),
}
TABLE_ORDER = ["images", "otc_ingredients", "otc_products", "product_classes", "product_ingredients",
               "product_interactions", "product_safety", "products"]
INDEXES = [
    "CREATE INDEX idx_products_name_norm ON products(name_norm)",
    "CREATE INDEX idx_pi_molecule ON product_ingredients(molecule_id)",
    "CREATE INDEX idx_pint_partner_molecule ON product_interactions(partner_molecule_id)",
    "CREATE INDEX idx_pint_partner_raw ON product_interactions(partner_raw)",
    "CREATE INDEX idx_pclass_name ON product_classes(class_type, class_name)",
    "CREATE INDEX idx_psafety_domain ON product_safety(domain, category)",
    "CREATE INDEX idx_otc_name_norm ON otc_products(name_norm)",
    "CREATE INDEX idx_otc_ing_norm ON otc_ingredients(normalised)",
]


def _cols(table):
    body = re.sub(r",\s*PRIMARY KEY \([^)]*\)", "", SCHEMA[table][0])
    return [c.strip().split()[0] for c in body.split(", ")]


def to_float(s):
    s = (s or "").strip().replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


class Inserter:
    def __init__(self, db, table, batch=5000):
        self.db, self.table, self.batch, self.buf = db, table, batch, []
        self.n = len(_cols(table))
        self.sql = "INSERT INTO %s VALUES (%s)" % (table, ",".join("?" * self.n))

    def add(self, row):
        self.buf.append(row)
        if len(self.buf) >= self.batch:
            self.flush()

    def flush(self):
        if self.buf:
            self.db.executemany(self.sql, self.buf)
            self.buf = []


def split_category(cat, name, light):
    parts = [p.strip() for p in (cat or "").split(">") if p.strip()]
    if parts and name and light(parts[-1]) == light(name):
        parts = parts[:-1]
    parts += [""] * 3
    return parts[0], parts[1], parts[2]


_ING_NOISE = re.compile(r"\([^()]*\)")


def split_otc_ingredients(text):
    return [p.strip() for p in (text or "").split("|") if p.strip()]


def otc_norm(raw, light):
    base = _ING_NOISE.sub(" ", raw)
    return light(base) or light(raw)


def hashable_rows(db, table):
    cols = _cols(table)
    order = SCHEMA[table][1]
    cur = db.execute("SELECT %s FROM %s ORDER BY %s" % (", ".join(cols), table, order))
    for r in cur:
        yield [None if v is None else str(v) for v in r]


# ----------------------------------------------------------------------------- build
def build(inputs, out_dir, period=None, table_pack=None, code_dir=None, quiet=False):
    t0 = time.time()
    code_dir = code_dir or DEFAULT_CODE
    mods = load_code(code_dir)
    light = get_light(code_dir)
    table_digest, overall_digest = canon_fns(code_dir)
    inputs = list(inputs)
    files = find_csvs(inputs)
    period = period or infer_period(inputs, files)
    if not re.fullmatch(r"20\d\d(0[1-9]|1[0-2])", period):
        raise SystemExit("period must be YYYYMM, got %r" % period)
    if table_pack is None:
        cands = sorted(glob.glob(DEFAULT_TABLE_PACK_GLOB))
        if not cands:
            raise SystemExit("no table pack found; pass --table-pack")
        table_pack = cands[-1]
    resolver = Resolver.from_table_pack(table_pack, code_dir)
    tp_meta = getattr(resolver, "table_pack_meta", {})
    tp_content = tp_meta.get("content_sha256", sha256_file(table_pack))
    csv.field_size_limit(1 << 30)

    # classify and order inputs deterministically
    plan = []
    for f in files:
        kind = classify(read_header(f))
        plan.append((os.path.basename(f), f, kind))
    plan.sort(key=lambda x: (x[0], x[1]))
    names = [p[0] for p in plan]
    if len(set(names)) != len(names):
        raise SystemExit("duplicate input file names: %s" % names)

    os.makedirs(out_dir, exist_ok=True)
    tmp = os.path.join(out_dir, ".build-%d.tmp" % os.getpid())
    for p in (tmp, tmp + "-journal"):
        if os.path.exists(p):
            os.remove(p)
    db = sqlite3.connect(tmp, isolation_level=None)
    db.execute("PRAGMA page_size=4096")
    db.execute("PRAGMA journal_mode=OFF")
    db.execute("PRAGMA synchronous=OFF")
    db.execute("PRAGMA cache_size=-262144")
    db.execute("PRAGMA temp_store=FILE")
    db.execute("PRAGMA encoding='UTF-8'")
    db.execute("BEGIN")
    for t in TABLE_ORDER:
        db.execute("CREATE TABLE %s (%s)" % (t, SCHEMA[t][0]))
    ins = {t: Inserter(db, t) for t in SCHEMA}

    st = {"files": {}, "drugs": {}, "otc": {}, "images": {}, "interactions": {}, "safety": {}, "ingredients": {}, "partners": {}}
    src_rows = []
    ing_use, par_use = {}, {}
    drug_seen, otc_seen = set(), set()
    ing_methods, par_methods = {}, {}
    unparsed_examples, safety_unparsed_examples = [], []
    fmt_counts = {}
    sev_counts = {}
    route_counts = {}
    ignored = []

    for fname, path, kind in plan:
        size = os.path.getsize(path)
        digest = sha256_file(path)
        nrows = 0
        imported = 0
        if kind is None:
            ignored.append(fname)
            src_rows.append((fname, "ignored", size, digest, 0, 0))
            continue
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            rd = csv.reader(f)
            header = next(rd)
            hi = {c.strip().lower(): i for i, c in enumerate(header)}

            def g(row, name, _hi=hi):
                i = _hi.get(name.lower())
                if i is None or i >= len(row):
                    return ""
                return row[i].strip()

            if kind == "drugs":
                s = st["drugs"]
                for row in rd:
                    nrows += 1
                    pid = g(row, "Product ID")
                    if not pid:
                        if any(c.strip() for c in row):
                            s["no_id_nonblank"] = s.get("no_id_nonblank", 0) + 1
                        else:
                            s["blank_rows"] = s.get("blank_rows", 0) + 1
                        continue
                    if pid in drug_seen:
                        s["duplicate_id"] = s.get("duplicate_id", 0) + 1
                        continue
                    drug_seen.add(pid)
                    name = g(row, "Product Name")
                    comp = g(row, "Composition")
                    ings = parse_composition(comp)
                    for ing in ings:
                        mid, how = resolver.resolve(ing["raw"])
                        ing_use[ing["raw"]] = ing_use.get(ing["raw"], 0) + 1
                        ing_methods[how] = ing_methods.get(how, 0) + 1
                        ins["product_ingredients"].add((pid, ing["position"], ing["raw"], mid, how, ing["strength_raw"],
                                                        ing["strength_value"], ing["strength_unit"]))
                    fb = parse_fact_box(g(row, "Fact_Box"))
                    habit = ""
                    pos = 0
                    for k, v in fb:
                        if k.lower() == "habit forming":
                            habit = v
                        else:
                            pos += 1
                            ins["product_classes"].add((pid, pos, k, v))
                    # safety
                    parsed, bad = parse_safety_advise(g(row, "safety_advise"))
                    if bad:
                        st["safety"]["unparsed_fragments"] = st["safety"].get("unparsed_fragments", 0) + bad
                        if len(safety_unparsed_examples) < 20:
                            safety_unparsed_examples.append((pid, g(row, "safety_advise")[:200]))
                    have = set()
                    pos = 0
                    for dom, cat, txt in parsed:
                        pos += 1
                        have.add(dom)
                        ins["product_safety"].add((pid, pos, dom, cat, txt))
                    for col, dom in SAFETY_COLUMNS:
                        val = g(row, col)
                        if val and dom not in have:
                            pos += 1
                            ins["product_safety"].add((pid, pos, dom, val, ""))
                            st["safety"]["from_column_only"] = st["safety"].get("from_column_only", 0) + 1
                        elif val:
                            for d2, c2, _t in parsed:
                                if d2 == dom and c2 != val:
                                    st["safety"]["column_category_mismatch"] = st["safety"].get("column_category_mismatch", 0) + 1
                                    break
                    # interactions
                    ents, nbad = parse_interactions(g(row, "drug-drug Interaction"), name, light)
                    for ix, e in enumerate(ents, 1):
                        if e["entry_format"] == "partner_route_severity":
                            mid, how = resolver.resolve(e["partner_raw"])
                        elif e["entry_format"] == "brand_pair":
                            mid, how = resolver.resolve_brand(e["partner_raw"])
                        else:
                            mid, how = None, "unparsed"
                        par_use[(e["entry_format"], e["partner_raw"])] = par_use.get((e["entry_format"], e["partner_raw"]), 0) + 1
                        par_methods[(e["entry_format"], how)] = par_methods.get((e["entry_format"], how), 0) + 1
                        fmt_counts[e["entry_format"]] = fmt_counts.get(e["entry_format"], 0) + 1
                        if e["entry_format"] == "partner_route_severity":
                            sev_counts[e["severity"]] = sev_counts.get(e["severity"], 0) + 1
                            route_counts[e["route"]] = route_counts.get(e["route"], 0) + 1
                        if e["entry_format"] == "unparsed" and len(unparsed_examples) < 20:
                            unparsed_examples.append((pid, e["advice"][:300]))
                        ins["product_interactions"].add((pid, ix, e["partner_raw"], mid, how, e["route"], e["severity"],
                                                         e["advice"], e["entry_format"], e["pair_raw"]))
                    mrp = g(row, "MRP")
                    ins["products"].add((pid, fname, name, light(name), g(row, "Marketer"), comp, g(row, "medicine_type"),
                                         g(row, "Product Form"), g(row, "Packaging Detail"), g(row, "Package"), g(row, "Qty"),
                                         mrp, to_float(mrp), g(row, "prescription_required"), habit, g(row, "primary_use"),
                                         g(row, "how_to_use"), g(row, "storage"), g(row, "country_of_origin"), len(ings), len(ents)))
                    imported += 1
            elif kind == "otc":
                s = st["otc"]
                for row in rd:
                    nrows += 1
                    pid = g(row, "Product ID")
                    if not pid:
                        s["no_id"] = s.get("no_id", 0) + 1
                        continue
                    if pid in otc_seen:
                        s["duplicate_id"] = s.get("duplicate_id", 0) + 1
                        continue
                    otc_seen.add(pid)
                    name = g(row, "Product Name")
                    cat = g(row, "Category")
                    l1, l2, l3 = split_category(cat, name, light)
                    ki = g(row, "Key Ingredients")
                    for pos, raw in enumerate(split_otc_ingredients(ki), 1):
                        ins["otc_ingredients"].add((pid, pos, raw, otc_norm(raw, light)))
                    mrp = g(row, "MRP")
                    ins["otc_products"].add((pid, fname, name, light(name), cat, l1, l2, l3, g(row, "Marketing Company"),
                                             g(row, "type"), g(row, "Packaging"), g(row, "Package"), g(row, "Qty"),
                                             g(row, "Product Form"), mrp, to_float(mrp), ki, g(row, "Directions for Use"),
                                             g(row, "Safety Information"), g(row, "country_of_origin")))
                    imported += 1
            else:  # images
                s = st["images"]
                img_seen = st.setdefault("_img_seen", set())
                for row in rd:
                    nrows += 1
                    pid = g(row, "Product ID")
                    if not pid:
                        s["no_id"] = s.get("no_id", 0) + 1
                        continue
                    urls = [u for u in re.split(r"[|\s]+", g(row, "Image_Urls")) if u]
                    real = [u for u in urls if PLACEHOLDER not in u.lower()]
                    if not real:
                        s["placeholder_only"] = s.get("placeholder_only", 0) + 1
                        continue
                    if pid in img_seen:
                        s["duplicate_id"] = s.get("duplicate_id", 0) + 1
                        continue
                    img_seen.add(pid)
                    ins["images"].add((pid, "drugs" if pid.startswith("DRS") else "otc", len(real), " | ".join(real)))
                    imported += 1
        src_rows.append((fname, kind, size, digest, nrows, imported))
        if not quiet:
            print("  read %-28s %-7s rows=%d imported=%d" % (fname, kind, nrows, imported), file=sys.stderr, flush=True)
    st.pop("_img_seen", None)
    for i in ins.values():
        i.flush()
    db.execute("COMMIT")

    # resolution stats
    uniq_ing = {k: resolver.resolve(k) for k in ing_use}
    st["ingredients"] = {
        "rows": sum(ing_use.values()), "unique_names": len(ing_use),
        "unique_resolved": sum(1 for v in uniq_ing.values() if v[0] is not None),
        "rows_resolved": sum(n for k, n in ing_use.items() if uniq_ing[k][0] is not None),
        "by_method_rows": dict(sorted(ing_methods.items())),
        "top_unresolved": sorted(((n, k) for k, n in ing_use.items() if uniq_ing[k][0] is None), reverse=True)[:30],
    }
    pr_total = {}
    for (fmt, raw), n in par_use.items():
        a = pr_total.setdefault(fmt, {"rows": 0, "rows_resolved": 0, "unique": 0, "unique_resolved": 0})
        if fmt == "partner_route_severity":
            r = resolver.resolve(raw)
        elif fmt == "brand_pair":
            r = resolver.resolve_brand(raw)
        else:
            r = (None, "unparsed")
        a["rows"] += n
        a["unique"] += 1
        if r[0] is not None:
            a["rows_resolved"] += n
            a["unique_resolved"] += 1
    st["partners"] = {"by_format": pr_total, "by_format_method_rows": {"%s|%s" % k: v for k, v in sorted(par_methods.items())}}
    pu = {}
    for (fmt, raw), n in par_use.items():
        if fmt == "partner_route_severity" and resolver.resolve(raw)[0] is None:
            pu[raw] = pu.get(raw, 0) + n
    st["partners"]["top_unresolved"] = sorted(((n, k) for k, n in pu.items()), reverse=True)[:30]
    st["interactions"] = {"entries_by_format": fmt_counts, "severity": dict(sorted(sev_counts.items())),
                          "routes": dict(sorted(route_counts.items(), key=lambda x: -x[1])),
                          "unparsed_examples": unparsed_examples,
                          "unparsed": fmt_counts.get("unparsed", 0)}
    st["safety"]["unparsed_examples"] = safety_unparsed_examples
    st["ignored_files"] = ignored

    # indexes, meta, hashes
    t1 = time.time()
    db.execute("BEGIN")
    for sql in INDEXES:
        db.execute(sql)
    db.execute("COMMIT")
    digests, counts = {}, {}
    for t in sorted(SCHEMA):
        digests[t] = table_digest(t, _cols(t), hashable_rows(db, t))
        counts[t] = db.execute("SELECT count(*) FROM %s" % t).fetchone()[0]
    src_canon = sorted([r[0], r[1], r[4], r[5]] for r in src_rows)   # name, kind, rows read / imported (not byte hashes)
    digests["SOURCES.json"] = hashlib.sha256(json.dumps(src_canon, sort_keys=True).encode("utf-8")).hexdigest()
    salts_sig = hashlib.sha256(json.dumps([sorted(resolver.salts), sorted(resolver.spell.items()), sorted(NOISE_TOKENS)]).encode()).hexdigest()
    build_ident = {"schema": SCHEMA_VERSION, "parser_version": PARSER_VERSION, "table_pack_content_sha256": tp_content,
                   "salt_spell_noise_sha256": salts_sig, "period": period}
    digests["BUILD.json"] = hashlib.sha256(json.dumps(build_ident, sort_keys=True).encode("utf-8")).hexdigest()
    table_id = "ddi-drdata-" + period
    content = overall_digest(table_id, digests)
    hash8 = content[:8]

    db.execute("BEGIN")
    db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID")
    meta = {"pack_format": SCHEMA_VERSION, "table_id": table_id, "period": period, "content_sha256": content,
            "parser_version": PARSER_VERSION, "table_pack": os.path.basename(table_pack), "table_pack_content_sha256": tp_content,
            "salt_spell_noise_sha256": salts_sig, "table_digests": json.dumps(digests, sort_keys=True),
            "row_counts": json.dumps(counts, sort_keys=True)}
    db.executemany("INSERT INTO meta VALUES (?,?)", sorted(meta.items()))
    db.execute("CREATE TABLE source_files (file TEXT PRIMARY KEY, kind TEXT NOT NULL, bytes INTEGER NOT NULL, "
               "sha256 TEXT NOT NULL, rows_read INTEGER NOT NULL, rows_imported INTEGER NOT NULL) WITHOUT ROWID")
    db.executemany("INSERT INTO source_files VALUES (?,?,?,?,?,?)", sorted(src_rows))
    db.execute("COMMIT")
    db.execute("ANALYZE")
    db.close()

    final = os.path.join(out_dir, "ddi-drdata-%s-%s.ddipack" % (period, hash8))
    if os.path.exists(final):
        os.chmod(final, 0o644)
    os.replace(tmp, final)
    os.chmod(final, 0o444)
    fsha = sha256_file(final)
    with open(final + ".sha256", "w", encoding="utf-8", newline="\n") as f:
        f.write("file_sha256 %s\ncontent_sha256 %s\n" % (fsha, content))
    t2 = time.time()
    info = {"pack": final, "name": os.path.basename(final), "period": period, "content_sha256": content, "hash8": hash8,
            "file_sha256": fsha, "size_bytes": os.path.getsize(final), "counts": counts, "table_digests": digests,
            "sources": [dict(zip(("file", "kind", "bytes", "sha256", "rows_read", "rows_imported"), r)) for r in sorted(src_rows)],
            "stats": st, "table_pack": table_pack, "table_pack_content_sha256": tp_content,
            "seconds_total": round(t2 - t0, 1), "seconds_index_hash": round(t2 - t1, 1)}
    with open(final + ".build.json", "w", encoding="utf-8") as f:
        json.dump(info, f, indent=1, sort_keys=True, default=str)
    return info


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build a Data Requisite data pack from a drop of CSV files.")
    ap.add_argument("inputs", nargs="+", help="drop directory(ies) or CSV files, then the output directory (last argument)")
    ap.add_argument("--period", help="YYYYMM (default: PERIOD file in the drop dir, or month/year in the names)")
    ap.add_argument("--table-pack", help="DDI table pack used to resolve molecules (default: newest ddi-table-*.ddipack)")
    ap.add_argument("--code-dir", help="checker code directory (default %s)" % DEFAULT_CODE)
    a = ap.parse_args(argv)
    if len(a.inputs) < 2:
        ap.error("need <drop_dir_or_csv_list> and <out_dir>")
    *ins, out = a.inputs
    info = build(ins, out, period=a.period, table_pack=a.table_pack, code_dir=a.code_dir)
    print("built %s\n  content_sha256 %s\n  size %d bytes\n  seconds %.1f" % (info["pack"], info["content_sha256"],
                                                                         info["size_bytes"], info["seconds_total"]))
    print("  rows: " + ", ".join("%s=%d" % kv for kv in sorted(info["counts"].items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
