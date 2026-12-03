"""T6 API SAFETY on the REAL table through /v1/check (the API mutants M4, M5, M6 survived because no pack exercised these):
 (1) options.min_grade filters EXACTLY: for each cut (moderate, major, contraindicated) the alerts returned are exactly the unfiltered alerts at or above the
     cut, and that set equals the one derived from pairs.csv grades (not from the API); the prescription holds a contraindicated, a major and a moderate pair so
     every cut removes something (or keeps everything it should);
 (2) an ambiguous input (penicillin, vitamin ...) is in unresolved[] (never only in resolved[]); and every line whose resolved[] status is not 'resolved' is in unresolved[];
 (3) a combination line with a part that has NO pair rows in the table reports it: in no_interaction_data (today) or in unresolved[] with part_of_line true
     (coming API r9). Never silent. A single-ingredient line with no rows is reported too."""
from .t0_served import served_ok
from .tabledata import Table

CUTS = (("moderate", 2), ("major", 1), ("contraindicated", 0))
RANK = {"contraindicated": 0, "major": 1, "moderate": 2}
AMBIGUOUS = ("penicillin", "vitamin")
COMBOS = ("Aceclofenac+Paracetamol+Serratiopeptidase", "Trypsin+Bromelain+Rutoside+Diclofenac", "Paracetamol+Menthol+Serratiopeptidase")
SINGLE_NO_ROWS = ("serratiopeptidase",)


def _pick(t, mods, grade, used):
    """a (mol_a, mol_b) pair of this exported grade whose preferred names both resolve to exactly themselves, disjoint from `used`."""
    for k, p in sorted(t.pairs.items()):
        if p["grade"] != grade or k[0] in used or k[1] in used or p["form_condition"] or k[0] == k[1]:
            continue
        ok = True
        for m in k:
            r = mods.resolve(t.names[m])
            if r.get("status") != "resolved" or [i["mol_id"] for i in r.get("ingredients") or []] != [m]:
                ok = False; break
        if ok:
            return k
    return None


def run(table_dir, mods, api):
    t = Table(table_dir)
    out = {"name": "T6 API SAFETY", "n": 0, "pass": 0, "fail": 0, "failures": [], "notes": []}

    def chk(ok, what, detail=None):
        out["n"] += 1
        if ok:
            out["pass"] += 1
        else:
            out["fail"] += 1; out["failures"].append({"check": what, "detail": detail})

    # ---- (1) min_grade, each cut
    used, items, picks = set(), [], {}
    for g in ("contraindicated", "major", "moderate"):
        k = _pick(t, mods, g, used)
        chk(k is not None, "found a %s pair whose names resolve exactly" % g)
        if k:
            picks[g] = k; used |= set(k)
            for m in k:
                items.append({"line_id": "L%d" % m, "text": t.names[m], "form": "tablet", "route": "oral"})
    if len(picks) == 3:
        mols = sorted(used)
        expect = {}   # (a,b) -> grade, from pairs.csv for every pair among the six drugs (independent of the API)
        for i, a in enumerate(mols):
            for b in mols[i + 1:]:
                p = t.pairs.get((a, b))
                if p and p["grade"] in RANK:
                    expect[(a, b)] = p["grade"]
        base = api.check_items(items)
        chk(served_ok(base, t.table_id), "min_grade base answer table_id")
        got = {(min(a["mol_a"], a["mol_b"]), max(a["mol_a"], a["mol_b"])): a["grade"] for a in base["alerts"]}
        chk(got == expect, "unfiltered alerts == pairs.csv grades for the %d drugs" % len(mols), {"api": sorted(got.items())[:12], "table": sorted(expect.items())[:12]})
        chk({"contraindicated", "major", "moderate"} <= set(got.values()), "prescription is non-vacuous: has contraindicated, major and moderate alerts", sorted(set(got.values())))
        prev = None
        for cut, rk in CUTS:
            r = api.check_items(items, options={"min_grade": cut})
            g2 = {(min(a["mol_a"], a["mol_b"]), max(a["mol_a"], a["mol_b"])): a["grade"] for a in r["alerts"]}
            want = {k: g for k, g in expect.items() if RANK[g] <= rk}
            chk(g2 == want, "min_grade=%s returns exactly the alerts at or above %s (%d)" % (cut, cut, len(want)), {"api": sorted(g2.items()), "want": sorted(want.items())})
            chk(all(RANK[a["grade"]] <= rk for a in r["alerts"]), "min_grade=%s: no alert below the cut" % cut)
            chk(len(g2) < len(got) or cut == "moderate" and len(g2) == len(got), "min_grade=%s filters (kept %d of %d)" % (cut, len(g2), len(got)))
            if prev is not None:
                chk(len(g2) < prev, "each stricter cut keeps fewer alerts (%s)" % cut, {"kept": len(g2), "previous": prev})
            prev = len(g2)
        r = api.check_items(items, options={"min_grade": "minor"})
        chk(len(r["alerts"]) == len(got), "min_grade=minor keeps every alert (minor is information, never an alert)")

    # ---- (2) ambiguous and every non-resolved line is in unresolved[]
    inputs = [{"line_id": "X%d" % i, "text": s} for i, s in enumerate(AMBIGUOUS + ("xyzzy plugh", "", "water for injection"))]
    r = api.check_items(inputs + [{"line_id": "OK", "text": "warfarin", "form": "tablet", "route": "oral"}])
    un = {u["line_id"]: u for u in r["unresolved"]}
    for i, s in enumerate(AMBIGUOUS):
        row = [x for x in r["resolved"] if x["line_id"] == "X%d" % i][0]
        chk(row.get("status") != "resolved", "'%s' is ambiguous (not resolved to a drug)" % s, {"status": row.get("status"), "reason": row.get("unresolved_reason"), "ing": row.get("ingredients")})
        chk("X%d" % i in un and un["X%d" % i].get("reason"), "'%s' (ambiguous) is in unresolved[] with a reason" % s, {"unresolved": r["unresolved"]})
    notres = {x["line_id"] for x in r["resolved"] if x.get("status") != "resolved"}
    chk(notres == set(un) - {u["line_id"] for u in r["unresolved"] if u.get("part_of_line")}, "every resolved[] line that is not resolved is in unresolved[], and nothing else is",
        {"not_resolved": sorted(notres), "unresolved": sorted(un)})
    chk("OK" not in un, "a resolved line is not in unresolved[]")

    # ---- (3) combination with a part without pair rows, and a single ingredient without rows
    has_rows = {m for k in t.pairs for m in k}
    n_lines_with_part_missing = 0
    for text in COMBOS + SINGLE_NO_ROWS:
        r = api.check_items([{"line_id": "C", "text": text, "form": "tablet", "route": "oral"}])
        res = r["resolved"][0]
        ings = [int(i["mol_id"]) for i in res.get("ingredients") or []] if res.get("status") == "resolved" else []
        missing = [m for m in ings if m not in has_rows]
        nodata = {int(x["mol_id"]) for x in r.get("no_interaction_data") or [] if x.get("line_id") == "C" and x.get("mol_id") is not None}
        part_un = [u for u in r["unresolved"] if u.get("line_id") == "C" and u.get("part_of_line") is True]
        if missing:
            n_lines_with_part_missing += 1
            reported = nodata >= set(missing) or len(part_un) >= len(missing)
            chk(reported, "'%s': ingredient(s) %s have no pair rows and are reported (no_interaction_data, or unresolved[] with part_of_line true)" % (
                text, [t.names[m] for m in missing]), {"missing": missing, "no_interaction_data": r.get("no_interaction_data"), "unresolved": r["unresolved"]})
        else:
            chk(not nodata, "'%s': no ingredient lacks rows, so nothing is reported as no data" % text, {"no_interaction_data": r.get("no_interaction_data")})
    chk(n_lines_with_part_missing >= 2, "non-vacuous: at least 2 lines have a part without pair rows (%d)" % n_lines_with_part_missing)
    out["notes"].append("min_grade cuts moderate/major/contraindicated; ambiguous inputs %s; combinations %s" % (", ".join(AMBIGUOUS), ", ".join(COMBOS)))
    return out
