"""v1.0.1 request/answer: optional generic_name / brand_name per line, did_you_mean on every unresolved entry, and the
service's optional unrecognised-name log. Stub resolvers for the answer shape; the real resolver where it is needed
(skipped when it has no resolve_fields)."""
import json
import os
import signal
import stat
import tempfile
import unittest

from api.core import Service
from api.lib import Checker
from api.serve import load_service
from api.unrecognised import ENV_LOG, HEADER, STRING_MAX, UnrecognisedLog, did_you_mean, redact
from tests import test_api_r5
from tests.test_api_r5 import _free_port
from tests.test_api_support import FIXTURE, FakeEngine, FakeResolver, LiveServer, real_table


class StubResolver(FakeResolver):
    """FakeResolver plus candidates on chosen words, resolve_fields and a partly checked line."""

    CANDIDATES = {"wafarin": [["warfarin"], ["aspirin", "paracetamol"], ["warfarin"]],
                  "manyone": ["a", "b", "c", "d", "e", "f", "g"]}

    def resolve(self, text, code=None, form=None, route=None):
        r = super().resolve(text, code=code, form=form, route=route)
        if r["status"] == "unresolved" and text in self.CANDIDATES:
            r["candidates"] = self.CANDIDATES[text]
        if text == "aspirin partly":
            r["unchecked_parts"] = [{"text": "qqpart", "reason": "not_checkable_component"}]
        return r

    def resolve_fields(self, text=None, code=None, form=None, route=None, generic_name=None, brand_name=None):
        r = self.resolve(generic_name or brand_name or "", code=code, form=form, route=route)
        r["resolved_by"] = "generic_name"
        return r


def stub_service(resolver=None):
    return Service(resolver or StubResolver(), FakeEngine(), FIXTURE)


def ask(svc, body):
    st, o, info = svc.check(json.dumps(body).encode())
    return st, o, info


def stable(o):
    o = dict(o)
    o.pop("timing_ms", None)
    return json.dumps(o, sort_keys=True)


def read_log(path):
    with open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    assert lines[0] == HEADER and lines[-1] == "", lines[:1]
    return {s: int(n) for n, s in (l.split("\t") for l in lines[1:-1])}


class DidYouMean(unittest.TestCase):
    def test_shapes(self):
        self.assertEqual(did_you_mean(None), [])
        self.assertEqual(did_you_mean([]), [])
        self.assertEqual(did_you_mean("warfarin"), [])
        self.assertEqual(did_you_mean(["a", "b", "a", "", 7]), ["a", "b"])
        self.assertEqual(did_you_mean([["a"], ["b", "c"]]), ["a", "b + c"])
        self.assertEqual(did_you_mean([{"name": "a", "mol_id": 3}, {"ingredients": [{"name": "b"}, "c"]}]), ["a", "b + c"])
        self.assertEqual(did_you_mean([["a", ""]]), [])           # never a partial combination as a name
        self.assertEqual(did_you_mean(list("abcdefg")), list("abcde"))

    def test_on_every_unresolved_entry_and_never_checked(self):
        svc = stub_service()
        st, o, _ = ask(svc, {"items": [{"text": "wafarin"}, {"text": "aspirin"}, {"text": "zzzz"},
                                       {"text": "manyone"}, {"text": "aspirin partly"}]})
        self.assertEqual(st, 200)
        self.assertEqual([(u["text"], u["did_you_mean"]) for u in o["unresolved"]],
                         [("wafarin", ["warfarin", "aspirin + paracetamol"]), ("zzzz", []),
                          ("manyone", list("abcde")), ("qqpart", [])])
        # the candidate warfarin is not checked against the aspirin line
        self.assertEqual(o["alerts"], [])
        self.assertEqual(o["resolved"][0]["ingredients"], [])
        self.assertEqual([l["line_id"] for l in svc.engine.last_lines], ["L1", "L4"])

    def test_library_has_the_field(self):
        o = Checker(stub_service()).check({"items": [{"text": "wafarin"}]})
        self.assertEqual(o["unresolved"][0]["did_you_mean"], ["warfarin", "aspirin + paracetamol"])


class NameFields(unittest.TestCase):
    def test_null_and_blank_name_fields_change_nothing(self):
        svc = stub_service()
        old = {"items": [{"text": "warfarin"}, {"text": "aspirin", "code": "X"}, {"text": "wafarin"}]}
        for v in (None, "", "  "):
            new = {"items": [dict(i, generic_name=v, brand_name=v) for i in old["items"]]}
            self.assertEqual(stable(ask(svc, old)[1]), stable(ask(svc, new)[1]), repr(v))

    def test_validation(self):
        svc = stub_service()
        for it in ({"generic_name": 5}, {"brand_name": ["x"]}, {"generic_name": None}, {"brand_name": " "},
                   {"text": "aspirin", "generic_name": {}}):
            self.assertEqual(ask(svc, {"items": [it]})[0], 400, it)
        for it in ({"generic_name": "aspirin"}, {"brand_name": "aspirin"}):
            self.assertEqual(ask(svc, {"items": [it]})[0], 200, it)

    def test_resolver_without_resolve_fields_never_drops_a_name_silently(self):
        svc = stub_service(FakeResolver())
        st, o, _ = ask(svc, {"items": [{"text": "aspirin", "generic_name": "warfarin"}]})
        self.assertEqual(st, 500)
        self.assertNotIn("alerts", o)
        self.assertEqual(ask(svc, {"items": [{"text": "aspirin"}]})[0], 200)

    def test_unresolved_text_of_a_name_line(self):
        st, o, info = ask(stub_service(), {"items": [{"generic_name": "wafarin"}, {"brand_name": "qq brand | sales words"}]})
        self.assertEqual([u["text"] for u in o["unresolved"]], ["wafarin", "qq brand | sales words"])
        self.assertEqual(info["unrecognised"], ["wafarin", "qq brand"])


class SpellingSuggestions(unittest.TestCase):
    """A misspelt name has no candidates: did_you_mean then shows the resolver's suggestions, display only."""

    class Resolver(StubResolver):
        SUGGEST = {"wafarn": ["warfarin"], "asprin": ["aspirin", "mol:77"], "manyoen": list("abcdefg")}
        SETS = {"unnamed": [{"mol_ids": [9], "names": ["mol:9"]}, {"mol_ids": [1, 2], "names": ["a", "b"]},
                            "mol:4", ["a", "mol:5"]],
                "both": [{"mol_ids": [1], "names": ["a"]}]}

        def resolve(self, text, code=None, form=None, route=None):
            r = super().resolve(text, code=code, form=form, route=route)
            if text in self.SETS:
                r["candidate_sets"] = self.SETS[text]
            if r["status"] == "unresolved" and text in self.SUGGEST:
                r["suggestions"] = self.SUGGEST[text]
            if text == "both":
                r["suggestions"] = ["zz"]
            if text == "aspirin partly misspelt":
                r["unchecked_parts"] = [{"text": "wafarn", "reason": "combination_component_unresolved"}]
            return r

        def resolve_fields(self, text=None, code=None, form=None, route=None, generic_name=None, brand_name=None):
            r = dict(super().resolve_fields(text, code=code, form=form, route=route, generic_name=generic_name,
                                            brand_name=brand_name))
            r.pop("suggestions", None)            # the real resolve_fields gives none
            return r

    def ask(self, *items):
        svc = stub_service(self.Resolver())
        st, o, _ = ask(svc, {"items": list(items)})
        self.assertEqual(st, 200, o)
        return svc, o

    def test_text_line_falls_back_to_suggestions_and_they_are_not_checked(self):
        svc, o = self.ask({"text": "wafarn"}, {"text": "aspirin"}, {"text": "manyoen"}, {"text": "both"})
        self.assertEqual([u["did_you_mean"] for u in o["unresolved"]], [["warfarin"], list("abcde"), ["a"]])
        self.assertEqual(o["alerts"], [])
        self.assertEqual([l["line_id"] for l in svc.engine.last_lines], ["L1"])

    def test_name_field_lines_and_parts(self):
        _, o = self.ask({"generic_name": "wafarn"}, {"brand_name": "asprin | sales words"},
                        {"text": "aspirin partly misspelt"})
        self.assertEqual([u["did_you_mean"] for u in o["unresolved"]], [["warfarin"], ["aspirin"], ["warfarin"]])

    def test_extra_lookups_are_bounded(self):
        svc, o = self.ask(*[{"generic_name": "wafarn", "brand_name": "asprin"} for _ in range(150)])
        extra = [c for c in svc.resolver.calls if c[0] == "asprin"]
        self.assertLessEqual(len(extra), 100)
        self.assertEqual(o["unresolved"][0]["did_you_mean"], ["warfarin", "aspirin"])

    def test_unnamed_molecules_are_never_shown_and_candidate_sets_pass_through(self):
        _, o = self.ask({"text": "unnamed"})
        self.assertEqual(o["unresolved"][0]["did_you_mean"], ["a + b"])
        self.assertEqual(o["resolved"][0]["candidate_sets"], self.Resolver.SETS["unnamed"])


class RealResolver(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import resolver
        d, why = real_table()
        if d is None:
            raise unittest.SkipTest(why)
        cls.svc = load_service(d, no_pin=True)
        cls.has_fields = hasattr(resolver.load(d), "resolve_fields")

    def setUp(self):
        if not self.has_fields:
            self.skipTest("this resolver has no resolve_fields")

    def test_four_fields_resolve_and_alert(self):
        st, o, _ = ask(self.svc, {"items": [{"line_id": "a", "generic_name": "warfarin", "route": "oral"},
                                            {"line_id": "b", "generic_name": "aspirin", "brand_name": "", "code": "zz-1"}]})
        self.assertEqual(st, 200, o)
        by = {r["line_id"]: r for r in o["resolved"]}
        self.assertEqual([by[k]["status"] for k in "ab"], ["resolved", "resolved"])
        self.assertIs(by["b"].get("code_unknown"), True)
        self.assertTrue(o["alerts"])

    def test_unknown_names(self):
        st, o, info = ask(self.svc, {"items": [{"generic_name": "qwertyzzz", "code": "zz-2"}, {"text": "xqzzyplugh"}]})
        self.assertEqual(st, 200, o)
        self.assertEqual([u["text"] for u in o["unresolved"]], ["qwertyzzz", "xqzzyplugh"])
        for u in o["unresolved"]:
            self.assertIsInstance(u["did_you_mean"], list)
            self.assertLessEqual(len(u["did_you_mean"]), 5)
        self.assertIs(o["resolved"][0].get("code_unknown"), True)
        self.assertEqual(info["unrecognised"], ["qwertyzzz", "xqzzyplugh"])

    def test_misspelt_names_get_suggestions(self):
        st, o, _ = ask(self.svc, {"items": [{"text": "Tab Clopidgril 75mg"}, {"generic_name": "aspirn"},
                                            {"brand_name": "Ecosprn 75"}, {"text": "Ecosprn 75"},
                                            {"line_id": "w", "text": "warfarin"}]})
        self.assertEqual(st, 200, o)
        by = {u["line_id"]: u["did_you_mean"] for u in o["unresolved"]}
        self.assertEqual(sorted(by), ["L0", "L1", "L2", "L3"], o["unresolved"])
        self.assertIn("clopidogrel", by["L0"])
        self.assertIn("aspirin", " ".join(by["L1"]))
        for k in ("L2", "L3"):
            self.assertIn("ecosprin", " ".join(by[k]), by)
        self.assertEqual((o["alerts"], o["pairs_checked"]), ([], 0))       # shown only, never checked

    def test_old_request_has_no_new_resolved_keys(self):
        st, o, _ = ask(self.svc, {"items": [{"text": "warfarin"}, {"text": "xqzzyplugh", "code": "zz-3"}]})
        for r in o["resolved"]:
            self.assertNotIn("code_unknown", r)
            self.assertNotIn("resolved_by", r)


class Log(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="ddi-unrec-")
        self.addCleanup(t.cleanup)
        self.path = os.path.join(t.name, "unrecognised.tsv")

    def new(self, **kw):
        kw.setdefault("interval", 0)
        log = UnrecognisedLog(self.path, **kw)
        self.addCleanup(log.close)
        return log

    def test_counts_sorted_private_and_continued(self):
        log = self.new()
        self.assertEqual(read_log(self.path), {})
        log.add(["zeta", "alpha", "zeta", "  ", "a\tb\nc d"])
        log.close()
        self.assertEqual(read_log(self.path), {redact("zeta"): 2, redact("alpha"): 1, redact("a b c d"): 1})
        self.assertEqual(list(read_log(self.path)), sorted(redact(s) for s in ("a b c d", "alpha", "zeta")))
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        log = self.new()
        log.add(["alpha"])
        log.flush()
        self.assertEqual(read_log(self.path)[redact("alpha")], 2)
        self.assertEqual(os.listdir(os.path.dirname(self.path)), ["unrecognised.tsv"])

    def test_bounded(self):
        log = self.new(max_strings=2)
        log.add(["a", "b", "c", "a", "c", "x" * 10000])
        log.flush()
        self.assertEqual(read_log(self.path), {redact("a"): 2, redact("b"): 1})
        long = self.new(max_strings=9)
        long.add(["y" * 10000])
        long.flush()
        self.assertIn(redact("y" * STRING_MAX), read_log(self.path))

    def test_a_foreign_file_is_never_overwritten(self):
        for content in (b'{"keys": []}\n', b"\xff\xfe", (HEADER + "\nnot a row\n").encode()):
            with open(self.path, "wb") as f:
                f.write(content)
            with self.assertRaises(ValueError):
                UnrecognisedLog(self.path, interval=0)
            with open(self.path, "rb") as f:
                self.assertEqual(f.read(), content)

    def test_timer_writes_without_close(self):
        import time
        log = self.new(interval=0.05)
        log.add(["later"])
        end = time.time() + 5
        while time.time() < end and redact("later") not in read_log(self.path):
            time.sleep(0.02)
        self.assertEqual(read_log(self.path), {redact("later"): 1})

    def test_server_logs_strings_and_counts_only(self):
        log = self.new()
        srv = LiveServer(stub_service(), unrecognised=log)
        self.addCleanup(srv.stop)
        body = {"client_ref": "REF-SECRET", "context": {"note": "CTX-SECRET"},
                "items": [{"line_id": "LID-SECRET", "text": "wafarin", "dose": "DOSE-SECRET", "form": "FORM-SECRET"},
                          {"text": "aspirin"}, {"text": "wafarin"}, {"text": "aspirin partly"},
                          {"text": "", "code": "CODE-SECRET"},
                          {"text": "TEXT-NOT-READ", "generic_name": "qqgeneric", "brand_name": "qqbrand"}]}
        self.assertEqual(srv.request("POST", "/v1/check", body)[0], 200)
        self.assertEqual(srv.request("POST", "/v1/check", {"items": [{"text": "badreq"}], "nope": 1})[0], 400)
        self.assertEqual(srv.request("POST", "/v1/check", {"items": [{"text": "unauth"}]}, auth=False)[0], 401)
        self.assertEqual(srv.request("GET", "/v1/resolve?q=qqresolve&code=CODE-SECRET")[0], 200)
        self.assertEqual(srv.request("GET", "/v1/resolve?q=aspirin")[0], 200)
        want = {redact(k): v for k, v in {"wafarin": 2, "qqpart": 1, "qqgeneric": 1, "qqbrand": 1, "qqresolve": 1}.items()}
        log.flush()                     # a count is taken before its answer is sent
        self.assertEqual(read_log(self.path), want)

    def test_library_never_logs(self):
        old = os.environ.get(ENV_LOG)
        os.environ[ENV_LOG] = self.path
        try:
            Checker(load_service(FIXTURE, no_pin=True)).check({"items": [{"text": "xqzzyplugh"}]})
        finally:
            if old is None:
                del os.environ[ENV_LOG]
            else:
                os.environ[ENV_LOG] = old
        self.assertFalse(os.path.exists(self.path))


class ServeEnv(unittest.TestCase):
    """The real service process: off by default, on with the variable, written on SIGTERM, refused for a foreign file."""

    setUp = test_api_r5.ServeProcess.setUp
    args = test_api_r5.ServeProcess.args
    start = test_api_r5.ServeProcess.start
    wait_listening = test_api_r5.ServeProcess.wait_listening

    def run_once(self, env_value):
        if env_value is None:
            self.env.pop(ENV_LOG, None)
        else:
            self.env[ENV_LOG] = env_value
        port = _free_port()
        p = self.start(port, FIXTURE)
        self.wait_listening(port, p)
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("POST", "/v1/check", body=json.dumps({"items": [{"text": "xqzzyplugh"}]}),
                  headers={"Authorization": "Bearer " + self.keys.key})
        r = c.getresponse()
        self.assertEqual(r.status, 200)
        self.assertEqual(json.loads(r.read())["unresolved"][0]["did_you_mean"], [])
        c.close()
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0)

    def test_off_by_default_and_on(self):
        path = os.path.join(self.tmp, "u.tsv")
        self.run_once(None)
        self.run_once("")
        self.assertFalse(os.path.exists(path))
        self.run_once(path)
        self.run_once(path)
        self.assertEqual(read_log(path), {redact("xqzzyplugh"): 2})

    def test_refuses_a_foreign_file(self):
        import subprocess
        for target in (self.keys.path, os.path.join(self.tmp, "r.log"), self.tmp):
            self.env[ENV_LOG] = target
            q = subprocess.run(self.args(_free_port(), FIXTURE), cwd=self.tmp, env=self.env, capture_output=True,
                               text=True, timeout=120)
            self.assertEqual(q.returncode, 2, q.stderr)
            self.assertIn(ENV_LOG, q.stderr)


if __name__ == "__main__":
    unittest.main()
