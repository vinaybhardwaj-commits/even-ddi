"""The display caps (engine.caps): local-only lines and absorption-only pairs."""
import json
import unittest

from engine import caps
from tests.test_api_support import real_table
from tests.grading_legacy import legacy


class Caps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t = real_table()[0]
        if not t:
            raise unittest.SkipTest("no table")
        from api.lib import open_checker
        cls.checker = open_checker(t, no_pin=True)

    @classmethod
    def tearDownClass(cls):
        cls.checker.close()

    def ask(self, a, b):
        st, o, _ = self.checker.service.check(json.dumps(
            {"items": [{"text": a, "line_id": "a"}, {"text": b, "line_id": "b"}],
             "options": {"include_minor": True}}).encode())
        self.assertEqual(st, 200)
        return [x for x in o["alerts"] + o.get("information", []) if x.get("cap")], o

    def test_gel_with_an_oral_nsaid_is_minor(self):
        capped, o = self.ask("diclofenac gel", "Tab aceclofenac 100")
        self.assertEqual([x["grade"] for x in o["alerts"] if x["grade"] != "minor"], [])
        found = capped or [x for x in o["minor_withheld_pairs"] if x.get("cap")]
        self.assertEqual(found[0]["action_text"], caps.TOPICAL_TEXT)

    def test_a_gel_stays_local_whatever_its_oils(self):
        for text, ids in (("Pain Relief Gel", (449, 1665)), ("Diclofenac Spray", (449,)), ("x transdermal patch", (449,)),
                          ("x nasal spray suspension", (449,)), ("x sl cream", (449,))):
            self.assertTrue(caps.topical_line((text,), None, ids), text)
        for text, ids in (("Fentanyl Transdermal Patch", (322,)), ("x gel", (322, 449)), ("x nasal spray", (1131,)),
                          ("x oral gel", (449,)), ("x gel suspension", (449,)), ("x sl spray", (449,))):
            self.assertFalse(caps.topical_line((text,), None, ids), text)

    def test_potassium_citrate_oral_keeps_its_two_medicines(self):
        o = self.ask("Potassium Citrate And Citric Acid Oral", "spironolactone")[1]
        self.assertEqual(sorted(i["mol_id"] for i in o["resolved"][0]["ingredients"]), [903, 1255])
        self.assertIn("major", [x["grade"] for x in o["alerts"]])

    def test_oral_pair_is_not_capped(self):
        capped, o = self.ask("Tab diclofenac 50", "Tab aceclofenac 100")
        self.assertEqual(capped, [])

    @legacy
    def test_absorption_pair_is_minor_with_the_interval(self):
        capped, o = self.ask("magnesium", "thioctic acid")
        found = capped or [x for x in o["minor_withheld_pairs"] if x.get("cap")]
        self.assertTrue(found[0]["action_text"].startswith(caps.ABSORPTION_TEXT))


if __name__ == "__main__":
    unittest.main()
