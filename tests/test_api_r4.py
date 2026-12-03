"""(nits after PASS): read timeout, no drain on 413, staging --wait + kill, client_ref fullmatch,
HTTP/2.0 and version-less request lines, unknown code-only line, VERSION file."""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import types
import unittest

from api import core
from tests.test_api_support import FIXTURE, ROOT, FakeEngine, FakeResolver, Keys, LiveServer

INFO = {"engine_version": "abc123", "resolver_version": "def456"}
BASE = {"table_id", "table_version", "engine_version", "api_version"}


class Base(unittest.TestCase):
    timeout = 10.0

    def setUp(self):
        self.svc = core.Service(FakeResolver(), FakeEngine(), FIXTURE, INFO)
        self.srv = LiveServer(self.svc, read_timeout=self.timeout)
        self.addCleanup(self.srv.stop)

    def post(self, body):
        return self.srv.request("POST", "/v1/check", body)

    def wire(self, data, wait=5.0):
        s = socket.create_connection(("127.0.0.1", self.srv.port), timeout=wait)
        s.sendall(data)
        out = b""
        try:
            while True:
                c = s.recv(65536)
                if not c:
                    break
                out += c
        except socket.timeout:
            pass
        s.close()
        head, _, body = out.partition(b"\r\n\r\n")
        return head, body


class TestTimeout(Base):
    timeout = 1.0

    def test_stalled_body_gets_408_and_frees_thread(self):
        key = self.srv.keys.key
        s = socket.create_connection(("127.0.0.1", self.srv.port), timeout=10)
        s.sendall(("POST /v1/check HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer %s\r\nContent-Length: 1000\r\n\r\n{\"items\"" % key).encode())
        t = time.time()
        out = b""
        while True:
            c = s.recv(65536)
            if not c:
                break
            out += c
        s.close()
        self.assertLess(time.time() - t, 4.0)
        self.assertTrue(out.startswith(b"HTTP/1.1 408"), out[:60])
        o = json.loads(out.partition(b"\r\n\r\n")[2])
        self.assertTrue(BASE <= set(o))
        self.assertEqual(self.srv.request("GET", "/v1/health", auth=False)[0], 200)

    def test_stalled_headers_connection_closed(self):
        s = socket.create_connection(("127.0.0.1", self.srv.port), timeout=10)
        s.sendall(b"POST /v1/check HTTP/1.1\r\nHost: x\r\n")  # never finishes the headers
        t = time.time()
        try:
            data = s.recv(100)  # server closes after its timeout: b"" (or a reset)
        except OSError:
            data = b""
        s.close()
        self.assertLess(time.time() - t, 4.0)
        self.assertEqual(data, b"")

    def test_413_answered_without_draining(self):
        key = self.srv.keys.key
        s = socket.create_connection(("127.0.0.1", self.srv.port), timeout=10)
        s.sendall(("POST /v1/check HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer %s\r\nContent-Length: 999999999\r\n\r\n" % key).encode())
        t = time.time()
        out = b""
        while True:  # the answer arrives and the server closes, although we never send the body
            c = s.recv(65536)
            if not c:
                break
            out += c
        s.close()
        self.assertLess(time.time() - t, 0.9)  # well under the 1 s socket timeout: not waiting for the body
        self.assertTrue(out.startswith(b"HTTP/1.1 413"), out[:40])
        self.assertTrue(BASE <= set(json.loads(out.partition(b"\r\n\r\n")[2])))


class TestRequestLinesAndRef(Base):
    def test_client_ref_trailing_newline_rejected(self):
        for bad in ("abc\n", "abc\r\n", "a\nb", "\n"):
            st, o = self.post({"items": [], "client_ref": bad})
            self.assertEqual(st, 400, repr(bad))
        self.assertEqual(self.post({"items": [], "client_ref": "abc"})[0], 200)

    def test_http2_and_versionless_lines(self):
        h, b = self.wire(b"GET /v1/health HTTP/2.0\r\nHost: x\r\n\r\n")
        self.assertTrue(h.startswith(b"HTTP/1.1 505"), h[:40])
        self.assertIn(b"application/json", h)
        self.assertTrue(BASE <= set(json.loads(b)))
        h, b = self.wire(b"GET /v1/health HTTP/9.9\r\n\r\n")
        self.assertTrue(h.startswith(b"HTTP/1.1 505"), h[:40])
        # version-less GET: a proper status line and JSON (not HTTP/0.9 body-only)
        h, b = self.wire(b"GET /v1/health\r\n\r\n")
        self.assertTrue(h.startswith(b"HTTP/1.1 200"), h[:40])
        self.assertEqual(json.loads(b)["status"], "ok")
        # version-less non-GET and garbage: proper status line + JSON error with versions
        for line, code in ((b"POST /v1/check\r\n\r\n", b"400"), (b"GARBAGE\r\n\r\n", b"400")):
            h, b = self.wire(line)
            self.assertTrue(h.startswith(b"HTTP/1."), (line, h[:40]))
            self.assertIn(code, h.split(b"\r\n")[0], line)
            self.assertTrue(BASE <= set(json.loads(b)), line)


class TestUnknownCode(Base):
    def test_code_only_unknown_is_no_match(self):
        st, o = self.post({"items": [{"code": "NOPE9"}, {"text": ""}, {"text": "zzzz", "code": "NOPE9"}]})
        self.assertEqual([u["reason"] for u in o["unresolved"]], ["no_match", "empty", "no_match"])
        self.assertEqual(o["resolved"][0]["unresolved_reason"], "no_match")
        self.assertEqual(o["unresolved"][0]["text"], "NOPE9")


class TestVersionFile(unittest.TestCase):
    def test_version_file_used_when_not_installed(self):
        from unittest import mock
        from api import versions
        d = tempfile.mkdtemp(prefix="ddi-ver-")
        self.addCleanup(shutil.rmtree, d, True)
        os.mkdir(os.path.join(d, "engine"))
        mod = types.SimpleNamespace(__file__=os.path.join(d, "engine", "__init__.py"))
        with mock.patch.object(versions, "_installed_version", lambda: None):
            self.assertEqual(versions.module_version(mod), "unknown")
            with open(os.path.join(d, "VERSION"), "w") as f:
                f.write("1.0.0\n")
            self.assertEqual(versions.module_version(mod), "1.0.0")      # a clone (git or not)
            with open(os.path.join(d, "VERSION"), "w") as f:
                f.write("bad value; rm -rf\n")
            self.assertEqual(versions.module_version(mod), "unknown")  # not a clean token: ignored
            with open(os.path.join(d, "VERSION"), "w") as f:
                f.write("source release\nengine tree abc\n")      # a multi-line note is not a version
            self.assertEqual(versions.module_version(mod), "unknown")

    def test_installed_package_version_wins(self):
        from unittest import mock
        from api import versions
        d = tempfile.mkdtemp(prefix="ddi-ver-")
        self.addCleanup(shutil.rmtree, d, True)
        os.mkdir(os.path.join(d, "engine"))
        with open(os.path.join(d, "VERSION"), "w") as f:
            f.write("9.9.9\n")
        mod = types.SimpleNamespace(__file__=os.path.join(d, "engine", "__init__.py"))
        with mock.patch("importlib.metadata.version", lambda name: "1.0.0" if name == "ddi-checker" else 1 / 0):
            self.assertEqual(versions.module_version(mod), "1.0.0")

    def test_installed_package_metadata_missing_is_not_an_error(self):
        from unittest import mock
        from importlib import metadata
        from api import versions
        with mock.patch("importlib.metadata.version", side_effect=metadata.PackageNotFoundError("ddi-checker")):
            self.assertIsNone(versions._installed_version())


SH = os.path.join(ROOT, "scripts", "ddi-staging.sh")


class TestStagingWait(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="ddi-stg4-")
        self.ks = Keys()
        self.addCleanup(shutil.rmtree, self.home, True)
        self.addCleanup(self.ks.cleanup)
        self.env = dict(os.environ, DDI_STAGING_HOME=self.home)
        self.addCleanup(lambda: subprocess.run(["bash", SH, "stop"], env=self.env, capture_output=True, timeout=30))

    def procs(self):
        out = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
        return [l for l in out.splitlines() if self.home in l and "api.serve" in l]

    def test_wait_zero_times_out_and_kills_started_process(self):
        r = subprocess.run(["bash", SH, "start", "--table", FIXTURE, "--keys", self.ks.path, "--no-pin-i-know", "--wait", "0"],
                           env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("failed to start within 0s", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.home, "ddi-api.pid")))
        time.sleep(0.5)
        self.assertEqual(self.procs(), [], "the started server must be killed, not orphaned")

    def test_default_wait_is_long_enough_and_bad_wait_rejected(self):
        r = subprocess.run(["bash", SH, "start", "--table", FIXTURE, "--keys", self.ks.path, "--no-pin-i-know", "--read-timeout", "5"],
                           env=self.env, capture_output=True, text=True, timeout=90)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        subprocess.run(["bash", SH, "stop"], env=self.env, capture_output=True, timeout=30)
        r = subprocess.run(["bash", SH, "start", "--wait", "x"], env=self.env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
