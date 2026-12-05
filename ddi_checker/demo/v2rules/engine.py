"""Deterministic rule advisor. Pure: no file I/O, no logging, no clock, no randomness.

evaluate(ruleset, request, v1_answer, include_draft=False) -> {"grade_changes": [...], "advisories": [...], ...}

v1_answer is the v1 /v1/check answer (a dict). Fields read: resolved[].line_id/status/ingredients[].mol_id and
alerts[], information[], suppressed_pairs[] (each with mol_a, mol_b, grade where present). Nothing else is read
(in particular not no_row_pairs). Nothing in v1_answer or request is changed. request.options (min_grade,
include_minor) is applied to the output.

Floor rule: a pair is KNOWN only when it has a visible row in alerts, information or suppressed_pairs.
Every other pair (row hidden by options, or no row) has an UNKNOWN floor; an item that contains one is emitted
only at major or contraindicated, never lower.
"""
import itertools
import re

from .schema import BANDS, CONTEXT_KEYS, RANK, ruleset_id, valid_value, is_num, rule_errors, tag_map_error

MAX_COMBOS = 5000
DOSE_MAX = {"mg": 10000.0, "mg/m2": 15000.0}  # per-dose ceiling by unit; amount must be > 0 and <= ceiling
# Dose allowlist: amount, unit (mg or mg/m2 only), then the WHOLE remainder must be exactly one of these phrases
# (single spaces inside, optional surrounding whitespace). Anything else, and any non-ASCII text, is no parse.
_DOSE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(mg/m2|mg)\s+([a-z ]+?)\s*$", re.I | re.A)
_FREQ = {"daily": "daily", "once daily": "daily", "od": "daily", "hs": "daily", "at night": "daily",
         "bd": "bid", "twice daily": "bid", "tds": "tid", "three times daily": "tid",
         "weekly": "weekly", "once weekly": "weekly", "once a week": "weekly", "every week": "weekly"}


def parse_dose(s):
    """v1 item dose string -> {"amount", "unit": "mg"|"mg/m2", "freq"} or None.
    Allowlist: <number> <mg|mg/m2> <one frequency phrase from _FREQ>, nothing else. Any other remainder
    ('not daily', 'daily except sunday', 'per kg', '-kg', '/kg'), any other unit, any non-ASCII character,
    a second number or a missing frequency gives None (no dose condition is met)."""
    if not isinstance(s, str) or not all(ord(c) < 128 for c in s):
        return None
    m = _DOSE.match(s)
    if not m:
        return None
    f = _FREQ.get(m.group(3).lower())
    if f is None:
        return None
    unit, amount = m.group(2).lower(), float(m.group(1))
    if not (0 < amount <= DOSE_MAX[unit]):  # zero, negative or absurd amounts are no parse
        return None
    return {"amount": amount, "unit": unit, "freq": f}


def _clean_context(ctx, line_ids):
    """Keep only context keys with a valid value. Anything else is ignored (never raises)."""
    out = {}
    if not isinstance(ctx, dict):
        return out
    for k in CONTEXT_KEYS:
        if k == "duration_days" or k not in ctx:
            continue
        if valid_value(k, ctx[k]):
            out[k] = ctx[k]
    dd = ctx.get("duration_days")
    if isinstance(dd, dict):
        good = {k: v for k, v in dd.items()
                if isinstance(k, str) and k in line_ids and isinstance(v, int) and not isinstance(v, bool)
                and 1 <= v <= 3650}
        if good:
            out["duration_days"] = good
    return out


def _cond(c, ctx):
    """One context condition. Missing or invalid value = False (never fires)."""
    if not isinstance(c, dict) or c.get("key") not in ctx or c.get("key") == "duration_days":
        return False
    v = ctx[c["key"]]
    if "band_in" in c:
        bands = BANDS.get(c["key"], {})
        return any(b in bands and bands[b][0] <= v < bands[b][1] for b in c["band_in"])
    op, x = c.get("op"), c.get("value")
    try:
        if op == "eq":
            return v == x
        if op == "ne":
            return v != x
        if not (is_num(v) and is_num(x)):
            return False
        return {"lt": v < x, "le": v <= x, "gt": v > x, "ge": v >= x}.get(op, False)
    except TypeError:
        return False


def _dose_ok(cond, dose):
    if cond is None:
        return True
    if dose is None or dose["unit"] != cond.get("unit"):
        return False
    if "freq_any" in cond and dose["freq"] not in cond["freq_any"]:
        return False
    a = dose["amount"]
    return ((("ge" not in cond) or a >= cond["ge"]) and (("gt" not in cond) or a > cond["gt"])
            and (("le" not in cond) or a <= cond["le"]) and (("lt" not in cond) or a < cond["lt"]))


def _dur_ok(cond, line_id, ctx):
    if cond is None:
        return True
    n = ctx.get("duration_days", {}).get(line_id)
    if n is None:
        return False
    return (("ge" not in cond) or n >= cond["ge"]) and (("le" not in cond) or n <= cond["le"])


def _pair(a, b):
    return (a, b) if a < b else (b, a)


def _pid(p):
    return "%d-%d" % p


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _read_v1(v1):
    """lines [(line_id, [mol ids])], visible table grades {pair: grade}, suppressed pair set."""
    lines = []
    for r in (v1.get("resolved") or []) if isinstance(v1, dict) else []:
        if isinstance(r, dict) and r.get("status") == "resolved" and isinstance(r.get("line_id"), str):
            mols = sorted({_int(i.get("mol_id")) for i in (r.get("ingredients") or []) if isinstance(i, dict)} - {None})
            lines.append((r["line_id"], mols))
    grades = {}
    for key in ("alerts", "information"):
        for a in ((v1.get(key) or []) if isinstance(v1, dict) else []):
            if isinstance(a, dict) and _int(a.get("mol_a")) is not None and _int(a.get("mol_b")) is not None \
                    and a.get("grade") in RANK:
                p = _pair(a["mol_a"], a["mol_b"])
                if p not in grades or RANK[a["grade"]] > RANK[grades[p]]:
                    grades[p] = a["grade"]
    supp = set()
    for a in ((v1.get("suppressed_pairs") or []) if isinstance(v1, dict) else []):
        if isinstance(a, dict) and _int(a.get("mol_a")) is not None and _int(a.get("mol_b")) is not None:
            supp.add(_pair(a["mol_a"], a["mol_b"]))
    return lines, grades, supp


def _tags(ruleset, mol):
    t = (ruleset.get("mol_tags") or {}).get(str(mol))
    return t if isinstance(t, list) else ()


def _candidates(ruleset, slot, lines, doses, ctx):
    out = []
    ta, ma = slot.get("tags_any"), slot.get("mols_any")
    want_t = {x for x in ta if isinstance(x, str)} if isinstance(ta, list) else set()
    want_m = {x for x in ma if _int(x) is not None} if isinstance(ma, list) else set()
    for line_id, mols in lines:
        for m in mols:
            if (m in want_m or want_t.intersection(_tags(ruleset, m))) \
                    and _dose_ok(slot.get("dose"), doses.get(line_id)) \
                    and _dur_ok(slot.get("duration_days"), line_id, ctx):
                out.append(m)
    return sorted(set(out))


def _fire(ruleset, rule, lines, doses, ctx, grades):
    """Return the valid slot assignments as sorted molecule tuples (distinct sets only); [] when the rule does
    not fire. A rule acts only on the pairs inside one assignment, never on a union of assignments."""
    tr = rule["trigger"]
    if tr.get("context_all") and not all(_cond(c, ctx) for c in tr["context_all"]):
        return []
    if tr.get("context_any") and not any(_cond(c, ctx) for c in tr["context_any"]):
        return []
    cands = [_candidates(ruleset, s, lines, doses, ctx) for s in tr["drugs"]]
    if not all(cands):
        return []
    n = 1
    for c in cands:
        n *= len(c)
    if n > MAX_COMBOS:
        return []
    out = set()
    for combo in itertools.product(*cands):
        if len(set(combo)) != len(combo):
            continue
        if any(grades.get(_pair(combo[i], combo[j])) is None or RANK[grades[_pair(combo[i], combo[j])]] < RANK[g]
               for i, j, g in tr.get("table_pair_min", [])):
            continue
        out.add(tuple(sorted(combo)))
    return sorted(out)


def evaluate(ruleset, request, v1_answer, include_draft=False):
    """Apply the rule set after the v1 answer. Never below the table, never hides, never raises an exception
    for bad input (bad input = nothing fires).

    Returns {grade_changes, advisories, dropped_lower, dropped_no_row, dropped_options, ruleset_id}.
    dropped_lower = items below a visible table row; dropped_no_row = items below major that touch a pair with no
    visible row (unknown floor); dropped_options = items removed by request.options (min_grade, include_minor).
    The three counters come from a context call: a caller must never log or write them .
    DRAFT rules fire only when include_draft is exactly True. SIGNED rules fire only when signed_by, an ISO
    signed_on and a matching signed_sha256 are present; the rule set id is always computed here."""
    out = {"grade_changes": [], "advisories": [], "dropped_lower": 0, "dropped_no_row": 0, "dropped_options": 0,
           "ruleset_id": None}
    try:
        return _evaluate(ruleset, request, v1_answer, include_draft is True, out)
    except Exception:  # fail to table: an engine bug must never change the answer
        out["grade_changes"], out["advisories"] = [], []
        out["error"] = True
        return out


def _options(request):
    o = request.get("options") if isinstance(request, dict) else None
    o = o if isinstance(o, dict) else {}
    mg = o.get("min_grade")
    return (mg if isinstance(mg, str) and mg in RANK else None), o.get("include_minor") is False


def _evaluate(ruleset, request, v1, include_draft, out):
    rid = ruleset_id(ruleset)  # never taken from the caller
    out["ruleset_id"] = rid
    ids = [r.get("rule_id") for r in ruleset.get("rules") or [] if isinstance(r, dict)]
    if len(ids) != len(set(map(repr, ids))):
        out["refused"] = "duplicate_rule_id"  # even when not validated first: nothing fires
        return out
    if tag_map_error(ruleset):
        out["refused"] = "tag_map_hash"  # the tag map is not the pinned one: nothing fires
        return out
    lines, grades, supp = _read_v1(v1)
    items = (request.get("items") if isinstance(request, dict) else None) or []
    doses = {}
    for it in items:
        if isinstance(it, dict) and isinstance(it.get("line_id"), str):
            d = parse_dose(it.get("dose"))
            if d:
                doses[it["line_id"]] = d
    ctx = _clean_context(request.get("context") if isinstance(request, dict) else None, {l for l, _ in lines})
    min_grade, no_minor = _options(request)
    found = []
    for rule in sorted((r for r in ruleset.get("rules") or [] if isinstance(r, dict)), key=lambda r: str(r.get("rule_id"))):
        status = rule.get("status")
        if not (status == "SIGNED" or (status == "DRAFT" and include_draft)):
            continue
        if rule_errors(rule):
            continue  # unsigned, wrongly signed, softening text, bad types, sub-major effect: never fires
        eff = rule["effect"]
        sev = eff["grade"] if eff["type"] == "raise_to" else eff["severity"]
        draft = rule["status"] != "SIGNED"
        for mols in _fire(ruleset, rule, lines, doses, ctx, grades):
            pairs = [_pair(a, b) for a, b in itertools.combinations(mols, 2)]  # pairs of this assignment only
            if any(p in supp for p in pairs):
                continue  # never speak about a suppressed pair
            rowed = [p for p in pairs if p in grades]
            unknown = len(rowed) < len(pairs)  # a pair with no visible row: hidden by options, or no row
            floor = max((grades[p] for p in rowed), key=lambda g: RANK[g], default=None)
            if floor is not None and RANK[sev] < RANK[floor]:
                out["dropped_lower"] += 1  # never emit below the table
                continue
            if unknown and RANK[sev] < RANK["major"]:
                out["dropped_no_row"] += 1  # unknown floor: major or above only
                continue
            raises = eff["type"] == "raise_to" and floor is not None and RANK[sev] > RANK[floor] and not unknown
            if eff["type"] == "raise_to" and floor is not None and not unknown and not raises:
                continue  # equal to the table: nothing to add
            if (min_grade and RANK[sev] < RANK[min_grade]) or (no_minor and RANK[sev] <= RANK["minor"]):
                out["dropped_options"] += 1  # request.options applies to rule output too
                continue
            found.append((-RANK[sev], rule["rule_id"], mols, {
                "kind": rule["kind"], "pair_ids": [_pid(p) for p in sorted(rowed)], "mol_ids": list(mols),
                "severity": sev, "grade_table": floor, "text": rule["text"],
                "source": ("draft_rule:" if draft else "signed_rule:") + rule["rule_id"],
                "model_id": "rules:%s%s" % (rid[:12], "-draft" if draft else ""),
                "confidence": 1.0, "reviewed": False}, raises))
    found.sort(key=lambda t: (t[0], t[1], t[2]))
    for _, rule_id, _m, adv, raises in found:
        out["advisories"].append(adv)
        if raises:
            out["grade_changes"].append({"rule_id": rule_id, "pair_ids": adv["pair_ids"], "mol_ids": adv["mol_ids"],
                                         "grade_table": adv["grade_table"], "grade_new": adv["severity"]})
    return out
