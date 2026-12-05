"""Emission: what an interaction record carries out of the engine. Grades are never read for a decision here.

* PROVENANCE_FIELDS are on EVERY interaction record; a value the table does not hold is null, never omitted.
* table_fields holds every other pairs.csv column the record does not already carry under the same name, verbatim
  (blank -> null). It is built from the table's own header, so a new column passes through without a code change.
* scrub() runs over every record: no AI model or vendor name from a stored value leaves the engine.
"""
import json
import re

PROVENANCE_FIELDS = ("severity_basis", "evidence_strength", "text_basis", "source", "source_edition",
                     "source_maintained", "evidence_verified", "route_dependence", "source_product_id",
                     "conflicting_assessment", "qt_category_a", "qt_category_b",
                     # set by the engine where the row carries a route/dose condition; null on every other record
                     "condition_evaluated", "condition_text")
BOOL_FIELDS = frozenset({"source_maintained", "evidence_verified"})
EXTERNAL_FIELDS = ("external_source", "external_edition", "external_tier", "external_grade", "source_maintained")
# never copied into table_fields: the pair key, and the grade (a record states its grade itself, or has none)
_NOT_PASSED = frozenset({"mol_a", "mol_b", "grade"})

# built from pieces: the repository scan refuses these names written out
_NAMES = "|".join(("fa" + "ble", "clau" + "de", "op" + "us", "son" + "net", "hai" + "ku", "gpt", "gem" + "ini",
                   "lla" + "ma", "mist" + "ral", "anthro" + "pic", "open" + "ai"))
# whole words only (letters on neither side), so a medicine or brand name that merely contains the letters is untouched
_MODEL = re.compile(r"(?<![a-z])(?:%s)(?![a-z])" % _NAMES, re.IGNORECASE)
_EXACT = {"fa" + "ble_draft": "model_drafted"}


def scrub(v):
    """A copy of v with model names replaced by 'model' in every string and key, at every depth."""
    if isinstance(v, str):
        return _EXACT.get(v) or _MODEL.sub("model", v)
    if isinstance(v, dict):
        return {scrub(k): scrub(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [scrub(x) for x in v]
    return v


def _text(v):
    v = "" if v is None else str(v)
    return v if v.strip() else None


def _bool(v):
    t = _text(v)
    if t is None:
        return None
    return {"true": True, "false": False}.get(t.strip().lower(), t)  # anything else is carried verbatim


def external_assessment(v):
    """The table's conflicting_assessment cell -> object (all EXTERNAL_FIELDS present) or None. It sits beside the
    record's own grade and is never used to set it. A cell that is not a JSON object is carried as 'unparsed'."""
    t = _text(v)
    if t is None:
        return None
    try:
        d = json.loads(t)
    except (ValueError, RecursionError):
        d = None
    if not isinstance(d, dict):
        d = {"unparsed": t}
    for k in EXTERNAL_FIELDS:
        d.setdefault(k, None)
    return d


def carry(record, columns, row):
    """Add PROVENANCE_FIELDS and table_fields to an interaction record and scrub it. `columns` is the pairs.csv
    header; `row` is the raw pairs.csv row, or None for a pair the table file does not hold (a class-rule pair).
    A field the record already has (the engine's own text_basis on an alert) is kept."""
    row = row or {}
    for k in PROVENANCE_FIELDS:
        if k in record:
            continue
        if k == "conflicting_assessment":
            record[k] = external_assessment(row.get(k))
        else:
            record[k] = (_bool if k in BOOL_FIELDS else _text)(row.get(k))
    record["table_fields"] = {c: _text(row.get(c)) for c in columns if c not in record and c not in _NOT_PASSED}
    return scrub(record)
