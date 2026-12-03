"""The same request through (a) the library, (b) the ddi-check command, (c) the HTTP server
gives identical bodies (timing removed). A wrong pin is refused identically by all three."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

import ddipack
from api.lib import TableRefused, open_checker
from api.serve import load_service
from ddipack.canon import content_digests
from tests.test_api_support import FIXTURE, ROOT, Keys, LiveServer

def _real():
    """DDI_TABLE_DIR (a table folder or a .ddipack), else the v1.0.4 folder in a development tree; None when absent."""
    e = os.environ.get("DDI_TABLE_PACK") or os.environ.get("DDI_TABLE_DIR")   # tests/__init__.py keeps a given .ddipack in DDI_TABLE_PACK
    for c in ([e] if e else []) + [os.path.join(ROOT, "data", "tables", "ddi-table-v1.0.4-00ec364c")]:
        if c and os.path.exists(c):
            return c
    return None


REAL = _real()
BAD_PIN = "0" * 64

REQUESTS = [
    {"items": [{"text": "warfarin"}, {"text": "aspirin"}]},
    {"items": [{"text": "paracetamol 500 mg tab"}, {"text": "Dolo 650"}]},
    {"items": [{"text": "warfarin 5 mg tab"}, {"text": "ibuprofen 400 mg tab"}, {"text": "omeprazole"}]},
    {"items": [{"text": "zzqxv"}]},
    {"items": []},
    {"items": [{"text": "clopidogrel"}, {"text": "aspirin"}], "options": {"include_minor": True}},
    {"items": [{"text": "clopidogrel"}, {"text": "aspirin"}], "options": {"min_grade": "major"}},
    {"items": [{"text": "metformin"}, {"text": "amlodipine"}, {"text": "atorvastatin"}], "client_ref": "c-1"},
    {"items": [{"text": "diclofenac gel", "form": "gel", "route": "topical"}, {"text": "warfarin"}]},
    {"items": [{"text": "aspirin", "line_id": "a"}, {"text": "aspirin", "line_id": "b"}]},
    {"items": [{"code": "N02BE01"}]},
    {"items": [{"text": "digoxin"}, {"text": "amiodarone"}], "context": {"age": 70}},
    {"items": [{"text": "ciprofloxacin"}, {"text": "theophylline"}]},
    {"items": [{"text": "simvastatin"}, {"text": "clarithromycin"}]},
    {"items": [{"text": "sildenafil"}, {"text": "isosorbide mononitrate"}]},
    {"items": [{"text": "naproxen"}, {"text": "ibuprofen"}]},
    {"items": [{"text": "ऐस्पिरिन"}, {"text": "warfarin"}]},
    {"items": [{"text": "  WARFARIN  "}, {"text": "Aspirin 75"}]},
    # request errors (4xx)
    {"items": "nope"},
    {"nope": 1},
    {"items": [{"text": "x", "bogus": 1}]},
    {"items": [{}]},
    {"items": [{"text": "a", "line_id": "d"}, {"text": "b", "line_id": "d"}]},
    {"items": [{"text": "a"}], "client_ref": "bad ref!"},
    {"items": [{"text": "a"}], "options": {"min_grade": "huge"}},
    {"items": [{"text": "a"}], "options": {"include_minor": "yes"}},
    {"items": [{"text": "a"}], "context": []},
    {"items": [{"text": 5}]},
    [],
    {"items": [{"text": "warfarin"}, {"text": "aspirin"}, {"text": "heparin"}, {"text": "tramadol"}, {"text": "sertraline"}]},
]


def strip(o):
    if isinstance(o, dict):
        return {k: strip(v) for k, v in o.items() if k not in ("timing_ms", "latency_ms")}
    if isinstance(o, list):
        return [strip(v) for v in o]
    return o


def content_sha(folder):
    s = ddipack.source(folder, verify=False)
    try:
        return content_digests(s)[0]
    finally:
        s.close()


class ThreeWays(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ddipack.build import build
        cls.tmp = tempfile.mkdtemp(prefix="ddi-3w-")
        cls.tables = {"fixture": (FIXTURE, content_sha(FIXTURE))}
        if REAL and os.path.isfile(REAL):          # a .ddipack given as DDI_TABLE_DIR: used as is
            cls.tables["real-pack"] = (REAL, content_sha(REAL))
        elif REAL:                                  # a table folder: build the pack first
            pack = os.path.join(cls.tmp, "real.ddipack")
            build(REAL, pack)
            cls.tables["real-pack"] = (pack, content_sha(REAL))

    def cli(self, table, sha, raw):
        p = subprocess.run([sys.executable, "-m", "ddi_checker", "--table", table, "--expect-content-sha256", sha, "-"],
                           input=raw, capture_output=True, cwd=ROOT, env=dict(os.environ, PYTHONPATH=ROOT), timeout=300)
        return p

    def test_identical_bodies(self):
        for name, (table, sha) in self.tables.items():
            raws = [json.dumps(r).encode() for r in REQUESTS]
            with open_checker(table, sha) as chk:
                lib = [(st, strip(b)) for st, b in (chk.check_bytes(r) for r in raws)]
                libdict = [strip(chk.check(r)) for r in REQUESTS if isinstance(r, dict)]
            self.assertEqual(libdict, [b for (s, b), r in zip(lib, REQUESTS) if isinstance(r, dict)])
            self.assertIn(200, {s for s, _ in lib})
            self.assertIn(400, {s for s, _ in lib})
            svc = load_service(table, sha)
            live = LiveServer(svc)
            try:
                http = []
                for r in raws:
                    st, body = live.request("POST", "/v1/check", r, {"Content-Type": "application/json"})
                    http.append((st, strip(body)))
            finally:
                live.stop()
            # command: the CLI takes one request per run; the first 3 of each class plus every request on the fixture
            idx = range(len(raws)) if name == "fixture" else [0, 2, 5, 8, 18, 27, 29]
            for i in idx:
                p = self.cli(table, sha, raws[i])
                self.assertEqual(p.returncode, 0 if lib[i][0] == 200 else 2, (name, i, p.stderr))
                self.assertEqual((lib[i][0], lib[i][1]), (lib[i][0], strip(json.loads(p.stdout))), (name, i))
            self.assertEqual(lib, http, name)

    def test_wrong_pin_refused_identically(self):
        table = self.tables["fixture"][0]
        with self.assertRaises(TableRefused) as lib:
            open_checker(table, BAD_PIN)
        with self.assertRaises(Exception) as srv:
            load_service(table, BAD_PIN)
        p = self.cli(table, BAD_PIN, b"{}")
        self.assertEqual(p.returncode, 3)
        self.assertEqual(p.stdout, b"")
        msg = "%s: %s" % (type(srv.exception).__name__, srv.exception)
        self.assertEqual(str(lib.exception), msg)
        self.assertEqual(p.stderr.decode().strip(), "refused: " + msg)
        # the server process refuses to start with the same message
        keys = Keys()
        self.addCleanup(keys.cleanup)
        q = subprocess.run([sys.executable, "-m", "api.serve", "--table", table, "--expect-content-sha256", BAD_PIN,
                            "--keys", keys.path, "--log", os.path.join(self.tmp, "r.log"), "--port", "0"], capture_output=True, text=True, cwd=ROOT, timeout=120,
                           env=dict(os.environ, PYTHONPATH=ROOT))
        self.assertEqual(q.returncode, 2)
        self.assertEqual(q.stderr.strip(), "refusing to start: " + msg)

    def test_no_pin_refused(self):
        with self.assertRaises(TableRefused):
            open_checker(self.tables["fixture"][0])


if __name__ == "__main__":
    unittest.main()
