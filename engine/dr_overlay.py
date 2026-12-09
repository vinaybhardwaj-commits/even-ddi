"""Data Requisite (DR) overlay: applies a pinned overlay pack to a loaded Engine's pair rows. See out/HOOKS.md.

Rules (V's rulings D-213/D-214). The graded table decides wherever it has a row:
  raise  an UNSIGNED table row graded moderate or minor, DR says Severe or Life-threatening -> grade major
         (never higher; DR never creates 'contraindicated'). The alert says "sources disagree" with both levels.
  new    a pair the table (including its class rules) does not hold: Life-threatening/Severe -> major,
         Moderate -> moderate, Mild -> minor. Source "Data Requisite Oct 2026 (single source)".
  info   DR rates lower than the table: the grade does not change; DR's level is attached to the alert as information.
A signed row (signed_set, or a row marked signed) is never touched. A row graded 'insufficient' is never touched.
The overlay can only RAISE a grade or ADD a pair: apply() refuses (OverlayError) any row that would lower one.
Without an overlay nothing here runs and answers are byte-identical.
"""
import re

SOURCE = "Data Requisite Oct 2026 (single source)"
BASIS_NEW = "dr_single_source"
BASIS_RAISE = "dr_raised"
RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}
DR_TO_GRADE = {"Life-threatening": "major", "Severe": "major", "Moderate": "moderate", "Mild": "minor"}
ADVICE_MAX = 300


class OverlayError(ValueError):
    pass


def _truthy(v):
    return str(v).strip().lower() == "true"


def expected_grade(kind, table_grade, dr_severity):
    """The rule table. -> the grade the pair must carry after the overlay, or None when the rule gives no change."""
    if dr_severity not in DR_TO_GRADE:
        return None
    if kind == "new":
        return DR_TO_GRADE[dr_severity]
    if kind == "raise":
        return "major" if table_grade in ("moderate", "minor") and dr_severity in ("Severe", "Life-threatening") else None
    return None


def _info(row, table_grade, grade_after, note):
    d = {"kind": row["kind"], "source": SOURCE, "dr_severity": row["dr_severity"],
         "dr_advice": (row["dr_advice"] or "")[:ADVICE_MAX], "table_grade": table_grade or None,
         "grade": grade_after, "note": note}
    if str(row.get("inconsistent", "")).strip() in ("1", "true", "True"):
        d["dr_inconsistent"] = True
        d["dr_severity_counts"] = row.get("dr_severity_counts") or None
    return d


def apply(engine, overlay, table_content_sha256=None):
    """Apply overlay (ddipack.droverlay.load result) to engine in place. -> counts dict (also engine.dr_overlay_counts)."""
    want = overlay.get("table_content_sha256") or ""
    if want and table_content_sha256 and want != table_content_sha256:
        raise OverlayError("the DR overlay was built against table %s, not %s" % (want, table_content_sha256))
    signed = {(s["mol_a"], s["mol_b"]) for s in engine.signed_set}
    pairs = engine._pairs
    counts = {"raise": 0, "new": 0, "info": 0, "skipped_signed": 0, "skipped_other": 0}
    for row in overlay["rows"]:
        a, b = int(row["mol_a"]), int(row["mol_b"])
        k = (a, b)
        if a >= b:
            raise OverlayError("overlay row %r is not ordered mol_a < mol_b" % (k,))
        kind, sev = row["kind"], row["dr_severity"]
        cur = pairs.get(k)
        cur_grade = None if cur is None else cur["grade"]
        if k in signed or (cur is not None and _truthy(cur.get("signed", ""))):
            counts["skipped_signed"] += 1
            continue
        if kind == "new":
            if cur is not None:  # the table (or a class rule) has a row: it decides
                counts["skipped_other"] += 1
                continue
            g = expected_grade("new", None, sev)
            if g is None or g != row["grade"] or g == "contraindicated":
                raise OverlayError("overlay 'new' row %r: grade %r does not follow from DR severity %r"
                                   % (k, row["grade"], sev))
            advice = (row["dr_advice"] or "")[:ADVICE_MAX]
            new = {c: "" for c in engine.pair_columns}
            new.update({"mol_a": str(a), "mol_b": str(b), "name_a": row["name_a"], "name_b": row["name_b"],
                        "grade": g, "grade_basis": BASIS_NEW, "signed": "false", "action": "review",
                        "action_text": advice, "text_basis": "dr_advice", "source": SOURCE,
                        "severity_basis": "Data Requisite: %s" % sev, "review_v": "false"})
            pairs[k] = new
            rec = engine._rec(k)
            rec["dr"] = _info(row, None, g, "single source: Data Requisite only, no table row")
            counts["new"] += 1
        elif kind == "raise":
            if cur is None or cur_grade != row["table_grade"]:
                counts["skipped_other"] += 1  # the table is not what the overlay was built against: leave it
                continue
            g = expected_grade("raise", cur_grade, sev)
            if g is None or g != row["grade"]:
                raise OverlayError("overlay 'raise' row %r: grade %r does not follow from table %r / DR %r"
                                   % (k, row["grade"], cur_grade, sev))
            if RANK[g] >= RANK[cur_grade]:
                raise OverlayError("overlay row %r would not raise the grade" % (k,))
            rec = engine._rec(k)
            note = "sources disagree: table %s, Data Requisite %s" % (cur_grade, sev)
            rec["grade"], rec["grade_basis"] = g, BASIS_RAISE
            if rec["action"] in ("", "none"):
                rec["action"] = "review"
            text = rec["action_text"] or (row["dr_advice"] or "")[:ADVICE_MAX]
            rec["action_text"] = (text + " " if text else "") + "[Sources disagree: table %s, Data Requisite %s.]" % (cur_grade, sev)
            rec["dr"] = _info(row, cur_grade, g, note)
            counts["raise"] += 1
        elif kind == "info":
            if cur is None or cur_grade not in RANK:
                counts["skipped_other"] += 1
                continue
            if cur_grade != row["table_grade"] or row["grade"] != cur_grade:
                counts["skipped_other"] += 1
                continue
            rec = engine._rec(k)
            rec["dr"] = _info(row, cur_grade, cur_grade, "Data Requisite rates this pair lower (%s); the table grade stands" % sev)
            counts["info"] += 1
        else:
            raise OverlayError("unknown overlay kind %r" % kind)
    engine.dr_overlay_counts = counts
    return counts
