"""Pure request logic: validation, resolve -> engine -> answer. No HTTP here.

resolver and engine are injected objects honouring .bc/PRODUCT-INTERFACES.md,
so this module is tested against fakes and run against the real packages.
"""
import csv
import json
import os
import re
import time
from datetime import datetime, timezone

from . import API_VERSION, SERVICE_VERSION

MAX_ITEMS = 200
GRADE_RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}
_BODY_KEYS = {"items", "options", "client_ref", "context"}
_CLIENT_REF = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
LOG_NAME_MAX = 80
LOG_PAIRS_MAX = 200
_ITEM_KEYS = {"line_id", "text", "code", "form", "route", "dose"}
_OPTION_KEYS = {"min_grade", "include_minor"}
ALERT_GRADES = ("contraindicated", "major", "moderate")  # minor is information, not an alert (ORDER 082c)
_OPTIONAL_STR = ("code", "form", "route", "dose")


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
    def __init__(self, resolver, engine, table_dir=None, info=None):
        """info: optional dict engine_version, resolver_version, table_sha256, content_sha256, pack_format."""
        if resolver.table_id != engine.table_id:
            raise ValueError("resolver and engine loaded different tables")
        info = info or {}
        self.resolver = resolver
        self.engine = engine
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
                  "pack_format": self.pack_format})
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
                "unresolved": [(q or code or "")[:LOG_NAME_MAX]] if un else []}
        return 200, d, info

    # ---- /check
    def parse(self, raw):
        """bytes -> dict(items, min_grade, client_ref, context_present); raises BadRequest."""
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
        if cref is not None and not (isinstance(cref, str) and _CLIENT_REF.match(cref)):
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
        clean, seen = [], set()
        for i, it in enumerate(items):
            if not isinstance(it, dict):
                raise BadRequest("items[%d] must be an object" % i)
            extra = sorted(set(it) - _ITEM_KEYS)
            if extra:
                raise BadRequest("items[%d]: %d unknown field(s)" % (i, len(extra)))
            text = it.get("text")
            code = it.get("code")
            if text is not None and not isinstance(text, str):
                raise BadRequest("items[%d].text must be a string" % i)
            if text is None and not (isinstance(code, str) and code.strip()):
                raise BadRequest("items[%d] needs text or code" % i)
            lid = it.get("line_id", "L%d" % i)
            if not isinstance(lid, str) or not lid:
                raise BadRequest("items[%d].line_id must be a non-empty string" % i)
            if lid in seen:
                raise BadRequest("items[%d].line_id duplicates an earlier line_id" % i)
            seen.add(lid)
            rec = {"line_id": lid, "text": text if text is not None else ""}
            for k in _OPTIONAL_STR:
                v = it.get(k)
                if v is not None and not isinstance(v, str):
                    raise BadRequest("items[%d].%s must be a string or null" % (i, k))
                rec[k] = v
            clean.append(rec)
        return {"items": clean, "min_grade": min_grade, "include_minor": include_minor, "client_ref": cref,
                "context_present": ctx is not None}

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

    def check(self, raw):
        """bytes -> (status, dict, info). Never a partial answer. info feeds the request log
        (counts + unresolved/no-data names only; never other item text)."""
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
            resolved, unresolved, lines, nodata = [], [], [], []
            for it in items:
                r = dict(self.resolver.resolve(it["text"], code=it["code"],
                                               form=it["form"], route=it["route"]))
                r["line_id"] = it["line_id"]
                resolved.append(r)
                if r.get("status") == "resolved":
                    ings = r.get("ingredients") or []
                    lines.append({"line_id": it["line_id"], "ingredients": ings,
                                  "form": r.get("form"), "route": r.get("route"), "dose": it["dose"]})
                    for ing in ings:
                        hp = ing.get("has_pairs")
                        if hp is None:
                            rows = self._has_rows()
                            hp = True if rows is False else (int(ing["mol_id"]) in rows)
                        if hp is False:
                            nodata.append({"line_id": it["line_id"], "text": r.get("input", it["text"]),
                                           "mol_id": ing["mol_id"], "name": ing.get("name"),
                                           "reason": "no table rows"})
                else:
                    unresolved.append({"line_id": it["line_id"], "text": it["text"] or (it["code"] or ""),
                                       "reason": r.get("unresolved_reason") or "no_match"})
            res = self.engine.check(lines)
            all_alerts = sorted(res.get("alerts") or [], key=alert_sort_key)
            minor = [a for a in all_alerts if a.get("grade") == "minor"]
            alerts = [a for a in all_alerts if a.get("grade") != "minor"]  # minor is information, never an alert
            if min_grade is not None:
                cut = GRADE_RANK[min_grade]
                alerts = [a for a in alerts if GRADE_RANK.get(a.get("grade"), 99) <= cut]
            out = self.base()
            out.update({"refuted": self.refuted,
                        "resolved": resolved, "alerts": alerts,
                        "duplications": res.get("duplications") or [],
                        "information": minor if req["include_minor"] else [],
                        "minor_withheld": 0 if req["include_minor"] else len(minor),
                        "unresolved": unresolved,
                        "no_interaction_data": nodata,
                        "advisories": [],
                        "suppressed": res.get("suppressed") or {},
                        "suppressed_pairs": res.get("suppressed_pairs") or [],
                        "pairs_checked": res.get("pairs_checked", 0)})
            if req["client_ref"] is not None:
                out["client_ref"] = req["client_ref"]
            nrp = self._no_row_pairs(lines, all_alerts, res.get("suppressed_pairs") or [])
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
                    no_row_pairs_total=len(nrp))
        out["timing_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return 200, out, info
