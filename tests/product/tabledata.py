"""Reads a table folder (DDI-TABLE-SCHEMA-v1 files only) for the test packs, and discovers tables."""
import csv, glob, json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "tests_table")


def discover_real():
    """DDI_TABLE_DIR, else data/tables/CURRENT, else newest data/tables/ddi-table-v0.9-*; (path|None, reason)."""
    e = os.environ.get("DDI_TABLE_DIR")
    if e:
        return (e, "DDI_TABLE_DIR") if os.path.isfile(os.path.join(e, "RELEASE.json")) else (None, "DDI_TABLE_DIR has no RELEASE.json")
    base = os.path.join(ROOT, "data", "tables")
    cur = os.path.join(base, "CURRENT")
    if os.path.isfile(cur):
        p = os.path.join(base, open(cur).read().strip())
        if os.path.isfile(os.path.join(p, "RELEASE.json")):
            return p, "data/tables/CURRENT"
    st = os.path.join(base, "STAGING")
    if os.path.isfile(st):
        p = os.path.join(base, open(st).read().strip())
        if os.path.isfile(os.path.join(p, "RELEASE.json")):
            return p, "data/tables/STAGING"
    c = sorted(d for d in glob.glob(os.path.join(base, "ddi-table-v0.9-*")) if os.path.isfile(os.path.join(d, "RELEASE.json")))
    if c:
        return c[-1], "newest ddi-table-v0.9-*"
    return None, "no published table under data/tables (none discovered)"


def _rows(d, name):
    p = os.path.join(d, name)
    if not os.path.isfile(p):
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


class Table:
    def __init__(self, d):
        self.dir = d
        self.release = json.load(open(os.path.join(d, "RELEASE.json")))
        self.table_id = self.release["table_id"]
        self.molecules = _rows(d, "molecules.csv")
        self.names = {int(r["mol_id"]): r["preferred_name"] for r in self.molecules}
        self.aliases = _rows(d, "aliases.csv")
        self.non_drug = {r["term_light"] for r in _rows(d, "non_drug_terms.csv")}
        self.pairs = {}
        for r in _rows(d, "pairs.csv"):
            self.pairs[(int(r["mol_a"]), int(r["mol_b"]))] = r
        self.signed = _rows(d, "signed_set.csv")
        self.brands = _rows(d, "brands.csv")
        self.brand_ing = _rows(d, "brand_ingredients.csv")
        self.formulary = _rows(d, "formulary_items.csv")
        self.links = _rows(d, "interaction_links.csv")

        self.raised, self.raised_unparsed = self._parse_raised()

    def _parse_raised(self):
        """RELEASE.json signed_raised_by_regulator: 'a + b: signed X, exported Y' -> {(mol_a, mol_b): (signed, exported)}."""
        byname = {}
        for i, n in self.names.items():
            byname.setdefault(n.lower(), []).append(i)
        out, bad = {}, []
        for line in self.release.get("signed_raised_by_regulator") or []:
            m = re.match(r"^(.*): signed (\w+), exported (\w+)\s*$", line)
            hit = None
            if m:
                parts = m.group(1).split(" + ")
                for k in range(1, len(parts)):
                    a = byname.get(" + ".join(parts[:k]).lower()); b = byname.get(" + ".join(parts[k:]).lower())
                    if a and b and len(a) == 1 and len(b) == 1:
                        hit = (min(a[0], b[0]), max(a[0], b[0])); break
            if hit:
                out[hit] = (m.group(2), m.group(3))
            else:
                bad.append(line)
        return out, bad

    def grade(self, a, b):
        r = self.pairs.get((min(a, b), max(a, b)))
        return r["grade"] if r else None
