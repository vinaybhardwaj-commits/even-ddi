"""FDA contraindicated-pair cross-check (Veda, 15 Dec 2026; built on Vinay Bhardwaj's approval, no clinician sign-off).

Rule data: engine/data/grading/fda_crosscheck.json (Veda's RC-01..RC-16; see docs/GRADING.md). Flag fda_crosscheck (default on).

- raise: the pair goes up to the rule's grade (contraindicated). A rule may name keep_when branches: a branch whose atoms are ALL
  positively true keeps the current grade (a prophylactic heparin dose stated on the line). A branch with an unknown atom does not
  apply: a raise is fail-safe, so a dose that cannot be read is treated as the dose the label means.
- lower: the pair goes down to the rule's grade. These are the pairs Veda found no source for (or a label that says the
  opposite); the owner approved each lowering, so a lower rule may go below a signed grade when it says overrides_signed.
- add_row: the rule also grades the pair when the table has no row (finerenone has none).
- VR-B2: a regulator-only contraindicated row that a raise rule names is not demoted (grading.floor_and_regulator).
- Label floors raise a contraindicated alert for a pair with no table row (lopinavir + domperidone; Engine._grading_finish).
- CTX-04 (linezolid + low-dose tricyclic at major) no longer applies (engine.context_rules).
Fenofibrate + rosuvastatin is never touched: the owner's no-alert record runs earlier and removes the pair.
"""
import re

from . import dose_rules as D
from . import grading as G
from . import india_practice as IP

NAME = "fda_crosscheck.json"
FLAG = "fda_crosscheck"
BASIS = "fda_crosscheck"


def data():
    return G.data(NAME)


def index(engine):
    """{(min mol, max mol): rule} over the table's molecules."""
    ix = getattr(engine, "_fx_index", None)
    if ix is None:
        nm = G.names(engine)
        ix, unresolved, conflicts = {}, [], []
        for r in data()["rules"]:
            for side in ("a", "b"):
                for n in r[side]:
                    if not nm.ids(n):
                        unresolved.append((r["id"], n))
            for x in nm.many(r["a"]):
                for y in nm.many(r["b"]):
                    if x == y:
                        continue
                    k = (min(x, y), max(x, y))
                    if k in ix and ix[k]["id"] != r["id"]:
                        conflicts.append((k, ix[k]["id"], r["id"]))
                        continue
                    ix[k] = r
        engine._fx_index, engine._fx_unresolved, engine._fx_conflicts = ix, unresolved, conflicts
    return ix


def coverage(engine):
    ix = index(engine)
    return {"rules": len(data()["rules"]), "pairs": len(ix), "unresolved": list(engine._fx_unresolved),
            "conflicts": list(engine._fx_conflicts)}


def rule_for(engine, k):
    if not G.on(FLAG):
        return None
    return index(engine).get((min(k), max(k)))


def vr_b2_exempt(engine, k):
    """A regulator-only contraindicated row that an unconditional raise rule names keeps contraindicated (RC-15)."""
    r = rule_for(engine, k)
    return r is not None and r["action"] == "raise" and r["to"] == "contraindicated" and not r.get("keep_when")


# ---------------------------------------------------------------- unit doses (heparins)
_UNITS = re.compile(r"(?<![\d.])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(k\s*)?(?:iu|i\.u\.|units?)(?![a-z])", re.I)


def units_per_dose(ln):
    """International units in one administration, read from the line's strength or text; None when absent or two differ."""
    rx = ln.get("rx") or {}
    found = set()
    for src in (rx.get("strength"), rx.get("dosage"), rx.get("text"), " ".join(str(w) for w in ln.get("written") or () if w)):
        for m in _UNITS.finditer(str(src or "")):
            v = float(m.group(1).replace(",", "")) * (1000 if m.group(2) else 1)
            found.add(v)
    return found.pop() if len(found) == 1 else None


def _units(c, ref, limit, daily):
    hs = c.holders(ref)
    if not hs:
        return None
    vals = []
    for _, ln in hs:
        u = units_per_dose(ln)
        if u is None:
            vals.append(None)
            continue
        if daily:
            n = D.administrations(ln)
            vals.append(None if n is None else u * n <= limit + 1e-9)
        else:
            vals.append(u <= limit + 1e-9)
    return IP._all(vals)


def atom(c, at):
    if at[0] == "units_daily_le":
        return _units(c, at[1], float(at[2]), True)
    if at[0] == "units_per_dose_le":
        return _units(c, at[1], float(at[2]), False)
    return IP.atom(c, at)


def keeps(c, rule):
    """True when a keep_when branch holds positively (every atom True)."""
    for br in rule.get("keep_when") or ():
        if all(atom(c, at) is True for at in br):
            return True
    return False


def _cits(rule):
    cat = data()["citations"]
    return [{"key": k, "text": cat.get(k, k)} for k in rule.get("citations", [])]


def _stamp(a, rule, before, to):
    a["fda_crosscheck"] = {"rule_id": rule["id"], "rc": rule["rc"], "from": before, "to": to}
    a["source_citation"] = {"basis": BASIS, "rule_id": rule["id"], "citations": _cits(rule)}
    a["rule_ids"] = list(a.get("rule_ids") or []) + [rule["id"]]
    a["action_text"] = rule.get("advice") or rule.get("condition")
    a["text_basis"] = BASIS
    a["action_missing"] = False
    a["action"] = {"contraindicated": "avoid", "major": "review"}.get(to, "monitor")
    G.trail(a, "6_fda_crosscheck", before, to, rule["id"], "FDA cross-check (%s): %s" % (rule["rc"], rule.get("condition") or ""))


def apply(engine, a, by_lid, lines, context):
    """Regrade alert a in place (raise or lower by Veda's FDA cross-check). Returns a."""
    if not G.on(FLAG) or a.get("grade") not in G.RANK:
        return a
    k = (a["mol_a"], a["mol_b"])
    rule = rule_for(engine, k)
    if rule is None:
        return a
    before, to = a["grade"], rule["to"]
    if rule["action"] == "raise":
        if G.RANK[to] >= G.RANK[before]:
            return a                                   # already at or above the rule's grade
        if keeps(IP.Ctx(engine, a, by_lid, lines, context), rule):
            G.trail(a, "6_fda_crosscheck", before, before, rule["id"], "kept: " + (rule.get("condition") or ""))
            return a
        a["grade"] = to
        a.pop("review", None) if a.get("contraindicated_basis") == "regulator_only" else None
        a.pop("contraindicated_basis", None) if a.get("contraindicated_basis") == "regulator_only" else None
    else:
        if G.RANK[to] <= G.RANK[before]:
            return a                                   # already at or below the rule's grade
        signed = G.signed_map(engine).get((min(k), max(k)))
        if signed is not None and G.RANK[to] > G.RANK[signed] and not rule.get("overrides_signed"):
            return a
        a["grade"] = to
        a.pop("label_clause", None)
    _stamp(a, rule, before, to)
    return a


def no_row_rule(engine, x, y):
    """The add_row raise rule for a pair with no table row, or None."""
    r = rule_for(engine, (x, y))
    return r if r is not None and r.get("add_row") and r["action"] == "raise" else None
