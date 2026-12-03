"""Fake resolver and engine that follow the product interface notes, reading only the fixture table's files.
Stand-ins until resolver-v1 / engine-v1 are merged. Test-only code."""
import csv
import json
import os

SKIN_ONLY = {"menthol", "methyl salicylate", "camphor", "capsaicin"}
RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}


def rows(d, name):
    with open(os.path.join(d, name), encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _rel(d):
    with open(os.path.join(d, "RELEASE.json"), encoding="utf-8") as f:
        return json.load(f)


def light(s):
    return " ".join((s or "").lower().split())


class FakeResolver:
    def __init__(self, d):
        self.table_id = _rel(d)["table_id"]
        self.mol = {int(r["mol_id"]): r["preferred_name"] for r in rows(d, "molecules.csv")}
        self.alias = {r["alias_light"]: int(r["mol_id"]) for r in rows(d, "aliases.csv")}
        self.brand = {r["brand_light"]: r for r in rows(d, "brands.csv")}
        self.bmol = {r["product_id"]: int(r["mol_id"]) for r in rows(d, "brand_ingredients.csv")}
        self.items = {r["item_code"]: r for r in rows(d, "formulary_items.csv") if r["item_code"]}
        self.nondrug = {r["term_light"] for r in rows(d, "non_drug_terms.csv")}

    def _ing(self, m, match):
        return {"mol_id": m, "name": self.mol[m], "match": match}

    def resolve(self, text, code=None, form=None, route=None):
        out = {"input": text, "status": "unresolved", "ingredients": [], "form": form, "route": route,
               "form_source": "request" if form else None, "unresolved_reason": None}
        t = light(text)
        src = None
        if code and code in self.items:
            it = self.items[code]
            out["ingredients"] = [self._ing(int(m), "formulary_code") for m in it["mol_ids"].split(";") if m]
            src = ("formulary_item", it["form"], it["route"])
        elif not t:
            out["unresolved_reason"] = "empty"
        elif t in self.nondrug:
            out["unresolved_reason"] = "non_drug"
        elif t in self.brand:
            b = self.brand[t]
            out["ingredients"] = [self._ing(m, "brand") for p, m in self.bmol.items() if p == b["product_id"]]
            src = ("brand", b["form"], b["route"])
        elif t in self.alias:
            out["ingredients"] = [self._ing(self.alias[t], "exact_alias")]
        elif "+" in t and all(light(x) in self.alias for x in t.split("+")):
            ms = sorted({self.alias[light(x)] for x in t.split("+")})
            out["ingredients"] = [self._ing(m, "combination") for m in ms]
            if any(self.mol[m] in SKIN_ONLY for m in ms):
                src = ("line_word", "cream", "topical")  # a listed line word, as the real resolver emits (engine r17)
        else:
            out["unresolved_reason"] = "no_match"
        if out["ingredients"]:
            out["status"] = "resolved"
            if src:
                if not out["form"]:
                    out["form"], out["form_source"] = src[1], src[0]
                if not out["route"]:
                    out["route"] = src[2]
        return out


class FakeEngine:
    def __init__(self, d):
        rel = _rel(d)
        self.table_id, self.refuted = rel["table_id"], rel["refuted"]
        self.pairs = {(int(r["mol_a"]), int(r["mol_b"])): r for r in rows(d, "pairs.csv")}

    @staticmethod
    def _meets(cond, line):
        form, route = line.get("form"), line.get("route")
        if form is None and route is None:
            return None
        if cond == "oral_only":
            return route == "oral"
        if cond == "solid_oral_only":
            return route == "oral" and form in ("tablet", "capsule")
        if cond == "systemic_only":
            return route not in ("topical", "ophthalmic", "otic", "nasal", "vaginal", "rectal")
        if cond == "iv_only":
            return route == "iv"
        return True

    def check(self, lines, context=None):
        alerts, sup, bymol, sp = [], {"insufficient": 0, "form_condition_not_met": 0, "same_line": 0, "local_route": 0}, {}, []
        for ln in lines:
            if ln.get("route") in ("topical", "ophthalmic", "otic"):
                continue
            for ing in ln["ingredients"]:
                bymol.setdefault(ing["mol_id"], (ing["name"], []))[1].append(ln["line_id"])
        n = 0
        for i, la in enumerate(lines):
            for lb in lines[i + 1:]:
                for ia in la["ingredients"]:
                    for ib in lb["ingredients"]:
                        a, b = ia["mol_id"], ib["mol_id"]
                        if a == b:
                            continue
                        n += 1
                        lo, hi = min(a, b), max(a, b)
                        p = self.pairs.get((lo, hi))
                        if not p:
                            continue
                        if la.get("route") in ("topical", "ophthalmic", "otic") or lb.get("route") in ("topical", "ophthalmic", "otic"):
                            sup["local_route"] += 1
                            sp.append({"mol_a": lo, "mol_b": hi, "line_a": la["line_id"], "line_b": lb["line_id"], "grade": p["grade"], "reason": "local_route"})
                            continue
                        if p["grade"] not in RANK:
                            sup["insufficient"] += 1
                            continue
                        note = None
                        if p["form_condition"]:
                            holder = la if any(x["mol_id"] == int(p["form_condition_drug"]) for x in la["ingredients"]) else lb
                            m = self._meets(p["form_condition"], holder)
                            if m is False:
                                sup["form_condition_not_met"] += 1
                                continue
                            if m is None:
                                note = "form unknown: alerted fail-safe"
                        l_lo, l_hi = (la, lb) if a == lo else (lb, la)
                        alerts.append({"id": "%d-%d" % (lo, hi), "line_a": l_lo["line_id"], "line_b": l_hi["line_id"], "mol_a": lo, "mol_b": hi,
                                       "name_a": p["name_a"], "name_b": p["name_b"], "grade": p["grade"], "grade_basis": p["grade_basis"],
                                       "signed": p["signed"] == "true", "rule_ids": [], "policy_id": p["policy_id"], "action": p["action"],
                                       "action_text": p["action_text"], "mechanism": p["mechanism"], "evidence": [],
                                       "form_condition": p["form_condition"], "form_note": note, "review_v": p["review_v"] == "true"})
        alerts.sort(key=lambda x: (RANK[x["grade"]], x["mol_a"], x["mol_b"], x["line_a"], x["line_b"]))
        dups = [{"mol_id": m, "name": nm, "line_ids": ids, "level": "warning"} for m, (nm, ids) in sorted(bymol.items()) if len(ids) > 1]
        return {"table_id": self.table_id, "alerts": alerts, "duplications": dups, "suppressed": sup, "suppressed_pairs": sp, "pairs_checked": n, "timing_ms": 0.0}


def loaders():
    return FakeResolver, FakeEngine
