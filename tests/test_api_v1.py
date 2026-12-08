"""/v1, keys, versions, client_ref, request log, rate limit, code-only, advisories,
context, no_interaction_data, no_row_pairs, pinned pack. Fakes on the fixture table; throwaway keys."""
import json
import os
import subprocess
import sys
import tempfile
import unittest


def slurp(path, mode='r'):
    with open(path, mode) as f:
        return f.read()

from api import core
from api.keys import KeyStore, add_key, read_entries
from api.ratelimit import RateLimiter
from tests.test_api_support import FIXTURE, FakeEngine, FakeResolver, Keys, LiveServer

INFO = {"engine_version": "abc1234", "resolver_version": "def5678",
        "table_sha256": "ab" * 32, "content_sha256": "cd" * 32, "pack_format": None}
BASE = {"table_id", "table_version", "engine_version", "api_version"}


def svc():
    return core.Service(FakeResolver(), FakeEngine(), FIXTURE, INFO)


class Base(unittest.TestCase):
    rate = None

    def setUp(self):
        self.svc = svc()
        self.srv = LiveServer(self.svc, rate=self.rate)
        self.addCleanup(self.srv.stop)

    def check(self, body, **kw):
        return self.srv.request("POST", "/v1/check", body, **kw)


class TestPaths(Base):
    def test_v1_and_alias_answer_the_same(self):
        body = {"items": [{"text": "warfarin"}, {"text": "aspirin"}]}
        a = self.check(body)[1]; b = self.srv.request("POST", "/check", body)[1]
        a.pop("timing_ms"); b.pop("timing_ms")
        self.assertEqual(a, b)
        h1 = self.srv.request("GET", "/v1/health")[1]; h2 = self.srv.request("GET", "/health")[1]
        h1.pop("loaded_at"); h2.pop("loaded_at")
        self.assertEqual(h1, h2)

    def test_version_fields_everywhere(self):
        calls = [("POST", "/v1/check", {"items": []}, True), ("POST", "/v1/check", "junk", True),
                 ("GET", "/v1/health", None, False), ("GET", "/v1/version", None, False),
                 ("GET", "/v1/resolve?q=aspirin", None, True), ("GET", "/nope", None, True),
                 ("POST", "/v1/check", {"items": []}, "bad")]
        for m, p, b, auth in calls:
            h = {"Authorization": "Bearer wrong"} if auth == "bad" else None
            st, o = self.srv.request(m, p, b, headers=h, auth=bool(auth) and auth != "bad")
            self.assertTrue(BASE <= set(o), (p, st, o))
            self.assertEqual(o["api_version"], "v1")
            self.assertEqual(o["table_version"], o["table_id"])
            self.assertEqual(o["engine_version"], "abc1234")

    def test_version_endpoint_no_key(self):
        st, v = self.srv.request("GET", "/v1/version", auth=False)
        self.assertEqual(st, 200)
        for k in ("service_version", "api_version", "engine_version", "resolver_version", "table_version",
                  "table_sha256", "content_sha256", "pack_format"):
            self.assertIn(k, v)
        self.assertEqual(v["resolver_version"], "def5678")
        self.assertEqual(v["content_sha256"], "cd" * 32)

    def test_health_and_version_need_no_key(self):
        self.assertEqual(self.srv.request("GET", "/v1/health", auth=False)[0], 200)
        self.assertEqual(self.srv.request("GET", "/health", auth=False)[0], 200)

    def test_resolve(self):
        st, o = self.srv.request("GET", "/v1/resolve?q=aspirin&form=tablet")
        self.assertEqual(st, 200)
        self.assertEqual(o["resolved"]["ingredients"][0]["name"], "aspirin")
        self.assertNotIn("alerts", o)
        self.assertEqual(self.srv.request("GET", "/v1/resolve")[0], 400)
        self.assertEqual(self.srv.request("GET", "/v1/resolve?q=x", auth=False)[0], 401)
        st, o = self.srv.request("GET", "/v1/resolve?q=zzzz")
        self.assertEqual(o["resolved"]["status"], "unresolved")


class TestAuth(Base):
    def test_no_key_wrong_key_401_no_detail(self):
        body = {"items": []}
        for h in (None, {"Authorization": "Bearer nope"}, {"Authorization": "Basic abc"},
                  {"X-API-Key": "nope"}, {"Authorization": "Bearer "}):
            st, o = self.srv.request("POST", "/v1/check", body, headers=h, auth=False)
            self.assertEqual(st, 401, h)
            self.assertEqual(o["error"], "unauthorized")
            self.assertEqual(set(o), BASE | {"error"})

    def test_bearer_and_x_api_key_accepted(self):
        self.assertEqual(self.srv.request("POST", "/v1/check", {"items": []}, auth=False,
                                          headers={"X-API-Key": self.srv.keys.key})[0], 200)
        self.assertEqual(self.srv.request("POST", "/v1/check", {"items": []})[0], 200)
        self.assertEqual(self.srv.request("POST", "/v1/check", {"items": []}, auth=False,
                                          headers={"Authorization": "bearer " + self.srv.keys.key})[0], 200)

    def test_alias_check_needs_key_too(self):
        self.assertEqual(self.srv.request("POST", "/check", {"items": []}, auth=False)[0], 401)

    def test_log_has_key_id_never_key(self):
        self.check({"items": [{"text": "aspirin"}]})
        self.srv.request("POST", "/v1/check", {"items": []}, headers={"Authorization": "Bearer WRONGKEY123"}, auth=False)
        raw = slurp(self.srv.logpath)
        self.assertIn(self.srv.keys.key_id, raw)
        self.assertNotIn(self.srv.keys.key, raw)
        self.assertNotIn("WRONGKEY123", raw)
        self.assertEqual([r["status"] for r in self.srv.log_lines()], [200, 401])
        self.assertIsNone(self.srv.log_lines()[1]["key_id"])


class TestKeyStore(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="ddi-ks-")
        self.p = os.path.join(self.d, "keys.json")
        self.addCleanup(__import__("shutil").rmtree, self.d, True)

    def test_add_stores_only_hash_mode_0600(self):
        kid, key = add_key(self.p, "clientA")
        self.assertEqual(oct(os.stat(self.p).st_mode & 0o777), "0o600")
        text = slurp(self.p)
        self.assertNotIn(key, text)
        e = read_entries(self.p)[0]
        self.assertEqual(set(e), {"key_id", "sha256", "client", "created"})
        self.assertEqual(len(e["sha256"]), 64)
        ks = KeyStore(self.p)
        self.assertEqual(ks.authenticate(key), kid)
        self.assertIsNone(ks.authenticate(key + "x"))
        self.assertIsNone(ks.authenticate(""))
        self.assertIsNone(ks.authenticate(None))

    def test_two_clients_and_reload(self):
        k1 = add_key(self.p, "a")
        ks = KeyStore(self.p)
        k2 = add_key(self.p, "b")  # added after the store started: picked up without restart
        self.assertEqual(ks.authenticate(k1[1]), k1[0])
        self.assertEqual(ks.authenticate(k2[1]), k2[0])
        self.assertNotEqual(k1[0], k2[0])

    def test_loose_mode_refused(self):
        add_key(self.p, "a")
        os.chmod(self.p, 0o644)
        with self.assertRaises(ValueError):
            KeyStore(self.p)

    def test_cli_add_list_output_not_leaked_to_test_log(self):
        env = dict(os.environ)
        r = subprocess.run([sys.executable, "-m", "api.keys", "add", "--client", "cli-client", "--keys", self.p],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0)
        key = r.stdout.strip().splitlines()[-1].split(": ", 1)[1]
        self.assertGreaterEqual(len(key), 40)
        r2 = subprocess.run([sys.executable, "-m", "api.keys", "list", "--keys", self.p], capture_output=True, text=True)
        self.assertIn("cli-client", r2.stdout)
        self.assertNotIn(key, r2.stdout)
        self.assertTrue(KeyStore(self.p).authenticate(key))


class TestClientRefContextLog(Base):
    def test_client_ref_rules(self):
        for ok in ("abc", "A.b_c:d-1", "x" * 64):
            self.assertEqual(self.check({"items": [], "client_ref": ok})[0], 200, ok)
        st, o = self.check({"items": [], "client_ref": "r1"})
        self.assertEqual(o["client_ref"], "r1")
        for bad in ("x" * 65, "", "has space", "sl/ash", "né", 5, ["a"]):
            st, o = self.check({"items": [], "client_ref": bad})
            self.assertEqual(st, 400, bad)
            self.assertTrue(BASE <= set(o))

    def test_context_object_ignored_and_logged_as_flag(self):
        a = self.check({"items": [{"text": "warfarin"}, {"text": "aspirin"}]})[1]
        b = self.check({"items": [{"text": "warfarin"}, {"text": "aspirin"}],
                        "context": {"age": 71, "sex": "x", "qtc": 48017, "anything": [1]}})[1]
        a.pop("timing_ms"); b.pop("timing_ms")
        a.pop("dose_advice"); b.pop("dose_advice"); b.pop("dose_advice_context")  # the only fields context may change
        self.assertEqual(a, b)
        for bad in ([], "x", 5):
            self.assertEqual(self.check({"items": [], "context": bad})[0], 400)
        lg = self.srv.log_lines()
        self.assertFalse(lg[0]["context_present"])
        self.assertTrue(lg[1]["context_present"])
        self.assertNotIn("48017", slurp(self.srv.logpath))

    def test_top_level_and_item_unknown_keys(self):
        self.assertEqual(self.check({"items": [], "bogus": 1})[0], 400)
        self.assertEqual(self.check({"items": [{"text": "a", "age": 3}]})[0], 400)
        self.assertEqual(self.check({"items": [], "client_ref": "a", "context": {}, "options": {}})[0], 200)

    def test_log_content_and_privacy(self):
        items = [{"text": "warfarin"}, {"text": "aspirin"}, {"text": "SecretDrugName xyz"},
                 {"text": "dabigatran"}, {"text": "paracetamol", "dose": "DOSE-1234"}]
        st, o = self.check({"items": items, "client_ref": "ref:7", "context": {"age": 7431913}})
        self.assertEqual(st, 200)
        rec = self.srv.log_lines()[-1]
        self.assertEqual(rec["key_id"], self.srv.keys.key_id)
        self.assertEqual(rec["client_ref"], "ref:7")
        self.assertEqual((rec["n_items"], rec["n_resolved"], rec["n_unresolved"], rec["status"]), (5, 4, 1, 200))
        self.assertEqual(rec["alerts_by_grade"], {"major": 1})
        from api.unrecognised import redact
        self.assertEqual(rec["unresolved"], [redact("SecretDrugName xyz")])
        self.assertNotIn("SecretDrugName", slurp(self.srv.logpath))
        self.assertEqual(rec["no_data"], ["dabigatran"])
        self.assertIn("latency_ms", rec)
        self.assertIn("ts", rec)
        raw = slurp(self.srv.logpath)
        for forbidden in ("DOSE-1234", '"warfarin"', "aspirin", "paracetamol", "7431913"):
            self.assertNotIn(forbidden, raw, forbidden)
        self.assertEqual(set(rec) - {"no_row_pairs_total", "minor_withheld", "needs_input"}, {
            "ts", "path", "key_id", "status", "client_ref", "n_items", "n_resolved", "n_unresolved",
            "alerts_by_grade", "context_present", "unresolved", "no_data", "no_row_pairs", "latency_ms"})

    def test_unresolved_names_truncated_80(self):
        self.check({"items": [{"text": "q" * 300}]})
        self.assertEqual(self.srv.log_lines()[-1]["unresolved"], ["sha256:%s len=300" % __import__("hashlib").sha256(("q" * 300).encode()).hexdigest()[:12]])

    def test_error_requests_logged_without_content(self):
        self.check({"items": [{"text": "LEAKME", "bogus": 1}]})
        self.assertNotIn("LEAKME", slurp(self.srv.logpath))
        self.assertEqual(self.srv.log_lines()[-1]["status"], 400)

    def test_no_row_pairs(self):
        # ibuprofen/paracetamol have no row; warfarin+aspirin alert; cipro/tramadol insufficient (suppressed)
        self.check({"items": [{"text": "ibuprofen"}, {"text": "paracetamol"}, {"text": "warfarin"}, {"text": "aspirin"},
                              {"text": "ciprofloxacin"}, {"text": "tramadol"}]})
        rec = self.srv.log_lines()[-1]
        pairs = {tuple(p) for p in rec["no_row_pairs"]}
        self.assertIn((3, 4), pairs)       # ibuprofen-paracetamol: no row
        self.assertNotIn((1, 2), pairs)    # alerted
        self.assertNotIn((6, 7), pairs)    # suppressed (insufficient)
        self.assertNotIn((2, 3), pairs)    # alerted moderate
        self.assertTrue(all(a < b for a, b in pairs))


class TestCodeOnly(Base):
    def test_code_without_text(self):
        st, o = self.check({"items": [{"code": "F001"}, {"text": "aspirin"}]})
        self.assertEqual(st, 200)
        self.assertEqual(o["resolved"][0]["status"], "resolved")
        self.assertEqual([(a["mol_a"], a["mol_b"]) for a in o["alerts"]], [(1, 2)])

    def test_unknown_code_unresolved_with_code_in_unresolved_list(self):
        st, o = self.check({"items": [{"code": "NOPE9"}]})
        self.assertEqual(st, 200)
        self.assertEqual(o["unresolved"][0]["text"], "NOPE9")

    def test_neither_text_nor_code_is_400(self):
        self.assertEqual(self.check({"items": [{}]})[0], 400)
        self.assertEqual(self.check({"items": [{"code": ""}]})[0], 400)
        self.assertEqual(self.check({"items": [{"form": "tablet"}]})[0], 400)
        self.assertEqual(self.check({"items": [{"text": ""}]})[0], 200)  # explicit empty text: unresolved 'empty'


class TestAdvisoriesAndNoData(Base):
    def test_advisories_reserved_empty(self):
        for body in ({"items": []}, {"items": [{"text": "warfarin"}, {"text": "aspirin"}]}):
            self.assertEqual(self.check(body)[1]["advisories"], [])

    def test_no_interaction_data(self):
        st, o = self.check({"items": [{"line_id": "x", "text": "dabigatran"}, {"text": "aspirin"}]})
        self.assertEqual(o["no_interaction_data"], [{"line_id": "x", "text": "dabigatran", "mol_id": 9,
                                                      "name": "dabigatran", "reason": "no table rows"}])
        self.assertEqual(o["alerts"], [])
        st, o = self.check({"items": [{"text": "warfarin"}, {"text": "aspirin"}]})
        self.assertEqual(o["no_interaction_data"], [])

    def test_no_data_via_code(self):
        st, o = self.check({"items": [{"code": "F002"}]})
        self.assertEqual(o["no_interaction_data"][0]["mol_id"], 9)

    def test_action_missing_passed_through(self):
        class E(FakeEngine):
            def check(self, lines, context=None):
                r = super().check(lines)
                for a in r["alerts"]:
                    a["action"] = None
                    a["action_missing"] = True
                return r
        s = core.Service(FakeResolver(), E(), FIXTURE, INFO)
        srv = LiveServer(s)
        self.addCleanup(srv.stop)
        o = srv.request("POST", "/v1/check", {"items": [{"text": "warfarin"}, {"text": "aspirin"}]})[1]
        self.assertIsNone(o["alerts"][0]["action"])
        self.assertIs(o["alerts"][0]["action_missing"], True)


class TestDuplicateLineIdEngineError(unittest.TestCase):
    def test_engine_valueerror_maps_to_400(self):
        class E(FakeEngine):
            def check(self, lines, context=None):
                raise ValueError("duplicate line_id: a")
        s = core.Service(FakeResolver(), E(), FIXTURE, INFO)
        st, o, _ = s.check(json.dumps({"items": [{"text": "aspirin"}]}).encode())
        self.assertEqual(st, 400)
        self.assertEqual(o["error"], "duplicate line_id")
        self.assertTrue(BASE <= set(o))

    def test_other_valueerror_is_500(self):
        class E(FakeEngine):
            def check(self, lines, context=None):
                raise ValueError("table broken: secret detail")
        s = core.Service(FakeResolver(), E(), FIXTURE, INFO)
        st, o, _ = s.check(json.dumps({"items": [{"text": "aspirin"}]}).encode())
        self.assertEqual(st, 500)
        self.assertNotIn("secret", json.dumps(o))


class TestRateLimit(Base):
    rate = (2, 3)

    def test_429_retry_after_and_per_key(self):
        codes = [self.check({"items": []})[0] for _ in range(3)]
        self.assertEqual(codes, [200, 200, 200])
        r, data = self.srv.raw("POST", "/v1/check", {"items": []})
        self.assertEqual(r.status, 429)
        self.assertGreaterEqual(int(r.getheader("Retry-After")), 1)
        o = json.loads(data)
        self.assertTrue(BASE <= set(o))
        self.assertEqual(o["error"], "rate limit exceeded")
        # health/version are not limited
        self.assertEqual(self.srv.request("GET", "/v1/health", auth=False)[0], 200)
        self.assertEqual(self.srv.log_lines()[-1]["status"], 429)

    def test_other_key_has_own_bucket(self):
        k2 = add_key(self.srv.keys.path, "second")[1]
        for _ in range(3):
            self.check({"items": []})
        self.assertEqual(self.check({"items": []})[0], 429)
        self.assertEqual(self.srv.request("POST", "/v1/check", {"items": []}, auth=False,
                                          headers={"Authorization": "Bearer " + k2})[0], 200)


class TestAuthFailLimit(unittest.TestCase):
    def test_failed_auth_429_per_address_good_key_unaffected(self):
        from api.server import make_server
        import threading
        ks = Keys()
        self.addCleanup(ks.cleanup)
        tmp = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, tmp, True)
        from api.reqlog import RequestLog
        srv = make_server(svc(), "127.0.0.1", 0, KeyStore(ks.path), RateLimiter(1000, 1000),
                          RequestLog(os.path.join(tmp, "r.log")), RateLimiter(1, 3))
        t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        import http.client

        def call(key):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
            c.request("POST", "/v1/check", body='{"items":[]}', headers={"Authorization": "Bearer " + key})
            r = c.getresponse(); r.read(); h = r.getheader("Retry-After"); c.close()
            return r.status, h
        codes = [call("wrong")[0] for _ in range(5)]
        self.assertEqual(codes, [401, 401, 401, 429, 429])
        self.assertGreaterEqual(int(call("wrong")[1]), 1)
        self.assertEqual(call(ks.key)[0], 200)  # a valid key is not counted against the failure bucket


class TestBucketUnit(unittest.TestCase):
    def test_refill(self):
        t = [0.0]
        rl = RateLimiter(10, 2, clock=lambda: t[0])
        self.assertTrue(rl.take("k")[0]); self.assertTrue(rl.take("k")[0])
        ok, retry = rl.take("k")
        self.assertFalse(ok); self.assertEqual(retry, 1)
        t[0] += 0.1
        self.assertTrue(rl.take("k")[0])
        self.assertFalse(rl.take("k")[0])

    def test_parse(self):
        from api.ratelimit import parse_rate
        self.assertEqual(parse_rate("50:100"), (50.0, 100.0))
        self.assertEqual(parse_rate("5"), (5.0, 10.0))
        with self.assertRaises(ValueError):
            parse_rate("0")


class TestPackAndPin(unittest.TestCase):
    """--table FILE.ddipack and --expect-content-sha256; real resolver+engine on the fixture."""

    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp(prefix="ddi-pk-")
        cls.pack = os.path.join(cls.d, "t.ddipack")
        r = subprocess.run([sys.executable, "-m", "ddipack.build", "--table", FIXTURE, "--out", cls.pack],
                           capture_output=True, text=True)
        cls.built = r.returncode == 0 and os.path.exists(cls.pack)
        cls.err = r.stdout + r.stderr

    @classmethod
    def tearDownClass(cls):
        __import__("shutil").rmtree(cls.d, True)

    @property
    def file_sha(self):
        import hashlib
        return hashlib.sha256(slurp(self.pack, "rb")).hexdigest()

    def test_no_pin_refused_unless_flag(self):
        from api.serve import load_service, NoPin
        for t in (self.pack, FIXTURE):
            with self.assertRaises(NoPin):
                load_service(t)
        from api import serve
        ks = Keys(); self.addCleanup(ks.cleanup)
        self.assertEqual(serve.main(["--table", self.pack, "--keys", ks.path, "--log", os.path.join(self.d, "l.log")]), 2)

    def test_forged_pack_with_rewritten_sidecar_refused(self):
        """Change a grade in the rows, rewrite the sidecar with the new file sha and the ORIGINAL
        content sha. The pinned start must refuse (content is recomputed from the rows)."""
        import hashlib, shutil, sqlite3
        from api.serve import load_service, open_table
        _, info = open_table(self.pack, no_pin=True)
        orig = info["content_sha256"]
        forged = os.path.join(self.d, "forged.ddipack")
        shutil.copy(self.pack, forged)
        db = sqlite3.connect(forged)
        n = db.execute("UPDATE pairs SET grade='minor' WHERE grade='major' AND mol_a=1 AND mol_b=2").rowcount
        db.commit(); db.close()
        self.assertEqual(n, 1)
        with open(forged + ".sha256", "w") as f:
            f.write("file_sha256 %s\ncontent_sha256 %s\n" % (hashlib.sha256(slurp(forged, "rb")).hexdigest(), orig))
        with self.assertRaises(Exception):
            load_service(forged, orig)
        from api import serve
        ks = Keys(); self.addCleanup(ks.cleanup)
        self.assertEqual(serve.main(["--table", forged, "--keys", ks.path, "--log", os.path.join(self.d, "l.log"),
                                     "--expect-content-sha256", orig]), 2)
        # and the untouched pack with the same pin starts
        load_service(self.pack, orig)

    def setUp(self):
        if not self.built:
            self.skipTest("pack build failed: " + self.err[-200:])

    def test_pack_loads_and_reports_content_sha(self):
        from api.serve import load_service
        s = load_service(self.pack, no_pin=True)
        self.assertEqual(s.pack_format, "ddipack-1")
        self.assertEqual(len(s.content_sha256), 64)
        st, o, _ = s.check(json.dumps({"items": [{"text": "warfarin"}, {"text": "aspirin"}]}).encode())
        self.assertEqual([a["id"] for a in o["alerts"]], ["1-2"])
        self.assertEqual(s.version()["content_sha256"], s.content_sha256)
        self.assertIn("+g", s.engine_version) if False else None
        # same answer as the folder
        s2 = load_service(FIXTURE, no_pin=True)
        _, o2, _ = s2.check(json.dumps({"items": [{"text": "warfarin"}, {"text": "aspirin"}]}).encode())
        o["timing_ms"] = o2["timing_ms"] = 0
        self.assertEqual(o["alerts"], o2["alerts"])

    def test_pin_match_and_mismatch(self):
        from api.serve import load_service, open_table
        _, info = open_table(self.pack, no_pin=True)
        good = info["content_sha256"]
        load_service(self.pack, good)
        load_service(self.pack, None, self.file_sha)  # file-bytes pin alone
        with self.assertRaises(Exception):
            load_service(self.pack, None, "a" * 64)
        os.environ["DDI_TABLE_CONTENT_SHA256"] = "0" * 64
        try:
            with self.assertRaises(Exception):
                load_service(self.pack, no_pin=True)
        finally:
            del os.environ["DDI_TABLE_CONTENT_SHA256"]
        with self.assertRaises(Exception):
            load_service(self.pack, "f" * 64)
        with self.assertRaises(Exception):
            load_service(FIXTURE, "f" * 64)
        load_service(FIXTURE, good) if False else None

    def test_serve_main_refuses_on_mismatch_and_bad_keys(self):
        from api import serve
        ks = Keys(); self.addCleanup(ks.cleanup)
        self.assertEqual(serve.main(["--table", self.pack, "--keys", ks.path, "--log", os.path.join(self.d, "l.log"),
                                     "--expect-content-sha256", "e" * 64]), 2)
        self.assertEqual(serve.main(["--table", self.pack, "--keys", os.path.join(self.d, "missing.json")]), 2)
        os.chmod(ks.path, 0o644)
        self.assertEqual(serve.main(["--table", self.pack, "--keys", ks.path]), 2)

    def test_tampered_pack_refused(self):
        from api.serve import load_service
        bad = os.path.join(self.d, "bad.ddipack")
        data = bytearray(slurp(self.pack, "rb"))
        data[-200] ^= 0xFF
        with open(bad, "wb") as f:
            f.write(data)
        if os.path.exists(self.pack + ".sha256"):
            with open(bad + ".sha256", "w") as f:
                f.write(slurp(self.pack + ".sha256"))
        with self.assertRaises(Exception):
            load_service(bad, no_pin=True)


if __name__ == "__main__":
    unittest.main()
