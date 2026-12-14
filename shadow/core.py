"""Replay logic. Uses the resolver and engine ONLY through PRODUCT-INTERFACES calls:
resolver.resolve(text, code, form, route) and engine.check(lines). Grades are never recomputed."""
from collections import defaultdict

from .guard import clean

GRADES = ("contraindicated", "major", "moderate", "minor")
RANK = {g: i for i, g in enumerate(GRADES)}
FAILSAFE_MARK = "fail-safe"


class CachedResolver:
    def __init__(self, resolver):
        self.r, self.cache = resolver, {}

    def resolve(self, text, code=None, form=None, route=None):
        k = (text, code, form, route)
        if k not in self.cache:
            self.cache[k] = self.r.resolve(text, code=code, form=form, route=route)
        return self.cache[k]


def _usable(res):
    return res.get("status") == "resolved" and bool(res.get("ingredients"))


def _line(line_id, res, dose=None):
    """Engine line from a resolution. Engine r17: a missing form_source is 'none', so the resolver's form_source is always carried."""
    ln = {"line_id": line_id, "ingredients": res["ingredients"], "form": res.get("form"),
          "route": res.get("route"), "dose": dose, "form_source": res.get("form_source") or "none"}
    if res.get("form_word"):
        ln["form_word"] = res["form_word"]
    return ln


def unchecked_reasons(*results):
    """Reasons of the resolver's unchecked_parts (a part of an item that could not be checked) over the given resolutions."""
    return [u.get("reason") or "unchecked" for r in results for u in (r.get("unchecked_parts") or [])]


# Cost line: what a known LOCAL form would do to an alert that exists only because the form is unknown.
PROBES = (("skin", "cream", "topical"), ("eye", "eye drops", "ophthalmic"), ("ear", "ear drops", "otic"))


def form_unknown_cost(engine, la, lb, alert):
    """-> (form_known_false, silenced_if_local_known, kinds). The alert's own pair is re-checked with ONE line given a
    structured local form (form_source request); silenced = the pair no longer alerts. Grades are never recomputed here."""
    if alert.get("form_known", True):
        return False, False, []
    kinds = []
    for kind, form, route in PROBES:
        for i in (0, 1):
            ls = [dict(la), dict(lb)]
            ls[i].update(form=form, route=route, form_source="request")
            ls[i].pop("form_word", None)
            if not any(x["id"] == alert["id"] for x in engine.check(ls).get("alerts", [])):
                kinds.append(kind)
                break
    return True, bool(kinds), kinds


def is_failsafe(alert):
    return bool(alert.get("form_condition")) and FAILSAFE_MARK in (alert.get("form_note") or "")


def top_alert(alerts):
    """Highest grade alert; ties keep engine order (already sorted)."""
    best = None
    for a in alerts:
        if a["grade"] in RANK and (best is None or RANK[a["grade"]] < RANK[best["grade"]]):
            best = a
    return best


def _add_suppressed(tot, sup):
    for k, v in (sup or {}).items():
        tot[k] += v


def dup_level(dups):
    """'warning' if any duplication is between systemic lines, else 'info' ; older engines have no level."""
    lv = {d.get("level", "warning") for d in dups}
    return "warning" if "warning" in lv else "info"


def silent_reason(chk):
    s, sp = chk.get("suppressed", {}), chk.get("suppressed_pairs") or []
    return ("local_route" if s.get("local_route") or any(x.get("reason") == "local_route" for x in sp) else
            "duplicate" if chk.get("duplications") else
            "insufficient" if s.get("insufficient") else
            "form_condition_not_met" if s.get("form_condition_not_met") else
            "condition_not_met" if _flagged(chk) else "absent")


def _flagged(chk):
    return any(x.get("state") == "flagged_ungraded" for x in chk.get("ungraded_pairs") or [])


def replay_pairs(rows, resolver, engine):
    """Form B. Each row is one pair-instance group of n instances; a row counts once at its highest-grade alert."""
    res = CachedResolver(resolver)
    out = {"alerting": [], "silent_rows": [], "unresolved_pairs": [], "duplicates": [], "by_grade": defaultdict(int),
           "failsafe_n": 0, "failsafe_rows": 0, "unresolved_names": defaultdict(lambda: {"n": 0, "reasons": set(), "rows": 0}),
           "suppressed": defaultdict(int), "rows_checked": 0, "n_total": 0, "n_checked": 0, "n_no_alert": 0,
           "n_unresolved": 0, "n_duplicate": 0, "table_ids": set(),
           "n_not_checked_part": 0, "not_checked_part_rows": [], "alert_with_unchecked_n": 0,
           "cost": {"rows": 0, "n": 0, "silenced_rows": 0, "silenced_n": 0, "pairs": []}}
    for r in rows:
        out["n_total"] += r["n"]
        ra, rb = res.resolve(r["drug_a"]), res.resolve(r["drug_b"])
        bad = [(r[k], x) for k, x in (("drug_a", ra), ("drug_b", rb)) if not _usable(x)]
        if bad:
            out["n_unresolved"] += r["n"]
            ub = {b[0] for b in bad}
            out["unresolved_pairs"].append({"drug_a": clean(r["drug_a"], r["drug_a"] in ub), "drug_b": clean(r["drug_b"], r["drug_b"] in ub), "n": r["n"],
                                            "unresolved": [clean(b[0], True) for b in bad]})
            for name, x in bad:
                u = out["unresolved_names"][clean(name, True)]
                u["n"] += r["n"]
                u["rows"] += 1
                u["reasons"].add(x.get("unresolved_reason") or "unresolved")
            continue
        la, lb = _line("A", ra), _line("B", rb)
        chk = engine.check([la, lb])
        unc = unchecked_reasons(ra, rb)
        out["rows_checked"] += 1
        out["n_checked"] += r["n"]
        out["table_ids"].add(chk.get("table_id"))
        _add_suppressed(out["suppressed"], chk.get("suppressed"))
        if chk.get("duplications"):
            out["n_duplicate"] += r["n"]
            out["duplicates"].append({"drug_a": clean(r["drug_a"]), "drug_b": clean(r["drug_b"]), "n": r["n"],
                                      "mols": [d["name"] for d in chk["duplications"]],
                                      "level": dup_level(chk["duplications"])})
        a = top_alert(chk.get("alerts", []))
        if a is None:
            why = silent_reason(chk)
            if unc and why == "absent":
                # a part of an item could not be checked: "no table row" is NOT "no interaction" 
                out["n_not_checked_part"] += r["n"]
                out["not_checked_part_rows"].append({"drug_a": clean(r["drug_a"]), "drug_b": clean(r["drug_b"]), "n": r["n"], "reasons": sorted(set(unc))})
                out["silent_rows"].append({"drug_a": clean(r["drug_a"]), "drug_b": clean(r["drug_b"]), "n": r["n"], "reason": "not_checked"})
                continue
            out["n_no_alert"] += r["n"]
            out["silent_rows"].append({"drug_a": clean(r["drug_a"]), "drug_b": clean(r["drug_b"]), "n": r["n"], "reason": why})
            continue
        if unc:
            out["alert_with_unchecked_n"] += r["n"]
        out["by_grade"][a["grade"]] += r["n"]
        fk_false, silenced, kinds = form_unknown_cost(engine, la, lb, a)
        if fk_false:
            c = out["cost"]
            c["rows"] += 1
            c["n"] += r["n"]
            if silenced:
                c["silenced_rows"] += 1
                c["silenced_n"] += r["n"]
                c["pairs"].append({"drug_a": clean(r["drug_a"]), "drug_b": clean(r["drug_b"]), "n": r["n"], "grade": a["grade"], "kinds": kinds})
        fs = is_failsafe(a)
        if fs:
            out["failsafe_n"] += r["n"]
            out["failsafe_rows"] += 1
        out["alerting"].append({"drug_a": clean(r["drug_a"]), "drug_b": clean(r["drug_b"]), "n": r["n"], "grade": a["grade"],
                                "action_text": a.get("action_text", ""), "grade_basis": a.get("grade_basis", ""),
                                "pair": a["id"], "name_a": a["name_a"], "name_b": a["name_b"],
                                "signed": a.get("signed"), "form_condition": a.get("form_condition") or "",
                                "failsafe": fs, "form_known": a.get("form_known"), "n_alerts_in_row": len(chk["alerts"])})
    out["cost"]["pairs"].sort(key=lambda x: (-x["n"], x["drug_a"], x["drug_b"]))
    out["alerting"].sort(key=lambda x: (-x["n"], RANK[x["grade"]], x["drug_a"], x["drug_b"]))
    out["unresolved_pairs"].sort(key=lambda x: (-x["n"], x["drug_a"], x["drug_b"]))
    out["duplicates"].sort(key=lambda x: (-x["n"], x["drug_a"], x["drug_b"]))
    out["unresolved_names"] = sorted(({"name": k, "n": v["n"], "rows": v["rows"], "reasons": sorted(v["reasons"])}
                                      for k, v in out["unresolved_names"].items()),
                                     key=lambda x: (-x["n"], x["name"]))
    out["by_grade"] = {g: out["by_grade"].get(g, 0) for g in GRADES}
    out["suppressed"] = dict(out["suppressed"])
    out["table_ids"] = sorted(t for t in out["table_ids"] if t)
    return out


def replay_prescriptions(rxs, resolver, engine):
    """Form A. A prescription counts once at its highest grade; per pair it counts once."""
    res = CachedResolver(resolver)
    out = {"n_rx": len(rxs), "top_grade": defaultdict(int), "pairs": {}, "duplications": {}, "unresolved": {},
           "rx_single_line": 0, "rx_checked": 0, "rx_with_unresolved": 0, "suppressed": defaultdict(int),
           "table_ids": set(), "rx_failsafe": 0}  # rx_failsafe: prescriptions with ANY alert that rests on a fail-safe form_condition
    for rx in rxs:
        lines, unres = [], {}
        for i, it in enumerate(rx["items"]):
            x = res.resolve(it["text"], code=it.get("code"), form=it.get("form"),
                            route=it.get("route") or it.get("route_of_administration"))
            if _usable(x):
                lines.append(_line("L%d" % i, x, it.get("dose")))
            else:
                key = clean(" ".join(it["text"].lower().split()), True)
                unres.setdefault(key, x.get("unresolved_reason") or "unresolved")
        for k, why in unres.items():
            u = out["unresolved"].setdefault(k, {"n_rx": 0, "reasons": set()})
            u["n_rx"] += 1
            u["reasons"].add(why)
        if unres:
            out["rx_with_unresolved"] += 1
        if len(lines) < 2:
            out["rx_single_line"] += 1
            continue
        chk = engine.check(lines)
        out["rx_checked"] += 1
        out["table_ids"].add(chk.get("table_id"))
        _add_suppressed(out["suppressed"], chk.get("suppressed"))
        seen_pairs, fs_any = {}, False
        for a in chk.get("alerts", []):
            if a["id"] not in seen_pairs:
                seen_pairs[a["id"]] = a
            fs_any = fs_any or is_failsafe(a)
        for pid, a in seen_pairs.items():
            p = out["pairs"].setdefault(pid, {"pair": pid, "name_a": a["name_a"], "name_b": a["name_b"], "grade": a["grade"],
                                              "grade_basis": a.get("grade_basis", ""), "action_text": a.get("action_text", ""),
                                              "n_rx": 0, "n_rx_failsafe": 0})
            p["n_rx"] += 1
            p["n_rx_failsafe"] += 1 if is_failsafe(a) else 0
        t = top_alert(list(seen_pairs.values()))
        if t:
            out["top_grade"][t["grade"]] += 1
            out["rx_failsafe"] += 1 if fs_any else 0
        for d in chk.get("duplications", []):
            e = out["duplications"].setdefault(d["mol_id"], {"mol_id": d["mol_id"], "name": d["name"], "n_rx": 0})
            e["n_rx"] += 1
    out["top_grade"] = {g: out["top_grade"].get(g, 0) for g in GRADES}
    out["pairs"] = sorted(out["pairs"].values(), key=lambda p: (-p["n_rx"], RANK[p["grade"]], p["pair"]))
    out["duplications"] = sorted(out["duplications"].values(), key=lambda d: (-d["n_rx"], d["name"]))
    out["unresolved"] = sorted(({"name": k, "n_rx": v["n_rx"], "reasons": sorted(v["reasons"])} for k, v in out["unresolved"].items()),
                               key=lambda x: (-x["n_rx"], x["name"]))
    out["suppressed"] = dict(out["suppressed"])
    out["table_ids"] = sorted(t for t in out["table_ids"] if t)
    return out


def resolve_item(res, text):
    """Resolve one reference-checker item ('A+B+C' = one product). Whole text first (the resolver owns combination and
    topical-form rules); else resolve each '+' part and union the ingredients. -> (resolution, unresolved_parts)."""
    whole = res.resolve(text)
    if _usable(whole):
        return whole, []
    parts = [x.strip() for x in text.split("+") if x.strip()]
    if len(parts) < 2:
        return whole, [text]
    rs = [(x, res.resolve(x)) for x in parts]
    bad = [x for x, r in rs if not _usable(r)]
    if bad:
        return whole, bad
    ings, seen = [], set()
    for _, r in rs:
        for i in r["ingredients"]:
            if i["mol_id"] not in seen:
                seen.add(i["mol_id"])
                ings.append(i)
    local = [r for _, r in rs if (r.get("route") in ("topical", "ophthalmic", "otic"))]
    pick = local[0] if local else next((r for _, r in rs if r.get("form") or r.get("route")), rs[0][1])
    return {"input": text, "status": "resolved", "ingredients": ings, "form": pick.get("form"), "route": pick.get("route"),
            "form_source": pick.get("form_source"), "unresolved_reason": None}, []


QT_NAMES = ("domperidone", "ondansetron")


def replay_reference(rows, resolver, engine):
    """Form C: real doctor lines with the reference checker's grade. Per row: our grade vs the reference checker's, weighted by n."""
    res = CachedResolver(resolver)
    out = {"rows": [], "n_total": 0, "classes": defaultdict(lambda: {"rows": 0, "n": 0}),
           "silent": defaultdict(lambda: {"rows": 0, "n": 0}), "matrix": defaultdict(int), "unresolved_names": {},
           "duplicate_rows": [], "local_route_rows": [], "qt_rows": [], "table_ids": set(), "suppressed": defaultdict(int),
           "cost_rows": [], "not_checked_part_rows": [], "unresolved_reasons": defaultdict(lambda: {"rows": 0, "n": 0})}
    for r in rows:
        out["n_total"] += r["n"]
        ra, ua = resolve_item(res, r["item_a"])
        rb, ub = resolve_item(res, r["item_b"])
        row = {"line": r["line"], "n": r["n"], "ref_grade": r["ref_grade"], "item_a": clean(r["item_a"]), "item_b": clean(r["item_b"]),
               "ours_grade": None, "action_text": "", "grade_basis": "", "signed": None, "rule_ids": [], "policy_id": "",
               "pair": "", "pair_names": "", "class": None, "silent_reason": None, "duplicate": [], "local_route_pairs": 0,
               "failsafe": False, "unresolved": [], "n_alerts": 0, "duplicate_level": ""}
        if ua or ub:
            row["class"], row["silent_reason"] = "ours_silent", "unresolved"
            row["item_a"], row["item_b"] = clean(r["item_a"], True), clean(r["item_b"], True)
            row["unresolved"] = [clean(x, True) for x in ua + ub]
            why = sorted({(x.get("unresolved_reason") or "unresolved") for x in (ra, rb) if not _usable(x)} or {"unresolved_part"})
            row["unresolved_reasons"] = why
            for w in why:
                out["unresolved_reasons"][w]["rows"] += 1
                out["unresolved_reasons"][w]["n"] += r["n"]
            for nm in row["unresolved"]:
                u = out["unresolved_names"].setdefault(nm, {"n": 0, "rows": 0})
                u["n"] += r["n"]
                u["rows"] += 1
        else:
            la, lb = _line("A", ra), _line("B", rb)
            chk = engine.check([la, lb])
            unc = unchecked_reasons(ra, rb)
            row["unchecked_parts"] = sorted(set(unc))
            out["table_ids"].add(chk.get("table_id"))
            _add_suppressed(out["suppressed"], chk.get("suppressed"))
            sp = chk.get("suppressed_pairs") or []
            row["duplicate"] = [d["name"] for d in chk.get("duplications", [])]
            row["duplicate_level"] = dup_level(chk["duplications"]) if chk.get("duplications") else ""
            row["local_route_pairs"] = sum(1 for x in sp if x.get("reason") == "local_route")
            row["n_alerts"] = len(chk.get("alerts", []))
            a = top_alert(chk.get("alerts", []))
            if a:
                row.update(ours_grade=a["grade"], action_text=a.get("action_text", ""), grade_basis=a.get("grade_basis", ""),
                           signed=a.get("signed"), rule_ids=a.get("rule_ids", []), policy_id=a.get("policy_id", ""),
                           pair=a["id"], pair_names="%s + %s" % (a["name_a"], a["name_b"]), failsafe=is_failsafe(a))
                row["form_known"] = a.get("form_known")
                fk_false, silenced, kinds = form_unknown_cost(engine, la, lb, a)
                if fk_false:
                    row["form_unknown_alert"], row["silenced_if_local"], row["local_kinds"] = True, silenced, kinds
                    out["cost_rows"].append(row)
                c = RANK[a["grade"]], RANK[r["ref_grade"]]
                row["class"] = "same" if c[0] == c[1] else ("ours_higher" if c[0] < c[1] else "ours_lower")
            else:
                row["class"] = "ours_silent"
                s = chk.get("suppressed", {})
                row["silent_reason"] = ("local_route" if row["local_route_pairs"] or s.get("local_route") else
                                        "duplicate" if row["duplicate"] else
                                        "insufficient" if s.get("insufficient") else
                                        "form_condition_not_met" if s.get("form_condition_not_met") else
                                        "condition_not_met" if _flagged(chk) else "absent")
                if row["silent_reason"] == "absent" and unc:
                    row["silent_reason"] = "not_checked"  # part of an item could not be checked: not "no interaction"
                    out["not_checked_part_rows"].append(row)
        txt = (r["item_a"] + " " + r["item_b"]).lower()
        if any(q in txt for q in QT_NAMES):
            out["qt_rows"].append(row)
        c = out["classes"][row["class"]]
        c["rows"] += 1
        c["n"] += r["n"]
        if row["silent_reason"]:
            sr = out["silent"][row["silent_reason"]]
            sr["rows"] += 1
            sr["n"] += r["n"]
        out["matrix"][(row["ref_grade"], row["ours_grade"] or "silent")] += r["n"]
        if row["duplicate"]:
            out["duplicate_rows"].append(row)
        if row["local_route_pairs"]:
            out["local_route_rows"].append(row)
        out["rows"].append(row)
    out["rows"].sort(key=lambda x: (-x["n"], x["line"]))
    for k in ("duplicate_rows", "local_route_rows", "qt_rows"):
        out[k].sort(key=lambda x: (-x["n"], x["line"]))
    out["classes"] = {k: dict(v) for k, v in sorted(out["classes"].items())}
    out["silent"] = {k: dict(v) for k, v in sorted(out["silent"].items(), key=lambda kv: -kv[1]["n"])}
    out["matrix"] = [{"ref_grade": a, "ours": b, "n": n} for (a, b), n in sorted(out["matrix"].items())]
    out["unresolved_names"] = sorted(({"name": k, **v} for k, v in out["unresolved_names"].items()), key=lambda x: (-x["n"], x["name"]))
    out["unresolved_reasons"] = {k: dict(v) for k, v in sorted(out["unresolved_reasons"].items())}
    for k in ("cost_rows", "not_checked_part_rows"):
        out[k].sort(key=lambda x: (-x["n"], x["line"]))
    out["suppressed"] = dict(out["suppressed"])
    out["table_ids"] = sorted(t for t in out["table_ids"] if t)
    return out
