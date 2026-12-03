"""API on the REAL engine package (fixture table) with the fake resolver."""
import json
import unittest

try:
    import engine
except ImportError:  # pragma: no cover
    engine = None

from api import core
from tests.test_api_support import FIXTURE, FakeResolver, LiveServer


@unittest.skipIf(engine is None, "engine package not merged")
class TestRealEngine(unittest.TestCase):
    def setUp(self):
        self.svc = core.Service(FakeResolver(), engine.load(FIXTURE), FIXTURE)
        self.srv = LiveServer(self.svc)
        self.addCleanup(self.srv.stop)

    def test_alerts_sorted_and_grades_from_table(self):
        st, o = self.srv.request("POST", "/check", {"items": [{"text": t} for t in
                                 ["paracetamol", "warfarin", "aspirin", "ibuprofen", "ciprofloxacin", "tizanidine", "sertraline", "tramadol"]]})
        self.assertEqual(st, 200)
        got = [(a["grade"], a["mol_a"], a["mol_b"]) for a in o["alerts"]]
        self.assertEqual(got[0][0], "contraindicated")
        rank = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}
        self.assertEqual(got, sorted(got, key=lambda g: (rank[g[0]], g[1], g[2])))
        by = {a["id"]: a for a in o["alerts"]}
        self.assertEqual(by["1-2"]["grade"], "major")
        self.assertIs(by["1-2"]["signed"], True)
        self.assertIs(by["5-6"]["review_v"], True)
        self.assertNotIn("6-7", by)  # insufficient never alerts

    def test_unknown_form_failsafe_note_and_dose(self):
        st, o = self.srv.request("POST", "/check", {"items": [{"text": "ciprofloxacin"}, {"text": "tizanidine", "dose": "2 mg"}]})
        self.assertTrue(o["alerts"][0]["form_note"].startswith("form unknown: alerted fail-safe"), o["alerts"][0]["form_note"])
        self.assertIs(o["alerts"][0]["form_known"], False)

    def test_health_matches_engine(self):
        st, h = self.srv.request("GET", "/health")
        self.assertEqual(h["table_id"], self.svc.engine.table_id)
        self.assertEqual(h["refuted"], self.svc.engine.refuted)

    def test_empty_items_with_real_engine(self):
        st, o = self.srv.request("POST", "/check", {"items": [{"text": "nonsense"}]})
        self.assertEqual(st, 200)
        self.assertEqual(o["alerts"], [])
        self.assertEqual(len(o["unresolved"]), 1)


if __name__ == "__main__":
    unittest.main()
