#!/usr/bin/env python3
"""gen_dr_lists.py: small data files for the resolver, generated from the Data Requisite (DR) product lists.

    DDI_TABLE_DIR=<table pack> python3 gen_dr_lists.py --code <code dir> --out <code>/resolver/data [--work <dir>] [--procs 6]

Reads ~/dr/csv/drugs1-Sheet1.csv and drugs2-Sheet1.csv (Product Name, Composition, Product Form; blank rows skipped).
Resolves every ingredient name of a composition to table molecules with the checker's own resolver (exact generic
names only: no spelling guess, no fuzzy tier). Writes:

  dr_forms.tsv         form <TAB> class <TAB> n_products          (every Product Form value, classed)
  dr_combinations.tsv  stem <TAB> mol_ids <TAB> complete <TAB> n   (every multi-ingredient product name, normalised)
  dr_aliases.tsv       key <TAB> kind <TAB> mol_ids <TAB> n   (the audit copy with example product and composition: --work/dr_aliases_audit.tsv)
  dr_brand_fixes.tsv   key <TAB> mol_ids <TAB> note     (failing brands whose checker reading disagrees with DR)
and, next to --work: dr_alias_conflicts.csv, dr_brand_check.csv, dr_stats.json.

Key = normalised product name. Two kinds: "full" (the name without form / pack / strength words, bare numbers kept:
"clopilet 150") and "stem" (the same without bare numbers: "clopilet"). A stem becomes an alias only when every DR
product of that stem has the same ingredient set. A key the checker already reads (a generic, alias, brand, ...) is never
overridden: it is listed in dr_alias_conflicts.csv when DR says something else, and dropped from dr_aliases.tsv.
Products with an ingredient that does not resolve to a table molecule are skipped for aliases (kept, flagged
complete=0, in dr_combinations.tsv)."""
import argparse, collections, csv, json, multiprocessing as mp, os, re, sys, time

csv.field_size_limit(10 ** 9)
DR = os.path.expanduser("~/dr/csv")
FILES = ("drugs1-Sheet1.csv", "drugs2-Sheet1.csv")
EXACT_TIERS = {"exact_alias", "confirmed_fix", "formulary_code"}      # a generic name, as the table holds it

# brands of the failing probes: the checker's reading is compared with DR's and written to dr_brand_check.csv
CHECK_BRANDS = ["clopilet", "brufen", "sorbitrate", "septran ds", "septran", "licab", "lithosun", "entresto", "valentas", "arney"]
# of those, the ones where DR is unambiguous and the checker is wrong are fixed (dr_brand_fixes.tsv): bare brand key -> DR set
FIX_KEYS = ["clopilet"]


def form_class(f):
    s = f.lower()
    w = set(re.findall(r"[a-z]+", s))
    if "vaccine" in w:
        return "injection"
    if w & {"injection", "infusion", "ampoule", "ampule", "syringe", "cartridge", "vial", "pen"} or s.startswith(("powder for inj", "powder for inf", "solution for inj", "solution for inf", "suspension for inj", "solvent for inj")):
        return "injection"
    if "inhal" in s or w & {"inhaler", "mdi", "respule", "rotacap", "respicap", "transhaler", "nebuliser", "autohaler", "multihaler", "evohaler",
                            "nexhaler", "diskette", "aerosphere", "synchrobreath", "transcap", "transpule", "oxipule", "oxycap"}:
        return "inhaled"
    if w & {"eye", "ophthalmic", "opticops"} or s.startswith(("eye/ear",)):
        return "ophthalmic"
    if "ear" in w or "otic" in w:
        return "otic"
    if w & {"nasal", "intranasal", "aquanase"}:
        return "nasal"
    if w & {"vaginal", "pessary"}:
        return "vaginal"
    if w & {"rectal", "suppository", "enema"}:
        return "rectal"
    if w & {"cream", "ointment", "lotion", "gel", "soap", "shampoo", "scrub", "paste", "patch", "transdermal", "liniment", "foam", "wipe",
            "paint", "lacquer", "oil", "dusting", "jelly", "serum", "conditioner", "face", "bar", "spray", "toothpaste", "mouth", "gargle",
            "gum", "dental", "toothbrush", "emulsion", "film", "lozenge", "pastille", "wash"} and not (w & {"capsule", "tablet", "syrup", "oral", "chewable", "chewing"}):
        return "topical"
    if w & {"tablet", "capsule", "syrup", "suspension", "solution", "drop", "drops", "liquid", "powder", "granule", "sachet", "softule", "caplet",
            "captab", "tabcap", "vegicap", "redicap", "instacap", "rheocap", "nexcap", "alicap", "gelatin", "gelatine", "oral", "chewable", "effervescent",
            "elixir", "linctus", "expectorant", "strip", "disintegrating", "sublingual", "gummy", "husk", "pellet", "grain", "particle", "combikit",
            "combipack", "kit", "combo", "chewing", "emulsion"}:
        return "oral"
    return "other"


def parse_comp(c):
    """'Aspirin (75mg) + Clopidogrel (75mg)' -> ['aspirin', 'clopidogrel']; None when it cannot be read."""
    out = []
    for part in re.split(r"\s\+\s", c):
        name = re.sub(r"\s*\([^()]*\)\s*$", "", part.strip())
        name = re.sub(r"\s*\([^()]*\)\s*$", "", name)
        if not name:
            return None
        out.append(name)
    return out


def read_dr():
    for fn in FILES:
        with open(os.path.join(DR, fn), newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                n = (r.get("Product Name") or "").strip()
                if n:
                    yield n, (r.get("Composition") or "").strip(), (r.get("Product Form") or "").strip()


R = None


def _init(code, table):
    global R, N
    sys.path.insert(0, code)
    sys.dont_write_bytecode = True
    from resolver.core import load
    R = load(table)


def _resolve_key(k):
    r = R.resolve(k)
    if r.get("status") == "resolved":
        return k, tuple(sorted(i["mol_id"] for i in r["ingredients"]))
    return k, None


def _resolve_ing(k):
    r = R.resolve(k)
    if r.get("status") == "resolved" and not r.get("unchecked_parts") and all(i["match"] in EXACT_TIERS for i in r["ingredients"]):
        return k, tuple(sorted(i["mol_id"] for i in r["ingredients"]))
    return k, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", default=None)
    ap.add_argument("--procs", type=int, default=6)
    a = ap.parse_args()
    table = os.environ["DDI_TABLE_DIR"]
    work = a.work or a.out
    os.makedirs(a.out, exist_ok=True); os.makedirs(work, exist_ok=True)
    sys.path.insert(0, a.code)
    sys.dont_write_bytecode = True
    from resolver import normalise as N
    t0 = time.time()
    forms = collections.Counter()
    prods = []                                   # (name, composition)
    for n, c, f in read_dr():
        forms[f] += 1
        prods.append((n, c))
    print("read", len(prods), "products %.0fs" % (time.time() - t0), file=sys.stderr)
    # 1. forms
    with open(os.path.join(a.out, "dr_forms.tsv"), "w", encoding="utf-8") as o:
        o.write("form\tclass\tn_products\n")
        for f, n in sorted(forms.items(), key=lambda x: (-x[1], x[0])):
            o.write("%s\t%s\t%d\n" % (N.light(f), form_class(f), n))
    # 2. ingredient names -> molecules
    comps = collections.Counter(c for _, c in prods)
    ings = set()
    parsed = {}
    for c in comps:
        p = parse_comp(c)
        parsed[c] = p
        if p:
            ings.update(N.light(x) for x in p)
    ings.discard("")
    print("distinct compositions", len(comps), "ingredient names", len(ings), file=sys.stderr)
    with mp.get_context("fork").Pool(a.procs, initializer=_init, initargs=(a.code, table)) as pool:
        ingmap = dict(pool.map(_resolve_ing, sorted(ings), chunksize=200))
        print("ingredient names resolved %d of %d %.0fs" % (sum(1 for v in ingmap.values() if v), len(ingmap), time.time() - t0), file=sys.stderr)
        # 3. per product
        by_stem = collections.defaultdict(lambda: collections.Counter())     # stem -> {(mols, complete): n}
        by_full = collections.defaultdict(lambda: collections.Counter())
        example = {}
        for name, c in prods:
            p = parsed.get(c)
            if not p:
                continue
            mols, ok = set(), True
            for x in p:
                m = ingmap.get(N.light(x))
                if m:
                    mols.update(m)
                else:
                    ok = False
            if not mols:
                continue
            fold = N.fold(name)
            full = N.stripped(fold)
            vs = N.variants(fold)
            stem = vs[-1] if vs else ""
            full = full if full else stem
            if len(stem) < 3 or not re.search(r"[a-z]", stem) or not re.search(r"[a-z]", full):
                continue
            sig = (tuple(sorted(mols)), ok)
            by_stem[stem][sig] += 1
            by_full[full][sig] += 1
            example.setdefault((stem, sig), (name, c))
            example.setdefault((full, sig), (name, c))
        # 4. combinations (multi-ingredient products, by stem)
        nc = 0
        with open(os.path.join(a.out, "dr_combinations.tsv"), "w", encoding="utf-8") as o:
            o.write("stem\tmol_ids\tcomplete\tn_products\n")
            for stem in sorted(by_stem):
                for (mols, ok), n in sorted(by_stem[stem].items()):
                    if len(mols) >= 2:
                        o.write("%s\t%s\t%d\t%d\n" % (stem, ",".join(map(str, mols)), 1 if ok else 0, n))
                        nc += 1
        # 5. alias candidates
        cand = {}
        nstemdis = 0
        for kind, table_ in (("full", by_full), ("stem", by_stem)):
            for k, cnt in table_.items():
                sets = {sig for sig in cnt if sig[1]}
                if len(sets) != 1 or len(cnt) != 1 and any(not s[1] for s in cnt):
                    if len(cnt) > 1:
                        nstemdis += 1
                    continue
                if len(cnt) != 1:
                    nstemdis += 1
                    continue
                sig = next(iter(cnt))
                if not sig[1]:
                    continue
                if k in cand and cand[k][0] != sig[0]:
                    cand.pop(k)                      # a full key and a stem key read differently: neither
                    continue
                ex = example[(k, sig)]
                cand[k] = (sig[0], kind, cnt[sig], ex[0], ex[1])
        print("alias candidates", len(cand), "disagreeing keys skipped", nstemdis, "%.0fs" % (time.time() - t0), file=sys.stderr)
        # 6. what does the checker read today for each key
        keys = sorted(cand)
        got = dict(pool.map(_resolve_key, keys, chunksize=200))
        brandkeys = sorted({k for k in by_stem for b in CHECK_BRANDS if k == b or k.startswith(b + " ")} |
                           {k for k in by_full for b in CHECK_BRANDS if k == b or k.startswith(b + " ")})
        got2 = dict(pool.map(_resolve_key, brandkeys, chunksize=50))
    names = {}
    n_alias = n_conf = n_same = 0
    with open(os.path.join(a.out, "dr_aliases.tsv"), "w", encoding="utf-8") as o, \
            open(os.path.join(work, "dr_aliases_audit.tsv"), "w", encoding="utf-8") as oa, \
            open(os.path.join(work, "dr_alias_conflicts.csv"), "w", encoding="utf-8", newline="") as cf:
        o.write("key\tkind\tmol_ids\tn_products\n")
        oa.write("key\tkind\tmol_ids\tn_products\texample\tcomposition\n")
        w = csv.writer(cf)
        w.writerow(["key", "kind", "dr_mol_ids", "checker_mol_ids", "n_products", "example_product", "dr_composition"])
        for k in keys:
            mols, kind, n, ex, comp = cand[k]
            g = got.get(k)
            if g is None:
                o.write("%s\t%s\t%s\t%d\n" % (k, kind, ",".join(map(str, mols)), n))
                oa.write("%s\t%s\t%s\t%d\t%s\t%s\n" % (k, kind, ",".join(map(str, mols)), n, ex.replace("\t", " "), comp.replace("\t", " ")))
                n_alias += 1
            elif g == mols:
                n_same += 1
            else:
                w.writerow([k, kind, " ".join(map(str, mols)), " ".join(map(str, g)), n, ex, comp])
                n_conf += 1
    # 7. brand check for the failing brands, and the brand fixes
    fixes = []
    with open(os.path.join(work, "dr_brand_check.csv"), "w", encoding="utf-8", newline="") as bf:
        w = csv.writer(bf)
        w.writerow(["key", "dr_mol_ids", "dr_complete", "n_products", "checker_mol_ids", "agree", "example_product", "dr_composition"])
        for k in brandkeys:
            for (tbl, kind) in ((by_stem, "stem"), (by_full, "full")):
                cnt = tbl.get(k)
                if not cnt:
                    continue
                for (mols, ok), n in sorted(cnt.items()):
                    ex = example.get((k, (mols, ok)), ("", ""))
                    g = got2.get(k)
                    w.writerow([k, " ".join(map(str, mols)), int(ok), n, " ".join(map(str, g or ())), "yes" if g == mols else ("unresolved" if g is None else "NO"), ex[0], ex[1]])
                    if k in FIX_KEYS and kind == "stem" and len(cnt) == 1 and ok and g is not None and g != mols:
                        fixes.append((k, mols, "DR: every product named %r has %s; checker read %s" % (k, ex[1], list(g))))
    with open(os.path.join(a.out, "dr_brand_fixes.tsv"), "w", encoding="utf-8") as o:
        o.write("key\tmol_ids\tnote\n")
        for k, mols, note in fixes:
            o.write("%s\t%s\t%s\n" % (k, ",".join(map(str, mols)), note))
    stats = {"products": len(prods), "forms": len(forms), "compositions": len(comps), "ingredient_names": len(ings),
             "ingredient_names_resolved": sum(1 for v in ingmap.values() if v), "combination_rows": nc,
             "alias_rows": n_alias, "alias_same_as_checker": n_same, "alias_conflicts": n_conf, "brand_fixes": len(fixes),
             "seconds": round(time.time() - t0)}
    json.dump(stats, open(os.path.join(work, "dr_stats.json"), "w"), indent=1)
    print(json.dumps(stats), file=sys.stderr)


if __name__ == "__main__":
    main()
