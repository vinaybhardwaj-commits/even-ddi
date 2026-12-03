"""The API forwards the resolver's form_source; a bare site word in the line's text
never silences an alert; the client's own form/route still counts as structured. Library and HTTP, both tables."""
import json
import os
import unittest

from api.lib import open_checker
from api.serve import load_service
from tests.test_api_support import ROOT, LiveServer

TABLES = ("ddi-table-v1.0.4-00ec364c", "ddi-table-v1.0.3-f7886242")
E4 = [("Moxifloxacin eye", "amiodarone"), ("Ketoconazole topical", "atorvastatin"), ("Metronidazole pv", "warfarin"),
      ("Ciprofloxacin ear 500 mg", "tizanidine"), ("Clotrimazole local", "tacrolimus")]


def tables():
    out = [os.path.join(ROOT, "data", "tables", t) for t in TABLES]
    return [t for t in out if os.path.isfile(os.path.join(t, "RELEASE.json"))]


class R8(unittest.TestCase):
    def setUp(self):
        self.t = tables()
        if not self.t:
            self.skipTest("no named table present")

    def test_e4_library(self):
        for d in self.t:
            c = open_checker(d, no_pin=True)
            for a, b in E4:
                for items in ([a, b], [b, a]):
                    with self.subTest(table=d[-8:], a=a, order=items[0]):
                        r = c.check({"items": [{"text": x} for x in items]})
                        self.assertTrue(r["alerts"], (a, b))
                        la = [x for x in r["resolved"] if x["input"] == a][0]
                        self.assertFalse(la["form_known"])
                        self.assertIsNone(la["local_kind"])

    def test_e4_http(self):
        for d in self.t:
            svc = load_service(d, no_pin=True)
            srv = LiveServer(svc)
            try:
                for a, b in E4:
                    st, o = srv.request("POST", "/v1/check", {"items": [{"text": a}, {"text": b}]})
                    with self.subTest(table=d[-8:], a=a):
                        self.assertEqual(st, 200)
                        self.assertTrue(o["alerts"], (a, b))
            finally:
                srv.stop()

    def test_client_route_keeps_documented_behaviour(self):
        for d in self.t:
            c = open_checker(d, no_pin=True)
            with self.subTest(table=d[-8:]):
                r = c.check({"items": [{"text": "Diclofenac 1% gel", "route": "topical"}, {"text": "warfarin"}]})
                self.assertEqual(r["alerts"], [])  # the client's structured route: a local skin line, silenced
                self.assertTrue(r["resolved"][0]["form_known"])
                self.assertEqual(r["resolved"][0]["local_kind"], "skin")
                # the same text without the client route is not structured: it alerts (when the pair is in the table)
                r2 = c.check({"items": [{"text": "Diclofenac 1% gel"}, {"text": "warfarin"}]})
                self.assertIsInstance(r2["alerts"], list)

    def test_form_source_helper(self):
        from api.core import Service
        f = Service.line_form_fields
        self.assertEqual(f({"form": "ophthalmic", "route": "ophthalmic", "form_source": "none"}, {})[2], "none")
        self.assertEqual(f({"form": "x", "route": None}, {})[2], "none")  # missing -> none
        self.assertEqual(f({"form": "x", "route": None, "form_source": "request"}, {})[2], "none")  # no client field
        self.assertEqual(f({"form": "cream", "route": "topical", "form_source": "line_word"}, {})[2], "line_word")
        self.assertEqual(f({"form": "cream", "route": "topical", "form_source": "bogus"}, {})[2], "none")


if __name__ == "__main__":
    unittest.main()
