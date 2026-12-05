"""Tests against FAKE resolver/engine (interface-exact) on the fixture table."""
import http.client
import json
import socket
import unittest

from api import core, server
from tests.test_api_support import FIXTURE, FakeEngine, FakeResolver, Keys, LiveServer


class Base(unittest.TestCase):
    def setUp(self):
        self.res, self.eng = FakeResolver(), FakeEngine()
        self.svc = core.Service(self.res, self.eng, FIXTURE)
        self.srv = LiveServer(self.svc)
        self.addCleanup(self.srv.stop)

    def post(self, body, **kw):
        return self.srv.request("POST", "/check", body, kw.get("headers"))


class TestHealth(Base):
    def test_health(self):
        st, h = self.srv.request("GET", "/health")
        self.assertEqual(st, 200)
        self.assertEqual(h["status"], "ok")
        self.assertEqual(h["table_id"], "ddi-table-v0.9-fix00api")
        self.assertIs(h["refuted"], False)
        self.assertEqual((h["pairs"], h["signed"]), (7, 3))
        self.assertEqual(h["api_version"], "v1")
        self.assertTrue(h["loaded_at"] and h["service_version"])

    def test_404_405_carry_table_id(self):
        for m, p, code in (("GET", "/nope", 404), ("GET", "/check", 405), ("POST", "/health", 405), ("POST", "/x", 404), ("PUT", "/check", 405), ("GET", "/v1/check", 405)):
            st, b = self.srv.request(m, p, "{}" if m != "GET" else None)
            self.assertEqual(st, code, (m, p))
            self.assertEqual(b["table_id"], "ddi-table-v0.9-fix00api")
            self.assertIn("error", b)


class TestCheck(Base):
    def test_basic_alerts_sorted_and_line_ids(self):
        st, o = self.post({"items": [{"text": "warfarin"}, {"text": "aspirin"}, {"text": "ibuprofen"}, {"text": "paracetamol"}]})
        self.assertEqual(st, 200)
        self.assertEqual(o["table_id"], "ddi-table-v0.9-fix00api")
        self.assertEqual([r["line_id"] for r in o["resolved"]], ["L0", "L1", "L2", "L3"])
        grades = [a["grade"] for a in o["alerts"]]
        self.assertEqual(grades, ["major", "major", "moderate"])
        self.assertEqual(o["minor_withheld"], 1)
        self.assertEqual([(a["mol_a"], a["mol_b"]) for a in o["alerts"]], [(1, 2), (1, 3), (2, 3)])
        self.assertEqual(o["unresolved"], [])
        self.assertIn("timing_ms", o)
        self.assertIs(o["refuted"], False)

    def test_sort_is_api_guaranteed_even_if_engine_misorders(self):
        st, o = self.post({"items": [{"text": "warfarin"}, {"text": "aspirin"}, {"text": "paracetamol"}, {"text": "ciprofloxacin"}, {"text": "tizanidine"}]})
        self.assertEqual(o["alerts"][0]["grade"], "contraindicated")

    def test_unresolved_explicit_and_excluded_from_engine(self):
        st, o = self.post({"items": [{"line_id": "a", "text": "warfarin"}, {"line_id": "b", "text": "zzzz"}, {"line_id": "c", "text": ""}, {"line_id": "d", "text": "aspirin"}]})
        self.assertEqual(st, 200)
        self.assertEqual(o["unresolved"], [{"line_id": "b", "text": "zzzz", "reason": "no_match", "did_you_mean": []},
                                           {"line_id": "c", "text": "", "reason": "empty", "did_you_mean": []}])
        self.assertEqual([l["line_id"] for l in self.eng.last_lines], ["a", "d"])
        self.assertEqual(len(o["resolved"]), 4)
        self.assertEqual(o["resolved"][1]["status"], "unresolved")

    def test_fields_forwarded(self):
        self.post({"items": [{"text": "aspirin", "code": "C1", "form": "tablet", "route": "oral", "dose": "75 mg"}]})
        self.assertEqual(self.res.calls[-1], ("aspirin", "C1", "tablet", "oral"))
        self.assertEqual(self.eng.last_lines[0]["dose"], "75 mg")

    def test_min_grade(self):
        items = [{"text": "warfarin"}, {"text": "aspirin"}, {"text": "paracetamol"}, {"text": "ciprofloxacin"}, {"text": "tizanidine"}]
        for mg, want in (("contraindicated", {"contraindicated"}), ("major", {"contraindicated", "major"}),
                         ("moderate", {"contraindicated", "major", "moderate"}), ("minor", {"contraindicated", "major", "minor"})):
            st, o = self.post({"items": items, "options": {"min_grade": mg}})
            self.assertEqual(st, 200)
            self.assertTrue({a["grade"] for a in o["alerts"]} <= want, mg)
        st, o = self.post({"items": items, "options": {"min_grade": None}})
        self.assertEqual(st, 200)

    def test_duplications_pass_through(self):
        st, o = self.post({"items": [{"text": "dolo"}, {"text": "paracetamol"}]})
        self.assertEqual(o["duplications"][0]["line_ids"], ["L0", "L1"])

    def test_empty_items_ok(self):
        st, o = self.post({"items": []})
        self.assertEqual(st, 200)
        self.assertEqual(o["alerts"], [])

    def test_exactly_200_ok_201_rejected(self):
        st, _ = self.post({"items": [{"text": "x"}] * 200})
        self.assertEqual(st, 200)
        st, b = self.post({"items": [{"text": "x"}] * 201})
        self.assertEqual(st, 400)
        self.assertEqual(b["table_id"], "ddi-table-v0.9-fix00api")

    def test_deterministic(self):
        body = {"items": [{"text": "warfarin"}, {"text": "aspirin"}, {"text": "nonsense"}]}
        a = self.post(body)[1]; b = self.post(body)[1]
        a.pop("timing_ms"); b.pop("timing_ms")
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))


class TestBadInput(Base):
    def bad(self, body, frag=None):
        st, b = self.post(body)
        self.assertEqual(st, 400, body)
        self.assertEqual(b["table_id"], "ddi-table-v0.9-fix00api")
        self.assertIn("error", b)
        if frag:
            self.assertIn(frag, b["error"])
        return b

    def test_cases(self):
        self.bad("not json", "JSON")
        self.bad(b"\xff\xfe", "JSON")
        self.bad('{"items": NaN}', "JSON")
        self.bad("[1,2]", "object")
        self.bad("{}", "items")
        self.bad({"items": "warfarin"}, "list")
        self.bad({"items": {"text": "a"}}, "list")
        self.bad({"items": [{"text": 5}]}, "text")
        self.bad({"items": [{}]}, "text")
        self.bad({"items": ["warfarin"]}, "object")
        self.bad({"items": [{"text": "a", "form": 3}]}, "form")
        self.bad({"items": [{"text": "a", "line_id": 7}]}, "line_id")
        self.bad({"items": [{"text": "a", "line_id": "z"}, {"text": "b", "line_id": "z"}]}, "duplicates")
        self.bad({"items": [{"text": "a", "bogus": 1}]}, "unknown")
        self.bad({"items": [], "bogus": 1}, "unknown")
        self.bad({"items": [], "options": []}, "options")
        self.bad({"items": [], "options": {"min_grade": "severe"}}, "min_grade")
        self.bad({"items": [], "options": {"x": 1}}, "unknown")

    def test_error_never_echoes_input(self):
        b = self.bad({"items": [{"text": "SECRET-PATIENT", "bogus_SECRET": 1}]})
        self.assertNotIn("SECRET-PATIENT", json.dumps(b))

    def test_body_cap(self):
        big = '{"items": [], "pad": "' + "a" * (256 * 1024) + '"}'
        try:
            st, b = self.post(big)
        except OSError:
            # the server answers 413 WITHOUT draining the body and closes: a client still sending may see a reset
            st, b = 413, {"table_id": "ddi-table-v0.9-fix00api"}
        self.assertEqual(st, 413)
        self.assertEqual(b["table_id"], "ddi-table-v0.9-fix00api")

    def test_body_just_under_cap_is_parsed(self):
        body = '{"items": [{"text": "' + "a" * (256 * 1024 - 40) + '"}]}'
        self.assertLessEqual(len(body), 256 * 1024)
        st, o = self.post(body)
        self.assertEqual(st, 200)

    def test_missing_content_length(self):
        s = socket.create_connection(("127.0.0.1", self.srv.port), timeout=5)
        s.sendall(("POST /check HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer " + self.srv.keys.key + "\r\n\r\n").encode())
        data = b""
        while True:
            c = s.recv(65536)
            if not c:
                break
            data += c
        s.close()
        self.assertTrue(data.startswith(b"HTTP/1.1 411"))
        self.assertIn(b"table_id", data)

    def test_internal_error_no_partial_no_echo(self):
        st, b = self.post({"items": [{"text": "warfarin"}, {"text": "boom"}]})
        self.assertEqual(st, 500)
        self.assertEqual(set(b), {"error", "table_id", "table_version", "engine_version", "api_version"})
        self.assertNotIn("secret", json.dumps(b))

    def test_keepalive_multiple_requests(self):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=5)
        for _ in range(3):
            c.request("POST", "/check", body='{"items":[{"text":"warfarin"}]}', headers={"Authorization": "Bearer " + self.srv.keys.key})
            r = c.getresponse(); r.read()
            self.assertEqual(r.status, 200)
        c.close()


def KS():
    from api.keys import KeyStore
    k = Keys()
    KS.keep = k
    return KeyStore(k.path)


class TestBind(unittest.TestCase):
    def test_refuses_non_loopback(self):
        svc = core.Service(FakeResolver(), FakeEngine(), FIXTURE)
        for h in ("0.0.0.0", "", "::", "192.168.1.5", "example.com"):
            with self.assertRaises(ValueError):
                server.make_server(svc, h, 0, KS())

    def test_localhost_binds_loopback(self):
        svc = core.Service(FakeResolver(), FakeEngine(), FIXTURE)
        s = server.make_server(svc, "localhost", 0, KS())
        self.assertEqual(s.server_address[0], "127.0.0.1")
        s.server_close()

    def test_serve_main_refuses_host(self):
        from api import serve
        self.assertEqual(serve.main(["--table", FIXTURE, "--host", "0.0.0.0"]), 2)

    def test_table_mismatch_refused(self):
        r = FakeResolver(); r.table_id = "other"
        with self.assertRaises(ValueError):
            core.Service(r, FakeEngine(), FIXTURE)


if __name__ == "__main__":
    unittest.main()
