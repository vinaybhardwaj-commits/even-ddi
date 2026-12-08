"""Even's medicine catalog map: a prescribed catalog item -> its ingredients.

The catalog is the 16,260 Firestore `medicines` rows EMR doctors have prescribed.  EMR (RelevantMedicine) and the new
EMR (Medication) send the same uid, drug_code, brand_name, generic_name and strength.  `lookup(fields)` tries, in order:
uid; drug_code; the generic name sent; the exact catalog brand (case- and space-normalised).

Result (a dict):
  {"status": "resolved", "via": "uid|drug_code|generic_name|brand", "entry": {...}|None,
   "ingredients": [{"name", "mol_ids": [...], "strength": str|None}]}
  {"status": "ambiguous", "via": ..., "candidates": [{"entry": {...}, "ingredients": [...]}]}   # truly different sets
  {"status": "not_found", "via": None, "reason": "..."}
A strength is read per ingredient only when the "+" parts of the strength match the count of ingredients; else None.
The map file (data/catalog_map.csv, built by scripts/build_catalog_map.py) holds the molecule ids, so lookup needs no
resolver; give `resolver` (a loaded resolver.Resolver, used read-only) to read a generic name sent that the map has not seen.
"""
import csv
import os
import re
from pathlib import Path

# The map holds the hospital's own drug codes, so it is not part of the repository (the repo scan refuses item codes):
# DDI_CATALOG_MAP names the file; without it (and without data/catalog_map.csv beside this module) a uid or drug_code is not resolved.
MAP_PATH = Path(os.environ.get("DDI_CATALOG_MAP") or Path(__file__).resolve().parent / "data" / "catalog_map.csv")
FIELDS = ("uid", "drug_code", "brand_name", "brand_key", "generic_name", "strength", "usage_counter", "status",
          "ingredients", "mol_ids", "strengths")

_SYNONYM = {"vitamin d3": "cholecalciferol", "vitamin d 3": "cholecalciferol", "vit d3": "cholecalciferol",
            "vitamin d": "cholecalciferol", "vitamin b12": "cyanocobalamin", "vitamin b 12": "cyanocobalamin",
            "vitamin b1": "thiamine", "vitamin b2": "riboflavin", "vitamin b6": "pyridoxine",
            "vitamin b3": "niacinamide", "vitamin c": "ascorbic acid", "vitamin e": "tocopherol",
            "vitamin k2": "menaquinone", "vitamin a": "retinol", "vitamin b5": "pantothenic acid", "vit b6": "pyridoxine", "vit b12": "cyanocobalamin",
            "vit k2": "menaquinone", "vit c": "ascorbic acid", "vit e": "tocopherol", "vit d": "cholecalciferol",
            "methylcobalamine": "methylcobalamin", "methyl cobalamin": "methylcobalamin", "calcitirol": "calcitriol",
            "calcitrol": "calcitriol", "thyroxine": "levothyroxine", "thyroxine sodm": "levothyroxine",
            "thyroxine sodium": "levothyroxine", "sod. bicarb": "sodium bicarbonate", "sod. alginate": "sodium alginate",
            "cal. carb": "calcium carbonate"}
_STRENGTH_TAIL = re.compile(r"\s*\d[\d.,]*\s*(?:mg|mcg|µg|ug|g|gm|gms|iu|ml|%|units?|u|meq)\b.*$|\s+\d[\d.,]*\s*$")
_PAREN = re.compile(r"\([^()]*\)")
_SPACE = re.compile(r"\s+")


def brand_key(text):
    """Case- and space-normalised brand: "FLUNIL 60MG   TABLET" -> "flunil 60mg tablet"."""
    return _SPACE.sub(" ", (text or "").casefold()).strip()


def split_parts(text):
    """Split a generic name or strength on "+" and on commas outside brackets; empty parts are dropped."""
    out, depth, cur = [], 0, []
    text = text or ""
    for i, ch in enumerate(text):
        depth += (ch == "(") - (ch == ")")
        digit_comma = ch == "," and cur and cur[-1].isdigit() and i + 1 < len(text) and text[i + 1].isdigit()
        if depth <= 0 and ch in "+," and not digit_comma:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return [p.strip() for p in out if p.strip()]


def norm_name(part):
    """One ingredient as written -> its normalised name: "Pantoprazole 40 Mg" -> "pantoprazole"; "Vitamin D3" ->
    "cholecalciferol"."""
    s = _SPACE.sub(" ", _PAREN.sub(" ", (part or "").casefold())).strip(" .;:-")
    s = _SPACE.sub(" ", _STRENGTH_TAIL.sub("", s)).strip(" .;:-")
    return _SYNONYM.get(s, s)


def embedded_strength(part):
    m = _STRENGTH_TAIL.search(_PAREN.sub(" ", part or ""))
    return _SPACE.sub("", m.group(0)).strip() if m else None


def pair_strengths(parts, strength):
    """Per-ingredient strengths: the "+" parts of `strength` when their count equals the ingredient count, else all None."""
    n = len(parts)
    sp = [p.strip() for p in (strength or "").split("+")] if (strength or "").strip() else []
    if n and len(sp) == n and all(sp):
        return sp
    return [None] * n


def read_generic(generic, strength=None):
    """[(normalised name, strength|None)] for a generic_name / strength pair as sent."""
    parts = split_parts(generic)
    st = pair_strengths(parts, strength)
    return [(norm_name(p), s) for p, s in zip(parts, st)]


def resolver_mapper(resolver):
    """name -> tuple of molecule ids, or None, by the existing resolver (read-only)."""
    cache = {}

    def mapper(name):
        if name not in cache:
            ids = None
            try:
                r = resolver.resolve(name)
                ing = r.get("ingredients") or []
                if r.get("status") == "resolved" and ing:
                    ids = tuple(sorted({i["mol_id"] for i in ing}))
            except Exception:
                ids = None
            cache[name] = ids
        return cache[name]
    return mapper


def _set(ings):
    return frozenset(frozenset(i["mol_ids"]) for i in ings)


class Catalog:
    def __init__(self, rows, resolver=None):
        self.rows = rows
        self.by_uid, self.by_code, self.by_brand = {}, {}, {}
        self.name_ids = {}
        self._mapper = resolver_mapper(resolver) if resolver is not None else None
        for e in rows:
            if e["uid"]:
                self.by_uid.setdefault(e["uid"], []).append(e)
            if e["drug_code"]:
                self.by_code.setdefault(e["drug_code"].casefold(), []).append(e)
            if e["brand_key"]:
                self.by_brand.setdefault(e["brand_key"], []).append(e)
            if e["status"] == "ok":
                for n, ids in zip(e["ingredients"], e["mol_ids"]):
                    self.name_ids.setdefault(n, ids)

    @classmethod
    def load(cls, path=None, resolver=None):
        rows = []
        with open(path or MAP_PATH, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                ings = r["ingredients"].split("|") if r["ingredients"] else []
                ids = [tuple(int(x) for x in g.split(",") if x) for g in r["mol_ids"].split("|")] if r["mol_ids"] else []
                sts = [s or None for s in r["strengths"].split("|")] if r["strengths"] else []
                rows.append({**r, "usage_counter": int(float(r["usage_counter"] or 0)), "ingredients": ings,
                             "mol_ids": ids, "strengths": sts})
        return cls(rows, resolver)

    # an entry as the caller sees it
    @staticmethod
    def _view(e):
        return {k: e[k] for k in ("uid", "drug_code", "brand_name", "generic_name", "strength", "usage_counter")}

    def _ings(self, e, strength=None):
        sts = e["strengths"]
        if strength is not None:                              # a strength sent: pair it with the catalog's ingredients
            sts = pair_strengths(e["ingredients"], strength)
        return [{"name": n, "mol_ids": list(ids), "strength": s}
                for n, ids, s in zip(e["ingredients"], e["mol_ids"], sts or [None] * len(e["ingredients"]))]

    def _from_entries(self, entries, via, strength):
        usable = [e for e in entries if e["status"] == "ok"]
        if not usable:
            return None
        groups = {}
        for e in usable:
            groups.setdefault(_set(self._ings(e)), []).append(e)
        if len(groups) > 1:
            return {"status": "ambiguous", "via": via,
                    "candidates": [{"entry": self._view(max(g, key=lambda x: x["usage_counter"])),
                                    "ingredients": self._ings(g[0], strength), "entries": len(g)}
                                   for g in sorted(groups.values(), key=lambda g: -sum(x["usage_counter"] for x in g))]}
        best = max(usable, key=lambda x: x["usage_counter"])
        return {"status": "resolved", "via": via, "entry": self._view(best), "ingredients": self._ings(best, strength)}

    def _from_generic(self, generic, strength):
        read = read_generic(generic, strength)
        if not read:
            return None
        ings = []
        for n, s in read:
            ids = self.name_ids.get(n)
            if ids is None and self._mapper:
                ids = self._mapper(n)
            if not ids:
                return None
            ings.append({"name": n, "mol_ids": list(ids), "strength": s})
        return {"status": "resolved", "via": "generic_name", "entry": None, "ingredients": ings}

    def lookup(self, fields):
        """fields: dict with any of uid, drug_code, generic_name, brand_name, strength.  See the module doc."""
        f = {k: (str(v).strip() if v is not None else "") for k, v in (fields or {}).items()}
        strength = f.get("strength") or None
        tiers = (("uid", lambda: self.by_uid.get(f.get("uid", ""), [])),
                 ("drug_code", lambda: self.by_code.get(f.get("drug_code", "").casefold(), [])),
                 ("generic_name", None),
                 ("brand", lambda: self.by_brand.get(brand_key(f.get("brand_name")), [])))
        for via, get in tiers:
            if via == "generic_name":
                r = self._from_generic(f["generic_name"], strength) if f.get("generic_name") else None
            else:
                r = self._from_entries(get(), via, strength)
            if r:
                return r
        return {"status": "not_found", "via": None, "reason": "no usable catalog entry"}
