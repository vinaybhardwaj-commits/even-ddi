"""Markdown rendering. Counts, names and table text only; never prescription content beyond drug names."""
from .core import GRADES

RISK_FILE_RX = 65019
RISK_FILE_NAME = "coprescription_risk_pairs_12m.csv"


AUDIT_NOTE = ("Domperidone class-contraindication rows are under audit (ORDER 082a, ORDER 083; table v1.0.4 coming). This is an audit report: "
              "grades are the current table's and are unchanged until V answers.")
INFO = "minor (information)"


def gl(g):
    """Display label: minor is information, not an alert (ORDER 082c/d)."""
    return INFO if g == "minor" else g


def noact(t):
    return t if t else "(no action text)"


def esc(s):
    return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ")


def pct(x, d):
    return "%.2f%%" % (100.0 * x / d) if d else "n/a"


def table(head, rows):
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(esc(c) for c in r) + " |" for r in rows]
    return out


def header_lines(h):
    L = ["> **Audit note.** " + AUDIT_NOTE, "", "> **Reading the grades.** contraindicated, major and moderate are alerts. Minor is shown as information and is not counted in any alert rate.", ""]
    if h.get("not_a_result"):
        L += ["> **NOT A RESULT.** " + h["not_a_result"], ""]
    for n in h.get("notes") or []:
        L += ["> **Note.** " + n, ""]
    if h.get("refuted") is not True:
        L += ["> **Table is NOT refuted (refuted=%s).** Staging table: figures are provisional." % h.get("refuted"), ""]
    rows = [("table_id", h["table_id"]), ("refuted", h["refuted"]), ("input file", h["input"]),
            ("input sha256", h["sha256"]), ("form", h["form"]), ("row counts", h["row_counts"]),
            ("run time", h["run_time"]), ("harness commit", h["commit"]), ("PHI guard", h.get("phi_guard", "off"))]
    return L + table(["field", "value"], rows) + [""]


def top_ci_major(rows, key="grade", k=25):
    """25 most frequent rows at contraindicated or major (n desc, then input order)."""
    return [x for x in sorted(rows, key=lambda x: -x["n"]) if x[key] in ("contraindicated", "major")][:k]


def render_b(h, r, rows_n, denom, denom_src, rx_total):
    top = h["top"]
    L = ["# DDI shadow replay: PAIR-LEVEL REPLAY (Form B)", "",
         "This is a **pair-level replay, not a per-prescription rate**. Item form is unknown in Form B, so form-condition pairs alert fail-safe and are counted separately.", ""]
    L += header_lines(h)
    L += ["## 1. Share of pair-instances that alert, by grade", "",
          "Denominator: **%d pair-instances** (%s). Each file row counts once, at its highest-grade alert." % (denom, denom_src), ""]
    al = sum(v for g, v in r["by_grade"].items() if g != "minor")
    mi = r["by_grade"]["minor"]
    L += ["**Alert rate (contraindicated + major + moderate, minor excluded): %d of %d pair-instances = %s.** Minor information: %d (%s)." % (al, denom, pct(al, denom), mi, pct(mi, denom)), ""]
    rows = [(gl(g), r["by_grade"][g], pct(r["by_grade"][g], denom)) for g in GRADES]
    rows.append(("**any alert (excl. minor)**", al, pct(al, denom)))
    rows.append(("resolved, no alert", r["n_no_alert"], pct(r["n_no_alert"], denom)))
    rows.append(("not checked: a name unresolved", r["n_unresolved"], pct(r["n_unresolved"], denom)))
    outside = denom - r["n_total"]
    if outside > 0:
        rows.append(("not in file (outside the listed pairs)", outside, pct(outside, denom)))
    L += table(["grade", "pair-instances", "share of denominator"], rows) + [""]
    if outside < 0:
        L += ["Note: the file's n sums to %d, which exceeds the stated denominator %d." % (r["n_total"], denom), ""]
    L += ["Of the alerting instances, **%d (%s)** are form_condition pairs alerted fail-safe (item form unknown), in %d rows. They are included in the grade counts above and counted separately here." % (
        r["failsafe_n"], pct(r["failsafe_n"], denom), r["failsafe_rows"]), ""]
    L += ["Duplications (both names resolve to the same molecule): **%d rows, %d pair-instances** (they overlap the rows above; the engine reports a duplication, never a grade)." % (
        len(r["duplicates"]), r["n_duplicate"]), ""]
    if r["suppressed"]:
        L += ["Engine suppressed (summed over checked rows): " + ", ".join("%s=%d" % kv for kv in sorted(r["suppressed"].items())), ""]
    if rx_total:
        L += ["## 2. Per 100 prescriptions: LOWER BOUND", "",
              "Over **%d prescriptions** (12 months). **LOWER BOUND**: only risk pairs were counted, and a prescription with several pairs is counted once per pair, so these are pair-instances per 100 prescriptions, not prescriptions with an alert." % rx_total, ""]
        rows = [(gl(g), r["by_grade"][g], "%.2f" % (100.0 * r["by_grade"][g] / rx_total)) for g in GRADES]
        rows.append(("**any alert (excl. minor)**", al, "%.2f" % (100.0 * al / rx_total)))
        L += table(["grade", "pair-instances", "per 100 prescriptions (>=)"], rows) + [""]
    k = 3 if rx_total else 2
    L += ["## %d. The 25 most frequent pairs at contraindicated or major" % k, ""]
    L += table(["#", "item_a", "item_b", "n", "grade", "grade_basis", "action_text"],
               [(i + 1, a["drug_a"], a["drug_b"], a["n"], a["grade"], a["grade_basis"], noact(a["action_text"])) for i, a in enumerate(top_ci_major(r["alerting"]))]) + [""]
    k += 1
    L += ["## %d. All pairs that alert or inform, ranked by n (top %d of %d; full list in --json)" % (k, top, len(r["alerting"])), ""]
    L += table(["#", "drug_a", "drug_b", "n", "grade", "action_text", "grade_basis", "form_cond", "fail-safe"],
               [(i + 1, a["drug_a"], a["drug_b"], a["n"], gl(a["grade"]), noact(a["action_text"]), a["grade_basis"], a["form_condition"],
                 "yes" if a["failsafe"] else "") for i, a in enumerate(r["alerting"][:top])]) + [""]
    k += 1
    L += ["## %d. Unresolved names ranked by summed n (%d names, %d pairs affected)" % (k, len(r["unresolved_names"]), len(r["unresolved_pairs"])), ""]
    L += table(["name", "summed n", "rows", "reason"], [(u["name"], u["n"], u["rows"], ",".join(u["reasons"])) for u in r["unresolved_names"][:top]]) + [""]
    k += 1
    L += ["## %d. Pairs with an unresolved name (top %d)" % (k, top), ""]
    L += table(["drug_a", "drug_b", "n", "unresolved"], [(p["drug_a"], p["drug_b"], p["n"], "; ".join(p["unresolved"])) for p in r["unresolved_pairs"][:top]]) + [""]
    k += 1
    L += ["## %d. Duplications (both names -> same molecule)" % k, ""]
    L += table(["drug_a", "drug_b", "n", "molecule", "level"], [(d["drug_a"], d["drug_b"], d["n"], ", ".join(d["mols"]), d["level"]) for d in r["duplicates"]]) + [""]
    return "\n".join(L) + "\n"


def render_a(h, r):
    top, N = h["top"], r["n_rx"]
    L = ["# DDI shadow replay: PER-PRESCRIPTION REPLAY (Form A)", ""] + header_lines(h)
    L += ["## 1. Alerts per 100 prescriptions, by grade", "",
          "Denominator: **%d prescriptions** in the file. A prescription is counted once, at its highest alert grade. %d prescriptions had fewer than 2 resolved lines and could not form a pair; they stay in the denominator." % (N, r["rx_single_line"]), ""]
    al = sum(v for g, v in r["top_grade"].items() if g != "minor")
    L += ["**Alert rate (minor excluded): %d of %d prescriptions = %.2f per 100.** Prescriptions whose highest grade is minor (information only): %d (%.2f per 100)." % (
        al, N, 100.0 * al / N if N else 0, r["top_grade"]["minor"], 100.0 * r["top_grade"]["minor"] / N if N else 0), ""]
    rows, cum = [], 0
    for g in GRADES:
        cum += r["top_grade"][g]
        rows.append((gl(g), r["top_grade"][g], "%.2f" % (100.0 * r["top_grade"][g] / N if N else 0), cum, "%.2f" % (100.0 * cum / N if N else 0)))
    L += table(["highest grade", "prescriptions", "per 100", "at this grade or higher", "per 100"], rows) + [""]
    L += ["Prescriptions with at least one alert (not necessarily the top one) that rests on a fail-safe form_condition (item form unknown): %d." % r["rx_failsafe"], ""]
    if r["suppressed"]:
        L += ["Engine suppressed (summed): " + ", ".join("%s=%d" % kv for kv in sorted(r["suppressed"].items())), ""]
    L += ["## 2. Top %d alerting pairs by prescription count (of %d pairs; full list in --json)" % (top, len(r["pairs"])), ""]
    L += table(["#", "drug_a", "drug_b", "prescriptions", "per 100", "grade", "action_text", "grade_basis", "fail-safe rx"],
               [(i + 1, p["name_a"], p["name_b"], p["n_rx"], "%.2f" % (100.0 * p["n_rx"] / N if N else 0), gl(p["grade"]), noact(p["action_text"]), p["grade_basis"],
                 p["n_rx_failsafe"]) for i, p in enumerate(r["pairs"][:top])]) + [""]
    L += ["## 3. Duplications (same molecule on two lines)", ""]
    L += table(["molecule", "prescriptions", "per 100"], [(d["name"], d["n_rx"], "%.2f" % (100.0 * d["n_rx"] / N if N else 0)) for d in r["duplications"][:top]]) + [""]
    L += ["## 4. Unresolved names ranked by prescription count (%d names; %d prescriptions affected)" % (len(r["unresolved"]), r["rx_with_unresolved"]), ""]
    L += table(["name", "prescriptions", "reason"], [(u["name"], u["n_rx"], ",".join(u["reasons"])) for u in r["unresolved"][:top]]) + [""]
    return "\n".join(L) + "\n"


BASELINE_CDMSS = ("Baseline context: the current CDMSS check alerted 8,239 of 47,620 notes (17.3%), 12,447 alerts "
                  "(26 per 100 notes), engine opd-note-audit/0.81.21, 8 Aug-2 Dec 2026.")
CLASS_LABEL = {"same": "same grade", "ours_higher": "ours higher", "ours_lower": "ours lower", "ours_silent": "ours silent"}


def render_c(h, r):
    N, top = r["n_total"], h["top"]
    L = ["# DDI shadow replay: CDMSS COMPARISON (Form C, real doctor lines, n-weighted)", "",
         "Each row is a pair of prescribed items that CDMSS alerted at its grade; `n` is how often. This is a **sample of CDMSS findings, not a per-prescription rate**. A silent row is not a defect until its reason is read: local_route, duplicate, unresolved, absent, insufficient and form_condition_not_met are different things.", "",
         BASELINE_CDMSS, ""] + header_lines(h)
    ours_alert = sum(x["n"] for x in r["rows"] if x["ours_grade"] and x["ours_grade"] != "minor")
    ours_info = sum(x["n"] for x in r["rows"] if x["ours_grade"] == "minor")
    L += ["**Our alert rate on these CDMSS findings (minor excluded): n=%d of %d = %s.** Our minor grades (information, not alerts): n=%d (%s). Ours silent: n=%d (%s)." % (
        ours_alert, N, pct(ours_alert, N), ours_info, pct(ours_info, N), r["classes"].get("ours_silent", {"n": 0})["n"], pct(r["classes"].get("ours_silent", {"n": 0})["n"], N)), ""]
    L += ["## 1. Our grade against CDMSS's, weighted by n (total n = %d over %d rows)" % (N, len(r["rows"])), ""]
    L += table(["class", "rows", "n", "share of n"], [(CLASS_LABEL[k], v["rows"], v["n"], pct(v["n"], N)) for k, v in r["classes"].items()]) + [""]
    L += ["Why silent (ours_silent rows):", ""]
    L += table(["reason", "rows", "n", "share of n"], [(k, v["rows"], v["n"], pct(v["n"], N)) for k, v in r["silent"].items()]) + [""]
    L += ["CDMSS grade x our grade (n):", ""]
    L += table(["cdmss_grade", "our grade", "n"], [(m["cdmss_grade"], gl(m["ours"]), m["n"]) for m in r["matrix"]]) + [""]
    L += ["## 1b. The 25 most frequent rows at contraindicated or major", ""]
    L += table(["#", "item_a", "item_b", "n", "grade", "grade_basis", "action_text", "cdmss"],
               [(i + 1, x["item_a"], x["item_b"], x["n"], x["ours_grade"], x["grade_basis"], noact(x["action_text"]), x["cdmss_grade"]) for i, x in enumerate(top_ci_major(r["rows"], "ours_grade"))]) + [""]
    L += ["## 2. DUPLICATE rows (same molecule in both items: a duplication, not an interaction)", ""]
    L += ["Level: warning = both lines systemic; info = one line is local (topical, eye or ear).", ""]
    L += table(["n", "cdmss", "item_a", "item_b", "duplicated molecule", "level", "also an interaction alert?"],
               [(x["n"], x["cdmss_grade"], x["item_a"], x["item_b"], ", ".join(x["duplicate"]), x["duplicate_level"], x["ours_grade"] or "no") for x in r["duplicate_rows"]]) + [""]
    L += ["## 3. local_route rows (topical, eye or ear item: never a systemic interaction; listed, not dropped)", ""]
    L += table(["n", "cdmss", "ours", "item_a", "item_b", "local_route pairs"],
               [(x["n"], x["cdmss_grade"], x["ours_grade"] or "silent (" + str(x["silent_reason"]) + ")", x["item_a"], x["item_b"], x["local_route_pairs"]) for x in r["local_route_rows"]]) + [""]
    L += ["## 4. QT rows (domperidone or ondansetron on either side): grade is whatever the table's rule gives", ""]
    L += table(["n", "cdmss", "ours", "basis", "signed", "rule_ids", "policy", "pair", "item_a", "item_b"],
               [(x["n"], x["cdmss_grade"], x["ours_grade"] or "silent (" + str(x["silent_reason"]) + ")", x["grade_basis"], x["signed"] if x["signed"] is not None else "",
                 ";".join(x["rule_ids"]), x["policy_id"], x["pair_names"], x["item_a"], x["item_b"]) for x in r["qt_rows"]]) + [""]
    L += ["## 5. Unresolved names ranked by summed n (%d)" % len(r["unresolved_names"]), ""]
    L += table(["name", "summed n", "rows"], [(u["name"], u["n"], u["rows"]) for u in r["unresolved_names"][:top]]) + [""]
    L += ["## 6. Every row, ranked by n", ""]
    L += table(["#", "n", "cdmss", "ours", "class / why silent", "action_text", "grade_basis", "pair", "item_a", "item_b"],
               [(i + 1, x["n"], x["cdmss_grade"], gl(x["ours_grade"]) if x["ours_grade"] else "", CLASS_LABEL[x["class"]] + (" / " + x["silent_reason"] if x["silent_reason"] else "") + (" / DUPLICATE (%s)" % x["duplicate_level"] if x["duplicate"] else ""),
                 noact(x["action_text"]) if x["ours_grade"] else "", x["grade_basis"], x["pair_names"], x["item_a"], x["item_b"]) for i, x in enumerate(r["rows"])]) + [""]
    return "\n".join(L) + "\n"


def render_diff(d):
    """d from shadow.diff.compare: a third section, 'diff vs the previous run'."""
    L = ["## Diff vs the previous run", "",
         "Previous run: table `%s`, input sha256 `%s`, run %s. This run: table `%s`." % (d["prev_table"], d["prev_sha"][:12], d["prev_time"], d["table"]), "",
         "%d rows changed grade or class (n %d of %d); %d unchanged." % (len(d["changes"]), d["changed_n"], d["total_n"], d["unchanged"]), ""]
    if d["changes"]:
        L += table(["n", "item / pair", "previous", "now", "why"], [(c["n"], c["key"], c["prev"], c["now"], c["why"]) for c in d["changes"]]) + [""]
    return "\n".join(L) + "\n"
