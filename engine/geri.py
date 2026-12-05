"""Three-valued evaluator of the declarative geriatric rules (V4 data pack). Pure standard library.

A case is {"as_of": "YYYY-MM-DD", "patient": {...}, "prescription": [{"mol_id": str, ...}]}.
all: any false -> false, else any unknown -> unknown. any: any true -> true, else any unknown -> unknown.
An unknown result is "needs" with the input names, never silent. `patient["diagnoses_unread"]` true means that a
diagnosis sent could not be mapped: a concept that is not listed is then unknown, not absent.
"""
import datetime
import operator

T, F, U = "true", "false", "unknown"
OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge, "==": operator.eq,
       "in": lambda a, b: a in b, "not_in": lambda a, b: a not in b}


def _ev(n, patient, rx, as_of, self_id):
    """-> (value, missing)"""
    if "all" in n or "any" in n:
        k = "all" if "all" in n else "any"
        rs = [_ev(x, patient, rx, as_of, self_id) for x in n[k]]
        stop, other = (F, T) if k == "all" else (T, F)
        if any(v == stop for v, _ in rs):
            return stop, []
        m = [i for v, mm in rs if v == U for i in mm]
        return (U, m) if m else (other, [])
    if "not" in n:
        v, m = _ev(n["not"], patient, rx, as_of, self_id)
        return {T: F, F: T}.get(v, U), m
    if "drug_present_any" in n:
        return (T if any(i in rx for i in n["drug_present_any"]) else F), []
    if "count_present" in n:
        q, yes, maybe = n["count_present"], 0, []
        for i in q["of"]:
            if i not in rx:
                continue
            v, m = T, []
            if i in q.get("member_requires", {}):
                v, m = _ev(q["member_requires"][i], patient, rx, as_of, i)
                if v == F:
                    continue
            if q.get("scheduled_only"):
                p = rx[i].get("prn")
                if p is True:
                    continue
                if p is None:
                    v, m = U, m + ["prn:" + i]
            if v == T:
                yes += 1
            else:
                maybe.append(m)
        if yes >= q["at_least"]:
            return T, []
        if yes + len(maybe) >= q["at_least"]:
            return U, [i for m in maybe for i in m]
        return F, []
    i = n["input"]
    of = self_id if n.get("of") == "$self" else n.get("of")
    if i == "duration_days":
        s = rx.get(of, {}).get("start_date")
        if s is None:
            return U, ["start_date:%s" % of]
        val = (datetime.date.fromisoformat(as_of) - datetime.date.fromisoformat(s)).days
    elif i in ("daily_dose", "route", "prn", "release"):
        d = rx.get(of, {})
        val = d.get(i)
        if val is None:
            return U, ["%s:%s" % (i, of)]
        if i == "daily_dose" and d.get("dose_unit") != n["unit"]:
            return U, ["%s:%s in %s" % (i, of, n["unit"])]
    elif i.startswith("flag:"):
        val = (patient.get("flags") or {}).get(i[5:])
        if val is None:
            return U, [i]
    else:
        val = patient.get(i)
        if val is None:
            return U, [i]
    if n["op"] == "has_any":
        if set(val) & set(n["value"]):
            return T, []
        return (U, [i]) if patient.get("diagnoses_unread") else (F, [])
    return (T if OPS[n["op"]](val, n["value"]) else F), []


def evaluate(rule, case):
    """-> dict(status = not_applicable | not_met | needs | fires)"""
    rx = {d["mol_id"]: d for d in case["prescription"]}
    patient, as_of = case["patient"], case["as_of"]
    trig = [d["mol_id"] for d in rule["drugs"]]
    kind = rule["trigger"]
    if kind == "all_listed_present" and not all(i in rx for i in trig):
        return {"status": "not_applicable"}
    if kind == "any_listed_present" and not any(i in rx for i in trig):
        return {"status": "not_applicable"}
    if kind == "any_drug" and not rx:
        return {"status": "not_applicable"}
    selves = sorted(rx) if kind == "any_drug" else [trig[0] if trig else None]
    if rule["kind"] == "score_sum":
        _, m = _ev(rule["condition"], patient, rx, as_of, None)
        total = sum(rule["scores"].get(i, 0) for i in rx)
        unscored = sorted(i for i in rx if i not in rule["scores"])
        base = {"score_total_lower_bound": total, "unscored_molecules": unscored}
        a, am = _ev(rule["age_gate"], patient, rx, as_of, None)
        if a == F:
            return dict(base, status="not_met")
        if total >= rule["threshold"]:
            if a != T:
                return dict(base, status="needs", needs=am or m)
            return dict(base, status="fires", recommendation=rule["recommendation"])
        return dict(base, status="not_met", incomplete=bool(unscored))
    out = []
    for s in selves:
        v, m = _ev(rule["condition"], patient, rx, as_of, s)
        if v == T and rule.get("tiers"):
            for t in rule["tiers"]:
                tv, tm = _ev(t["when"], patient, rx, as_of, s)
                if tv == T:
                    return {"status": "fires", "recommendation": t["recommendation"]}
                if tv == U:
                    return {"status": "needs", "needs": sorted(set(tm)),
                            "note": "criterion met; recommendation tier undecided"}
            return {"status": "needs", "needs": ["tier undecidable"]}
        out.append((v, m))
    if any(v == T for v, _ in out):
        return {"status": "fires", "recommendation": rule["recommendation"]}
    mm = sorted({i for v, m in out if v == U for i in m})
    return {"status": "needs", "needs": mm} if mm else {"status": "not_met"}
