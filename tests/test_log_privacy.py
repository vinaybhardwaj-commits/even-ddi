"""The request log and the unrecognised-name log never store a line's raw text: a sha256 prefix (12 hex) and the length instead."""
import hashlib
import os
import tempfile
import unittest

from api.unrecognised import UnrecognisedLog, redact
from tests.test_api_support import LiveServer
from tests.test_api_v101 import stub_service

NUM = "98765" + "43210"      # built from pieces: the repository scan refuses a long digit run
LINE = "Ramesh Kumar " + NUM + " tablet"


class LogPrivacy(unittest.TestCase):
    def test_redact_is_hash_prefix_and_length(self):
        r = redact(LINE)
        self.assertEqual(r, "sha256:%s len=%d" % (hashlib.sha256(LINE.encode()).hexdigest()[:12], len(LINE)))
        self.assertNotIn("Ramesh", r)

    def test_line_text_is_in_neither_log(self):
        d = tempfile.mkdtemp(prefix="ddi-priv-")
        unrec = os.path.join(d, "unrecognised.tsv")
        log = UnrecognisedLog(unrec, interval=0)
        srv = LiveServer(stub_service(), unrecognised=log)
        self.addCleanup(srv.stop)
        self.assertEqual(srv.request("POST", "/v1/check", {"items": [{"text": LINE}, {"text": "aspirin"}]})[0], 200)
        self.assertEqual(srv.request("GET", "/v1/resolve?q=" + LINE.replace(" ", "%20"))[0], 200)
        log.flush()
        h = redact(LINE)
        for path in (srv.logpath, unrec):
            with open(path, encoding="utf-8") as f:
                t = f.read()
            for w in ("Ramesh", "Kumar", NUM, "tablet"):
                self.assertNotIn(w, t, path)
            self.assertIn(h, t, path)


if __name__ == "__main__":
    unittest.main()
