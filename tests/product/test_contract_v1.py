"""API CONTRACT TESTS against a server started with a THROWAWAY key in a temp dir.
Uses the real api.serve when it supports --keys (071 round shipped), else the contract-faithful fake (labelled in the output)."""
import re
import hashlib, http.client, json, os, secrets, socket, subprocess, sys, tempfile, time, unittest
from urllib.parse import urlparse

from tests.product import backends, fake_v1
from tests.product.tabledata import FIXTURE, ROOT, Table

VERSIONS = ("table_version", "engine_version", "api_version")
REAL = backends.real_available()["api"]
DOC_LOG_KEYS = {"ts", "path", "key_id", "client_ref", "status", "n_items", "n_resolved", "n_unresolved", "alerts_by_grade", "context_present",
                "latency_ms", "unresolved", "no_data", "no_row_pairs", "no_row_pairs_total",
                "minor_withheld", "needs_input"}


def real_table():
    """The table under test (run.py sets P4_TABLE), else the discovered real table."""
    if os.environ.get("P4_TABLE"):
        return os.environ["P4_TABLE"]
    from tests.product.tabledata import discover_real
    return discover_real()[0]


def boot(table, rate):
    """-> (url, stop, kind, key, log_path). Real api.serve with a throwaway key; the fake 071 server only if api/ is absent."""
    kt = backends.ThrowawayKey()
    if REAL:
        url, stop, kind, key = backends.start_api(table, rate=rate, kt=kt)
        return url, stop, kind, key, kt.log_path
    keys = json.load(open(kt.keys_path))
    r, b = (float(x) for x in rate.split(":"))
    url, stop = fake_v1.serve(table, keys, kt.log_path, rate=r, burst=b)
    return url, (lambda: (stop(), kt.tmp.cleanup())), "FAKE v1", kt.key, kt.log_path



def call(url, method, path, body=None, headers=None):
    u = urlparse(url)
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=30)
    h = dict(headers or {})
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode(); h["Content-Type"] = "application/json"
    c.request(method, path, data, h)
    r = c.getresponse(); raw = r.read(); c.close()
    try:
        js = json.loads(raw)
    except Exception:
        js = None
    return r.status, js, dict(r.getheaders())


# text_basis values: the engine's own (generic, none, table) and opaque audit codes from the table build (a lowercase code)
TEXT_BASIS = ("generic", "none", "table")


class V1(unittest.TestCase):
    TABLE = FIXTURE
    RATE = "20:40"

    @classmethod
    def setUpClass(cls):
        cls.url, cls.stop, cls.kind, cls.key, cls.log_path = boot(cls.TABLE, cls.RATE)
        print("\ncontract tests (%s) served by: %s" % (os.path.basename(cls.TABLE), cls.kind))

    @classmethod
    def tearDownClass(cls):
        cls.stop()

    def auth(self):
        return {"Authorization": "Bearer " + self.key}

    def versions(self, js, where):
        self.assertIsInstance(js, dict, where)
        for k in VERSIONS:
            self.assertTrue(js.get(k), "%s missing %s" % (where, k))
        self.assertEqual(js["api_version"], "v1")
        self.assertEqual(js["table_version"], js.get("table_id", js["table_version"]))
        self.assertEqual(js["table_id"], Table(self.TABLE).table_id, where + ": answer table_id must be the served RELEASE.json table_id")

    ITEMS = {"items": [{"text": "warfarin"}, {"text": "aspirin"}, {"text": "xyzzy plugh"}], "client_ref": "ref-1"}

    def test_check_ok_bearer_and_xapikey(self):
        for h in (self.auth(), {"X-API-Key": self.key}):
            st, js, _ = call(self.url, "POST", "/v1/check", self.ITEMS, h)
            self.assertEqual(st, 200)
            self.versions(js, "/v1/check")
            self.assertEqual([a["id"] for a in js["alerts"]], ["1-2"])
            self.assertEqual(js["client_ref"], "ref-1")

    def test_order_082c_minor_only_in_information(self):
        items = {"items": [{"text": "warfarin"}, {"text": "paracetamol"}]}  # fixture pair: minor
        st, a, _ = call(self.url, "POST", "/v1/check", items, self.auth())
        self.assertEqual(st, 200)
        self.assertEqual((a["alerts"], a["information"], a["minor_withheld"]), ([], [], 1))
        st, b, _ = call(self.url, "POST", "/v1/check", dict(items, options={"include_minor": True}), self.auth())
        self.assertEqual(st, 200)
        self.assertEqual([x["grade"] for x in b["information"]], ["minor"])
        self.assertEqual((b["alerts"], b["minor_withheld"]), ([], 0))
        st, c, _ = call(self.url, "POST", "/v1/check", dict(items, options={"include_minor": "yes"}), self.auth())
        self.assertEqual(st, 400); self.versions(c, "400 include_minor")

    def test_served_table_is_pinned_and_matches_release(self):
        st, js, _ = call(self.url, "GET", "/v1/version")
        self.assertEqual(st, 200)
        self.assertEqual(js["table_id"], Table(self.TABLE).table_id)
        if REAL:
            self.assertIs(js.get("pinned"), True)
            self.assertEqual(js.get("pack_format"), "ddipack-1")

    def test_unresolved_listed_explicitly(self):
        st, js, _ = call(self.url, "POST", "/v1/check", self.ITEMS, self.auth())
        self.assertEqual([u["line_id"] for u in js["unresolved"]], ["L2"])
        self.assertEqual(len(js["resolved"]), 3)
        self.assertIn(js["unresolved"][0]["reason"], ("non_drug", "no_match", "empty", "ambiguous"))
        self.assertEqual(js["unresolved"][0]["text"], "xyzzy plugh")

    def test_advisories_reserved_empty_and_context_ignored(self):
        st, a, _ = call(self.url, "POST", "/v1/check", self.ITEMS, self.auth())
        self.assertEqual(a["advisories"], [])
        body = dict(self.ITEMS, context={"age": 71, "sex": "f", "egfr": 20, "qtc": 520, "pregnant": True})
        st, b, _ = call(self.url, "POST", "/v1/check", body, self.auth())
        self.assertEqual(st, 200)
        self.assertEqual(b["advisories"], [])
        for d in (a, b):
            d.pop("timing_ms", None)
            d.pop("dose_advice", None)          # the only fields context may change
            d.pop("dose_advice_context", None)
        self.assertEqual(a, b, "context must not change any other answer field")
        st, js, _ = call(self.url, "POST", "/v1/check", dict(self.ITEMS, context=[1]), self.auth())
        self.assertEqual(st, 400); self.versions(js, "400 context")
        st, js, _ = call(self.url, "POST", "/v1/check", dict(self.ITEMS, surprise=1), self.auth())
        self.assertEqual(st, 400); self.versions(js, "400 unknown key")

    def test_no_interaction_data_listed(self):
        # fixture molecule mupirocin has no pairs.csv rows at all: 'no data' is not 'no interactions'
        st, js, _ = call(self.url, "POST", "/v1/check", {"items": [{"text": "warfarin"}, {"text": "mupirocin"}]}, self.auth())
        self.assertEqual(st, 200)
        self.assertEqual([x["name"] for x in js["no_interaction_data"]], ["mupirocin"])
        self.assertEqual(js["alerts"], [])

    def test_code_without_text(self):
        st, js, _ = call(self.url, "POST", "/v1/check", {"items": [{"code": "F001"}, {"text": "aspirin"}]}, self.auth())
        self.assertEqual(st, 200, js)
        self.assertEqual(js["unresolved"], [])

    def test_401_without_and_wrong_key(self):
        for h in ({}, {"Authorization": "Bearer " + secrets.token_urlsafe(32)}, {"X-API-Key": "nope"}):
            st, js, hdr = call(self.url, "POST", "/v1/check", self.ITEMS, h)
            self.assertEqual(st, 401)
            self.versions(js, "401")
            self.assertNotIn("alerts", js)
            self.assertEqual(set(js) - set(VERSIONS) - {"table_id", "refuted"}, {"error"}, "401 must carry no detail")
        st, js, _ = call(self.url, "GET", "/v1/resolve?q=aspirin")
        self.assertEqual(st, 401)

    def test_health_and_version_without_key(self):
        st, js, _ = call(self.url, "GET", "/v1/health")
        self.assertEqual(st, 200); self.versions(js, "health")
        st, js, _ = call(self.url, "GET", "/v1/version")
        self.assertEqual(st, 200); self.versions(js, "version")
        for k in ("service_version", "api_version", "engine_version", "resolver_version", "table_version", "table_sha256", "pack_format"):
            self.assertIn(k, js)

    def test_resolve(self):
        st, js, _ = call(self.url, "GET", "/v1/resolve?q=warfarin", None, self.auth())
        self.assertEqual(st, 200); self.versions(js, "resolve")
        r = js.get("resolved", js)
        self.assertEqual(r["status"], "resolved")
        self.assertNotIn("alerts", js)

    def test_errors_carry_versions(self):
        st, js, _ = call(self.url, "POST", "/v1/check", b"{not json", self.auth())
        self.assertEqual(st, 400); self.versions(js, "400 bad json")
        st, js, _ = call(self.url, "POST", "/v1/check", {"items": [{"text": "aspirin"}], "client_ref": "bad ref!"}, self.auth())
        self.assertEqual(st, 400); self.versions(js, "400 client_ref")
        st, js, _ = call(self.url, "POST", "/v1/check", {"items": [{"text": "aspirin"}], "client_ref": "x" * 65}, self.auth())
        self.assertEqual(st, 400)
        st, js, _ = call(self.url, "GET", "/v1/nope", None, self.auth())
        self.assertEqual(st, 404); self.versions(js, "404")

    def test_alias_equals_v1(self):
        a = call(self.url, "POST", "/v1/check", self.ITEMS, self.auth())[1]
        b = call(self.url, "POST", "/check", self.ITEMS, self.auth())[1]
        for d in (a, b):
            d.pop("timing_ms", None)
        self.assertEqual(a, b)

    def test_zz_log_documented_fields_only(self):
        call(self.url, "POST", "/v1/check", {"items": [{"text": "lithium", "dose": "300 mg BD", "form": "syrup"}, {"text": "UNIQUEPROBEWORD"},
                                                        {"text": "warfarin"}, {"text": "mupirocin"}], "client_ref": "probe:1", "context": {"age": 71, "marker": "CTXPROBE"}}, self.auth())
        time.sleep(0.3)
        raw = open(self.log_path).read()
        self.assertTrue(raw.strip(), "request log empty")
        for needle in ("lithium", "warfarin", "300 mg", "CTXPROBE", self.key):  # (mupirocin is allowed: documented no_data)
            self.assertNotIn(needle, raw, "request content outside the documented log fields")
        rec = [json.loads(l) for l in raw.splitlines() if "probe:1" in l][0]
        self.assertTrue(set(rec) <= DOC_LOG_KEYS, set(rec) - DOC_LOG_KEYS)
        for k in ("ts", "path", "key_id", "client_ref", "status", "n_items", "n_resolved", "n_unresolved", "alerts_by_grade", "context_present", "latency_ms"):
            self.assertIn(k, rec)
        self.assertEqual((rec["key_id"], rec["n_items"], rec["n_unresolved"], rec["context_present"]), ("k-test", 4, 1, True))
        self.assertEqual(rec["unresolved"], ["UNIQUEPROBEWORD"])  # documented: unresolved item strings only
        self.assertEqual(rec["no_data"], ["mupirocin"])
        self.assertIn([1, 33], rec["no_row_pairs"])  # warfarin x mupirocin: cross-line systemic pair with no table row

    def test_zzz_rate_limit_429(self):
        saw = None
        for _ in range(800):
            st, js, h = call(self.url, "GET", "/v1/resolve?q=aspirin", None, self.auth())
            if st == 429:
                saw = (js, h); break
        self.assertIsNotNone(saw, "no 429 after 800 rapid requests")
        self.versions(saw[0], "429")
        self.assertIn("retry-after", {k.lower() for k in saw[1]})
        st, js, _ = call(self.url, "GET", "/v1/health")
        self.assertEqual(st, 200, "/v1/health is not rate limited")


@unittest.skipUnless(REAL, "real api.serve needed")
class V1RealTable(unittest.TestCase):
    TABLE = None
    """Real table: CI/major pairs the table has no action for must say so (action_missing), e.g. ketoconazole + atorvastatin."""

    @classmethod
    def setUpClass(cls):
        d = real_table()
        if not d:
            raise unittest.SkipTest("no real table")
        cls.table = cls.TABLE = d
        cls.url, cls.stop, cls.kind, cls.key, cls.log_path = boot(d, "100000:100000")
        print("\ncontract tests (real table %s) served by: %s" % (os.path.basename(d), cls.kind))

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "stop"):
            cls.stop()

    def post(self, items, **kw):
        return call(self.url, "POST", "/v1/check", dict(items=items, **kw), {"Authorization": "Bearer " + self.key})

    def test_action_missing_on_contraindicated_without_action(self):
        # grading upgrade VR-B2 (Veda, approved): a regulator-only contraindication is shown as major + review, so this
        # table-contract test asks for the v7.0.2 grading (every grading flag off) to see the raw table row
        from engine import grading
        st, js, _ = self.post([{"text": "ketoconazole"}, {"text": "atorvastatin"}], options={"grading_flags": grading.ALL_OFF})
        self.assertEqual(st, 200)
        self.assertEqual((js["table_id"], js["table_version"]), (Table(self.table).table_id,) * 2)
        al = [a for a in js["alerts"] if a["name_a"] == "ketoconazole" or a["name_b"] == "ketoconazole"]
        self.assertEqual(len(al), 1, js["alerts"])
        a = al[0]
        self.assertEqual(a["grade"], "contraindicated")
        import csv
        row = next(r for r in csv.DictReader(open(os.path.join(self.table, "pairs.csv"))) if (int(r["mol_a"]), int(r["mol_b"])) == (a["mol_a"], a["mol_b"]))
        if row["action"] in ("", "none") and not row["action_text"]:  # table carries no action: null + action_missing (older tables)
            self.assertIs(a.get("action_missing"), True)
            self.assertIsNone(a["action"])
        else:  # table carries an action (v1.0.4: 'review' accepted): served as is, never flagged missing
            self.assertFalse(a.get("action_missing"))
            self.assertEqual(a["action"], row["action"])

    def test_action_missing_never_silently_none_for_ci_major(self):
        import csv
        rows = [r for r in csv.DictReader(open(os.path.join(self.table, "pairs.csv"))) if r["grade"] in ("contraindicated", "major")]
        names = {int(r["mol_id"]): r["preferred_name"] for r in csv.DictReader(open(os.path.join(self.table, "molecules.csv")))}
        checked = 0
        for r in rows:
            a, b = int(r["mol_a"]), int(r["mol_b"])
            st, js, _ = self.post([{"text": names[a]}, {"text": names[b]}])
            al = [x for x in js["alerts"] if (x["mol_a"], x["mol_b"]) == (a, b)]
            if not al:
                continue  # name did not resolve to the molecule or a form condition applied: not this test's subject
            checked += 1
            x = al[0]
            self.assertTrue(x.get("text_basis") in TEXT_BASIS or re.fullmatch(r"[a-z0-9_]+", str(x.get("text_basis"))), (names[a], names[b]))
            if r["action"] in ("none", ""):
                if r["grade"] == "major" and not (r["action_text"] or "").strip():  # major with neither action nor text: generic review text
                    self.assertEqual((x["action"], x.get("action_missing"), x.get("text_basis")), ("review", False, "generic"), (names[a], names[b]))
                else:  # contraindicated, or major whose row has text but action none (v1.0.3: acyclovir x xylometazoline): null + action_missing, never "no action needed"
                    self.assertIs(x.get("action_missing"), True, (names[a], names[b]))
                    self.assertIsNone(x["action"], (names[a], names[b]))
            else:
                self.assertFalse(x.get("action_missing"), (names[a], names[b]))
        self.assertGreater(checked, 10)
        self.assertGreater(checked, len(rows) // 2, "too many rows skipped: %d checked of %d" % (checked, len(rows)))

    def test_no_interaction_data_for_unknown_molecule_rows(self):
        st, js, _ = self.post([{"text": "warfarin"}, {"text": "xyzzy plugh"}])
        self.assertEqual([u["line_id"] for u in js["unresolved"]], ["L1"])

    def test_context_accepted_and_ignored_real_table(self):
        a = self.post([{"text": "warfarin"}, {"text": "aspirin"}])[1]
        b = self.post([{"text": "warfarin"}, {"text": "aspirin"}], context={"age": 80, "egfr": 15})[1]
        for d in (a, b):
            d.pop("timing_ms", None)
            d.pop("dose_advice", None)          # the only fields context may change
            d.pop("dose_advice_context", None)
        self.assertEqual(a, b)
        self.assertEqual(b["advisories"], [])


if __name__ == "__main__":
    unittest.main()
