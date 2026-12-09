#!/usr/bin/env python3
"""build_constituents.py: DR product -> constituents map (V7 integ).

Usage: python3 -I build_constituents.py OUT.sqlite [--dr PACK] [--table PACK] [--v5 PACK] [--ayush DIR] [--ayush2 DIR]

Deterministic: same inputs -> same content hash (rows are written in sorted order; the hash is over the rows, not the file).
Every DR product (394,714 drug + 342,466 OTC) gets its constituents, each with
  kind (molecule | v5_substance | v5_remedy | homeopathic | excipient | food | fragrance | unknown),
  target_id (table mol_id, V5 substance key or V5 remedy key), amount, potency + scale, match_method
  (exact | synonym | formulation | homeo), confidence (copied from the source map) and the raw DR text.
Inputs for OTC text: ayush round 1 (synonyms.csv, tokens.csv, homeo_parsed.csv); ayush round 2 (formulations.csv, synonyms_v2.csv,
homeo_map.csv) only when ~/v7/ayush2/out/.done exists. Nothing is graded and nothing is guessed: an ingredient that maps to nothing
is kind unknown and keeps its raw text.
"""
import argparse, csv, glob, hashlib, html, json, os, re, sqlite3, sys
sys.dont_write_bytecode = True
csv.field_size_limit(10 ** 9)
H = os.path.expanduser("~")

# ---------------------------------------------------------------- tokenizer (same rules as ~/v7/ayush/tokens.py, so tokens.csv keys match)
UNIT = r'(?:mg|mcg|µg|μg|ug|gm|gms|g|kg|ml|l|iu|%|cfu|billion|million|kcal|cal|ppm|x|ch|c|d|cc)'
DOSE = re.compile(r'(?<![a-z])\d+(?:[.,]\d+)?\s*(?:-\s*\d+(?:[.,]\d+)?\s*)?' + UNIT + r'\b')
AMT = re.compile(r'(?<![a-z0-9.])(\d+(?:\.\d+)?)\s*(mg|mcg|µg|μg|ug|gm|gms|g|iu|ml|%)\b', re.I)
STOP = {'and', 'rsquo', 'ndash', 'lsquo', 'ldquo', 'rdquo', 'amp', 'nbsp', 'mdash', 'quot', 'etc', 'others', 'other', 'with', 'the', 'of', 'a', 'or',
        'for', 'as', 'in', 'to', 'per', 'each', 'contains', 'content', 'extract', 'qs', 'q s', 'nil', 'na', 'n a', 'none'}
MAX_TOKENS = 60


def light(s):
    return re.sub(r'[^a-z0-9]+', ' ', s.lower()).strip()


def segs(s):
    s = html.unescape(s).lower()
    out = []
    while True:
        inner = re.findall(r'\(([^()]*)\)', s)
        if not inner:
            break
        out += inner
        s = re.sub(r'\([^()]*\)', ' , ', s)
    out.append(s)
    toks = []
    for o in out:
        for p in re.split(r'[|,;+&\n]|\band\b|\bwith\b', o):
            p = DOSE.sub(' ', p)
            p = light(p)
            p = re.sub(r'^(?:\d+\s+)+', '', p)
            if len(p) >= 2 and not p.isdigit() and p not in STOP:
                toks.append(p)
    return toks


def pieces(s):
    """top-level pieces of an ingredient string, parentheses kept inside their piece"""
    s = html.unescape(s)
    out, depth, cur = [], 0, []
    for ch in s:
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth = max(0, depth - 1)
        if depth == 0 and ch in '|,;+&\n':
            out.append(''.join(cur)); cur = []
        else:
            cur.append(ch)
    out.append(''.join(cur))
    return [p.strip() for p in out if p.strip()]


FORM_WORDS = ("tablet tablets tab tabs capsule capsules cap caps syrup suspension injection inj cream gel ointment lotion drops drop solution oral "
              "powder sachet granules dry eye ear nasal spray sr er xr cr mr dt md ds forte plus").split()
# only the plain dosage-form words are stripped for the second key ("plus", "forte", "ds" are part of a brand's name)
STRIP = set("tablet tablets tab tabs capsule capsules cap caps syrup suspension injection inj cream gel ointment lotion drops drop solution oral "
            "powder sachet granules dry".split())


def name_keys(name_norm):
    k1 = name_norm.strip()
    w = [x for x in k1.split() if x not in STRIP]
    k2 = " ".join(w)
    return [k1] + ([k2] if k2 and k2 != k1 else [])


# ---------------------------------------------------------------- homeopathic potency
def pharmacological(value, scale):
    """True when a remedy at this potency can hold a pharmacological amount: mother tincture Q, up to X3 (D3), up to C1. None when not known."""
    if scale is None or scale == "":
        return None
    if scale == "Q":
        return True
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if scale == "X":
        return v <= 3
    if scale == "C":
        return v <= 1
    return False   # LM (0/N series) and M (1000C steps) are far past any molecule


# ---------------------------------------------------------------- loaders
def load_table(path):
    c = sqlite3.connect("file:%s?mode=ro&immutable=1" % path, uri=True)
    names = {int(m): n for m, n in c.execute("select mol_id, preferred_name from molecules")}
    alias = {}
    for m, n in sorted(names.items()):
        alias.setdefault(light(n), m)
    for a, m in c.execute("select alias_light, mol_id from aliases order by alias_light, mol_id"):
        alias.setdefault(a, int(m))
    return names, alias


def load_v5(path):
    c = sqlite3.connect("file:%s?mode=ro&immutable=1" % path, uri=True)
    sub = {k: [re.compile(x, re.I) for x in json.loads(j)] for k, j in c.execute("select key, json from substances order by key")}
    rem = {k: json.loads(j)["name"] for k, j in c.execute("select key, json from remedies order by key")}
    return sub, rem


def supp_match(t, sub, rem):
    if t in rem:
        return "remedy:" + rem[t]
    for k in sorted(sub):
        if light(k) == t or any(r.search(t) for r in sub[k]):
            return "substance:" + k
    return ""


class Mapper:
    def __init__(self, a):
        self.table_names, self.table_alias = load_table(a.table)
        self.sub, self.rem = load_v5(a.v5)
        self.cache = {}
        self.tokens, self.syn, self.homeo, self.forms = {}, {}, {}, {}
        self.ayush_version = 1
        d2 = a.ayush2
        v2 = bool(d2) and os.path.exists(os.path.join(d2, ".done"))
        self.ayush_version = 2 if v2 else 1
        for r in csv.DictReader(open(os.path.join(a.ayush, "tokens.csv"), newline="", encoding="utf-8")):
            self.tokens[r["token"]] = (r["supp_pack_match"], r["table_pack_match"])
        syn_path = os.path.join(d2, "synonyms_v2.csv") if v2 and os.path.exists(os.path.join(d2, "synonyms_v2.csv")) else os.path.join(a.ayush, "synonyms.csv")
        self.syn_src = syn_path
        for r in csv.DictReader(open(syn_path, newline="", encoding="utf-8")):
            if v2 and (r.get("confidence") or "").strip().lower() not in ("high", "medium"):
                continue  # V7 asm: round 2 uses high and medium confidence only
            self.syn.setdefault(r["token"], r)
        hp = os.path.join(d2, "homeo_map.csv") if v2 and os.path.exists(os.path.join(d2, "homeo_map.csv")) else None
        for r in csv.DictReader(open(os.path.join(a.ayush, "homeo_parsed.csv"), newline="", encoding="utf-8")):
            self.homeo[r["product_id"]] = r
        self.homeo_map = {}
        if hp:
            for r in csv.DictReader(open(hp, newline="", encoding="utf-8")):
                self.homeo_map[light(r.get("remedy") or r.get("remedy_norm") or "")] = r
        fp = os.path.join(d2, "formulations.csv") if v2 else None
        self.form_alias = {}
        if fp and os.path.exists(fp):
            for r in csv.DictReader(open(fp, newline="", encoding="utf-8")):
                self.forms.setdefault(r["formulation_key"], []).append(r)
            for k, rows in self.forms.items():
                for al in rows[0]["token_aliases"].split(";"):
                    if al.strip():
                        self.form_alias.setdefault(light(al), k)

    # -- one token -> constituent dict (without amount)
    def token(self, t, raw):
        key = (t,)
        if key in self.cache:
            return [dict(x, raw=raw) for x in self.cache[key]]
        out = self._token(t)
        self.cache[key] = out
        return [dict(x, raw=raw) for x in out]

    def herb(self, name, binomial=None):
        for q in (binomial, name):
            if not q:
                continue
            tq = light(q)
            m = self.table_alias.get(tq)
            if m is not None:
                return dict(kind="molecule", target_id=str(m), name=self.table_names.get(m, q))
            sm = supp_match(tq, self.sub, self.rem)
            if sm:
                k, v = sm.split(":", 1)
                return dict(kind="v5_substance" if k == "substance" else "v5_remedy", target_id=v, name=v)
        return dict(kind="unknown", target_id="", name=name)

    def _token(self, t):
        if t in self.form_alias:
            out = []
            for r in self.forms[self.form_alias[t]]:
                h = self.herb(r.get("ingredient_binomial") or r.get("ingredient_sanskrit") or "", r.get("ingredient_binomial"))
                if h["kind"] == "unknown":
                    h["name"] = r.get("ingredient_binomial") or r.get("ingredient_sanskrit") or t
                out.append(dict(h, match_method="formulation", confidence=r.get("confidence") or "medium",
                                note="%s: %s" % (r.get("formulation_name"), r.get("proportion") or "")))
            return out
        sp, tm = self.tokens.get(t, ("", ""))
        if tm:
            _, mid, nm = tm.split(":", 2)
            return [dict(kind="molecule", target_id=mid, name=self.table_names.get(int(mid), nm), match_method="exact", confidence="high")]
        if sp:
            k, v = sp.split(":", 1)
            return [dict(kind="v5_substance" if k == "substance" else "v5_remedy", target_id=v, name=v, match_method="exact", confidence="high")]
        s = self.syn.get(t)
        if s:
            kind = s["kind"]
            conf = s.get("confidence") or "low"
            if s.get("target_pack") == "table_v1.1.9z2" and s.get("target_id"):
                mid = int(s["target_id"])
                return [dict(kind="molecule", target_id=str(mid), name=self.table_names.get(mid, s["canonical_name"]), match_method="synonym", confidence=conf)]
            if s.get("target_pack") == "supp_v5" and s.get("target_id"):
                return [dict(kind="v5_substance", target_id=s["target_id"], name=s["target_id"], match_method="synonym", confidence=conf)]
            if kind == "noise":
                return []
            if kind in ("excipient", "food", "fragrance"):
                return [dict(kind=kind, target_id="", name=s["canonical_name"], match_method="synonym", confidence=conf)]
            return [dict(kind="unknown", target_id="", name=s["canonical_name"], match_method="synonym", confidence=conf, note=kind)]
        return [dict(kind="unknown", target_id="", name=t, match_method="", confidence="")]


def otc_constituents(M, raw):
    out, seen = [], set()
    ps = pieces(raw)
    for p in ps:
        toks = segs(p)
        am = AMT.search(p)
        for i, t in enumerate(toks):
            for c in M.token(t, p[:200]):
                k = (c["kind"], c["target_id"], c["name"])
                if k in seen:
                    continue
                seen.add(k)
                c = dict(c)
                if am and len(toks) == 1 and c["kind"] in ("molecule", "v5_substance"):
                    c["amount_value"], c["amount_unit"] = float(am.group(1)), am.group(2).lower()
                out.append(c)
        if len(out) >= MAX_TOKENS:
            break
    return out[:MAX_TOKENS]


def homeo_constituent(M, hp, raw_ing, name):
    rem = (hp.get("remedy") or "").strip()
    pv = (hp.get("potency_value") or "").strip()
    sc = (hp.get("scale") or "").strip()
    conf = "medium" if hp.get("inferred_scale") == "1" else ("high" if sc else "low")
    c = dict(kind="homeopathic", name=rem or name, target_id="", match_method="homeo", confidence=conf, raw=(raw_ing or name)[:200])
    if pv != "":
        try:
            c["potency_value"] = float(pv)
        except ValueError:
            pass
    c["potency_scale"] = sc
    vm = (hp.get("v5_match") or "").strip()
    if vm:
        k, v = vm.split(":", 1)
        c["target_id"] = k + ":" + v      # remedy:<key> | substance:<key>
    elif rem:
        h = M.herb(rem)
        if h["kind"] == "molecule":
            c["target_id"] = "mol:" + h["target_id"]
        elif h["kind"] in ("v5_substance", "v5_remedy"):
            c["target_id"] = ("substance:" if h["kind"] == "v5_substance" else "remedy:") + h["target_id"]
    if not rem:
        c["kind"] = "unknown"
    return c


SCHEMA = """
create table meta(key text primary key, value text);
create table product(pid text primary key, kind text, name text, name_norm text, product_form text, n_constituents integer);
create table pkey(key text, pid text);
create table constituent(pid text, pos integer, kind text, target_id text, name text, amount_value real, amount_unit text,
  potency_value real, potency_scale text, match_method text, confidence text, raw text, note text);
"""
INDEX = "create index pkey_k on pkey(key); create index constituent_p on constituent(pid, pos);"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    A = os.path.join(H, "v6/v601/merge/out/assets")
    ap.add_argument("--dr", default=glob.glob(os.path.join(H, "v7/drpack/out/ddi-drdata-*.ddipack"))[0])
    ap.add_argument("--table", default=glob.glob(A + "/ddi-table-*.ddipack")[0])
    ap.add_argument("--v5", default=glob.glob(A + "/ddi-v5data-*.ddipack")[0])
    ap.add_argument("--ayush", default=os.path.join(H, "v7/ayush/out"))
    ap.add_argument("--ayush2", default=os.path.join(H, "v7/ayush2/out"))
    a = ap.parse_args()
    M = Mapper(a)
    dr = sqlite3.connect("file:%s?mode=ro&immutable=1" % a.dr, uri=True)
    if os.path.exists(a.out):
        os.remove(a.out)
    db = sqlite3.connect(a.out)
    db.executescript("pragma journal_mode=off; pragma synchronous=off; pragma page_size=4096;" + SCHEMA)
    h = hashlib.sha256()
    n_c = [0, 0]
    stats = {}

    def emit(pid, kind, name, name_norm, form, cons):
        for i, c in enumerate(cons, 1):
            row = (pid, i, c["kind"], c.get("target_id", ""), (c.get("name") or "")[:120], c.get("amount_value"), c.get("amount_unit"),
                   c.get("potency_value"), c.get("potency_scale"), c.get("match_method", ""), c.get("confidence", ""), (c.get("raw") or "")[:200], c.get("note"))
            db.execute("insert into constituent values (?,?,?,?,?,?,?,?,?,?,?,?,?)", row)
            h.update(repr(row).encode())
        db.execute("insert into product values (?,?,?,?,?,?)", (pid, kind, name, name_norm, form, len(cons)))
        h.update(repr((pid, kind, name_norm, len(cons))).encode())
        for k in name_keys(name_norm):
            db.execute("insert into pkey values (?,?)", (k, pid))

    # ---- drug products
    ing = {}
    for pid, pos, raw, mid, rm, sraw, sv, su in dr.execute(
            "select product_id, position, raw, molecule_id, resolve_method, strength_raw, strength_value, strength_unit from product_ingredients order by product_id, cast(position as integer)"):
        ing.setdefault(pid, []).append((raw, mid, rm, sv, su))
        if len(ing) % 100000 == 0 and pos == "1":
            pass
    batch = 0
    for pid, name, nn, form, comp in dr.execute("select product_id, name, name_norm, product_form, composition from products order by product_id"):
        cons = []
        for raw, mid, rm, sv, su in ing.get(pid, []):
            c = {"raw": raw}
            if mid not in (None, ""):
                m = int(mid)
                c.update(kind="molecule", target_id=str(m), name=M.table_names.get(m, raw), match_method="exact" if rm == "exact" else "synonym",
                         confidence="high" if rm in ("exact", "salt", "salt_parent") else "medium")
            else:
                t = light(re.sub(r"\([^)]*\)", " ", html.unescape(raw or "")))
                got = M.token(t, raw) if t else []
                c.update(got[0] if got else dict(kind="unknown", target_id="", name=raw, match_method="", confidence=""))
                c["raw"] = raw
                if c["kind"] == "molecule":
                    c["match_method"] = "synonym"
            try:
                if sv not in (None, ""):
                    c["amount_value"], c["amount_unit"] = float(sv), su or ""
            except ValueError:
                pass
            cons.append(c)
        emit(pid, "drug", name, nn, form, cons)
        stats[("drug", bool(cons))] = stats.get(("drug", bool(cons)), 0) + 1
        batch += 1
    # ---- OTC products
    for pid, name, nn, form, cat2, kio in dr.execute(
            "select id, name, name_norm, product_form, cat_l2, key_ingredients_raw from otc_products order by id"):
        if cat2 == "Homeopathy" and pid in M.homeo:
            c = homeo_constituent(M, M.homeo[pid], kio, name)
            cons = [c]
        else:
            cons = otc_constituents(M, kio or "") if (kio or "").strip() else []
        emit(pid, "otc", name, nn, form, cons)
        stats[("otc", bool(cons))] = stats.get(("otc", bool(cons)), 0) + 1
    db.executescript(INDEX)
    meta = {"schema": "1", "source": "Data Requisite Oct 2026", "dr_pack": os.path.basename(a.dr), "content_sha256": h.hexdigest(),
            "ayush_round": str(M.ayush_version), "ayush_synonyms": os.path.basename(M.syn_src),
            "n_products": str(sum(stats.values())), "tokenizer": "ayush tokens.py segs (vendored)",
            "pharmacological": "Q, X<=3, C<=1", "stats": json.dumps({"%s:%s" % k: v for k, v in sorted(stats.items())})}
    for k, v in sorted(meta.items()):
        db.execute("insert into meta values (?,?)", (k, v))
    db.commit()
    db.close()
    print(json.dumps(meta, indent=1))
    open(a.out + ".sha256", "w").write("content_sha256 %s\n" % h.hexdigest())


if __name__ == "__main__":
    main()
