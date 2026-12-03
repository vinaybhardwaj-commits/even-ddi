"""Reference fakes for the P1/P2/P3 contract (PRODUCT-INTERFACES v1), used until the real modules are merged.
FakeEngine(mutation=...) injects one deliberate defect so the packs can be shown to fail (mutation self-tests)."""
import json, re, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .tabledata import Table

RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}
SOLID = {"tablet", "capsule", "caplet", "pill"}
LIQUID = {"syrup", "solution", "suspension", "injection", "drops"}
TOPICAL = {"cream", "ointment", "gel", "lotion"}
FORMS = SOLID | LIQUID | TOPICAL


def light(s):
    return " ".join("".join(c if c.isalnum() else " " for c in (s or "").lower()).split())


class FakeResolver:
    def __init__(self, table_dir):
        t = Table(table_dir)
        self.table_id = t.table_id
        self.alias = {}
        for r in t.aliases:
            self.alias.setdefault(r["alias_light"], []).append((int(r["mol_id"]), r["kind"]))
        self.names = t.names
        self.non_drug = t.non_drug
        self.brand = {}
        for b in t.brands:
            self.brand[b["brand_light"]] = (b["product_id"], b["form"], b["route"])
        self.bi = {}
        for r in t.brand_ing:
            self.bi.setdefault(r["product_id"], []).append(int(r["mol_id"]))
        self.formulary = {r["item_light"]: r for r in t.formulary}
        self.by_code = {r["item_code"]: r for r in t.formulary if r["item_code"]}

    def resolve(self, text, code=None, form=None, route=None):
        out = {"input": text, "status": "unresolved", "ingredients": [], "form": form, "route": route,
               "form_source": "request" if form else None, "unresolved_reason": None}
        lt = light(text)
        if code and code in self.by_code:
            lt = self.by_code[code]["item_light"]
        if not lt:
            out["unresolved_reason"] = "empty"; return out
        if lt in self.non_drug:
            out["unresolved_reason"] = "non_drug"; return out
        ids, tier = None, None
        if lt in self.formulary and self.formulary[lt]["mol_ids"]:
            f = self.formulary[lt]
            ids = [int(x) for x in f["mol_ids"].split(";")]; tier = "formulary_code"
            if not form and f["form"]:
                out["form"], out["form_source"] = f["form"], "formulary_item"
            if not route and f["route"]:
                out["route"] = f["route"]
        elif lt in self.alias:
            ids = sorted({m for m, _ in self.alias[lt]}); tier = "exact_alias"
        else:
            toks = lt.split()
            for tk in toks:
                if tk in self.brand:
                    pid, bf, br = self.brand[tk]
                    ids = self.bi[pid]; tier = "brand"
                    if not form and bf:
                        out["form"], out["form_source"] = bf, "brand"
                    if not route and br:
                        out["route"] = br
                    break
            if ids is None:
                hit = [tk for tk in toks if tk in self.alias]
                if hit:
                    hit.sort(key=lambda s: (-len(s), s))
                    ids = sorted({m for m, _ in self.alias[hit[0]]}); tier = "token_longest"
        if ids is None:
            out["unresolved_reason"] = "no_match"; return out
        if not out["form"]:
            for tk in lt.split():
                if tk in FORMS:
                    out["form"], out["form_source"] = tk, "text"; break
        out["status"] = "resolved"
        out["ingredients"] = [{"mol_id": m, "name": self.names[m], "match": tier} for m in ids]
        return out


class FakeEngine:
    def __init__(self, table_dir, mutation=None):
        t = Table(table_dir)
        self.table_id = t.table_id
        self.refuted = bool(t.release.get("refuted"))
        self.pairs = t.pairs
        from .localrule import Rule
        self.rule = Rule(t)
        self.mutation = mutation

    @staticmethod
    def _cond(cond, form, route):
        """returns True met, False not met, None unknown"""
        form = (form or "").lower() or None
        route = (route or "").lower() or None
        if form is None and route is None:
            return None
        if cond == "solid_oral_only":
            return None if form is None else form in SOLID and route in (None, "oral")
        if cond == "oral_only":
            return route == "oral" if route else (None if form is None else form in SOLID | {"syrup", "solution", "suspension", "drops"})
        if cond == "systemic_only":
            return not (route == "topical" or form in TOPICAL)
        if cond == "iv_only":
            return route == "iv" if route else None
        return True

    def check(self, lines, context=None):
        m = self.mutation
        alerts, sup, sp = [], {"insufficient": 0, "form_condition_not_met": 0, "same_line": 0, "local_route": 0}, []
        n = 0
        def kind_of(l):
            r, f = (l.get("route") or "").lower(), (l.get("form") or "").lower()
            k = {"topical": "skin", "ophthalmic": "eye", "otic": "ear", "nasal": "nose", "vaginal": "vaginal", "wound": "wound"}.get(r)
            if k or r:
                return k
            return "skin" if f in TOPICAL else ("mouth_throat" if f in ("lozenge", "troche") else ("wound" if f == "wound" else None))
        loc = lambda l, mol: kind_of(l) is not None and self.rule.local(kind_of(l), mol)  # V1 rule, per ingredient (localrule.Rule)
        for i in range(len(lines)):
            for j in range(len(lines)):
                if i == j or j < i:
                    continue
                la, lb = lines[i], lines[j]
                for ia in la["ingredients"]:
                    for ib in lb["ingredients"]:
                        a, b = ia["mol_id"], ib["mol_id"]
                        if a == b:
                            continue
                        if m == "asymmetric" and a > b:
                            continue
                        key = (min(a, b), max(a, b))
                        row = self.pairs.get(key)
                        if not row:
                            continue
                        n += 1
                        g = row["grade"]
                        if loc(la, ia["mol_id"]) or loc(lb, ib["mol_id"]):
                            if m != "no_local_route":
                                sup["local_route"] += 1
                                if m != "silent_local":
                                    x, y = (la, lb) if ia["mol_id"] == key[0] else (lb, la)
                                    sp.append({"mol_a": key[0], "mol_b": key[1], "line_a": x["line_id"], "line_b": y["line_id"], "grade": g, "reason": "local_route", "local_kind": kind_of(la if loc(la, ia["mol_id"]) else lb)})
                                continue
                        if g == "insufficient" and m != "alert_insufficient":
                            sup["insufficient"] += 1; continue
                        note = None
                        cond = row["form_condition"]
                        if cond:
                            holder = la if int(row["form_condition_drug"]) == ia["mol_id"] else lb
                            if int(row["form_condition_drug"]) not in (ia["mol_id"], ib["mol_id"]):
                                holder = la
                            r = self._cond(cond, holder.get("form"), holder.get("route"))
                            if r is False and kind_of(holder) is not None:
                                r = None  # a local-looking line is never read as 'not met' (alert kept, noted)
                            if r is False:
                                sup["form_condition_not_met"] += 1; continue
                            if r is None:
                                if m == "no_failsafe":
                                    sup["form_condition_not_met"] += 1; continue
                                note = "form unknown: alerted fail-safe"
                        for ln_, ing_ in ((la, ia), (lb, ib)):
                            if kind_of(ln_) is not None and not self.rule.local(kind_of(ln_), ing_["mol_id"]) and not note:
                                note = "local %s form, alert kept: ingredient is not in the local set of that kind" % kind_of(ln_)
                        x, y = (la, lb) if ia["mol_id"] == key[0] else (lb, la)
                        if g == "insufficient":
                            g = "minor"
                        if m == "grade_drift" and g == "moderate":
                            g = "major"
                        alerts.append({"id": "%d-%d" % key, "line_a": x["line_id"], "line_b": y["line_id"], "mol_a": key[0], "mol_b": key[1],
                                       "name_a": row["name_a"], "name_b": row["name_b"], "grade": g, "grade_basis": row["grade_basis"],
                                       "signed": row["signed"] == "true", "rule_ids": [r for r in row["rule_ids"].split(";") if r],
                                       "policy_id": row["policy_id"] or None, "action": row["action"], "action_text": row["action_text"],
                                       "mechanism": row["mechanism"], "evidence": [e for e in row["evidence"].split(";") if e],
                                       "form_condition": cond, "form_note": note, "review_v": row["review_v"] == "true"})
        for l in lines:
            ids = [x["mol_id"] for x in l["ingredients"]]
            sup["same_line"] += len(ids) * (len(ids) - 1) // 2
        alerts.sort(key=lambda a: (RANK[a["grade"]], a["mol_a"], a["mol_b"], a["line_a"], a["line_b"]))
        by = {}
        for l in lines:
            for x in l["ingredients"]:
                by.setdefault(x["mol_id"], [x["name"], [], False])
                by[x["mol_id"]][1].append(l["line_id"]); by[x["mol_id"]][2] = by[x["mol_id"]][2] or loc(l, x["mol_id"])
        dups = [{"mol_id": k, "name": v[0], "line_ids": sorted(set(v[1])), "level": "info" if v[2] else "warning"} for k, v in sorted(by.items()) if len(set(v[1])) > 1]
        if m == "no_duplication":
            dups = []
        res = {"table_id": self.table_id, "alerts": alerts, "duplications": dups, "suppressed": sup, "suppressed_pairs": sp, "pairs_checked": n, "timing_ms": 0.1}
        if m == "nondeterministic":
            import random
            res["alerts"] = sorted(alerts, key=lambda a: random.random())
        return res


def compose(resolver, engine, items, options=None):
    """API-shaped composition used by the fake server and by the module-level backend."""
    lines, resolved, unresolved = [], [], []
    for i, it in enumerate(items):
        lid = it.get("line_id") or "L%d" % i
        r = resolver.resolve(it.get("text", ""), it.get("code"), it.get("form"), it.get("route"))
        r = dict(r, line_id=lid)
        resolved.append(r)
        if r["status"] == "resolved":
            lines.append({"line_id": lid, "ingredients": r["ingredients"], "form": r["form"], "route": r["route"], "dose": it.get("dose")})
        elif getattr(engine, "mutation", None) != "drop_unresolved":
            unresolved.append({"line_id": lid, "text": it.get("text", ""), "reason": r["unresolved_reason"]})
    e = engine.check(lines)
    inc = bool((options or {}).get("include_minor"))
    minor = [a for a in e["alerts"] if a["grade"] == "minor"]
    if getattr(engine, "mutation", None) == "minor_in_alerts":
        minor = []
    alerts = [a for a in e["alerts"] if a not in minor]
    return {"table_id": e["table_id"], "table_version": e["table_id"], "refuted": engine.refuted, "resolved": resolved, "alerts": alerts,
            "information": minor if inc else [], "minor_withheld": 0 if inc else len(minor),
            "duplications": e["duplications"], "suppressed": e["suppressed"], "suppressed_pairs": e.get("suppressed_pairs", []), "unresolved": unresolved, "timing_ms": e["timing_ms"]}


def serve_fake(table_dir, mutation=None, res=None, eng=None):
    """Starts the fake API on an ephemeral 127.0.0.1 port; returns (url, stop())."""
    res = res or FakeResolver(table_dir)
    eng = eng or FakeEngine(table_dir, mutation)

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _send(self, code, obj):
            b = json.dumps(obj, sort_keys=True).encode()
            self.send_response(code); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            if self.path in ("/health", "/v1/health"):
                self._send(200, {"status": "ok", "table_id": eng.table_id, "refuted": eng.refuted, "pairs": len(eng.pairs)})
            elif self.path.startswith("/v1/resolve"):
                from urllib.parse import parse_qs, urlparse
                q = (parse_qs(urlparse(self.path).query).get("q") or [""])[0]
                self._send(200, {"resolved": res.resolve(q), "table_id": eng.table_id, "table_version": eng.table_id})
            else:
                self._send(404, {"error": "not found", "table_id": eng.table_id})

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n))
                items = body["items"]
                assert isinstance(items, list)
            except Exception:
                return self._send(400, {"error": "bad input", "table_id": eng.table_id})
            self._send(200, compose(res, eng, items, body.get("options")))

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    def stop():
        srv.shutdown(); srv.server_close()
    return "http://127.0.0.1:%d" % srv.server_address[1], stop
