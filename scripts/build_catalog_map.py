"""Build resolver/data/catalog_map.csv from the catalog export, mapping each ingredient to resolver molecule ids.

usage: python3 scripts/build_catalog_map.py TABLE_DIR [CATALOG_CSV] [OUT_MAP_CSV] [OUT_UNMAPPED_CSV]
The resolver is used read-only, by import.
"""
import collections
import csv
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import resolver  # noqa: E402
from resolver import catalog as C  # noqa: E402


def main(argv):
    table = argv[1]
    src = argv[2] if len(argv) > 2 else os.environ.get("DDI_CATALOG_SRC", "catalog_used.csv")
    out = argv[3] if len(argv) > 3 else str(C.MAP_PATH)
    unm = argv[4] if len(argv) > 4 else str(ROOT.parent / "out" / "catalog_unmapped.csv")
    R = resolver.load(table, warm=True)
    mapper = C.resolver_mapper(R)
    unmapped = collections.Counter()
    unmapped_raw = collections.defaultdict(collections.Counter)
    n = collections.Counter()
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with open(src, newline="", encoding="utf-8") as f, open(out, "w", newline="", encoding="utf-8") as g:
        w = csv.DictWriter(g, C.FIELDS)
        w.writeheader()
        for r in csv.DictReader(f):
            generic = r["generic_name"].strip()
            read = C.read_generic(generic, r["strength"])
            use = int(float(r["usage_counter"] or 0))
            ids = [mapper(name) if name else None for name, _ in read]
            if not read:
                status = "no_generic"
            elif all(ids):
                status = "ok"
            else:
                status = "unmapped"
                for (name, _), i in zip(read, ids):
                    if not i:
                        unmapped[name] += use
                        unmapped_raw[name][generic] += use
            n[status] += 1
            w.writerow({"uid": r["uid"], "drug_code": r["drug_code"], "brand_name": r["brand_name"],
                        "brand_key": C.brand_key(r["brand_name"]), "generic_name": generic, "strength": r["strength"],
                        "usage_counter": use, "status": status,
                        "ingredients": "|".join(name for name, _ in read) if status == "ok" else "",
                        "mol_ids": "|".join(",".join(map(str, i)) for i in ids) if status == "ok" else "",
                        "strengths": "|".join(s or "" for _, s in read) if status == "ok" else ""})
    Path(unm).parent.mkdir(parents=True, exist_ok=True)
    with open(unm, "w", newline="", encoding="utf-8") as g:
        w = csv.writer(g)
        w.writerow(["generic_name_normalised", "usage_counter_sum", "example_as_written"])
        for name, c in sorted(unmapped.items(), key=lambda kv: (-kv[1], kv[0])):
            w.writerow([name, c, unmapped_raw[name].most_common(1)[0][0]])
    print(dict(n), "unmapped names:", len(unmapped))


if __name__ == "__main__":
    main(sys.argv)
