"""Rule file format, validation, canonical bytes, rule set id. No network; load() reads one file."""
import datetime
import hashlib
import json
import math
import re

from . import RULES_FORMAT

GRADES = ("info", "minor", "moderate", "major", "contraindicated")  # low to high
RANK = {g: i for i, g in enumerate(GRADES)}
KINDS = ("context", "multi_drug")
STATUSES = ("DRAFT", "SIGNED")
TEXT_MAX = 600

# context keys: (type, low, high) or enum tuple
CONTEXT_KEYS = {
    "age_years": ("num", 0, 120),
    "sex": ("enum", ("female", "male", "other")),
    "weight_kg": ("num", 1, 400),
    "egfr_ml_min": ("num", 0, 200),
    "hepatic_child_pugh": ("enum", ("A", "B", "C")),
    "k_mmol_l": ("num", 1.0, 10.0),
    "mg_mmol_l": ("num", 0.2, 3.0),
    "qtc_ms": ("num", 200, 700),
    "pregnancy": ("enum", ("no", "yes", "unknown")),
    "duration_days": ("durations",),
}

# Named bands (lo inclusive, hi exclusive). Bands are input normalisation only; never logged.
BANDS = {
    "egfr_ml_min": {"<15": (0, 15), "15-29": (15, 30), "30-59": (30, 60), ">=60": (60, 200.0000001)},
    "age_years": {"<18": (0, 18), "18-64": (18, 65), "65-74": (65, 75), ">=75": (75, 120.0000001)},
    "k_mmol_l": {"<3.0": (1.0, 3.0), "3.0-3.4": (3.0, 3.5), "3.5-5.4": (3.5, 5.5), ">=5.5": (5.5, 10.0000001)},
    "mg_mmol_l": {"<0.5": (0.2, 0.5), "0.5-0.69": (0.5, 0.7), ">=0.7": (0.7, 3.0000001)},
    "qtc_ms": {"<450": (200, 450), "450-499": (450, 500), ">=500": (500, 700.0000001)},
}
OPS = ("lt", "le", "gt", "ge", "eq", "ne")
DOSE_UNITS = ("mg", "mg/m2")
FREQS = ("daily", "weekly", "once", "bid", "tid", "qid")
RULE_KEYS = {"rule_id", "kind", "trigger", "effect", "text", "source", "status", "signed_by", "signed_on",
             "signed_sha256"}
SIGN_KEYS = ("status", "signed_sha256")  # not part of the signed body; signed_by and signed_on ARE signed
TRIGGER_KEYS = {"drugs", "table_pair_min", "context_all", "context_any"}
SLOT_KEYS = {"tags_any", "mols_any", "dose", "duration_days"}  # every slot needs mols_any or tags_any
# The engine only raises: an effect severity below major is never valid (no lowering, no reassurance).
EFFECT_GRADES = ("major", "contraindicated")
# Text must never reassure or soften. Case-insensitive, whole words, whitespace collapsed.
SOFTENING = (
    "safe", "safely", "no interaction", "no significant interaction", "no clinically relevant interaction",
    "no clinically significant interaction", "not clinically relevant", "not clinically significant",
    "clinically insignificant", "no monitoring", "no need to monitor", "no monitoring needed", "low risk",
    "low-risk", "can be combined", "can be co-administered", "can be coadministered", "can be used together",
    "can be given together", "can be taken together", "minimal", "negligible", "harmless", "no action",
    "no dose adjustment", "no adjustment", "unlikely", "acceptable", "no concern", "not a concern",
    "no problem", "not a problem", "ok to", "okay to", "fine to", "well tolerated", "not expected",
    "no precautions", "no special precautions", "no risk", "minor interaction", "mild interaction",
)
_SOFT_RE = re.compile(r"(?<![a-z0-9])(?:%s)(?![a-z0-9])" % "|".join(
    re.escape(w).replace(r"\ ", r"\s+") for w in sorted(SOFTENING, key=len, reverse=True)))


class SchemaError(ValueError):
    pass


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def valid_value(key, v):
    """True when v is a valid value for context key (duration_days checked elsewhere)."""
    spec = CONTEXT_KEYS.get(key)
    if spec is None:
        return False
    if spec[0] == "num":
        return is_num(v) and spec[1] <= v <= spec[2]
    if spec[0] == "enum":
        return isinstance(v, str) and v in spec[1]
    return False


def ascii_text_ok(text):
    """True only for ASCII printable characters (0x20-0x7e). Rejects every non-ASCII character (homoglyphs,
    zero-width and other Unicode Cf characters) and every control character, newline and tab included."""
    return isinstance(text, str) and all(0x20 <= ord(c) <= 0x7e for c in text)


def tag_map_sha256(mol_tags):
    """sha256 of the canonical JSON of the mol_tags map (pinned by the rule set field mol_tags_sha256)."""
    return hashlib.sha256(json.dumps(mol_tags, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def softening_in(text):
    """The first reassurance or softening phrase found in text, or None."""
    t = text.lower()
    t = re.sub(r"(?<=[a-z])0(?![0-9])|(?<![0-9])0(?=[a-z])", "o", t)  # N0 -> no
    for v in (t, re.sub(r"[-_/.]", " ", t), re.sub(r"[-_/.]", "", t)):  # separators -> space, or dropped (S-a-f-e)
        m = _SOFT_RE.search(re.sub(r"\s+", " ", v))
        if m:
            return m.group(0)
    return None


def rule_body_sha256(rule):
    """sha256 of the rule body = the rule without status and signed_sha256 (canonical JSON); signed_by and
    signed_on are inside the hash."""
    body = {k: v for k, v in rule.items() if k not in SIGN_KEYS}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def sign_rule(rule, signed_by, signed_on):
    """Return a SIGNED copy of rule with the matching body hash (used by signing tools and tests)."""
    r = dict(rule)
    r.update(status="SIGNED", signed_by=signed_by, signed_on=signed_on)
    r["signed_sha256"] = rule_body_sha256(r)
    return r


def _iso_date(v):
    if not isinstance(v, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[T ][0-9:.+\-Z]+)?", v):
        return False
    try:
        (datetime.date.fromisoformat(v) if len(v) == 10 else datetime.datetime.fromisoformat(v))
    except ValueError:
        return False
    return True


def canonical_bytes(ruleset):
    """Canonical file bytes: the rule set without 'ruleset_id', sorted keys, compact JSON, UTF-8."""
    body = {k: v for k, v in ruleset.items() if k != "ruleset_id"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def ruleset_id(ruleset):
    return hashlib.sha256(canonical_bytes(ruleset)).hexdigest()


def _cond_errors(c, where):
    e = []
    if not isinstance(c, dict):
        return [f"{where}: condition not an object"]
    k = c.get("key")
    if k not in CONTEXT_KEYS or k == "duration_days":
        return [f"{where}: bad context key {k!r}"]
    has_band = "band_in" in c
    if has_band:
        b = c["band_in"]
        if CONTEXT_KEYS[k][0] != "num" or k not in BANDS:
            e.append(f"{where}: no bands for {k}")
        elif not (isinstance(b, list) and b and all(x in BANDS[k] for x in b)):
            e.append(f"{where}: unknown band")
    elif c.get("op") in OPS:
        if CONTEXT_KEYS[k][0] == "num":
            if not is_num(c.get("value")):
                e.append(f"{where}: value not a number")
        elif c["op"] not in ("eq", "ne") or not valid_value(k, c.get("value")):
            e.append(f"{where}: bad enum condition")
    else:
        e.append(f"{where}: needs op or band_in")
    return e


def validate(ruleset):
    """Return a list of error strings (empty = valid)."""
    e = []
    if not isinstance(ruleset, dict):
        return ["rule set not an object"]
    if ruleset.get("format") != RULES_FORMAT:
        e.append("bad format")
    for k in ("name", "version"):
        if not isinstance(ruleset.get(k), str) or not ruleset.get(k):
            e.append(f"missing {k}")
    mt = ruleset.get("mol_tags", {})
    if not isinstance(mt, dict) or not all(isinstance(v, list) and all(isinstance(t, str) for t in v)
                                           for v in mt.values()):
        e.append("mol_tags must map mol id to a list of tag names")
    elif tag_map_error(ruleset):
        e.append(tag_map_error(ruleset))
    rules = ruleset.get("rules")
    if not isinstance(rules, list):
        return e + ["rules must be a list"]
    seen = set()
    for r in rules:
        rid = r.get("rule_id") if isinstance(r, dict) else None
        if isinstance(rid, str) and rid:
            if rid in seen:
                e.append(f"rule {rid!r}: duplicate rule_id")
            seen.add(rid)
        e += rule_errors(r)
        e += _lint(r) if not rule_errors(r) else []
    return e


def tag_map_error(ruleset):
    """The rule set pins its tag map: mol_tags_sha256 must equal the sha256 of mol_tags. None when it does."""
    if not isinstance(ruleset, dict):
        return "rule set not an object"
    if ruleset.get("mol_tags_sha256") != tag_map_sha256(ruleset.get("mol_tags", {})):
        return "mol_tags_sha256 missing or does not match mol_tags"
    return None


def _lint(r):
    """File-level style check (the engine does not need it): a context rule must have a condition."""
    tr = r["trigger"]
    has = (tr.get("context_all") or tr.get("context_any") or tr.get("table_pair_min")
           or any(s.get("dose") or s.get("duration_days") for s in tr["drugs"]))
    return [] if r["kind"] != "context" or has else [
        f"rule {r['rule_id']!r}: context rule needs a context, dose, duration or table_pair_min condition"]


def _int_ok(x):
    return isinstance(x, int) and not isinstance(x, bool)


def rule_errors(r):
    """Errors for one rule (the engine re-checks every rule it is about to fire)."""
    rid = r.get("rule_id") if isinstance(r, dict) else None
    if not isinstance(r, dict) or not isinstance(rid, str) or not rid:
        return ["rule without rule_id"]
    w = f"rule {rid!r}"
    e = []
    if set(r) - RULE_KEYS or RULE_KEYS - set(r):
        return [f"{w}: keys must be exactly {sorted(RULE_KEYS)}"]
    if r["kind"] not in KINDS:
        e.append(f"{w}: bad kind")
    if r["status"] not in STATUSES:
        e.append(f"{w}: bad status")
    sig = (r["signed_by"], r["signed_on"], r["signed_sha256"])
    if r["status"] == "SIGNED":
        if not (isinstance(r["signed_by"], str) and r["signed_by"].strip()):
            e.append(f"{w}: SIGNED needs signed_by")
        if not _iso_date(r["signed_on"]):
            e.append(f"{w}: SIGNED needs an ISO signed_on")
        if not (isinstance(r["signed_sha256"], str) and r["signed_sha256"] == rule_body_sha256(r)):
            e.append(f"{w}: signed_sha256 does not match the rule body")
    elif any(sig):
        e.append(f"{w}: DRAFT must not carry a signature")
    t = r["text"]
    if not isinstance(t, str) or not t.strip() or len(t) > TEXT_MAX:
        e.append(f"{w}: text missing or over {TEXT_MAX} chars")
    elif not ascii_text_ok(t):
        e.append(f"{w}: text must be ASCII printable only")
    elif softening_in(t):
        e.append(f"{w}: text softens or reassures ({softening_in(t)!r})")
    if not isinstance(r["source"], str) or not r["source"]:
        e.append(f"{w}: source missing ('source needed' is allowed)")
    ef = r["effect"]
    if not isinstance(ef, dict) or not (
            (ef.get("type") == "raise_to" and set(ef) == {"type", "grade"} and ef["grade"] in EFFECT_GRADES) or
            (ef.get("type") == "advisory" and set(ef) == {"type", "severity"} and ef["severity"] in EFFECT_GRADES)):
        e.append(f"{w}: bad effect (type raise_to|advisory, grade/severity major or contraindicated)")
    tr = r["trigger"]
    if not isinstance(tr, dict) or set(tr) - TRIGGER_KEYS or not isinstance(tr.get("drugs"), list) or not tr["drugs"]:
        return e + [f"{w}: bad trigger"]
    pm = tr.get("table_pair_min", [])
    if not isinstance(pm, list):
        e.append(f"{w}: bad table_pair_min")
        pm = []
    for p in pm:
        if not (isinstance(p, list) and len(p) == 3 and p[2] in RANK and p[0] != p[1]
                and all(_int_ok(x) and 0 <= x < len(tr["drugs"]) for x in p[:2])):
            e.append(f"{w}: bad table_pair_min")
    for i, s in enumerate(tr["drugs"]):
        if not isinstance(s, dict) or set(s) - SLOT_KEYS:
            e.append(f"{w}: bad drug slot {i}")
            continue
        ta, ma = s.get("tags_any"), s.get("mols_any")
        bad = False
        if "tags_any" in s and not (isinstance(ta, list) and ta and all(isinstance(x, str) and x for x in ta)):
            bad = True
        if "mols_any" in s and not (isinstance(ma, list) and ma and all(_int_ok(x) and x > 0 for x in ma)):
            bad = True
        if bad or not (ta or ma):
            e.append(f"{w}: bad drug slot {i}")
            continue
        d = s.get("dose")
        if d is not None and (not isinstance(d, dict) or d.get("unit") not in DOSE_UNITS
                              or set(d) - {"unit", "freq_any", "ge", "gt", "le", "lt"}
                              or any(not is_num(d[k]) for k in ("ge", "gt", "le", "lt") if k in d)
                              or not isinstance(d.get("freq_any", []), list)
                              or any(f not in FREQS for f in d.get("freq_any", []))):
            e.append(f"{w}: bad dose condition in slot {i}")
        n = s.get("duration_days")
        if n is not None and (not isinstance(n, dict) or set(n) - {"ge", "le"}
                              or any(not is_num(v) for v in n.values())):
            e.append(f"{w}: bad duration condition in slot {i}")
    n_ctx = 0
    for grp in ("context_all", "context_any"):
        conds = tr.get(grp, [])
        if not isinstance(conds, list):
            e.append(f"{w}: {grp} must be a list")
            continue
        for j, c in enumerate(conds):
            e += _cond_errors(c, f"{w} {grp}[{j}]")
            n_ctx += 1
    if r["kind"] == "multi_drug" and len(tr["drugs"]) < 3:
        e.append(f"{w}: multi_drug needs 3 or more drug slots")
    return e


def load(path):
    """Read and validate a rule set file. Returns the dict with 'ruleset_id' filled in."""
    with open(path, encoding="utf-8") as f:
        rs = json.load(f)
    errs = validate(rs)
    if errs:
        raise SchemaError("; ".join(errs[:10]))
    rs["ruleset_id"] = ruleset_id(rs)
    return rs
