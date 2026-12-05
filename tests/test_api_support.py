"""Test support: fakes honouring the resolver/engine interfaces, table discovery, HTTP helpers."""
import csv
import glob
import http.client
import json
import os
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "api_table")
RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}


def _candidates():
    d = os.environ.get("DDI_TABLE_DIR")
    if d:
        return [d]
    base = os.path.join(ROOT, "data", "tables")
    out = []
    for ptr in ("STAGING", "CURRENT"):
        pf = os.path.join(base, ptr)
        if os.path.isfile(pf):
            with open(pf) as f:
                out.append(os.path.join(base, f.read().strip()))
    out += sorted(glob.glob(os.path.join(base, "ddi-table-v1.*")), reverse=True)
    out += sorted(glob.glob(os.path.join(base, "ddi-table-v0.9-*")), reverse=True)
    seen, res = set(), []
    for c in out:
        if c not in seen and os.path.isfile(os.path.join(c, "RELEASE.json")):
            seen.add(c)
            res.append(c)
    return res


def real_table():
    """Discovery order: DDI_TABLE_DIR, STAGING, CURRENT, newest v1.*, v0.9-*. The first table the engine can
    load is used; tables that fail to load are named loudly (a table/engine mismatch is a finding)."""
    cands = _candidates()
    if not cands:
        return None, "no published table (DDI_TABLE_DIR / data/tables/STAGING / CURRENT / ddi-table-v*)"
    try:
        import engine
    except ImportError:
        return cands[0], ""
    skipped = []
    for c in cands:
        try:
            engine.load(c)
            if skipped:
                print("NOTE real_table: engine cannot load %s; using %s" % (", ".join(skipped), c))
            return c, ""
        except Exception as e:  # noqa
            skipped.append("%s (%s: %s)" % (os.path.basename(c), type(e).__name__, str(e)[:80]))
    return None, "engine cannot load any table: " + "; ".join(skipped)


def _rows(name):
    with open(os.path.join(FIXTURE, name), encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


class FakeResolver:
    table_id = "ddi-table-v0.9-fix00api"

    def __init__(self):
        self.alias = {r["alias_light"]: int(r["mol_id"]) for r in _rows("aliases.csv")}
        self.names = {int(r["mol_id"]): r["preferred_name"] for r in _rows("molecules.csv")}
        self.codes = {r["item_code"]: [int(x) for x in r["mol_ids"].split(";")] for r in _rows("formulary_items.csv") if r["mol_ids"]}
        self.with_pairs = {int(r[k]) for r in _rows("pairs.csv") for k in ("mol_a", "mol_b")}
        self.calls = []

    def resolve(self, text, code=None, form=None, route=None):
        self.calls.append((text, code, form, route))
        out = {"input": text, "status": "unresolved", "ingredients": [], "form": form,
               "route": route, "form_source": "request" if form else None, "unresolved_reason": None}
        t = text.strip().lower()
        if not t and code not in self.codes:
            out["unresolved_reason"] = "empty"
            return out
        mols = []
        if code in self.codes:
            mols = self.codes[code]
        for tok in t.replace("+", " ").split():
            if tok in self.alias:
                mols.append(self.alias[tok])
        if t == "boom":
            raise RuntimeError("resolver blew up on secret text")
        if not mols:
            out["unresolved_reason"] = "no_match"
            return out
        out["status"] = "resolved"
        out["ingredients"] = [{"mol_id": m, "name": self.names[m], "match": "exact_alias", "has_pairs": m in self.with_pairs} for m in sorted(set(mols))]
        return out


class FakeEngine:
    table_id = "ddi-table-v0.9-fix00api"
    refuted = False

    def __init__(self):
        self.pairs = {(int(r["mol_a"]), int(r["mol_b"])): r for r in _rows("pairs.csv")}
        self.last_lines = None

    def check(self, lines, context=None):
        self.last_lines = lines
        alerts, dups, seen, checked, sp, supp = [], [], {}, 0, [], {"insufficient": 0, "form_condition_not_met": 0, "same_line": 0}
        for ln in lines:
            for ing in ln["ingredients"]:
                seen.setdefault(ing["mol_id"], []).append(ln["line_id"])
        for m, ids in seen.items():
            if len(ids) > 1:
                dups.append({"mol_id": m, "name": "x", "line_ids": ids})
        for i, a in enumerate(lines):
            for b in lines[i + 1:]:
                for x in a["ingredients"]:
                    for y in b["ingredients"]:
                        if x["mol_id"] == y["mol_id"]:
                            continue
                        ma, mb = sorted((x["mol_id"], y["mol_id"]))
                        r = self.pairs.get((ma, mb))
                        checked += 1
                        if not r:
                            continue
                        if r["grade"] == "insufficient":
                            supp["insufficient"] += 1
                            sp.append({"mol_a": ma, "mol_b": mb, "line_a": a["line_id"], "line_b": b["line_id"], "grade": "insufficient", "reason": "insufficient"})
                            continue
                        la, lb = (a, b) if x["mol_id"] == ma else (b, a)
                        alerts.append({"id": "%d-%d" % (ma, mb), "line_a": la["line_id"], "line_b": lb["line_id"],
                                       "mol_a": ma, "mol_b": mb, "name_a": r["name_a"], "name_b": r["name_b"],
                                       "grade": r["grade"], "grade_basis": r["grade_basis"],
                                       "signed": r["signed"] == "true", "rule_ids": [], "policy_id": "",
                                       "action": r["action"], "action_text": r["action_text"],
                                       "mechanism": r["mechanism"], "evidence": [r["evidence"]],
                                       "form_condition": r["form_condition"], "form_note": None,
                                       "review_v": r["review_v"] == "true"})
        # deliberately NOT sorted well: API must still return the documented order
        alerts.sort(key=lambda a: (-RANK[a["grade"]], a["mol_a"]))
        return {"table_id": self.table_id, "alerts": alerts, "duplications": dups, "suppressed": supp,
                "pairs_checked": checked, "suppressed_pairs": sp, "timing_ms": 0.01}


class Keys:
    """Throwaway key store in a temp dir (never in the repo)."""

    def __init__(self, n=1):
        from api import keys as K
        self.dir = tempfile.mkdtemp(prefix="ddi-keys-")
        self.path = os.path.join(self.dir, "keys.json")
        self.pairs = [K.add_key(self.path, "test-client-%d" % i) for i in range(n)]  # (key_id, key)
        self.key_id, self.key = self.pairs[0]

    def cleanup(self):
        import shutil
        shutil.rmtree(self.dir, True)


class LiveServer:
    """Starts api.server on an ephemeral loopback port; always stopped by the test."""

    def __init__(self, service, rate=None, log=None, keys=None, read_timeout=10.0, unrecognised=None):
        from api.keys import KeyStore
        from api.ratelimit import RateLimiter
        from api.reqlog import RequestLog
        from api.server import make_server
        self.keys = keys or Keys()
        self.tmp = tempfile.mkdtemp(prefix="ddi-live-")
        self.logpath = log or os.path.join(self.tmp, "requests.log")
        self.srv = make_server(service, "127.0.0.1", 0, KeyStore(self.keys.path),
                               RateLimiter(*(rate or (1000, 1000))), RequestLog(self.logpath), read_timeout=read_timeout,
                               unrecognised=unrecognised)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def log_lines(self):
        with open(self.logpath, encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]

    def raw(self, method, path, body=None, headers=None, auth=True):
        h = dict(headers or {})
        if auth and "Authorization" not in h and "X-API-Key" not in h:
            h["Authorization"] = "Bearer " + self.keys.key
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        if body is not None and not isinstance(body, (bytes, str)):
            body = json.dumps(body)
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def request(self, method, path, body=None, headers=None, auth=True):
        r, data = self.raw(method, path, body, headers, auth)
        try:
            return r.status, json.loads(data)
        except ValueError:
            return r.status, data

    def stop(self):
        import shutil
        self.srv.shutdown()
        self.srv.server_close()
        self.t.join(5)
        shutil.rmtree(self.tmp, True)
        self.keys.cleanup()
