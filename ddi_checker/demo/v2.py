"""Version 2 preview, offline: the draft rules, combination warnings from drug-class tags, and "no entry" notes. No model, no outside service.
It reads the answer of the interaction check and adds notes; it never changes or lowers that answer."""
import itertools
from pathlib import Path

from .v2rules import engine, load, schema

RULES_FILE = Path(__file__).resolve().parent / "v2rules" / "rules_draft.json"
NO_MODEL = "The label-reading model is not available in this demo, so no drug label was read."
DRAFT_NOTE = "These notes come from draft rules and drug-class tags that no clinician has signed, and from gaps in the table."
MAX_NO_ENTRY = 20

# page field -> (advisor context key, accepted types)
_PATIENT = (("age", "age_years", (int,)), ("egfr", "egfr_ml_min", (int, float)),
            ("potassium", "k_mmol_l", (int, float)), ("qtc_ms", "qtc_ms", (int,)),
            ("pregnant", None, (bool,)), ("bleeding_risk", None, (bool,)))


class BadRequest(ValueError):
    pass


def load_rules():
    return schema.load(str(RULES_FILE))


_TAGS = []


def load_tags():
    if not _TAGS:
        _TAGS.append(load.load_tagmap())
    return _TAGS[0]


def context_of(patient):
    if patient is None:
        return {}
    if not isinstance(patient, dict):
        raise BadRequest("patient")
    out = {}
    for key, dest, kinds in _PATIENT:
        v = patient.get(key)
        if v is None:
            continue
        if isinstance(v, bool) != (kinds == (bool,)) or not isinstance(v, kinds):
            raise BadRequest(key)
        if dest:
            out[dest] = v
    return out


def _names(answer):
    """mol_id -> name, and the recognised molecules of each line."""
    names, lines = {}, []
    for r in answer.get("resolved") or []:
        if not isinstance(r, dict) or r.get("status") != "resolved":
            continue
        mols = []
        for i in r.get("ingredients") or []:
            if isinstance(i, dict) and type(i.get("mol_id")) is int:
                names[i["mol_id"]] = str(i.get("name") or i["mol_id"])
                if i.get("match") != "fuzzy":
                    mols.append(i["mol_id"])
        lines.append(mols)
    return names, lines


def combination_warnings(answer, already):
    """Warnings for several medicines of one risk class together. `already` = molecule sets the draft rules named.
    A group holding a pair the check set aside (local use, form) is not warned about."""
    names, lines = _names(answer)
    grades, aside = {}, []
    for key in ("alerts", "information"):
        for a in answer.get(key) or []:
            if isinstance(a, dict) and type(a.get("mol_a")) is int and type(a.get("mol_b")) is int \
                    and a.get("grade") in load.GR:
                pair = frozenset((a["mol_a"], a["mol_b"]))
                if load.GR.index(a["grade"]) >= load.GR.index(grades.get(pair, "info")):
                    grades[pair] = a["grade"]
    for a in answer.get("suppressed_pairs") or []:
        if isinstance(a, dict) and a.get("reason") in ("local_route", "form_condition_not_met"):
            aside.append({a.get("mol_a"), a.get("mol_b")})
    mols = {m for line in lines for m in line}
    found = load.warnings(mols, names, load_tags(), lambda a, b: grades.get(frozenset((a, b))))
    return [w for w in found
            if set(w["mol_ids"]) not in already and not any(p <= set(w["mol_ids"]) for p in aside)]


def ungraded_pairs(answer):
    """Pairs the table has a row for but not enough data to grade."""
    names, _ = _names(answer)
    return sorted({tuple(sorted((a["mol_a"], a["mol_b"]))) for a in answer.get("suppressed_pairs") or []
                   if isinstance(a, dict) and a.get("reason") == "insufficient"
                   and a.get("mol_a") in names and a.get("mol_b") in names})


def no_entry_pairs(answer):
    """Pairs of recognised medicines on different lines for which the table answer has no row at all."""
    if answer.get("minor_withheld"):
        return []  # rows were hidden from this answer, so a missing row proves nothing
    _, lines = _names(answer)
    rowed = set()
    for key in ("alerts", "information", "suppressed_pairs", "ungraded_pairs"):
        for a in answer.get(key) or []:
            if isinstance(a, dict) and type(a.get("mol_a")) is int and type(a.get("mol_b")) is int:
                rowed.add(frozenset((a["mol_a"], a["mol_b"])))
    present = [set(m) for m in lines]
    found = set()
    for one, two in itertools.combinations(present, 2):
        for a in one:
            for b in two:
                if a != b and frozenset((a, b)) not in rowed:
                    found.add(tuple(sorted((a, b))))
    return sorted(found)


def advise(rules, body):
    """The page's request {items, options, v1_answer, patient} -> the reply the page draws. Raises BadRequest."""
    if not isinstance(body, dict) or not isinstance(body.get("items"), list) \
            or not isinstance(body.get("v1_answer"), dict):
        raise BadRequest("items and v1_answer are required")
    answer = body["v1_answer"]
    request = {"items": body["items"], "options": body.get("options") or {},
               "context": context_of(body.get("patient"))}
    result = engine.evaluate(rules, request, answer, include_draft=True)
    if result.get("error") or result.get("refused"):
        raise RuntimeError("the rules could not be applied")
    names, _ = _names(answer)
    advice = []
    for a in result["advisories"]:
        rule_id = a["source"].split(":", 1)[-1]
        advice.append({"level": a["severity"], "kind": "combination" if a["kind"] == "multi_drug" else "draft_rule",
                       "molecules": [names.get(m, str(m)) for m in a["mol_ids"]], "text": a["text"],
                       "evidence": [{"source": "draft rule, not signed by a clinician", "where": rule_id,
                                     "quote": None}], "by": a.get("model_id")})
    named = [set(a["mol_ids"]) for a in result["advisories"]]
    for w in combination_warnings(answer, named):
        advice.append({"level": w["severity"], "kind": "combination", "molecules": w["names"], "text": w["text"],
                       "evidence": [{"source": "drug-class tags, no model", "where": e.get("id"), "quote": e.get("quote")}
                                    for e in w["evidence"]], "by": w["by"]})
    gaps = no_entry_pairs(answer)
    for a, b in gaps[:MAX_NO_ENTRY]:
        advice.append({"level": "note", "kind": "no_table_entry", "molecules": [names[a], names[b]],
                       "text": "The table has no entry for this pair. That does not show the pair is without risk.",
                       "evidence": [{"source": "release table", "where": None, "quote": None}], "by": "table"})
    for a, b in ungraded_pairs(answer)[:MAX_NO_ENTRY]:
        advice.append({"level": "note", "kind": "not_enough_data", "molecules": [names[a], names[b]],
                       "text": "The table does not have enough data to grade this pair. That does not show the pair is "
                               "without risk.",
                       "evidence": [{"source": "release table", "where": None, "quote": None}], "by": "table"})
    notes = [NO_MODEL, DRAFT_NOTE]
    if len(gaps) > MAX_NO_ENTRY:
        notes.append("%d more pairs without a table entry are not listed." % (len(gaps) - MAX_NO_ENTRY))
    return {"advice": advice, "notes": notes, "advisor_version": "offline " + str(rules.get("version")),
            "reader": None}
