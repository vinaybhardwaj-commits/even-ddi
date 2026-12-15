"""Grading upgrade (Veda's precedence order, 14 Dec 2026; approved by Vinay Bhardwaj, no clinician sign-off needed).

Rule data lives in engine/data/grading/ (class_rules.json, upgrade_data.json, grading_policy.json); the shipped pair
table is not edited. Every behaviour here has a flag (grading_policy.json "flags"), all ON by default. Flags can be
turned off for a process with DDI_GRADING_FLAGS="name=0,other=0" or for one request with options.grading_flags.

Order applied by Engine.check (Veda section 5):
 1 normalise: stopped lines dropped (offset window kept); carried-forward lines gated (duration / 30 days; SOS/PRN never)
 2 gate by route, form and local product (engine.core + topical helpers here; local-product exceptions kept)
 3 pair lookup; no row -> not_assessed, then class fallback (engine.class_fallback)
 4 base grade from the table row
 5 label floor / regulator-only contraindicated -> major + review
 6 context rules (engine.context_rules, D-228 dose rules)
 7 overlays: raise only, tagged
 8 display caps: shown tier only (stored_grade keeps the grade)
 9 merge: strictest stored grade
10 output: grade_trail + source_citation on every alert; insufficient shown as unknown
"""
import contextlib
import contextvars
import datetime
import json
import os
import re

_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "grading")
RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}
_cache = {}


def data(name):
    """One of the three JSON files, loaded once."""
    if name not in _cache:
        with open(os.path.join(_DATA, name), encoding="utf-8") as f:
            _cache[name] = json.load(f)
    return _cache[name]


def policy():
    return data("grading_policy.json")


DEFAULT_FLAGS = {k: True for k in policy()["flags"]}
_flags = contextvars.ContextVar("ddi_grading_flags", default=None)


_env_cache = {}


def _env_flags():
    """DEFAULT_FLAGS (all on), then DDI_GRADING_FLAGS="all=0,label_floor=1" (applied left to right; 'all' sets every flag)."""
    raw = os.environ.get("DDI_GRADING_FLAGS") or ""
    if raw not in _env_cache:
        out = dict(DEFAULT_FLAGS)
        for part in raw.split(","):
            if "=" in part:
                k, v = part.split("=", 1)
                k, val = k.strip(), v.strip().lower() not in ("0", "false", "off", "no")
                if k == "all":
                    out = {n: val for n in out}
                elif k in out:
                    out[k] = val
        _env_cache[raw] = out
    return dict(_env_cache[raw])


ALL_OFF = {k: False for k in DEFAULT_FLAGS}  # the v7.0.2 behaviour


def flags():
    f = _flags.get()
    return f if f is not None else _env_flags()


def on(name):
    return bool(flags().get(name, False))


@contextlib.contextmanager
def use_flags(overrides=None):
    """Flags for one request: the flags in force (process env, or an enclosing use_flags), then the request's own
    overrides ({name: bool})."""
    f = dict(flags())
    for k, v in (overrides or {}).items():
        if k in f and isinstance(v, bool):
            f[k] = v
    tok = _flags.set(f)
    try:
        yield f
    finally:
        _flags.reset(tok)


def validate_flag_overrides(v):
    """-> error text or None (options.grading_flags)."""
    if not isinstance(v, dict):
        return "options.grading_flags must be an object of flag name -> true/false"
    bad = sorted(k for k in v if k not in DEFAULT_FLAGS)
    if bad:
        return "options.grading_flags: unknown flag(s) %s" % ", ".join(bad[:5])
    if any(not isinstance(x, bool) for x in v.values()):
        return "options.grading_flags values must be true or false"
    return None


# ---------------------------------------------------------------- names -> molecule ids
class Names:
    """Resolves rule-data drug names to table molecule ids: preferred names, the table's aliases, and 'atc:PREFIX'."""

    def __init__(self, engine):
        self.e = engine
        self.by_name = {}
        for m, n in engine.mol_names.items():
            if n:
                self.by_name.setdefault(" ".join(n.lower().split()), set()).add(m)
        path = os.path.join(engine.table_dir, "aliases.csv") if getattr(engine, "table_dir", None) else ""
        self.alias = {}
        if os.path.exists(path):
            import csv
            with open(path, newline="", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    try:
                        self.alias.setdefault(" ".join(row["alias_light"].lower().split()), set()).add(int(row["mol_id"]))
                    except (KeyError, ValueError):
                        continue
        self.aliases = policy().get("class_name_aliases", {})
        self.unresolved = set()
        self._memo = {}

    def ids(self, name):
        if name in self._memo:
            return self._memo[name]
        out = set()
        for nm in self.aliases.get(name, [name]):
            if nm.startswith("atc:"):
                p = nm[4:]
                out |= {m for m, cs in self.e.mol_atc.items() if any(c.startswith(p) for c in cs)}
                continue
            key = " ".join(re.sub(r"\([^)]*\)", " ", nm).lower().split())
            raw = " ".join(nm.lower().split())     # a name whose own brackets are part of it: "Rho(D) immune globulin"
            got = self.by_name.get(raw) or self.by_name.get(key) or self.alias.get(key) or set()
            out |= got
        if not out:
            self.unresolved.add(name)
        self._memo[name] = frozenset(out)
        return self._memo[name]

    def many(self, names):
        out = set()
        for n in names or ():
            out |= self.ids(n)
        return frozenset(out)

    def atc(self, prefixes):
        ps = tuple(prefixes or ())
        if not ps:
            return frozenset()
        return frozenset(m for m, cs in self.e.mol_atc.items() if any(c.startswith(ps) for c in cs))


def names(engine):
    n = getattr(engine, "_grading_names", None)
    if n is None:
        n = Names(engine)
        engine._grading_names = n
    return n


# ---------------------------------------------------------------- step 1: line status
def _date(v):
    if not v or not isinstance(v, str):
        return None
    try:
        return datetime.date(int(v[0:4]), int(v[5:7]), int(v[8:10]))
    except (ValueError, IndexError):
        return None


_DUR = re.compile(r"(\d+(?:\.\d+)?)\s*(d|day|days|w|wk|wks|week|weeks|m|mo|mon|month|months|y|yr|year|years)\b", re.I)
_UNIT_DAYS = {"d": 1, "day": 1, "days": 1, "w": 7, "wk": 7, "wks": 7, "week": 7, "weeks": 7, "m": 30, "mo": 30, "mon": 30,
              "month": 30, "months": 30, "y": 365, "yr": 365, "year": 365, "years": 365}


def duration_days(text):
    """Prescribed duration in days ('5 days', '2 weeks', '1 month', 'x 10 days'), or None when none can be read
    ('continue', 'SOS', blank)."""
    if not text or not isinstance(text, str):
        return None
    m = _DUR.search(text)
    if not m:
        return None
    return float(m.group(1)) * _UNIT_DAYS[m.group(2).lower()]


def origin_of(ln):
    """'carried' | 'new' | None (unknown -> treated as new: fail-safe, the line alerts)."""
    cf = policy()["carried_forward"]
    o = str(ln.get("origin") or "").strip().lower()
    if o in cf["origin_carried_values"]:
        return "carried"
    if o in cf["origin_new_values"]:
        return "new"
    if on("carried_forward_from_line_id_prefix"):
        lid = str(ln.get("item_id") or ln.get("line_id") or "")
        if re.match(cf["line_id_carried"], lid):
            return "carried"
        if re.match(cf["line_id_new"], lid):
            return "new"
    return None


def is_prn(ln):
    if ln.get("item_status") == "prn" or ln.get("prn") is True or (ln.get("geri") or {}).get("prn") is True:
        return True
    rx = ln.get("rx") or {}
    text = " ".join(str(x) for x in (rx.get("frequency"), rx.get("dosage"), ln.get("duration")) if x)
    return bool(re.search(policy()["carried_forward"]["prn_pattern"], text, re.I))


def _offset_days(engine, ings):
    best = None
    nm = names(engine)
    for o in policy()["stopped_offsets"]:
        ids = nm.many(o["drugs"])
        if any(m in ids for m in ings):
            best = max(best or 0, o["days"])
    return best


def line_exclusion(engine, ln, as_of):
    """(reason, note) when the line takes part in no pair, else (None, note-or-None)."""
    ings = [int(i["mol_id"]) for i in ln.get("ingredients") or []]
    stop = _date(ln.get("stop"))
    stopped = ln.get("item_status") == "stopped" or (stop is not None and as_of is not None and stop < as_of)
    if stopped and on("drop_stopped_lines"):
        off = _offset_days(engine, ings)
        if off is not None and (stop is None or as_of is None or (as_of - stop).days <= off):
            return None, "stopped, kept inside its %d-day offset window" % off
        return "stopped", None
    if origin_of(ln) == "carried":
        if on("carried_forward_prn_never") and is_prn(ln):
            return "carried_forward_prn", None
        if on("carried_forward_duration_or_30d"):
            start = _date(ln.get("start"))
            if start is not None and as_of is not None:
                age = (as_of - start).days
                dur = duration_days(ln.get("duration"))
                if dur is not None:
                    if start + datetime.timedelta(days=dur) < as_of:
                        return "carried_forward_course_ended", None
                elif age > policy()["carried_forward"]["max_age_days_without_duration"]:
                    return "carried_forward_older_than_30_days", None
    return None, None


EXCLUSION_TEXT = {
    "stopped": "stopped: not checked against the other lines",
    "carried_forward_prn": "an SOS / as-needed medicine from an earlier prescription: never carried forward (repeat it on this prescription to check it)",
    "carried_forward_course_ended": "carried forward from an earlier prescription whose stated course had ended by this date",
    "carried_forward_older_than_30_days": "carried forward from an earlier prescription more than 30 days ago with no stated duration",
}


# ---------------------------------------------------------------- trail and citation
def trail(a, step, before, after, rule=None, reason=None):
    if not on("grade_trail"):
        return a
    a.setdefault("grade_trail", []).append({"step": step, "grade_before": before, "grade_after": after,
                                            "rule_id": rule, "note": reason})
    return a


def public_citations(cits):
    """Citations as shown in an answer: key and title only. URLs stay in the rule data files (the release gate keeps
    links and paths out of answers; tests/test_no_internal_strings.py)."""
    return [{"key": c.get("key"), "text": c.get("title")} for c in (cits or []) if isinstance(c, dict)]


def citation_for_row(a, table_id):
    return {"basis": a.get("grade_basis"), "source": a.get("source") or None, "table_id": table_id,
            "source_edition": a.get("source_edition") or None, "signed": is_true(a.get("signed")),
            "evidence": [e for e in (a.get("evidence") or []) if not str(e).startswith("flag:")][:8]}


# ---------------------------------------------------------------- step 5: label floor / regulator-only
def label_floor_map(engine):
    lf = getattr(engine, "_grading_label_floor", None)
    if lf is None:
        nm = names(engine)
        lf = {}
        for p in policy()["label_floor"]["pairs"]:
            for x in nm.many(p["a"]):
                for y in nm.many(p["b"]):
                    if x != y:
                        lf[(min(x, y), max(x, y))] = p
        engine._grading_label_floor = lf
    return lf


def owner_no_alert(engine, k):
    """The pair rule (a, b) names an owner decision of 'no alert' (flag fenofibrate_rosuvastatin_no_alert) -> its record or None."""
    if not on("fenofibrate_rosuvastatin_no_alert"):
        return None
    m = getattr(engine, "_g_owner_no", None)
    if m is None:
        nm = names(engine)
        m = []
        for rec in policy().get("owner_no_alert_pairs", {}).values():
            m.append((nm.many(rec["a"]), nm.many(rec["b"]), rec))
        engine._g_owner_no = m
    for A, B, rec in m:
        if (k[0] in A and k[1] in B) or (k[1] in A and k[0] in B):
            return rec
    return None


def signed_map(engine):
    """{(mol_a, mol_b): signed grade} from the table's signed_set: no grading-upgrade step goes below it."""
    m = getattr(engine, "_g_signed_map", None)
    if m is None:
        m = {}
        for r in getattr(engine, "signed_set", None) or []:
            try:
                x, y = int(r["mol_a"]), int(r["mol_b"])
            except (KeyError, TypeError, ValueError):
                continue
            g = r.get("signed_grade")
            if g in RANK:
                m[(min(x, y), max(x, y))] = g
        engine._g_signed_map = m
    return m


def _locked_floor(engine, k):
    keep = policy()["regulator_only"].get("keep_contraindicated") or {}
    m = getattr(engine, "_g_locked", None)
    if m is None:
        nm = names(engine)
        anyp = set(nm.many(keep.get("any_partner", [])))
        pairs = set()
        for x, y in keep.get("pairs", []):
            for i in nm.ids(x):
                for j in nm.ids(y):
                    pairs.add((min(i, j), max(i, j)))
        m = engine._g_locked = (anyp, pairs)
    return k[0] in m[0] or k[1] in m[0] or (min(k), max(k)) in m[1]


def keep_signed_floor(engine, a, before):
    """A grading-upgrade step lowered the grade: never below the clinician-signed grade of the pair."""
    s = signed_map(engine).get((min(a["mol_a"], a["mol_b"]), max(a["mol_a"], a["mol_b"])))
    if s is None or a["grade"] not in RANK or RANK[a["grade"]] <= RANK[s]:
        return a
    floor = s if RANK[s] >= RANK.get(before, 0) else before
    lowered = a["grade"]
    a["grade"] = floor
    if floor == "contraindicated":
        a["action"] = "avoid"
    a.pop("review", None) if a.get("contraindicated_basis") == "regulator_only" else None
    a.pop("contraindicated_basis", None) if a.get("contraindicated_basis") == "regulator_only" else None
    trail(a, "5_signed_floor", lowered, floor, "signed_set", "the pair has a clinician-signed grade; no rule goes below it")
    return a


def floor_and_regulator(engine, a, raw_row):
    k = (a["mol_a"], a["mol_b"])
    g = a["grade"]
    lf = label_floor_map(engine).get(k) if on("label_floor") else None
    if lf is not None:
        a["label_clause"] = {"text": lf["clause"], "rule_id": lf["rule_id"]}  # the link stays in grading_policy.json
        if g != "contraindicated":
            a["grade"] = "contraindicated"
            a["action"] = "avoid"
            a["action_missing"] = False
            trail(a, "5_label_floor", g, "contraindicated", lf["rule_id"], lf["clause"])
        return a
    if (on("regulator_only_contraindicated_to_major") and g == "contraindicated"
            and a.get("grade_basis") == policy()["regulator_only"]["basis"] and not is_true(a.get("signed"))
            and (min(k), max(k)) not in signed_map(engine) and not _locked_floor(engine, k)
            and not _fda_confirmed(engine, a, k)):
        ro = policy()["regulator_only"]
        a["grade"] = "major"
        a["review"] = True
        a["contraindicated_basis"] = "regulator_only"
        if a.get("action") in (None, "", "none", "avoid"):
            a["action"] = "review"
        trail(a, "5_regulator_only", g, "major", ro["rule_id"], ro["text"])
    return a


def _fda_confirmed(engine, a, k):
    """RC-15: a regulator-only row that Veda's FDA cross-check confirms (FDA section 4 + EU / ANSM) is not demoted by VR-B2.
    The alert says so: fda_crosscheck {rule_id, rc, from, to, vr_b2_exempt} and a trail step."""
    from . import fda_crosscheck as FX
    if not FX.vr_b2_exempt(engine, k):
        return False
    r = FX.rule_for(engine, k)
    a["fda_crosscheck"] = {"rule_id": r["id"], "rc": r["rc"], "from": a["grade"], "to": a["grade"], "vr_b2_exempt": True}
    a["rule_ids"] = list(a.get("rule_ids") or []) + [r["id"]]
    a["source_citation"] = {"basis": FX.BASIS, "rule_id": r["id"], "citations": FX._cits(r)}
    trail(a, "5_regulator_only", a["grade"], a["grade"], r["id"],
          "regulator-only contraindication confirmed by FDA section 4 and EU / ANSM (FDA cross-check %s): VR-B2 does not apply" % r["rc"])
    return True


def is_true(v):
    """A 'signed'-style field read safely: True only for True or the string "true" (the pack mixes strings and booleans)."""
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() == "true"


def policy_names():
    """Every drug name the grading policy's floors and lists use: [(where, name)]."""
    p = policy()
    out = []
    for lf in p["label_floor"]["pairs"]:
        out += [(lf["rule_id"], n) for n in lf["a"] + lf["b"]]
    keep = p["regulator_only"].get("keep_contraindicated") or {}
    out += [("keep_contraindicated", n) for n in keep.get("any_partner", [])]
    out += [("keep_contraindicated", n) for pr in keep.get("pairs", []) for n in pr]
    for key, rec in (p.get("owner_no_alert_pairs") or {}).items():
        out += [(key, n) for n in rec["a"] + rec["b"]]
    return out


def unresolved_policy_names(engine):
    """[(where, name)] of policy names that resolve to no table molecule (a floor that would skip silently)."""
    nm = names(engine)
    return [(w, n) for w, n in policy_names() if not nm.ids(n)]


# ---------------------------------------------------------------- step 7: overlay tags
def overlay_tags(a):
    if not on("overlay_tags"):
        return a
    b = a.get("grade_basis")
    tags = []
    if b in ("dr_raised", "dr_single_source") or a.get("dr_overlay"):
        tags += ["single_source", "unreviewed"]
    if b in ("model_assessment", "evidence_panel"):
        tags.append("unreviewed")
    if tags:
        a["tags"] = sorted(set(a.get("tags", []) + tags))
    return a


# ---------------------------------------------------------------- step 8: absorption intervals
def absorption_map(engine):
    am = getattr(engine, "_grading_absorption", None)
    if am is None:
        nm = names(engine)
        am = {}
        for it in data("upgrade_data.json")["absorption_intervals"]["items"]:
            a, b = it["pair"]
            for x in nm.ids(a):
                for y in nm.ids(b):
                    if x != y:
                        am[(min(x, y), max(x, y))] = it
        engine._grading_absorption = am
    return am


def iv_iron_ids(engine):
    return names(engine).many(policy()["absorption"]["iv_only_iron"])


# ---------------------------------------------------------------- not_assessed
def high_alert_ids(engine):
    h = getattr(engine, "_grading_high_alert", None)
    if h is None:
        nm = names(engine)
        ha = policy()["high_alert"]
        h = nm.atc(ha["atc"]) | nm.many(ha["names"])
        engine._grading_high_alert = h
    return h


INSUFFICIENT_TEXT = "Not enough evidence to grade. Treat as unknown."
