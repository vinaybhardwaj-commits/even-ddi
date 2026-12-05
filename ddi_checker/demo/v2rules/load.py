"""Deterministic combination load warnings (kind load_warning). Pure given (tag map, pair grades, names).
No model, no network, no clock, no randomness. Tags come only from load_tags.json (built from the table).

warnings(mol_ids, names, tagmap, pair_grade) -> list of advisories (contract kind load_warning), sorted.
  names: {mol_id: name}; pair_grade(a, b) -> table grade string or None (no row).
Severity = max(major, highest table grade over all pairs among the warning's names): never below the table.
Anticholinergic load needs an ACB list; none is on disk, so it is skipped (tagmap['acb']['available'] is False).
"""
import itertools
import json
import os

GR = ("info", "minor", "moderate", "major", "contraindicated")
BY = "table tags (no model)"
HERE = os.path.dirname(os.path.abspath(__file__))


def load_tagmap(path=None):
    with open(path or os.path.join(HERE, "load_tags.json"), encoding="utf-8") as f:
        return json.load(f)


def _floor(ids, pair_grade):
    top = "major"
    for a, b in itertools.combinations(sorted(ids), 2):
        g = pair_grade(a, b)
        if g in GR and GR.index(g) > GR.index(top):
            top = g
    return top


def _quote(parts):
    """Evidence quote: every drug name is always listed; the rest is shortened, never a name cut. parts = [(name, detail)]."""
    for q in ("; ".join(f"{n}: {d}" for n, d in parts), "; ".join(f"{n}: {d.split('/')[0].split(':')[-1]}" for n, d in parts),
              "; ".join(n for n, _ in parts)):
        if len(q) <= 200:
            return q
    return "; ".join(n for n, _ in parts)


def _ev(src, tag, ids, names, cm):
    return [{"source": src, "id": tag, "quote": _quote([(names[i], "/".join(cm[i])) for i in ids])}]


QT_RANK = {"known": 0, "possible": 1, "conditional": 2}
STRONG_SERO = ("SSRI", "SNRI", "MAOI", "linezolid")


def _qt_cat(why):
    return min((w.split("qt_")[1] for w in why if w.startswith("tag:qt_")), key=QT_RANK.get)


def _list(xs):
    xs = list(xs)
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def warnings(mol_ids, names, tagmap, pair_grade):
    ids = sorted({int(m) for m in mol_ids})
    cl = tagmap["classes"]
    members = {c: {i: cl[c]["mol_ids"][str(i)] for i in ids if str(i) in cl[c]["mol_ids"]} for c in cl}
    out = []

    def emit(kind, inv, text, cname):
        inv = sorted(inv)
        out.append({"kind": "load_warning", "load_kind": kind, "names": [names[i] for i in inv], "mol_ids": inv,
                    "severity": _floor(inv, pair_grade), "grade_table": None, "text": text,
                    "evidence": _ev("table tags", cname, inv, names, members[cname]), "by": BY, "seconds": 0.0})

    q = members["qt"]
    cats = {i: _qt_cat(w) for i, w in q.items()}
    if len(q) >= 3 and "known" in cats.values():
        desc = "; ".join(f"{names[i]} ({cats[i]} risk)" for i in sorted(q))
        emit("qt_load", q, f"{len(q)} QT-prolonging drugs together, at least one with "
             f"known risk of torsades (QT tags carried in the table): {desc}. Additive QT risk. Check QTc, potassium and magnesium.", "qt")
    nsd, rasd, dd = members["nsaid"], {**members["ace_inhibitor"], **members["arb"]}, members["diuretic"]
    tw = [(n, r, d) for n in nsd for r in rasd for d in dd if len({n, r, d}) == 3]
    if tw:
        inv = {i for t in tw for i in t}
        out_ev = [{"source": "table tags", "id": "nsaid + ace_inhibitor/arb + diuretic",
                   "quote": _quote([(names[i], "/".join(c for c in ("nsaid", "ace_inhibitor", "arb", "diuretic")
                                                        if i in members[c])) for i in sorted(inv)])}]
        out.append({"kind": "load_warning", "load_kind": "triple_whammy", "names": [names[i] for i in sorted(inv)],
                    "mol_ids": sorted(inv), "severity": _floor(inv, pair_grade), "grade_table": None,
                    "text": "NSAID with an ACE inhibitor or ARB and a diuretic (triple whammy): risk of acute kidney injury. "
                            "Check kidney function and hydration.", "evidence": out_ev, "by": BY, "seconds": 0.0})
    s = members["serotonergic"]
    ssub = {i: cl["serotonergic"]["sub"][str(i)] for i in s}
    if len(s) >= 2 and (len(set(ssub.values())) >= 2 or set(ssub.values()) & set(STRONG_SERO)):
        emit("serotonergic_load", s, f"{len(s)} serotonergic drugs together ({_list(sorted(set(ssub.values())))}): risk of serotonin syndrome. "
             "Watch for agitation, tremor, sweating, fever and clonus.", "serotonergic")
    c = members["cns_depressant"]
    if len(c) >= 3:
        present = sorted({cl["cns_depressant"]["sub"][str(i)] for i in c})
        emit("cns_depressant_load", c, f"{len(c)} CNS-depressant drugs together ({_list(present)}): additive sedation and "
             "respiratory depression.", "cns_depressant")
    b = members["bleeding"]
    if len(b) >= 3:
        bp = _list(sorted({cl["bleeding"]["sub"][str(i)] for i in b}))
        emit("bleeding_load", b, f"{len(b)} drugs that raise bleeding risk together ({bp}): additive bleeding risk. Check for bleeding and consider gastric protection.", "bleeding")
    # anticholinergic load (ACB sum >= 3): skipped, no ACB list on disk (tagmap['acb']['available'] False)
    out.sort(key=lambda a: (-GR.index(a["severity"]), a["load_kind"]))
    return out
