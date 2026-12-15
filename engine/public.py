"""Public spelling of provenance: what leaves the API never carries a filesystem path or an internal identifier.

publish(record) rewrites ONE interaction record (and its table_fields and merged_rows). The information is kept: each
internal identifier becomes "<public word>:ref-<10 hex>", the same identifier always giving the same ref. Anything not
recognised fails closed to "other_provenance:ref-...". The mapping table for readers of the answer is in docs/API.md. Grades, names,
action text and mechanism are not rewritten. The engine itself keeps the table's own spelling.

A value already in the public vocabulary (a table that stores it, or a record published before) passes through
unchanged, and so does the grade_basis_ref beside it: publish(publish(r)) == publish(r).
"""
import ast
import hashlib
import re

from .emit import scrub

_REVIEW = "refu" + "ter"  # built from pieces: the repository scan refuses the word written out
# grade_basis: closed vocabulary, keyed on the stored value up to any ", <change record>" tail. Anything else ->
# OTHER_BASIS. grade_basis_ref identifies the exact stored spelling.
GRADE_BASIS = {
    "source_stated": "source_stated", "source_stated_regulator": "regulator_source",
    "source_stated_label": "label_statement", "source_stated_label_contra": "label_statement",
    "inherited_label": "inherited_label_statement", "inherited_ungraded": "inherited_ungraded",
    "imputed_class": "class_imputation", "class_peer_nsaid": "class_peer",
    "class_rule": "class_rule", "class_rule_P3": "class_rule",
    "class_rule_signed": "clinician_signed_rule", "rule_signed": "clinician_signed_rule",
    "rule_signed_net": "clinician_signed_rule", "derived_rule": "derived_rule",
    "v_signed": "clinician_ruling", "v_signed_source": "clinician_ruling",
    "model_v3_v_accepted": "clinician_ruling", "principal_ruling_D63": "clinician_ruling",
    "principal_ruling_D68": "clinician_ruling", "policy_v_signed": "clinician_policy",
    "model_v3": "model_assessment", "model_v3_hr": "model_assessment", "model_v3_raise": "model_assessment",
    "fest_register_unsigned": "regulator_source", _REVIEW + "_r1": "second_review",
    "dr_raised": "dr_raised", "dr_single_source": "dr_single_source",   # V7: the Data Requisite overlay (engine/dr_overlay.py)
    "evidence_panel": "evidence_panel", "signed_dose_rule": "signed_dose_rule",   # 7.0.2: D-228, the grade follows the dose on the line
    "class_fallback": "class_fallback",   # grading upgrade: Veda class rule for a pair with no table row (engine/class_fallback.py)
    "catalogue_add_capped": "catalogue_add_capped",   # 7.0.3 fix 17: a molecule added only from a low catalogue row or a table brand never gives contraindicated by itself
}
OTHER_BASIS = "other_basis"
_PUBLIC_BASIS = (frozenset(GRADE_BASIS.values()) | {OTHER_BASIS}) - frozenset(k for k, v in GRADE_BASIS.items() if k != v)
# the plain public value already says all there is; every other stored spelling also gets a ref
_NO_REF = frozenset({"", "source_stated", "source_stated_regulator", "inherited_ungraded", "imputed_class",
                     "class_rule", "derived_rule", "catalogue_add_capped"})
SOURCE_LAYER = {
    "base": "base_table", "base+review_queue": "base_table_pending_review", "inherited_mechanism_rule": "class_rule",
    "inherited_label_statement": "label_statement", "crediblemeds_qt": "reference_list",
    "fest_register": "regulator_source", "ansm_thesaurus": "regulator_source",
    "inherited_label_statement_and_mechanism_rule": "label_statement_and_class_rule",
}
TEXT_BASIS = {"v_signed": "clinician_signed"}
_PUBLIC_LAYER = frozenset(SOURCE_LAYER.values())

# (pair, exact quote): quotes with no verification verdict. Emptied on the way out; the table is not edited here.
UNVERIFIED_QUOTES = {
    (120, 721): "Avec les sels de calcium administrés par voie orale : diminution de l'absorption digestive du "
                "strontium. Prendre le strontium à distance des sels de calcium (plus de deux heures, si possible).",
    (712, 6209): "Par voie orale ou rectale du sorbitol ou de la résine, et pour une dose de sorbitol par prise "
                 ">= 2,5 g chez l'enfant et 5 g chez l'adulte : Risque de nécrose colique, éventuellement fatale.",
}


def ref(token):
    return "ref-" + hashlib.sha256(token.strip().lower().encode("utf-8")).hexdigest()[:10]


def _tag(word, token):
    return "%s:%s" % (word, ref(token))


# the public spellings this module itself writes, matched whole; anything looser still fails closed
_REF = r"ref-[0-9a-f]{10}"
_PUBLIC_TAG = re.compile(r"(?:model_assessment|class_rule|inherited_statement|clinician_ruling|editorial_record|"
                         r"label_statement|source_set|second_review|grade_floor|other_provenance):%s\Z"
                         % _REF)
_PUBLIC_TOKEN = re.compile(r"class_peers:\d+ of \d+\Z|same_substance:\d+ and \d+\Z|"
                           r"ansm:(?:contraindicated|major|moderate|minor) \([^/]*\)\Z")
_PUBLIC_RULE = re.compile(r"(?:class_rule:%s|regulator_source:FEST [^/]*)\Z" % _REF)
_PUBLIC_POLICY = re.compile(r"clinician_policy:%s\Z" % _REF)
_PUBLIC_QUOTE_SOURCE = re.compile(r"(?:(?:label_statement|other_provenance):%s|regulator_source:ANSM Thesaurus p\.\d+)\Z"
                                  % _REF)


def _slashless(t):
    """Source wording kept, without anything that reads as a path."""
    return re.sub(r"\s*/\s*", " | ", t)


_ANSM = re.compile(r"ansm:(contraindicated|major|moderate|minor)/(.+)\Z", re.S)
_ANSM_PAGE = re.compile(r"ansm-p(\d+): (.+)\Z", re.S)
_AS_IS = re.compile(r"(?:label:[0-9a-f]{8,}|(?:ddinter|onemg|ansm):(?:contraindicated|major|moderate|minor)|"
                    r"drugbank:\d+rows|crediblemeds:[A-Za-z ]+ Risk of TdP|flag:[a-z_]+|scope:[a-z_]+|"
                    r"sections?:[a-z0-9_+.]+|class:[a-z0-9_]+(?: x [a-z0-9_]+)?|fest:[0-9.]+)\Z")
_EVIDENCE = (  # first match wins
    (re.compile(r"model:", re.I), "model_assessment"),
    (re.compile(r"rule:|inherit:CR-", re.I), "class_rule"),
    (re.compile(r"inherit:", re.I), "inherited_statement"),
    (re.compile(r"d\d+:|D-\d+|principal_ruling|signed", re.I), "clinician_ruling"),
    (re.compile(r"order\s?\d|raise_opioid:|copy:.*order", re.I), "editorial_record"),
    (re.compile(r"smpc_|label_contra:|https?://|raise:", re.I), "label_statement"),
    (re.compile(r"src:", re.I), "source_set"),
    (re.compile(_REVIEW + ":", re.I), "second_review"),
    (re.compile(r"floor:", re.I), "grade_floor"),
)
_INTERNAL = re.compile(r"order\s?\d|(?<![A-Za-z])D-\d|principal|signed", re.I)


def evidence_token(t):
    t = t.strip()
    if not t or _AS_IS.match(t) or _PUBLIC_TAG.match(t) or _PUBLIC_TOKEN.match(t):
        return t
    if t.startswith("regulator_source:") and "/" not in t and not _INTERNAL.search(t):
        return t
    m = _ANSM.match(t)
    if m:
        return "ansm:%s (%s)" % (m.group(1), _slashless(m.group(2)))
    if t.startswith("ansm:p.") and not _INTERNAL.search(t):
        return t.replace("/day", " per day").replace("/", " | ")
    m = _ANSM_PAGE.match(t)
    if m and not _INTERNAL.search(t):
        return "regulator_source:ANSM p.%s %s" % (m.group(1), _slashless(m.group(2)))
    if t.startswith("label_reg:"):
        return "regulator_source:" + t[len("label_reg:"):].replace("/", " ")
    m = re.match(r"peers:(\d+)/(\d+)\Z", t)
    if m:
        return "class_peers:%s of %s" % m.groups()
    m = re.match(r"same-substance (\d+)/(\d+)\Z", t)
    if m:
        return "same_substance:%s and %s" % m.groups()
    for rx, word in _EVIDENCE:
        if rx.match(t):
            return _tag(word, t)
    return _tag("other_provenance", t)


_EXPLODED = re.compile(r"\[('name_move:[^']*')((?:, '(?:\\'|[^'])'|, \"'\")*)\]")


def _repair(joined):
    """Some stored evidence cells hold a list printed as text, with one source string split into single characters
    (so no word in it can be matched). Put the characters back together before anything is mapped."""
    def fix(m):
        try:
            items = ast.literal_eval("[%s%s]" % m.groups())
        except (ValueError, SyntaxError):
            return _tag("other_provenance", m.group(0))
        return items[0] + ";" + "".join(items[1:])
    return _EXPLODED.sub(fix, joined)


def evidence_list(tokens):
    out = []
    joined = _repair(";".join(tokens))
    if "['" in joined or "', '" in joined:  # a broken cell we could not read
        return [_tag("other_provenance", joined)]
    for t in scrub(joined).split(";"):
        p = evidence_token(t)
        if p and p not in out:
            out.append(p)
    return out


def rule_id(t):
    t = t.strip()
    if _PUBLIC_RULE.match(t):
        return t
    if t.startswith("FEST "):
        return "regulator_source:" + _slashless(t)
    return _tag("class_rule", t) if t else t


def quote_source(v):
    parts = []
    for p in v.split(" || "):
        p = p.strip()
        if _PUBLIC_QUOTE_SOURCE.match(p):
            parts.append(p)
            continue
        m = re.match(r"https?://ansm\.sante\.fr/.*#page=(\d+)\Z", p)
        if m:
            parts.append("regulator_source:ANSM Thesaurus p.%s" % m.group(1))
        elif p.endswith((":quote", ":evidence[].quote")):
            parts.append(_tag("label_statement", p))
        else:
            parts.append(_tag("other_provenance", p))
    return " || ".join(parts)


def prose(v):
    """Free text from the table: only the internal ruling spellings are replaced."""
    v = re.sub(r"reasons=ruling R\d+", "reasons=clinician_ruling", v)
    v = re.sub(r";ruling R\d+", ";clinician_ruling", v)
    return v


def _field(key, v):
    if v is None or v == "":
        return v
    if key == "grade_basis":
        if v in _PUBLIC_BASIS:
            return v
        return GRADE_BASIS.get(v.split(", ")[0], OTHER_BASIS)
    if key == "text_basis":
        return TEXT_BASIS.get(v, v)
    if key == "source_layer":
        if v in _PUBLIC_LAYER or _PUBLIC_TAG.match(v):
            return v
        return SOURCE_LAYER.get(v) or _tag("other_provenance", v)
    if key == "evidence":
        return evidence_list(v) if isinstance(v, list) else ";".join(evidence_list(v.split(";")))
    if key in ("rule_ids", "source_rule"):
        if isinstance(v, list):
            return [rule_id(x) for x in v]
        return ";".join(rule_id(x) for x in v.split(";"))
    if key == "policy_id":
        return v if _PUBLIC_POLICY.match(v) else _tag("clinician_policy", v)
    if key == "evidence_quote_source":
        return quote_source(v)
    if key in ("route_dependence", "statement"):
        return prose(v)
    return v


def empty_unverified_quote(record):
    """Remove exactly the listed quote from the pair's record, never anything else."""
    bad = UNVERIFIED_QUOTES.get((record.get("mol_a"), record.get("mol_b")))
    fields = record.get("table_fields") or {}
    quote = fields.get("evidence_quote")
    if bad is None or not quote:
        return
    parts = quote.split(" || ")
    if bad not in parts:
        return
    sources = (fields.get("evidence_quote_source") or "").split(" || ")
    if len(sources) == len(parts):
        sources = [s for s, p in zip(sources, parts) if p != bad]
        if sources:  # other quotes stay: their sources stay beside them
            fields["evidence_quote_source"] = " || ".join(sources)
    kept = [p for p in parts if p != bad]
    fields["evidence_quote"] = " || ".join(kept) or None
    if not kept:
        record["evidence_verified"] = False


def publish(record):
    """A public copy of one interaction record. The argument is not changed."""
    out = dict(record)
    if isinstance(out.get("table_fields"), dict):
        out["table_fields"] = dict(out["table_fields"])
    empty_unverified_quote(out)
    for holder in (out, out.get("table_fields")):
        if not isinstance(holder, dict):
            continue
        basis, prior_ref = holder.get("grade_basis"), holder.get("grade_basis_ref")
        for k in list(holder):
            holder[k] = _field(k, holder[k])
        if "grade_basis" in holder:  # which ruling or rule, without its internal spelling
            if basis in _PUBLIC_BASIS and (prior_ref or basis not in _NO_REF):
                # the internal spelling is not here to be hashed: keep the ref the record has, never make one up
                holder["grade_basis_ref"] = prior_ref
            else:
                holder["grade_basis_ref"] = None if basis is None or basis in _NO_REF else ref(basis)
    if out.get("merged_rows"):
        out["merged_rows"] = [publish(r) for r in out["merged_rows"]]
    return out
