"""Every request gets a JSON answer with the version fields."""
import json
import os
import random
import re
import socket
import subprocess
import tempfile
import unittest

from api import core
from api.reqlog import RequestLog
from api.versions import package_version
from tests.test_api_support import FIXTURE, FakeEngine, FakeResolver, LiveServer

INFO = {"engine_version": "abc123", "resolver_version": "def456"}
BASE = {"table_id", "table_version", "engine_version", "api_version"}


class Base(unittest.TestCase):
    def setUp(self):
        self.svc = core.Service(FakeResolver(), FakeEngine(), FIXTURE, INFO)
        self.srv = LiveServer(self.svc)
        self.addCleanup(self.srv.stop)

    def post(self, body):
        return self.srv.request("POST", "/v1/check", body)

    def wire(self, data, want_close=True):
        s = socket.create_connection(("127.0.0.1", self.srv.port), timeout=10)
        s.sendall(data)
        out = b""
        while True:
            try:
                c = s.recv(65536)
            except socket.timeout:
                break
            if not c:
                break
            out += c
        s.close()
        head, _, body = out.partition(b"\r\n\r\n")
        return head, body


class TestF1(Base):
    def ok400(self, body, frag=None):
        st, o = self.post(body)
        self.assertEqual(st, 400, body if len(str(body)) < 200 else "big")
        self.assertTrue(BASE <= set(o))
        if frag:
            self.assertIn(frag, o["error"])
        return o

    def test_bad_option_types(self):
        for mg in (["major"], {"a": 1}, 5, True, 1.5, [], {}):
            self.ok400({"items": [], "options": {"min_grade": mg}}, "min_grade")
        self.ok400({"items": [], "options": {"min_grade": "nope"}})
        # `{}` and `[]` as min_grade were the unhashable-type crash

    def test_non_string_where_string_expected(self):
        for bad in ({"items": [{"text": ["a"]}]}, {"items": [{"text": {"a": 1}}]}, {"items": [{"text": 1}]},
                    {"items": [{"text": "a", "code": ["x"]}]}, {"items": [{"text": "a", "line_id": ["x"]}]},
                    {"items": [{"text": "a", "line_id": {"a": 1}}]}, {"items": [{"text": "a", "form": {}}]},
                    {"items": [{"text": "a", "dose": []}]}, {"items": [{"text": "a", "route": 3}]},
                    {"items": [{"text": "a"}], "client_ref": ["a"]}, {"items": [{"text": "a"}], "client_ref": {"a": 1}},
                    {"items": None}, {"items": 5}, {"items": [None]}, {"items": [[]]},
                    {"items": [], "options": 5}, {"items": [], "options": "x"}, {"items": [], "context": "x"}):
            self.ok400(bad)

    def test_lone_surrogates(self):
        for raw in ('{"items":[{"text":"xq\\ud800"}]}', '{"items":[{"text":"paracetamol \\ud800"}]}',
                    '{"items":[{"text":"a","line_id":"a\\ud800"}]}', '{"items":[],"client_ref":"a","context":{"k\\udc00":1}}',
                    '{"items":[{"text":"a","form":"\\udfff"}]}', '{"items":[{"text":"a","dose":"x\\ud83d"}]}'):
            self.ok400(raw, "invalid text")
        self.assertEqual(self.post('{"items":[{"text":"caf\\u00e9 \\ud83d\\ude00"}]}')[0], 200)  # valid pair is fine

    def test_deep_json(self):
        self.ok400('{"items":[],"context":' + "[" * 5000 + "]" * 5000 + "}", "nested")
        self.ok400('{"items":[],"context":' + '{"a":' * 40 + "1" + "}" * 40 + "}", "nested")
        self.assertEqual(self.post('{"items":[],"context":{"a":' + "[" * 20 + "]" * 20 + "}}")[0], 200)
        # brackets inside strings do not count as nesting
        self.assertEqual(self.post({"items": [{"text": "[" * 100 + "{" * 100}]})[0], 200)

    def test_invalid_utf8_and_junk(self):
        for raw in (b"\xff\xfe\x00", b"", b"\x00" * 10, b"{", b"null", b"[[[[", b'{"items":[]} trailing'):
            st, o = self.srv.request("POST", "/v1/check", raw)
            self.assertEqual(st, 400, raw)
            self.assertTrue(BASE <= set(o))

    def test_unknown_field_names_no_client_text(self):
        o = self.ok400({"items": [], "SECRETKEYNAME": 1})
        self.assertNotIn("SECRETKEYNAME", json.dumps(o))
        o = self.ok400({"items": [{"text": "a", "SECRETITEMKEY": 1}]})
        self.assertNotIn("SECRETITEMKEY", json.dumps(o))
        o = self.ok400({"items": [], "options": {"SECRETOPT": 1}})
        self.assertNotIn("SECRETOPT", json.dumps(o))

    def test_log_writer_never_raises(self):
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        lg = RequestLog(os.path.join(d, "r.log"))
        lg.write({"unresolved": ["bad \ud800 text", "ok é"], "x": 1})
        lg.write({"obj": object()})  # not serialisable: still no exception
        lg._f.close()
        lg.write({"after": "close"})  # closed file: still no exception

    def test_last_resort_500_json_with_versions_and_no_text_logged(self):
        def boom(raw):
            raise RuntimeError("TOPSECRETTEXT")
        self.svc.check = boom
        st, o = self.post({"items": [{"text": "aspirin"}]})
        self.assertEqual(st, 500)
        self.assertTrue(BASE <= set(o))
        self.assertNotIn("TOPSECRETTEXT", json.dumps(o))
        with open(self.srv.logpath) as f:
            self.assertNotIn("TOPSECRETTEXT", f.read())
        self.assertEqual(self.srv.request("GET", "/v1/health", auth=False)[0], 200)  # server still alive

    def test_fuzz_1000_shapes_always_json_with_versions(self):
        rnd = random.Random(20261202)
        keys = ["items", "options", "client_ref", "context", "text", "code", "line_id", "form", "route", "dose",
                "min_grade", "x", "", "é"]
        strs = ["aspirin", "warfarin", "", "x" * 300, "\ud800", "a\u0000b", "💊", "line1", "F001", "major", "[", "{\"a\":1}"]

        def rv(depth=0):
            c = rnd.random()
            if depth > 4 or c < 0.35:
                return rnd.choice(strs)
            if c < 0.45:
                return rnd.randint(-5, 10 ** 12)
            if c < 0.5:
                return rnd.random()
            if c < 0.55:
                return None
            if c < 0.6:
                return rnd.choice([True, False])
            if c < 0.8:
                return [rv(depth + 1) for _ in range(rnd.randint(0, 4))]
            return {rnd.choice(keys): rv(depth + 1) for _ in range(rnd.randint(0, 4))}

        def shape():
            b = {}
            if rnd.random() < 0.9:
                b["items"] = [({"text": rnd.choice(strs)} if rnd.random() < 0.6 else rv(1))
                              if rnd.random() < 0.8 else {"code": rnd.choice(strs), rnd.choice(keys): rv(2)}
                              for _ in range(rnd.randint(0, 5))] if rnd.random() < 0.85 else rv()
            for k in ("options", "client_ref", "context"):
                if rnd.random() < 0.4:
                    b[k] = rv()
            return b
        n_ok = n_400 = 0
        for i in range(1000):
            if i % 10 == 0:
                raw = bytes(rnd.getrandbits(8) for _ in range(rnd.randint(0, 60)))
            else:
                raw = json.dumps(shape(), ensure_ascii=bool(i % 2)).encode("utf-8", "surrogatepass")
            r, data = self.srv.raw("POST", "/v1/check", raw)
            o = json.loads(data)  # always a JSON body
            self.assertTrue(BASE <= set(o), (i, raw[:100], o))
            self.assertIn(r.status, (200, 400), (i, raw[:100], r.status, o))
            n_ok += r.status == 200
            n_400 += r.status == 400
        self.assertGreater(n_ok, 20)
        self.assertGreater(n_400, 100)


class TestNits(Base):
    def test_head_health_version_200_no_body(self):
        for p in ("/v1/health", "/health", "/v1/version"):
            r, data = self.srv.raw("HEAD", p)
            self.assertEqual(r.status, 200, p)
            self.assertEqual(data, b"", p)
            self.assertEqual(r.getheader("Content-Type"), "application/json; charset=utf-8")

    def test_head_options_405_json(self):
        for m in ("HEAD", "OPTIONS"):
            for p in ("/v1/check", "/v1/health", "/v1/version", "/check"):
                if m == "HEAD" and p in ("/v1/health", "/v1/version"):
                    continue          # HEAD of a GET route answers 200 with no body (test above)
                r, data = self.srv.raw(m, p)
                self.assertEqual(r.status, 405, (m, p))
                self.assertEqual(r.getheader("Content-Type"), "application/json; charset=utf-8")
                if m == "OPTIONS":
                    self.assertTrue(BASE <= set(json.loads(data)))
            r, data = self.srv.raw(m, "/nope")
            self.assertEqual(r.status, 404)

    def test_stdlib_errors_are_json_with_versions(self):
        cases = {
            "uri_too_long": (b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\nHost: x\r\n\r\n", b"414"),
            "too_many_headers": (b"GET /v1/health HTTP/1.1\r\nHost: x\r\n" + b"".join(b"X-%d: 1\r\n" % i for i in range(150)) + b"\r\n", b"431"),
            "bad_request_line": (b"GARBAGE\r\n\r\n", b"400"),
            "bad_version": (b"GET /v1/health HTTP/9.9\r\n\r\n", b"505"),
            "unknown_method": (b"FOO /v1/check HTTP/1.1\r\nHost: x\r\n\r\n", b"501"),
        }
        for name, (data, code) in cases.items():
            head, body = self.wire(data)
            if head.startswith(b"HTTP/"):
                self.assertIn(code, head.split(b"\r\n")[0], name)
                self.assertIn(b"application/json", head, name)
            else:  # request line without a usable HTTP version: stdlib answers HTTP/0.9 style (body only)
                self.assertIn(name, ("bad_request_line", "bad_version"))
                body = head
            o = json.loads(body)
            self.assertTrue(BASE <= set(o), name)
            self.assertNotIn(b"<html", body.lower(), name)

    def test_versions_in_real_package_are_the_release_version(self):
        import engine, resolver
        from api.versions import module_version
        want = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "VERSION"), encoding="utf-8").read().strip()
        for m in (engine, resolver):
            self.assertEqual(module_version(m), want)

    def test_dirty_marker(self):
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        g = lambda *a: subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t"] + list(a), cwd=d, capture_output=True, check=True)
        g("init", "-q")
        os.mkdir(os.path.join(d, "pkg"))
        with open(os.path.join(d, "pkg", "a.py"), "w") as f:
            f.write("x=1\n")
        g("add", ".")
        g("commit", "-qm", "c")
        clean = package_version(os.path.join(d, "pkg"))
        self.assertRegex(clean, r"^[0-9a-f]{12}$")
        # new process-level cache: use a fresh key by touching via another path spelling
        with open(os.path.join(d, "pkg", "a.py"), "w") as f:
            f.write("x=2\n")
        from api import versions
        versions._cache.clear()
        self.assertEqual(package_version(os.path.join(d, "pkg")), clean + "-dirty")


class TestSuppressedPairs(Base):
    def test_suppressed_pairs_in_answer_fake(self):
        st, o = self.post({"items": [{"text": "ciprofloxacin"}, {"text": "tramadol"}]})
        self.assertEqual(st, 200)
        self.assertEqual(o["suppressed_pairs"], [{"mol_a": 6, "mol_b": 7, "line_a": "L0", "line_b": "L1",
                                                  "grade": "insufficient", "reason": "insufficient"}])
        self.assertEqual(self.post({"items": []})[1]["suppressed_pairs"], [])


class TestMinorIsNotAnAlert(Base):
    ITEMS = {"items": [{"text": "warfarin"}, {"text": "aspirin"}, {"text": "ibuprofen"}, {"text": "paracetamol"}]}

    def test_default_excludes_minor(self):
        st, o = self.post(self.ITEMS)
        self.assertEqual([a["grade"] for a in o["alerts"]], ["major", "major", "moderate"])
        self.assertEqual(o["information"], [])
        self.assertEqual(o["minor_withheld"], 1)

    def test_include_minor_goes_to_information_never_alerts(self):
        st, o = self.post(dict(self.ITEMS, options={"include_minor": True}))
        self.assertEqual(st, 200)
        self.assertNotIn("minor", {a["grade"] for a in o["alerts"]})
        self.assertEqual([(a["grade"], a["mol_a"], a["mol_b"]) for a in o["information"]], [("minor", 1, 4)])
        self.assertEqual(o["minor_withheld"], 0)
        self.assertEqual(set(o["information"][0]), set(o["alerts"][0]))  # same shape

    def test_include_minor_false_explicit_and_bad_type(self):
        st, o = self.post(dict(self.ITEMS, options={"include_minor": False}))
        self.assertEqual((o["information"], o["minor_withheld"]), ([], 1))
        for bad in ("yes", 1, None if False else [], {}, "true"):
            st, o = self.post(dict(self.ITEMS, options={"include_minor": bad}))
            self.assertEqual(st, 400, bad)
            self.assertTrue(BASE <= set(o))

    def test_min_grade_within_alert_grades(self):
        st, o = self.post(dict(self.ITEMS, options={"min_grade": "major", "include_minor": True}))
        self.assertEqual([a["grade"] for a in o["alerts"]], ["major", "major"])
        self.assertEqual(len(o["information"]), 1)  # information is not filtered by min_grade
        st, o = self.post(dict(self.ITEMS, options={"min_grade": "minor"}))
        self.assertEqual([a["grade"] for a in o["alerts"]], ["major", "major", "moderate"])
        self.assertEqual(o["minor_withheld"], 1)

    def test_no_minor_means_zero_withheld(self):
        st, o = self.post({"items": [{"text": "warfarin"}, {"text": "aspirin"}]})
        self.assertEqual((o["information"], o["minor_withheld"]), ([], 0))

    def test_log_counts_alerts_only(self):
        self.post(self.ITEMS)
        self.assertEqual(self.srv.log_lines()[-1]["alerts_by_grade"], {"major": 2, "moderate": 1})


if __name__ == "__main__":
    unittest.main()
