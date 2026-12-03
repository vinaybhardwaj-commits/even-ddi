"""scripts/ddi-staging.sh. Server started only inside tests, on its own port + temp home, always stopped."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import urllib.request

from tests.test_api_support import FIXTURE, ROOT, Keys

SH = os.path.join(ROOT, "scripts", "ddi-staging.sh")
try:
    import engine, resolver  # noqa
    HAVE = True
except ImportError:
    HAVE = False


def sh(home, *args):
    env = dict(os.environ, DDI_STAGING_HOME=home)
    return subprocess.run(["bash", SH, *args], env=env, capture_output=True, text=True, timeout=60)


class TestStagingScript(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="ddi-stg-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.ks = Keys()
        self.addCleanup(self.ks.cleanup)
        self.addCleanup(sh, self.home, "stop")

    def test_usage_and_status_not_running(self):
        self.assertEqual(sh(self.home).returncode, 2)
        self.assertEqual(sh(self.home, "bogus").returncode, 2)
        self.assertEqual(sh(self.home, "start", "--port", "abc").returncode, 2)
        r = sh(self.home, "status")
        self.assertEqual(r.returncode, 3)
        self.assertIn("not running", r.stdout)
        self.assertEqual(sh(self.home, "stop").returncode, 0)

    def test_start_without_keys_file_fails(self):
        r = sh(self.home, "start", "--table", FIXTURE, "--keys", self.home + "/nokeys.json")
        self.assertEqual(r.returncode, 2)
        self.assertIn("no keys file", r.stderr)

    def test_start_without_pin_refused(self):
        r = sh(self.home, "start", "--table", FIXTURE, "--keys", self.ks.path)
        self.assertEqual(r.returncode, 2)
        self.assertIn("pin", r.stderr)

    def test_start_without_table_fails(self):
        r = sh(self.home, "start", "--table", "/nonexistent-table")
        self.assertEqual(r.returncode, 2)

    @unittest.skipUnless(HAVE, "resolver/engine not merged")
    def test_start_status_stop_loopback_only(self):
        r = sh(self.home, "start", "--table", FIXTURE, "--keys", self.ks.path, "--no-pin-i-know")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        port = int(open(os.path.join(self.home, "ddi-api.port")).read())
        self.assertGreaterEqual(port, 18100)
        h = json.load(urllib.request.urlopen("http://127.0.0.1:%d/v1/health" % port, timeout=3))
        self.assertEqual(h["status"], "ok")
        self.assertIn("running", sh(self.home, "status").stdout)
        self.assertIn("already running", sh(self.home, "start", "--table", FIXTURE, "--keys", self.ks.path, "--no-pin-i-know").stdout)
        pid = int(open(os.path.join(self.home, "ddi-api.pid")).read())
        ss = subprocess.run(["ss", "-ltnH"], capture_output=True, text=True).stdout
        mine = [l for l in ss.splitlines() if (":%d " % port) in l]
        self.assertTrue(mine and all("127.0.0.1:%d" % port in l for l in mine), mine)
        self.assertEqual(sh(self.home, "stop").returncode, 0)
        with self.assertRaises(OSError):
            os.kill(pid, 0) if False else urllib.request.urlopen("http://127.0.0.1:%d/v1/health" % port, timeout=2)

    @unittest.skipUnless(HAVE, "resolver/engine not merged")
    def test_explicit_port_busy_refused(self):
        import socket
        s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(1)
        try:
            r = sh(self.home, "start", "--table", FIXTURE, "--keys", self.ks.path, "--no-pin-i-know", "--port", str(s.getsockname()[1]))
            self.assertEqual(r.returncode, 1)
        finally:
            s.close()


if __name__ == "__main__":
    unittest.main()
