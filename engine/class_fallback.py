"""Class fallback rules (Veda, class_rules.json, approved by Vinay Bhardwaj 14 Dec 2026).

Used only for a pair with NO row in the pair table (never over a row). Both orders are matched; when several rules
fire, the strictest grade wins and the others are kept under merged_rows. Each alert carries grade_basis
'class_fallback', the rule id, tier, confidence and citations. CR-RENAL-02 is the three-drug rule: it is additive and
fires even when the pair has a row. Tier membership subsets live in grading_policy.json (class_tier_members); the
'when' text of each tier is implemented below, one function per rule.
"""
import re

from . import dose_rules as D
from . import grading as G

ASPIRIN_ANTIPLATELET_MAX = 150.0


class Rules:
    def __init__(self, engine):
        self.e = engine
        nm = G.names(engine)
        self.nm = nm
        self.rules = []
        for r in G.data("class_rules.json")["rules"]:
            sets = {}
            for c in ("class_a", "class_b", "class_c"):
                d = r.get(c)
                if d:
                    sets[c] = nm.many(d.get("ingredients")) | nm.atc(d.get("atc"))
            self.rules.append((r, sets))
        tm = G.policy()["class_tier_members"]
        self.m = {}
        for k, v in tm.items():
            self.m[k] = nm.atc(v) if k.endswith("_atc") else nm.many(v)
        self.aspirin = nm.ids("aspirin")
        self.ketorolac = nm.ids("ketorolac")
        self.diuretic = nm.atc(["C03"])

    def member(self, key, mol):
        return mol in self.m.get(key, ())


def rules(engine):
    r = getattr(engine, "_grading_class_rules", None)
    if r is None:
        r = Rules(engine)
        engine._grading_class_rules = r
    return r


class Ctx:
    """Prescription facts a tier may read."""

    def __init__(self, engine, lines, context):
        self.lines = lines
        self.age = (context or {}).get("age_years") if isinstance(context, dict) else None
        diags = (context or {}).get("diagnoses") if isinstance(context, dict) else None
        # a diagnosis may be written as text ("type 2 diabetes") or as an ICD-10 code (E10 to E14)
        def _diabetic(d):
            return any("diabet" in v.lower() or re.match(r"\s*E1[0-4](?![0-9])", v, re.I)
                       for v in (d.values() if isinstance(d, dict) else [d]) if isinstance(v, str))
        self.diabetes = None if not diags else any(_diabetic(d) for d in diags)
        self.mols = {int(i["mol_id"]) for ln in lines for i in ln.get("ingredients") or []}
        self._asa = "unset"

    def aspirin_total(self, asa_ids):
        if self._asa == "unset":
            tot, seen = 0.0, False
            for ln in self.lines:
                for i in ln.get("ingredients") or []:
                    m = int(i["mol_id"])
                    if m in asa_ids:
                        seen = True
                        d = D.daily_mg(ln, m)
                        if d is None:
                            self._asa = None
                            return None
                        tot += d
            self._asa = tot if seen else None
        return self._asa

    def daily(self, mol):
        from .context_rules import total_daily
        return total_daily(self.lines, mol)


def _tier(rule, name):
    for t in rule["tiers"]:
        if t["tier"] == name:
            return t
    return None


def _pick(rule, x, y, sets, R, ctx):
    """-> (tier name, precipitant, object, context_unknown) or None. x, y in either order."""
    rid = rule["rule_id"]
    A, B = sets.get("class_a", frozenset()), sets.get("class_b", frozenset())
    sym = str(rule.get("direction", "")).startswith("symmetric")
    if rid == "CR-K-01":
        for e_, o_ in ((x, y), (y, x)):
            if R.member("CR-K.eplerenone", e_) and R.member("CR-K.k_partners", o_):
                return "eplerenone_K", o_, e_, False
    if x in A and y in B:
        a, b = x, y
    elif y in A and x in B:
        a, b = y, x
    else:
        return None
    if a == b:
        return None
    asa = R.aspirin
    M = R.member
    if rid == "CR-QT-01":
        dom = R.nm.ids("domperidone")
        if a in dom or b in dom:
            return None
        kr = A
        ka, kb = a in kr, b in kr
        return ("KR+KR" if ka and kb else "KR+PR" if ka or kb else "PR+PR"), a, b, False
    if rid == "CR-QT-02":
        if M("CR-QT-02.label_CI", a):
            return "label_CI", a, b, False
        if M("CR-QT-02.moderate_inhibitor", a):
            return "moderate_inhibitor", a, b, False
        return "caution", a, b, False
    if rid == "CR-SER-01":
        mao, other = (a, b) if a in A else (b, a)
        if M("CR-SER-01.nonselective", mao):
            return "nonselective_MAOI_linezolid_MB", mao, other, False
        if M("CR-SER-01.maob", mao):
            if M("CR-SER-01.maob_opioid_partners", other):
                return "MAOB_opioid_label", mao, other, False
            return "MAOB_antidepressant", mao, other, False
        return "MAOB_antidepressant", mao, other, False
    if rid == "CR-SER-03":
        ss = R.m.get("CR-SSRI_SNRI_atc", frozenset())
        if a in ss and b in ss:
            return None                       # two SSRIs/SNRIs: duplicate type, not this rule
        return "all", a, b, False
    if rid in ("CR-NSAID-01",):
        k, o = (a, b) if a in R.ketorolac else (b, a)
        return "all", k, o, False
    if rid == "CR-NSAID-02":
        if a in asa or b in asa:
            t = ctx.aspirin_total(asa)
            if t is None:
                return "two_NSAIDs", a, b, True
            return ("two_NSAIDs" if t > ASPIRIN_ANTIPLATELET_MAX else "NSAID_plus_low_aspirin"), a, b, False
        return "two_NSAIDs", a, b, False
    if rid in ("CR-BLEED-01", "CR-RENAL-01", "CR-LI-01", "CR-MTX-01") and (a in asa or b in asa):
        t = ctx.aspirin_total(asa)
        if t is not None and t <= ASPIRIN_ANTIPLATELET_MAX:
            return None                       # antiplatelet-dose aspirin is not an NSAID here
    if rid == "CR-BLEED-03":
        anticoag = R.nm.atc(["B01AA", "B01AB", "B01AE", "B01AF"])
        other = b if a in A else a
        return ("anticoagulant" if other in anticoag else "antiplatelet"), a, b, False
    if rid == "CR-CNS-02":
        return ("gabapentinoid" if (M("CR-CNS.gabapentinoids", a) or M("CR-CNS.gabapentinoids", b)) else "other"), a, b, False
    if rid == "CR-CNS-03":
        cns = A | B
        n = sum(1 for m in ctx.mols if m in cns)
        if n >= 3 and isinstance(ctx.age, (int, float)) and ctx.age >= 65:
            return "three_or_more_age65", a, b, False
        return "pair", a, b, False
    if rid == "CR-STAT-01":
        inh, st = a, b
        if M("CR-STAT.simva_lova", st):
            if M("CR-STAT.strong", inh):
                return "simva_lova_strong", inh, st, False
            cap = 10 if M("CR-STAT.simva_cap10", inh) else 20 if M("CR-STAT.simva_cap20", inh) else None
            if cap is None:
                return None
            d = ctx.daily(st)
            if d is None:
                return "simva_over_cap", inh, st, True
            return ("simva_over_cap" if d > cap else "simva_within_cap"), inh, st, False
        if M("CR-STAT.atorva", st):
            if M("CR-STAT.boosted", inh):
                return "atorva_over_cap", inh, st, False
            if M("CR-STAT.atorva_cap20", inh):
                d = ctx.daily(st)
                if d is None:
                    return "atorva_over_cap", inh, st, True
                return ("atorva_over_cap" if d > 20 else "atorva_within_cap"), inh, st, False
            return "atorva_moderate_inhibitor", inh, st, False
        return None
    if rid == "CR-3A4-01":
        if M("CR-3A4.label_CI", b):
            return "label_CI", a, b, False
        return "major", a, b, False
    if rid == "CR-K-01":
        return ("RAAS_trimethoprim" if M("CR-K.trimethoprim", b) else "RAAS_MRA_or_K"), a, b, False
    if rid == "CR-K-02":
        arni = lambda m: M("CR-K2.arni", m)  # noqa: E731
        acei = lambda m: M("CR-K2.acei_atc", m)  # noqa: E731
        arb = lambda m: M("CR-K2.arb_atc", m)  # noqa: E731
        ali = lambda m: M("CR-K2.aliskiren", m)  # noqa: E731
        if (arni(a) and acei(b)) or (arni(b) and acei(a)):
            return "ARNI_ACEI", a, b, False
        if ((ali(a) and arni(b)) or (ali(b) and arni(a))) and ctx.diabetes:
            return "aliskiren_ARNI_diabetes", a, b, False
        if (acei(a) and arb(b)) or (arb(a) and acei(b)) or ali(a) or ali(b):
            return "ACEI_ARB", a, b, False
        return None
    if rid == "CR-HYPO-01":
        hyp = b
        if M("CR-HYPO.su_atc", hyp):
            if M("CR-HYPO.fq_atc", a):
                return "SU_FQ", a, b, False
            if M("CR-HYPO.su_other", a):
                return "SU_other", a, b, False
            return None
        if M("CR-HYPO.insulin_atc", hyp) and M("CR-HYPO.fq_atc", a):
            return "insulin_FQ", a, b, False
        return None
    if rid == "CR-VKA-01":
        return ("warfarin_modulator" if b in R.nm.ids("warfarin") else "other_VKA"), a, b, False
    if rid == "CR-QT-03":
        if any(R.member("CR-QT03.k_sparing", m) for m in ctx.mols):
            return None
        return "all", a, b, False
    if rid == "CR-ACH-01":
        return ("age65" if isinstance(ctx.age, (int, float)) and ctx.age >= 65 else "other"), a, b, False
    if rid == "CR-MTX-01":
        if M("CR-MTX.tmp", a):
            return "TMP_any", a, b, False
        wk = ctx.daily(b)
        # weekly methotrexate: the daily reading of a weekly line is the dosing-day amount
        if M("CR-MTX.ppi_atc", a):
            return ("PPI_high" if wk is None or wk > 25 else None), a, b, wk is None
        if wk is None:
            return "NSAID_high", a, b, True
        return ("NSAID_high" if wk > 25 else "NSAID_low"), a, b, False
    if rid == "CR-LI-01":
        if M("CR-LI.moderate", a):
            return "loop_metronidazole", a, b, False
        return "thiazide_RAAS_NSAID", a, b, False
    if rid == "CR-MISC-03":
        if M("CR-MISC03.major", a):
            return "label_30_50pct_cut", a, b, False
        if a in R.nm.many(["verapamil", "spironolactone", "mirabegron"]):
            return "label_15_30pct_cut", a, b, False
        return "not_in_table_read", a, b, False
    if rid == "CR-MISC-07":
        return ("booster" if M("CR-MISC07.booster", a) and M("CR-MISC07.strong_steroids", b) else "other"), a, b, False
    if rid == "CR-MISC-09":
        d = ctx.daily(a)
        if d is None:
            return "high", a, b, True
        return ("high" if d >= 1300 else "low"), a, b, False
    if rid == "CR-RENAL-02":
        return None                           # three-drug rule: see three_drug()
    # rules whose tiers are 'all' / 'any', or whose first tier is the member rule
    t0 = rule["tiers"][0]["tier"]
    if not sym and not (a in A and b in B):
        return None
    return t0, a, b, False


def fallback(engine, x, y, ctx):
    """-> list of fired-rule records for the unordered pair (x, y), strictest first."""
    R = rules(engine)
    out = []
    for rule, sets in R.rules:
        if rule.get("applies_when") != "no_pair_row":
            continue
        got = _pick(rule, x, y, sets, R, ctx)
        if not got:
            continue
        tname, prec, obj, unknown = got
        t = _tier(rule, tname)
        if t is None:
            continue
        out.append({"rule": rule, "tier": tname, "grade": t["grade"], "precipitant": prec, "object": obj,
                    "context_unknown": unknown})
    out.sort(key=lambda d: G.RANK[d["grade"]])
    return out


def three_drug(engine, ctx, systemic_lines):
    """CR-RENAL-02 over the prescription's systemic lines -> list of (rule, (line, mol) x3)."""
    R = rules(engine)
    out = []
    for rule, sets in R.rules:
        if rule.get("direction") != "three-drug":
            continue
        A, B, Cc = sets.get("class_a", frozenset()), sets.get("class_b", frozenset()), sets.get("class_c", frozenset())
        t = ctx.aspirin_total(R.aspirin)
        def pick(S, skip_asa=False):
            for lid, ings in sorted(systemic_lines, key=lambda x: str(x[0])):
                for m in sorted(ings):
                    if m in S and not (skip_asa and m in R.aspirin and (t is None or t <= ASPIRIN_ANTIPLATELET_MAX)):
                        return lid, m
            return None
        a, b, c = pick(A, True), pick(B), pick(Cc)
        if a and b and c and len({a[1], b[1], c[1]}) == 3:
            out.append((rule, a, b, c))
    return out
