"""Pure request logic: validation, resolve -> engine -> answer. No HTTP here.

resolver and engine are injected objects honouring the product interface notes,
so this module is tested against fakes and run against the real packages.
"""
import csv
import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone

from engine.dosing import Advisor
from engine.emit import scrub
from engine.public import publish
from engine.v4 import DOSE_UNITS, ITEM_FIELDS, RELEASES, RULE_ROUTES, Layers, dose_notes, not_loaded
from engine.v5 import Layer as ProductLayer, not_loaded as v5_not_loaded
from engine.v6 import Layer as V6Layer, not_loaded as v6_not_loaded

from . import API_VERSION, SERVICE_VERSION
from .unrecognised import STRING_MAX, did_you_mean

MAX_ITEMS = 200
SPELLING_LOOKUPS_MAX = 200  # extra resolver reads per request, made only to fill did_you_mean
GRADE_RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}
_BODY_KEYS = {"items", "options", "client_ref", "context"}
_CLIENT_REF = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
LOG_NAME_MAX = 80
LOG_PAIRS_MAX = 200
_ITEM_KEYS = {"line_id", "text", "code", "form", "route", "dose", "status", "start", "stop", "generic_name", "brand_name",
              "prn", "release", "daily_dose", "dose_unit"}
ITEM_STATUSES = ("active", "prn", "stopped", "planned", "held")
LINE_ID_MAX = 128
_ISO_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})", re.ASCII)
_ISO_DATETIME = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([01][0-9]|2[0-3]):([0-5][0-9])(:[0-5][0-9])?(Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?", re.ASCII)
ALERT_ID_RECIPE = 2
_OPTION_KEYS = {"min_grade", "include_minor", "v4", "v5", "v6"}
ALERT_GRADES = ("contraindicated", "major", "moderate")  # minor is information, not an alert
RECORD_LISTS = ("alerts", "information", "ungraded_pairs", "suppressed_pairs")  # the lists of interaction records
_OPTIONAL_STR = ("code", "form", "route", "dose")
_NAME_FIELDS = ("generic_name", "brand_name")  # the two name fields of an EMR line: optional, additive


MAX_DEPTH = 32


def _too_deep(raw):
    """True when JSON nesting exceeds MAX_DEPTH. Scans bytes outside strings; skipped when the body
    cannot possibly nest that deep (cheap bracket count)."""
    if raw.count(b"[") + raw.count(b"{") <= MAX_DEPTH:
        return False
    depth = 0
    in_str = esc = False
    for c in raw:
        if in_str:
            if esc:
                esc = False
            elif c == 0x5C:
                esc = True
            elif c == 0x22:
                in_str = False
        elif c == 0x22:
            in_str = True
        elif c in (0x5B, 0x7B):
            depth += 1
            if depth > MAX_DEPTH:
                return True
        elif c in (0x5D, 0x7D):
            depth -= 1
    return False


def _valid_text(obj):
    """False if any string (key or value) is not valid UTF-8 text (lone surrogates). Iterative."""
    stack = [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, str):
            try:
                o.encode("utf-8")
            except UnicodeEncodeError:
                return False
        elif isinstance(o, dict):
            stack.extend(o.keys())
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
    return True


def _iso_ok(v):
    """True for an ISO 8601 date YYYY-MM-DD or date-time YYYY-MM-DDThh:mm[:ss][Z|+hh:mm] (a real calendar date)."""
    m = _ISO_DATE.fullmatch(v) or _ISO_DATETIME.fullmatch(v)
    if not m:
        return False
    try:
        datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return False
    return True


def alert_id(a, lines=None):
    """Stable id of an alert's own content (recipe 2): the pair, what the prescriber is told, and the form_known /
    local_kind of both lines (so a fail-safe topical alert and a known systemic one of the same pair differ).
    `lines` maps line_id -> the engine's per-line dict.
    Not the table id, line ids or provenance fields, so a table release that leaves the advice unchanged keeps it.
    An alert of a row with a route or dose condition also hashes condition_evaluated (true / false), so acknowledging
    the unchecked warning never covers the checked one; other alerts hash the same list as before."""
    fields = ([ALERT_ID_RECIPE, a.get("mol_a"), a.get("mol_b"), a.get("grade"), a.get("action"),
               a.get("action_text"), a.get("form_condition")]
              + [v for lid in (a.get("line_a"), a.get("line_b"))
                 for v in ((lines or {}).get(lid, {}).get("form_known"),
                           (lines or {}).get(lid, {}).get("local_kind"))])
    if a.get("condition_evaluated") is not None:
        fields.append(a["condition_evaluated"])
    payload = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
    return "a%d-%s" % (ALERT_ID_RECIPE, hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16])


def say_listing(records, resolved):
    """Puts `composition_note` on every record about a drug whose line was read through a brand composition taken from a
    public product listing."""
    src = {r.get("line_id"): r["composition_source"] for r in resolved if r.get("composition_source")}
    if not src:
        return
    for a in records:
        got = []
        for side in ("a", "b"):
            s = src.get(a.get("line_" + side))
            if s and a.get("mol_" + side) in s["mol_ids"]:
                got.append({"line_id": a.get("line_" + side), "note": s["note"], "urls": s["urls"]})
        if got:
            a["composition_note"] = got


def withheld_minor(a):
    """A minor pair the client's own include_minor setting kept out of `information`: which drugs on which lines."""
    d = {k: a.get(k) for k in ("alert_id", "line_a", "line_b", "mol_a", "mol_b", "name_a", "name_b", "grade")}
    d["withheld_by"] = "include_minor"
    if a.get("cap"):  # a pair the table grades higher, shown as minor by a cap: say so even when withheld
        d["action"], d["action_text"], d["cap"] = a.get("action"), a.get("action_text"), a["cap"]
    return d


class BadRequest(Exception):
    """Input rejected; message is safe to return (never echoes input values)."""


def alert_sort_key(a):
    return (GRADE_RANK.get(a.get("grade"), 99), a.get("mol_a"), a.get("mol_b"),
            str(a.get("line_a")), str(a.get("line_b")))


def _count_table(table_dir):
    """(pairs, signed) for /health: RELEASE.json counts, else count pairs.csv."""
    pairs = signed = None
    try:
        with open(os.path.join(table_dir, "RELEASE.json"), encoding="utf-8") as f:
            counts = json.load(f).get("counts") or {}
        p = counts.get("pairs")
        if isinstance(p, dict):
            p = sum(v for v in p.values() if isinstance(v, int))
        if isinstance(p, int):
            pairs = p
        s = counts.get("signed", counts.get("signed_n"))
        if isinstance(s, int):
            signed = s
    except (OSError, ValueError, AttributeError):
        pass
    if pairs is None or signed is None:
        n = sg = 0
        try:
            with open(os.path.join(table_dir, "pairs.csv"), encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    n += 1
                    if (row.get("signed") or "").strip().lower() == "true":
                        sg += 1
        except OSError:
            pass
        pairs = n if pairs is None else pairs
        signed = sg if signed is None else signed
    return pairs, signed


class Service:
    def __init__(self, resolver, engine, table_dir=None, info=None, v4_data=None, v5_data=None, v6_data=None):
        """info: optional dict engine_version, resolver_version, table_sha256, content_sha256, pack_format."""
        if resolver.table_id != engine.table_id:
            raise ValueError("resolver and engine loaded different tables")
        info = info or {}
        self.resolver = resolver
        self.engine = engine
        self.dosing = Advisor(merged=getattr(engine, "merged", None))
        # None: started without the V4 data pack; a request that asks for the layers is told nothing was checked
        self.layers = None if v4_data is None else Layers(v4_data, merged=getattr(engine, "merged", None))
        # None: started without the V5 data pack, same rule
        self.products = None if v5_data is None else ProductLayer(v5_data, resolver, engine)
        # None: started without the V6 data pack, same rule
        self.v6 = None if v6_data is None else V6Layer(v6_data)
        self.table_id = engine.table_id
        self.refuted = bool(engine.refuted)
        self.engine_version = info.get("engine_version", "unversioned")
        self.resolver_version = info.get("resolver_version", "unversioned")
        self.table_sha256 = info.get("table_sha256")
        self.content_sha256 = info.get("content_sha256")
        self.pack_format = info.get("pack_format")
        self.pinned = bool(info.get("pinned", False))
        self.loaded_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.pairs, self.signed = _count_table(table_dir) if table_dir else (0, 0)
        self._rows = None
        try:
            from engine import classify_form
            self._classify = classify_form
        except ImportError:  # pragma: no cover
            self._classify = None

    def base(self):
        """Fields carried by EVERY answer, errors included."""
        return {"table_id": self.table_id, "table_version": self.table_id,
                "engine_version": self.engine_version, "api_version": API_VERSION}

    def health(self):
        d = self.base()
        d.update({"status": "ok", "refuted": self.refuted, "pairs": self.pairs, "signed": self.signed,
                  "loaded_at": self.loaded_at, "service_version": SERVICE_VERSION})
        return d

    def version(self):
        d = self.base()
        d.update({"service_version": SERVICE_VERSION, "resolver_version": self.resolver_version,
                  "table_sha256": self.table_sha256, "content_sha256": self.content_sha256, "pinned": self.pinned,
                  "pack_format": self.pack_format,
                  # the data of the v4 layers; null when the service was started without that pack
                  "v4_data": None if self.layers is None else {"table_id": self.layers.table_id,
                                                               "content_sha256": self.layers.content_sha256}})
        if self.products is not None:  # present only when that pack is loaded
            d["v5_data"] = {"table_id": self.products.table_id, "content_sha256": self.products.content_sha256}
        if self.v6 is not None:  # present only when that pack is loaded
            d["v6_data"] = {"table_id": self.v6.table_id, "content_sha256": self.v6.content_sha256}
        return d

    def error(self, message, **extra):
        d = self.base()
        d["error"] = message
        d.update(extra)
        return d

    # ---- /v1/resolve
    def resolve(self, q, code=None, form=None, route=None):
        """-> (status, body, info). Resolver output only."""
        if not q and not code:
            return 400, self.error("q (or code) is required"), {"n_items": 0}
        try:
            r = dict(self.resolver.resolve(q or "", code=code, form=form, route=route))
        except Exception:
            return 500, self.error("internal error while resolving; no result produced"), {"n_items": 1}
        un = r.get("status") != "resolved"
        d = self.base()
        d["resolved"] = r
        info = {"n_items": 1, "n_resolved": 0 if un else 1, "n_unresolved": 1 if un else 0,
                "unresolved": [(q or code or "")[:LOG_NAME_MAX]] if un else [],
                "unrecognised": [q] if un and q else []}
        return 200, d, info

    # ---- /check
    def parse(self, raw):
        """bytes -> dict(items, min_grade, client_ref, context, context_present); raises BadRequest."""
        if _too_deep(raw):
            raise BadRequest("JSON nested deeper than %d levels" % MAX_DEPTH)
        try:
            def no_const(c):
                raise ValueError(c)
            body = json.loads(raw.decode("utf-8"), parse_constant=no_const)
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise BadRequest("body is not valid JSON")
        if not _valid_text(body):
            raise BadRequest("invalid text")
        if not isinstance(body, dict):
            raise BadRequest("body must be a JSON object")
        extra = sorted(set(body) - _BODY_KEYS)
        if extra:
            raise BadRequest("%d unknown field(s)" % len(extra))
        cref = body.get("client_ref")
        if cref is not None and not (isinstance(cref, str) and _CLIENT_REF.fullmatch(cref)):
            raise BadRequest("client_ref must be a string of 1-64 characters from A-Z a-z 0-9 . _ : -")
        ctx = body.get("context")
        if ctx is not None and not isinstance(ctx, dict):
            raise BadRequest("context must be an object")
        items = body.get("items")
        if not isinstance(items, list):
            raise BadRequest("items is required and must be a list")
        if len(items) > MAX_ITEMS:
            raise BadRequest("too many items (max %d)" % MAX_ITEMS)
        opts = body.get("options")
        min_grade = None
        include_minor = False
        v4 = False
        v5 = False
        v6 = False
        if opts is not None:
            if not isinstance(opts, dict):
                raise BadRequest("options must be an object")
            extra = sorted(set(opts) - _OPTION_KEYS)
            if extra:
                raise BadRequest("%d unknown option(s)" % len(extra))
            min_grade = opts.get("min_grade")
            if min_grade is not None and not (isinstance(min_grade, str) and min_grade in GRADE_RANK):
                raise BadRequest("options.min_grade must be one of " + ", ".join(GRADE_RANK))
            include_minor = opts.get("include_minor", False)
            if not isinstance(include_minor, bool):
                raise BadRequest("options.include_minor must be true or false")
            v4 = opts.get("v4", False)
            if not isinstance(v4, bool):
                raise BadRequest("options.v4 must be true or false")
            v5 = opts.get("v5", False)
            if not isinstance(v5, bool):
                raise BadRequest("options.v5 must be true or false")
            v6 = opts.get("v6", False)
            if not isinstance(v6, bool):
                raise BadRequest("options.v6 must be true or false")
        clean, seen = [], set()
        v6_extra = set()
        for i, it in enumerate(items):
            if not isinstance(it, dict):
                raise BadRequest("items[%d] must be an object" % i)
            # the v4 line facts are fields only of a request that asks for the layers
            extra = sorted(set(it) - (_ITEM_KEYS if v4 else _ITEM_KEYS.difference(ITEM_FIELDS)))
            if extra and not v6:
                raise BadRequest("items[%d]: %d unknown field(s)" % (i, len(extra)))
            if v6:
                v6_extra.update(extra)  # named in a V6 note
            text = it.get("text")
            code = it.get("code")
            if text is not None and not isinstance(text, str):
                raise BadRequest("items[%d].text must be a string" % i)
            for k in _NAME_FIELDS:
                if it.get(k) is not None and not isinstance(it.get(k), str):
                    raise BadRequest("items[%d].%s must be a string or null" % (i, k))
            has_name = any((it.get(k) or "").strip() for k in _NAME_FIELDS)
            if text is None and not (isinstance(code, str) and code.strip()) and not has_name:
                raise BadRequest("items[%d] needs text, code, generic_name or brand_name" % i)
            lid = it.get("line_id", "L%d" % i)
            if not isinstance(lid, str):
                raise BadRequest("items[%d].line_id must be a non-empty string" % i)
            if not 1 <= len(lid) <= LINE_ID_MAX:
                raise BadRequest("items[%d].line_id must be 1-%d characters" % (i, LINE_ID_MAX))
            if lid in seen:
                raise BadRequest("items[%d].line_id duplicates an earlier line_id" % i)
            seen.add(lid)
            rec = {"line_id": lid, "text": text if text is not None else ""}
            for k in _NAME_FIELDS:
                if it.get(k) is not None:
                    rec[k] = it[k]          # only when sent: a request without them is handled exactly as before
            for k in _OPTIONAL_STR:
                v = it.get(k)
                if v is not None and not isinstance(v, str):
                    raise BadRequest("items[%d].%s must be a string or null" % (i, k))
                rec[k] = v
            st = it.get("status")
            if st is not None and st not in ITEM_STATUSES:  # also rejects non-strings
                raise BadRequest("items[%d].status must be one of %s" % (i, ", ".join(ITEM_STATUSES)))
            rec["status"] = st
            for k in ("start", "stop"):
                v = it.get(k)
                if v is not None and not (isinstance(v, str) and _iso_ok(v)):
                    raise BadRequest("items[%d].%s must be an ISO 8601 date or date-time" % (i, k))
                rec[k] = v
            # optional facts of the line, used only by the v4 layers (and by V6, which reads them leniently)
            prn, release, dose, unit = it.get("prn"), it.get("release"), it.get("daily_dose"), it.get("dose_unit")
            if v6 and not v4:
                if not isinstance(prn, bool):
                    prn = None
                if release not in RELEASES:
                    release = None
                if isinstance(dose, bool) or not isinstance(dose, (int, float)) or not 0 < dose < 1e9:
                    dose = None
                if not (isinstance(unit, str) and unit.strip().lower() in DOSE_UNITS):
                    unit = None
            if v6:
                fr = it.get("frequency")
                rec["frequency"] = fr[:60] if isinstance(fr, str) else None
            if prn is not None and not isinstance(prn, bool):
                raise BadRequest("items[%d].prn must be true, false or null" % i)
            if release is not None and release not in RELEASES:
                raise BadRequest("items[%d].release must be one of %s" % (i, ", ".join(RELEASES)))
            if dose is not None and (isinstance(dose, bool) or not isinstance(dose, (int, float))
                                     or not 0 < dose < 1e9):
                raise BadRequest("items[%d].daily_dose must be a positive number or null" % i)
            if unit is not None and not (isinstance(unit, str) and unit.strip().lower() in DOSE_UNITS):
                raise BadRequest("items[%d].dose_unit must be mg or microgram" % i)
            rec.update(prn=True if prn is None and st == "prn" else prn, release=release, daily_dose=dose,
                       dose_unit=None if unit is None else DOSE_UNITS[unit.strip().lower()])
            clean.append(rec)
        return {"items": clean, "min_grade": min_grade, "include_minor": include_minor, "client_ref": cref,
                "context": ctx, "context_present": ctx is not None, "v4": v4, "v5": v5, "v6": v6, "v6_item_keys": sorted(v6_extra)}

    def _has_rows(self):
        """Fallback when the resolver gives no has_pairs: molecules with any table row."""
        if self._rows is None:
            pairs = getattr(self.engine, "_pairs", None)
            s = set()
            if pairs:
                for a, b in pairs:
                    s.add(a)
                    s.add(b)
            self._rows = s if pairs else False
        return self._rows

    def _no_row_pairs(self, lines, alerts, suppressed_pairs):
        """Cross-line systemic mol pairs with no alert and no suppression record (and no table row)."""
        seen = {tuple(sorted((a["mol_a"], a["mol_b"]))) for a in alerts}
        for sp in suppressed_pairs:
            seen.add(tuple(sorted((sp["mol_a"], sp["mol_b"]))))
        lookup = getattr(self.engine, "lookup", None)
        sys_lines = []
        for ln in lines:
            if self._classify is not None:
                try:
                    if self._classify(ln.get("form"), ln.get("route"), ())["local"]:
                        continue
                except Exception:
                    pass
            sys_lines.append({int(i["mol_id"]) for i in ln["ingredients"]})
        out = set()
        for i in range(len(sys_lines)):
            for j in range(i + 1, len(sys_lines)):
                for x in sys_lines[i]:
                    for y in sys_lines[j]:
                        if x == y:
                            continue
                        k = (x, y) if x < y else (y, x)
                        if k in seen or k in out:
                            continue
                        if lookup is not None and lookup(*k) is not None:
                            continue
                        out.add(k)
        return sorted(out)

    @staticmethod
    def line_form_fields(r, it):
        """(form, route, form_source) the engine sees for a resolved line.
        form_source is the resolver's own value. It is 'request' only where the CLIENT's structured form/route
        produced it; a local word the resolver read from the line's text is never promoted to 'request'. A missing or
        unknown value is 'none' (the engine never treats a line from text as structured)."""
        form, route, fs = r.get("form"), r.get("route"), r.get("form_source")
        if fs not in ("formulary_code", "formulary_exact", "request", "line_word", "none"):
            fs = "none"
        c_form, c_route = (it.get("form") or "").strip(), (it.get("route") or "").strip()
        if fs == "request" and not (c_form or c_route):
            fs = "none"  # 'request' without a client field is not a client field
        if fs in ("line_word", "none", "formulary_code", "formulary_exact") and c_route:
            try:
                from engine.core import STRUCTURED_LOCAL, _norm_val
                from resolver.normalise import canonical_route
                ok = canonical_route(it["route"]) and canonical_route(it["route"]) == route
            except Exception:
                ok = False
            if ok:
                # the client's own route is a structured field: the line is judged on it, and a LOCAL form word that
                # came from the line's text is not a structured field (a plain dosage form stays: it can contradict)
                if fs in ("line_word", "none") and form and _norm_val(form) in STRUCTURED_LOCAL:
                    form = None
                fs = "request"
        return form, route, fs

    def _did_you_mean(self, r, reason, names, lookups):
        """The did_you_mean names of one unchecked line or part: the resolver's candidates; when there are none, its
        spelling suggestions. A line sent by name fields, and a part of a line, carry no suggestions of their own, so
        each of `names` that was not recognised is read alone for them. Display only: none of this is ever checked.
        `lookups` is the request's remaining number of such extra reads, held in a one-item list."""
        out = (did_you_mean(r.get("part_suggestions") and r.get("suggestions"))
               or did_you_mean(r.get("candidate_sets")) or did_you_mean(r.get("candidates"))
               or did_you_mean(r.get("suggestions")))
        if out or reason not in ("no_match", "combination_component_unresolved"):
            return out
        found = []
        for name in names:
            name = (name or "").strip()
            if name and len(name) <= STRING_MAX and lookups[0] > 0:
                lookups[0] -= 1
                x = self.resolver.resolve(name, code=None, form=None, route=None)
                found.extend(x.get("suggestions") or [a["read_as"] for a in x.get("spelling_assumed") or ()])
        return did_you_mean(found)

    def check(self, raw):
        """bytes -> (status, dict, info). Never a partial answer. info feeds the request log
        (counts + unresolved/no-data names only; never other item text) and the service's unrecognised-name log
        (info["unrecognised"]: the name strings that were not resolved)."""
        t0 = time.perf_counter()
        info = {}
        try:
            req = self.parse(raw)
        except BadRequest as e:
            return 400, self.error(str(e)), info
        except Exception:  # any other parse failure is still a client error, never a dropped connection
            return 400, self.error("bad request"), info
        items, min_grade = req["items"], req["min_grade"]
        info.update(client_ref=req["client_ref"], context_present=req["context_present"], n_items=len(items))
        try:
            resolved, unresolved, lines, nodata, unrecognised = [], [], [], [], []
            lookups = [SPELLING_LOOKUPS_MAX]
            ungraded_only = getattr(self.engine, "ungraded_only_mols", set)()
            for it in items:
                named = any((it.get(k) or "").strip() for k in _NAME_FIELDS)
                if named:  # a resolver without resolve_fields fails the request: a name field is never silently dropped
                    r = dict(self.resolver.resolve_fields(it["text"], code=it["code"], form=it["form"], route=it["route"],
                                                          generic_name=it.get("generic_name"),
                                                          brand_name=it.get("brand_name")))
                else:
                    r = dict(self.resolver.resolve(it["text"], code=it["code"],
                                                   form=it["form"], route=it["route"]))
                r["line_id"] = it["line_id"]
                # echoed untouched, no effect on the check (reserved for v2). `status` is the resolver's own key
                # (resolved/unresolved), so the item's status is echoed as `item_status`.
                r["item_status"], r["start"], r["stop"] = it["status"], it["start"], it["stop"]
                r.setdefault("form_known", None)
                r.setdefault("local_kind", None)  # replaced by the engine's per-line answer below
                shown = it["text"] or (it.get("generic_name") or "").strip() or (it.get("brand_name") or "").strip()
                if (not shown) and (it["code"] or "").strip() and r.get("unresolved_reason") == "empty":
                    r["unresolved_reason"] = "no_match"  # a code-only line with an unknown code: not "empty"
                resolved.append(r)
                if r.get("status") == "resolved":
                    ings = r.get("ingredients") or []
                    f_form, f_route, f_src = self.line_form_fields(r, it)
                    lines.append({"line_id": it["line_id"], "ingredients": ings,
                                  "form": f_form, "route": f_route, "form_source": f_src,
                                  # the words written about the line, read only for the topical cap (engine.caps)
                                  "written": [it.get(k) for k in ("text", "brand_name", "generic_name", "form")],
                                  # a line with a part left unchecked may be a combination: its dose is nobody's
                                  "dose": None if r.get("unchecked_parts") else it["dose"],
                                  "geri": {"prn": it["prn"], "release": it["release"],
                                           "daily_dose": None if r.get("unchecked_parts") else it["daily_dose"],
                                           "dose_unit": it["dose_unit"],
                                           "start_date": it["start"][:10] if it["start"] else None,
                                           "route": (it["route"] or "").strip().lower()
                                           if (it["route"] or "").strip().lower() in RULE_ROUTES else None}})
                    for ing in ings:
                        hp = ing.get("has_pairs")
                        if hp is None:
                            rows = self._has_rows()
                            hp = True if rows is False else (int(ing["mol_id"]) in rows)
                        # keyed on GRADED rows: ungraded rows alone never silence the notice
                        reason = ("no table rows" if hp is False
                                  else "no graded table rows" if int(ing["mol_id"]) in ungraded_only else None)
                        if reason:
                            nodata.append({"line_id": it["line_id"], "text": r.get("input", it["text"]),
                                           "mol_id": ing["mol_id"], "name": ing.get("name"),
                                           "reason": reason})
                    for part in r.get("unchecked_parts") or []:
                        # a partly checked line lists each part it could not check, so it cannot be missed
                        unresolved.append({"line_id": it["line_id"], "text": part.get("text"),
                                           "reason": part.get("reason") or "not_checkable_component",
                                           "part_of_line": True,
                                           "did_you_mean": self._did_you_mean(
                                               part, part.get("reason"), [part.get("text")], lookups)})
                        unrecognised.append(part.get("text"))
                else:
                    reason = r.get("unresolved_reason") or "no_match"
                    names = [(it.get(k) or "").split(" | ", 1)[0] for k in _NAME_FIELDS] if named else []
                    unresolved.append({"line_id": it["line_id"], "text": shown or (it["code"] or ""),
                                       "reason": reason,
                                       "did_you_mean": self._did_you_mean(r, reason, names, lookups)})
                    # the log takes the name strings the resolver read, never a code: with a name field sent, those are
                    # the name fields (text is not read then)
                    if named:
                        unrecognised.extend((it.get(k) or "").split(" | ", 1)[0] for k in _NAME_FIELDS)
                    else:
                        unrecognised.append(it["text"])
            res = self.engine.check(lines)
            info_by_line = {d.get("line_id"): d for d in (res.get("lines") or [])}
            for r in resolved:
                d = info_by_line.get(r["line_id"])
                if d is not None:
                    r["form_known"], r["local_kind"] = d.get("form_known"), d.get("local_kind")  # the engine's own value
            all_alerts = sorted(res.get("alerts") or [], key=alert_sort_key)
            minor = [a for a in all_alerts if a.get("grade") == "minor"]
            alerts = [a for a in all_alerts if a.get("grade") != "minor"]  # minor is information, never an alert
            for a in all_alerts:
                a["alert_id"] = alert_id(a, info_by_line)
            if min_grade is not None:
                cut = GRADE_RANK[min_grade]
                alerts = [a for a in alerts if GRADE_RANK.get(a.get("grade"), 99) <= cut]
            out = self.base()
            out.update({"refuted": self.refuted,
                        "resolved": resolved, "alerts": alerts,
                        "duplications": res.get("duplications") or [],
                        "information": minor if req["include_minor"] else [],
                        "minor_withheld": 0 if req["include_minor"] else len(minor),
                        "minor_withheld_pairs": [] if req["include_minor"] else [withheld_minor(a) for a in minor],
                        "unresolved": unresolved,
                        "no_interaction_data": nodata,
                        "advisories": [],
                        "suppressed": res.get("suppressed") or {},
                        "suppressed_pairs": res.get("suppressed_pairs") or [],
                        "ungraded_pairs": res.get("ungraded_pairs") or [],
                        "pairs_checked": res.get("pairs_checked", 0)})
            if req["client_ref"] is not None:
                out["client_ref"] = req["client_ref"]
            say_listing(out["alerts"] + out["information"] + out["minor_withheld_pairs"] + out["ungraded_pairs"]
                        + out["suppressed_pairs"], resolved)
            nrp = self._no_row_pairs(lines, all_alerts, res.get("suppressed_pairs") or [])
            # additive: patient-parameter dose advice, apart from every interaction list
            advice, used = self.dosing.advise(
                lines, req["context"], {k: v.get("local_kind") for k, v in info_by_line.items() if v.get("local_kind")},
                layers=req["v4"])
            out["dose_advice"] = scrub(advice)
            if used is not None:
                out["dose_advice_context"] = scrub(used)
            # additive: geriatric, allergy and population layers, apart from every interaction list; only when asked
            if req["v4"] and self.layers is None:
                out["v4"] = not_loaded()
            elif req["v4"]:
                out["v4"] = scrub(self.layers.check(
                    lines, req["context"], resolver=self.resolver,
                    local_kinds={k: v.get("local_kind") for k, v in info_by_line.items() if v.get("local_kind")},
                    unread_lines=[u.get("text") or "line %s" % u.get("line_id") for u in unresolved]))
                if used is not None:
                    out["dose_advice_context"]["notes"] = dose_notes(out["dose_advice_context"]["notes"])
            # additive: product, herbal and homoeopathy layer, apart from every interaction list; only when asked
            if req["v5"] and self.products is None:
                out["v5"] = v5_not_loaded()
            elif req["v5"]:
                v5 = self.products.check(
                    items, resolved, lines, req["context"],
                    local_kinds={k: v.get("local_kind") for k, v in info_by_line.items() if v.get("local_kind")},
                    allergy_layers=self.layers, v4=out.get("v4") if req["v4"] else None, base_alerts=alerts)
                for a in v5["table_alerts"]:
                    a["alert_id"] = alert_id(a, info_by_line)
                v5["table_alerts"] = [publish(a) for a in v5["table_alerts"]]
                out["v5"] = scrub(v5)
            # additive: patient- and dose-aware layer, apart from every interaction list; only when asked
            if req["v6"] and self.v6 is None:
                out["v6"] = v6_not_loaded()
            elif req["v6"]:
                out["v6"] = scrub(self.v6.check(items, lines, req["context"], base_alerts=alerts, item_keys=req.get("v6_item_keys") or ()))
            needed = {}
            for a in advice:
                if a["needs"]:
                    needed[a["needs"]] = needed.get(a["needs"], 0) + 1
        except ValueError as e:
            if str(e).startswith("duplicate line_id"):
                return 400, self.error("duplicate line_id"), info
            return 500, self.error("internal error while checking; no result produced"), info
        except Exception:  # fail loud, no partial answer, no input echoed
            return 500, self.error("internal error while checking; no result produced"), info
        by_grade = {}
        for a in alerts:
            by_grade[a["grade"]] = by_grade.get(a["grade"], 0) + 1
        info.update(n_resolved=len(lines), n_unresolved=len(unresolved), alerts_by_grade=by_grade,
                    unresolved=[u["text"][:LOG_NAME_MAX] for u in unresolved],
                    no_data=sorted({(n["name"] or "")[:LOG_NAME_MAX] for n in nodata}),
                    no_row_pairs=[list(p) for p in nrp[:LOG_PAIRS_MAX]],
                    no_row_pairs_total=len(nrp),
                    unrecognised=[s for s in unrecognised if isinstance(s, str) and s.strip()],
                    minor_withheld=out["minor_withheld"], needs_input=needed)
        try:  # last step: internal identifiers and paths never leave. A failure here sends nothing
            for k in RECORD_LISTS:
                out[k] = [publish(r) for r in out[k]]
        except Exception:
            return 500, self.error("internal error while checking; no result produced"), info
        out["timing_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return 200, out, info
