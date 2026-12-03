"""SIGTERM cleanup, port in use, action_missing always present, form_known/note pass-through."""
import glob
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from api import core
from api.serve import load_service
from tests.test_api_support import FIXTURE, ROOT, FakeEngine, FakeResolver, Keys, LiveServer, real_table

INFO = {"engine_version": "abc123", "resolver_version": "def456"}


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class ServeProcess(unittest.TestCase):
    def setUp(self):
        self.keys = Keys()
        self.addCleanup(self.keys.cleanup)
        self.tmp = tempfile.mkdtemp(prefix="ddi-r5-")
        self.tmpdir = tempfile.mkdtemp(prefix="ddi-r5-tmp-")  # TMPDIR of the child: only its temp folders land here
        self.env = dict(os.environ, TMPDIR=self.tmpdir, PYTHONPATH=ROOT)

    def args(self, port, table):
        return [sys.executable, "-m", "api.serve", "--table", table, "--no-pin-i-know", "--keys", self.keys.path,
                "--log", os.path.join(self.tmp, "r.log"), "--port", str(port)]

    def start(self, port, table):
        p = subprocess.Popen(self.args(port, table), cwd=ROOT, env=self.env, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        return p

    def wait_listening(self, port, p, secs=60):
        t = time.time() + secs
        while time.time() < t:
            if p.poll() is not None:
                self.fail("server exited early: %r" % p.stderr.read())
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                return
            except OSError:
                time.sleep(0.2)
        self.fail("server did not listen")

    @staticmethod
    def errlines(q):
        return [l for l in q.stderr.splitlines() if l.strip() and not l.startswith("WARNING:")]

    def build_pack(self):
        pack = os.path.join(self.tmp, "fixture.ddipack")
        r = subprocess.run([sys.executable, "-m", "ddipack.build", "--table", FIXTURE, "--out", pack], cwd=ROOT,
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-300:])
        return pack

    def test_sigterm_removes_temp_folder_and_port_in_use(self):
        pack = self.build_pack()
        port = _free_port()
        p = self.start(port, pack)
        self.wait_listening(port, p)
        self.assertEqual(len(glob.glob(os.path.join(self.tmpdir, "ddi-pack-*"))), 1)
        # port in use: a second server on the same port, one line, exit 3, no traceback, no temp folder left
        q = subprocess.run(self.args(port, pack), cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual(q.returncode, 3)
        self.assertEqual(self.errlines(q), ["port %d is in use" % port])
        self.assertNotIn("Traceback", q.stderr)
        self.assertEqual(len(glob.glob(os.path.join(self.tmpdir, "ddi-pack-*"))), 1)  # only the first server's
        # SIGTERM: clean exit, temp folder gone
        p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(timeout=15), 0)
        self.assertEqual(glob.glob(os.path.join(self.tmpdir, "ddi-pack-*")), [])

    def test_sigterm_drains_requests_in_flight(self):
        """N requests are in flight (headers sent, body half sent) when SIGTERM arrives: every one gets 200 once its
        body is complete; a connection made after the signal is refused; the process exits 0 and the temp folder is gone."""
        pack = self.build_pack()
        port = _free_port()
        p = self.start(port, pack)
        self.wait_listening(port, p)
        body = json.dumps({"items": [{"text": "warfarin 5 mg tablet"}, {"text": "aspirin 75 mg tablet"}]}).encode()
        socks = []
        for _ in range(8):
            c = socket.create_connection(("127.0.0.1", port), timeout=20)
            c.sendall(("POST /v1/check HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer %s\r\nContent-Type: application/json\r\n"
                       "Content-Length: %d\r\nConnection: close\r\n\r\n" % (self.keys.key, len(body))).encode() + body[:10])
            socks.append(c)
        time.sleep(0.5)                        # every handler is running and waiting for the rest of its body
        p.send_signal(signal.SIGTERM)
        time.sleep(0.7)
        with self.assertRaises(OSError):       # after the signal: connection refused
            socket.create_connection(("127.0.0.1", port), timeout=2).close()
        for c in socks:                        # the requests sent before the signal still finish
            c.sendall(body[10:])
            data = b""
            while True:
                chunk = c.recv(65536)
                if not chunk:
                    break
                data += chunk
            c.close()
            self.assertTrue(data.startswith(b"HTTP/1.1 200"), data[:80])
            self.assertIn(b'"alerts"', data)
        self.assertEqual(p.wait(timeout=20), 0)
        self.assertEqual(glob.glob(os.path.join(self.tmpdir, "ddi-pack-*")), [])
        self.assertNotIn("Bad file descriptor", p.stderr.read())

    def test_sigint_also_cleans(self):
        pack = self.build_pack()
        port = _free_port()
        p = self.start(port, pack)
        self.wait_listening(port, p)
        p.send_signal(signal.SIGINT)
        self.assertEqual(p.wait(timeout=15), 0)
        self.assertEqual(glob.glob(os.path.join(self.tmpdir, "ddi-pack-*")), [])

    def test_port_in_use_from_folder(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = s.getsockname()[1]
        self.addCleanup(s.close)
        q = subprocess.run(self.args(port, FIXTURE), cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=120)
        self.assertEqual(q.returncode, 3)
        self.assertEqual(self.errlines(q), ["port %d is in use" % port])


class FormKnownEngine(FakeEngine):
    def check(self, lines, context=None):
        out = super().check(lines, context)
        for a in out["alerts"]:
            a["action_missing"] = a["action"] in ("", None)
            a["form_known"] = False
            a["note"] = "form unknown for L0: alerted fail-safe"
        return out


class FormKnownResolver(FakeResolver):
    def resolve(self, text, code=None, form=None, route=None):
        r = super().resolve(text, code, form, route)
        r["form_known"] = False
        r["note"] = "item note"
        for ing in r["ingredients"]:
            ing["form_known"] = False
        return r


class PassThrough(unittest.TestCase):
    def test_item_and_alert_fields_unchanged(self):
        svc = core.Service(FormKnownResolver(), FormKnownEngine(), FIXTURE, INFO)
        st, o, _ = svc.check(json.dumps({"items": [{"text": "warfarin"}, {"text": "aspirin"}]}).encode())
        self.assertEqual(st, 200)
        for r in o["resolved"]:
            self.assertIs(r["form_known"], False)
            self.assertEqual(r["note"], "item note")
        self.assertTrue(o["alerts"])
        for a in o["alerts"]:
            self.assertIs(a["form_known"], False)
            self.assertEqual(a["note"], "form unknown for L0: alerted fail-safe")
            self.assertIn("action_missing", a)


class RealEngine(unittest.TestCase):
    """Merged engine-v1 / resolver-v1 HEAD on the fixture and the real table: action_missing is on every alert,
    resolver/engine fields pass through unchanged."""
    table = FIXTURE

    @classmethod
    def setUpClass(cls):
        cls.svc = load_service(cls.table, no_pin=True)

    def test_action_missing_always_present_and_bool(self):
        names = ["warfarin", "aspirin", "tramadol", "sertraline", "paracetamol", "ibuprofen", "clopidogrel", "omeprazole"]
        st, o, _ = self.svc.check(json.dumps({"items": [{"text": n} for n in names]}).encode())
        self.assertEqual(st, 200)
        for a in o["alerts"]:
            self.assertIn(a["action_missing"], (True, False))
            self.assertIn("text_basis", a)
            self.assertEqual(a["action"] is None, a["action_missing"])

    def test_form_known_and_form_note_pass_through_real_engine(self):
        items = [{"text": "warfarin"}, {"text": "aspirin"}, {"text": "timolol"}, {"text": "tramadol"},
                 {"text": "sertraline"}, {"text": "amiodarone"}, {"text": "digoxin"}]
        body = json.dumps({"items": items}).encode()
        st, o, _ = self.svc.check(body)
        self.assertEqual(st, 200)
        eng = self.svc.engine.check([{"line_id": r["line_id"], "ingredients": r["ingredients"], "form": r.get("form"),
                                      "route": r.get("route"), "dose": None} for r in o["resolved"] if r["status"] == "resolved"])
        want = {(a["line_a"], a["line_b"], a["mol_a"], a["mol_b"]): a for a in eng["alerts"] if a["grade"] != "minor"}
        got = {(a["line_a"], a["line_b"], a["mol_a"], a["mol_b"]): a for a in o["alerts"]}
        self.assertTrue(got)
        for k, a in got.items():
            self.assertIn("form_known", a)
            self.assertIsInstance(a["form_known"], bool)
            self.assertIn("form_note", a)
            self.assertEqual(a["form_known"], want[k]["form_known"])
            self.assertEqual(a["form_note"], want[k]["form_note"])

    def test_resolved_items_are_the_resolvers_output(self):
        items = [{"text": "warfarin 5 mg tab"}, {"text": "timolol eye drops"}]
        st, o, _ = self.svc.check(json.dumps({"items": items}).encode())
        for it, r in zip(items, o["resolved"]):
            want = dict(self.svc.resolver.resolve(it["text"]))
            for k, v in want.items():
                self.assertEqual(r[k], v, k)


_REAL, _WHY = real_table()


@unittest.skipUnless(_REAL, _WHY)
class RealTableEngine(RealEngine):
    table = _REAL


if __name__ == "__main__":
    unittest.main()
