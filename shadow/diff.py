"""Round 3: compare this run with a previous run's --json (same form). Reports only what the two runs show."""


def _b_state(r):
    st = {}
    for a in r["alerting"]:
        st[(a["drug_a"].lower(), a["drug_b"].lower())] = (a["grade"], "alert", a["grade_basis"], a["n"])
    for x in r.get("silent_rows", []):
        st[(x["drug_a"].lower(), x["drug_b"].lower())] = ("silent", x["reason"], "", x["n"])
    for x in r["unresolved_pairs"]:
        st[(x["drug_a"].lower(), x["drug_b"].lower())] = ("silent", "unresolved", "", x["n"])
    return st


def _c_state(r):
    st = {}
    for x in r["rows"]:
        st[(x["item_a"].lower(), x["item_b"].lower())] = (x["ours_grade"] or "silent", x["silent_reason"] or x["class"], x["grade_basis"], x["n"])
    return st


def _why(p, c, tp, tc):
    bits = []
    if tp != tc:
        bits.append("table %s -> %s" % (tp, tc))
    if p[0] == "silent" and c[0] != "silent":
        bits.append("was silent (%s), now alerts%s" % (p[1], " via " + c[2] if c[2] else ""))
    elif p[0] != "silent" and c[0] == "silent":
        bits.append("now silent (%s)" % c[1])
    elif p[0] == "silent" and c[0] == "silent":
        bits.append("silent reason %s -> %s" % (p[1], c[1]))
    else:
        bits.append("grade_basis %s -> %s" % (p[2], c[2]) if p[2] != c[2] else "same basis")
    return "; ".join(bits)


def compare(prev, cur, form):
    """prev, cur: result dicts of the same form ('B' or 'C'). -> dict for report.render_diff."""
    f = _b_state if form == "B" else _c_state
    a, b = f(prev), f(cur)
    tp, tc = ",".join(prev.get("table_ids") or ["?"]), ",".join(cur.get("table_ids") or ["?"])
    changes, unchanged, total, changed_n = [], 0, 0, 0
    for k in sorted(set(a) | set(b), key=lambda k: (-(b.get(k) or a.get(k))[3], k)):
        p, c = a.get(k), b.get(k)
        n = (c or p)[3]
        total += n
        if p is None and form == "B" and "silent_rows" not in prev and c is not None:
            p = ("silent", "not recorded in the previous json", "", c[3])
        if p is None or c is None:
            changes.append({"key": " x ".join(k), "n": n, "prev": "(not in previous run)" if p is None else p[0], "now": "(not in this run)" if c is None else c[0], "why": "row absent from one run"})
            changed_n += n
        elif p[0] == c[0] and (p[0] != "silent" or p[1] == c[1] or "not recorded" in p[1]):
            unchanged += 1
        else:
            changes.append({"key": " x ".join(k), "n": n, "prev": "%s (%s)" % (p[0], p[1]), "now": "%s (%s)" % (c[0], c[1]), "why": _why(p, c, tp, tc)})
            changed_n += n
    return {"prev_table": tp, "table": tc, "changes": changes, "changed_n": changed_n, "total_n": total, "unchanged": unchanged,
            "prev_sha": prev["header"]["sha256"], "prev_time": prev["header"]["run_time"]}
