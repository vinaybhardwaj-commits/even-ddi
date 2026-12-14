"""India-practice regrade (Veda's regrade of 385 pairs, shipped on the owner's say-so: Vinay Bhardwaj, 14 Dec 2026, no clinician review).

Rule data: engine/data/grading/india_practice.json (built from Veda's list; see docs/GRADING.md). A rule has a pair (names),
the grade it lowers to, and branches: [{when: [atoms], grade}]. The first branch whose atoms are ALL true decides. An atom that
cannot be checked (dose unreadable, age or eGFR absent, no diagnoses list, no specialty) is UNKNOWN and keeps the current grade.
A rule never raises a grade. grade null = no alert (the pair goes to suppressed_pairs, reason india_practice_no_alert).
The locked contraindicated list is never touched; a pair with a signed grade is lowered at most to that grade and never removed; flag india_practice_regrade (default on).
"""
import re

from . import dose_rules as D
from . import grading as G

NAME = "india_practice.json"
REASON = "india_practice_no_alert"
T, F, U = True, False, None

_LOCAL = re.compile(r"(?<![a-z])(?:creams?|ointments?|oint|gels?|lotions?|drops?|eyes?|ears?|nasal|nose|sprays?|vaginal|pessary|pessaries|"
                    r"inhal\w*|rotacaps?|respules?|nebuli[sz]\w*|mdi|dpi|puffs?|shampoo|paint|mouthwash|gargle|topical|skin|"
                    r"transdermal|lozenges?|troche|swabs?)(?![a-z])|\d\s*%", re.I)
_NOT_LOCAL = re.compile(r"(?<![a-z])(?:tablets?|tabs?|capsules?|caps?|inj\w*|iv|im|infusion|ampoules?|vials?|syrup|suspension|susp)(?![a-z])", re.I)
_GELCAP = re.compile(r"gel[\s-]?caps?|softgels?|gelcaps?", re.I)
_INJ = re.compile(r"(?<![a-z])(?:inj\w*|iv|im|infusion|ampoules?|vials?|intravenous|intramuscular|subcutaneous)(?![a-z])", re.I)
_LIQUID = re.compile(r"(?<![a-z])(?:solution|syrup|liquid|suspension|susp|drops?|sachets?|elixir|\d+\s*ml)(?![a-z])", re.I)
_SOLID = re.compile(r"(?<![a-z])(?:tablets?|tabs?|capsules?|caps?|er|sr|xl|cr|retard)(?![a-z])", re.I)
_SINGLE = re.compile(r"(?<![a-z])(?:stat|single dose|one dose|1 dose|once only|one time|only once|kit|sos|single)(?![a-z])", re.I)
_STATINS = ("atorvastatin", "rosuvastatin", "simvastatin", "pravastatin", "pitavastatin", "lovastatin", "fluvastatin")


def data():
    return G.data(NAME)


# ---------------------------------------------------------------- the index
def _lists(engine):
    m = getattr(engine, "_ip_lists", None)
    if m is None:
        nm = G.names(engine)
        m = {k: nm.many(v) for k, v in data()["lists"].items()}
        m["qt_known_risk"] = nm.many(G.policy()["context"]["qt_known_risk"])
        engine._ip_lists = m
    return m


def index(engine):
    """{(min mol, max mol): rule} over the table's molecules; conflicts (two rules, one pair) are kept in engine._ip_conflicts."""
    ix = getattr(engine, "_ip_index", None)
    if ix is None:
        nm = G.names(engine)
        ix, conflicts, unresolved, owner = {}, [], [], []
        own = [(nm.many(o["a"]), nm.many(o["b"])) for o in G.policy().get("owner_no_alert_pairs", {}).values()]
        for r in data()["rules"]:
            A, B = nm.many(r["a"]), nm.many(r["b"])
            if not A or not B:
                unresolved.append(r["id"])
                continue
            for x in A:
                for y in B:
                    if x == y:
                        continue
                    k = (min(x, y), max(x, y))
                    if any((x in P and y in Q) or (y in P and x in Q) for P, Q in own):
                        owner.append(r["id"])           # the owner's own no-alert record (its own flag) decides this pair
                        continue
                    if k in ix and ix[k]["id"] != r["id"]:
                        conflicts.append((k, ix[k]["id"], r["id"]))
                        continue
                    ix[k] = r
        engine._ip_index, engine._ip_conflicts, engine._ip_unresolved, engine._ip_owner = ix, conflicts, unresolved, sorted(set(owner))
    return ix


def coverage(engine):
    """{rules, pairs, unresolved: [rule ids with a name the table does not know], conflicts}"""
    ix = index(engine)
    return {"rules": len(data()["rules"]), "pairs": len(ix), "unresolved": list(engine._ip_unresolved),
            "conflicts": list(engine._ip_conflicts), "owner_decision": list(engine._ip_owner)}


# ---------------------------------------------------------------- the atoms
class Ctx:
    def __init__(self, engine, a, by_lid, lines, context):
        self.e = engine
        self.k = (a["mol_a"], a["mol_b"])
        la, lb = by_lid.get(str(a["line_a"])), by_lid.get(str(a["line_b"]))
        self.pair_lines = [x for x in (la, lb) if x is not None]
        self.lines = [ln for ln in lines if ln.get("item_status") not in ("stopped", "held")]
        self.context = context if isinstance(context, dict) else {}
        self.lists = _lists(engine)
        self.nm = G.names(engine)

    def ids(self, ref):
        if ref.startswith("@"):
            return self.lists.get(ref[1:], frozenset())
        out = set()
        for p in ref.split("|"):
            out |= self.nm.ids(p)
        return frozenset(out)

    def holders(self, ref):
        """[(mol, line)] of the pair's molecules that ref names, each with the line of the pair that holds it."""
        ids = self.ids(ref)
        out = []
        for m in self.k:
            if m in ids:
                for ln in self.pair_lines:
                    if any(int(i["mol_id"]) == m for i in ln.get("ingredients") or []):
                        out.append((m, ln))
                        break
        return out

    def active_mols(self, minus=()):
        s = set()
        for ln in self.lines:
            for i in ln.get("ingredients") or []:
                s.add(int(i["mol_id"]))
        return s - set(minus)


def _text(ln):
    rx = ln.get("rx") or {}
    return " ".join(str(x) for x in (rx.get("text"), rx.get("brand"), rx.get("generic"), rx.get("strength"), rx.get("dosage"), ln.get("form"), ln.get("route"),
                                     " ".join(str(w) for w in ln.get("written") or () if w)) if x)


def _all(vals):
    if any(v is F for v in vals):
        return F
    if any(v is U for v in vals):
        return U
    return T if vals else U


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.strip())
        except ValueError:
            return None
    return None


def is_local(ln):
    """Positive evidence that the line is a local form: the engine's known local kind, a local route or form, or local words."""
    from .core import line_local_kind
    fs = ln.get("form_source") or "none"
    form, route = ln.get("form"), ln.get("route")
    try:
        if line_local_kind(ln.get("form_word") or form if fs == "line_word" else form, route, fs):
            return True
    except Exception:  # noqa: BLE001 - a form the engine cannot classify is not evidence
        pass
    t = _GELCAP.sub(" ", _text(ln))
    if _INJ.search(t):
        return False
    if _LOCAL.search(t):
        return not (_NOT_LOCAL.search(t) and str(form or "").lower() in ("tablet", "capsule"))
    return False


def _daily(c, ref, mg, strict=False):
    hs = c.holders(ref)
    if not hs:
        return U
    out = []
    for m, ln in hs:
        from .context_rules import total_daily
        once = any(n in (c.e.mol_names.get(m) or "").lower() for n in _STATINS)
        d = total_daily(c.lines, m, ln, once_daily=once)
        out.append(U if d is None else (d < mg if strict else d <= mg + 1e-9))
    return _all(out)


def atom(c, at):
    n = at[0]
    if n in ("daily_le", "daily_lt"):
        return _daily(c, at[1], float(at[2]), strict=(n == "daily_lt"))
    if n in ("per_dose_le", "per_dose_eq"):
        hs = c.holders(at[1])
        if not hs:
            return U
        vals = []
        for m, ln in hs:
            d = D.per_dose_mg(ln, m)
            vals.append(U if d is None else (d <= float(at[2]) + 1e-9 if n == "per_dose_le" else abs(d - float(at[2])) < 1e-6))
        return _all(vals)
    if n == "admin_eq":
        hs = c.holders(at[1])
        if not hs:
            return U
        return _all([U if D.administrations(ln) is None else D.administrations(ln) == int(at[2]) for _, ln in hs])
    if n == "weekly_le":
        hs = c.holders(at[1])
        if not hs:
            return U
        vals = []
        for m, ln in hs:
            rx = ln.get("rx") or {}
            per, weekly, refused = D.dose6.frequency(str(rx.get("frequency") or rx.get("text") or ""))
            d = D.per_dose_mg(ln, m)
            if not weekly or per is None or d is None:
                vals.append(U)
            else:
                vals.append(d * per * 7 <= float(at[2]) + 1e-9)
        return _all(vals)
    if n == "age_lt" or n == "age_ge":
        age = _num(c.context.get("age_years"))
        if age is None:
            return U
        return age < float(at[1]) if n == "age_lt" else age >= float(at[1])
    if n == "egfr_ge":
        e = _num(c.context.get("egfr"))
        if e is None:
            e = _num(c.context.get("crcl"))
        return U if e is None else e >= float(at[1])
    if n == "local":
        hs = c.holders(at[1])
        return _all([is_local(ln) for _, ln in hs]) if hs else F
    if n == "local_any":
        return T if any(is_local(ln) for ln in c.pair_lines) else F
    if n == "oral":
        hs = c.holders(at[1])
        return _all([not is_local(ln) and not _INJ.search(_text(ln)) for _, ln in hs]) if hs else U
    if n in ("liquid", "solid"):
        hs = c.holders(at[1])
        vals = []
        for _, ln in hs:
            t = _text(ln)
            liq, sol = bool(_LIQUID.search(t)), bool(_SOLID.search(t))
            if liq == sol:
                vals.append(U)
            else:
                vals.append(liq if n == "liquid" else sol)
        return _all(vals) if hs else U
    if n == "course_le":
        hs = c.holders(at[1])
        if not hs:
            return U
        vals = []
        for _, ln in hs:
            d = G.duration_days(ln.get("duration"))
            vals.append(U if d is None else d <= float(at[2]))
        return _all(vals)
    if n == "single_dose":
        hs = c.holders(at[1])
        if not hs:
            return U
        vals = []
        for _, ln in hs:
            t = _text(ln) + " " + str(ln.get("duration") or "")
            dd = G.duration_days(ln.get("duration"))
            adm = D.administrations(ln)
            if _SINGLE.search(t) or dd == 1 or (dd is None and adm == 1 and re.search(r"(?<![a-z])(?:once|stat|1\s*day)(?![a-z])", t, re.I)):
                vals.append(T)
            elif (dd is not None and dd > 1) or (adm is not None and adm > 1):
                vals.append(F)
            else:
                vals.append(U)
        return _all(vals)
    if n == "no_other_qt":
        return c.active_mols(c.k).isdisjoint(c.lists.get("qt_known_risk", frozenset()))
    if n == "no_drug":
        return c.active_mols(c.k).isdisjoint(c.ids(at[1]))
    if n == "no_cns3":
        return c.active_mols(c.k).isdisjoint(c.lists.get("cns_depressant", frozenset()))
    if n in ("no_dx", "no_dx_lenient"):
        dx = c.context.get("diagnoses")
        if not isinstance(dx, (list, tuple)):
            return T if n == "no_dx_lenient" else U
        h = data()["history"][at[1]]
        for x in dx:
            for v in (x.values() if isinstance(x, dict) else [x]):
                if not isinstance(v, str):
                    continue
                text = re.sub(r"[^a-z0-9 ]", "", v.lower())
                code = re.sub(r"[^A-Z0-9]", "", v.upper())
                if any(code.startswith(c) for c in h["codes"]) or any(w in text for w in h["words"]):
                    return F
        return T
    if n == "specialty":
        sp = c.context.get("specialty")
        if isinstance(sp, (list, tuple)):
            sp = " ".join(str(x) for x in sp)
        if not isinstance(sp, str) or not sp.strip():
            return U
        s = sp.lower()
        return any(w in s for w in data()["specialty_words"])
    if n == "no_words":
        hs = c.holders(at[1])
        return _all([not re.search(at[2], _text(ln), re.I) for _, ln in hs]) if hs else U
    return U


def decide(c, rule):
    """(grade or None, taken) - taken False = keep the current grade. First branch whose atoms are all true wins; a branch
    with an unknown atom (and none false) stops the search: the answer cannot be given."""
    for br in rule["branches"]:
        vals = [atom(c, at) for at in br["when"]]
        if any(v is F for v in vals):
            continue
        if any(v is U for v in vals):
            return None, False
        return br["grade"], True
    return None, False


def apply(engine, a, by_lid, lines, context):
    """Regrade alert a in place. Returns "removed" when the layer's answer is no alert, else a."""
    if not G.on("india_practice_regrade"):
        return a
    k = (a["mol_a"], a["mol_b"])
    key = (min(k), max(k))
    rule = index(engine).get(key)
    if rule is None or a.get("grade") not in G.RANK:
        return a
    if G._locked_floor(engine, k):
        return a
    c = Ctx(engine, a, by_lid, lines, context)
    to, taken = decide(c, rule)
    if not taken:
        return a
    before = a["grade"]
    if to is not None and G.RANK[to] <= G.RANK[before]:
        return a                                    # never raise, never repeat
    signed = G.signed_map(engine).get(key)
    if signed is not None and (to is None or G.RANK[to] > G.RANK[signed]):
        return a                                    # a signed pair: lowered at most to its signed grade, never removed
    note = "India-practice regrade: " + (rule.get("condition") or "").strip()
    cits = [{"key": ck, "text": data()["citations"].get(ck, ck)} for ck in rule.get("citations", [])]
    a["india_practice"] = {"rule_id": rule["id"], "from": before, "to": to or "none"}
    a["source_citation"] = {"basis": "india_practice", "rule_id": rule["id"], "citations": cits}
    a["rule_ids"] = list(a.get("rule_ids") or []) + [rule["id"]]
    G.trail(a, "6_india_practice", before, to or "none", rule["id"], note)
    if to is None:
        a["_ip_removed"] = rule
        return "removed"
    a["grade"] = to
    a["action_text"] = rule.get("advice") or rule.get("note") or note
    a["text_basis"] = "india_practice"
    a["action"] = "review" if to == "major" else "monitor"
    a["action_missing"] = False
    return a
