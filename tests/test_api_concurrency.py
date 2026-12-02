"""Lane P3 round 2: thread safety. 8 threads x 500 POST /v1/check against one warm service; every answer
must equal the single-threaded answer for the same body (timing_ms excluded). Fixture always; real table if any."""
import http.client
import json
import threading
import unittest

from api.serve import load_service
from tests.test_api_support import FIXTURE, LiveServer, real_table

NAMES = ["warfarin", "aspirin", "ibuprofen", "paracetamol", "sertraline", "tramadol", "ciprofloxacin",
         "tizanidine", "dolo", "dabigatran", "metformin", "atorvastatin", "amlodipine", "pantoprazole",
         "ondansetron", "clopidogrel", "azithromycin", "diclofenac", "Rivaroxiban", "Ecosprin 75",
         "Tab Warfarin 5mg", "crocin", "unknownthing", "linezolid", "sumatriptan", "fluoxetine", "digoxin", "amiodarone"]
THREADS, PER = 8, 500


def bodies(n=64):
    out = []
    for i in range(n):
        its = [{"line_id": "L%d" % j, "text": NAMES[(i * 5 + j * 3 + i // 7) % len(NAMES)]} for j in range(10)]
        out.append(json.dumps({"items": its, "client_ref": "c%d" % i}))
    return out


def strip(o):
    o = dict(o)
    o.pop("timing_ms", None)
    return json.dumps(o, sort_keys=True)


def run(test, table):
    svc = load_service(table, no_pin=True)
    srv = LiveServer(svc, rate=(1e6, 1e6))
    test.addCleanup(srv.stop)
    bs = bodies()
    hdr = {"Authorization": "Bearer " + srv.keys.key}

    def one(conn, b):
        conn.request("POST", "/v1/check", body=b, headers=hdr)
        r = conn.getresponse()
        return r.status, r.read()

    c = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    base = []
    for b in bs:
        st, d = one(c, b)
        test.assertEqual(st, 200)
        base.append(strip(json.loads(d)))
    c.close()
    bad, errors = [], []

    def worker(w):
        try:
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=60)
            for k in range(PER):
                i = (w * 131 + k * 17) % len(bs)
                st, d = one(conn, bs[i])
                if st != 200 or strip(json.loads(d)) != base[i]:
                    bad.append((w, k, i, st))
            conn.close()
        except Exception as e:  # noqa
            errors.append(repr(e))

    ts = [threading.Thread(target=worker, args=(w,)) for w in range(THREADS)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    test.assertEqual(errors, [])
    test.assertEqual(bad, [], "answers differing from single-threaded run: %d of %d" % (len(bad), THREADS * PER))
    return THREADS * PER


class TestConcurrencyFixture(unittest.TestCase):
    def test_8x500_equal_single_threaded(self):
        self.assertEqual(run(self, FIXTURE), 4000)


_REAL, _WHY = real_table()


@unittest.skipIf(_REAL is None, "real-table concurrency skipped: " + _WHY)
class TestConcurrencyReal(unittest.TestCase):
    def test_8x500_equal_single_threaded(self):
        n = run(self, _REAL)
        print("concurrency: %d requests on %s, 0 differing answers" % (n, _REAL))


if __name__ == "__main__":
    unittest.main()
