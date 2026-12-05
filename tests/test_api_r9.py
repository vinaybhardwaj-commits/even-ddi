"""Resolver r10; a resolved line's unchecked parts are listed in unresolved[] with part_of_line true."""
import os
import unittest

from api.lib import open_checker
from tests.test_api_r8 import E4, tables


class R9(unittest.TestCase):
    def setUp(self):
        self.t = tables()
        if not self.t:
            self.skipTest("no named table present")

    def chk(self, d, items):
        return open_checker(d, no_pin=True).check({"items": [{"text": x} for x in items]})

    def test_tadalfil_dapoxetine_nitrate(self):
        for d in self.t:
            r = self.chk(d, ["Tadalfil+Dapoxetine", "isosorbide mononitrate"])
            self.assertTrue(r["alerts"])
            self.assertEqual([a["grade"] for a in r["alerts"]], ["major"])
            self.assertEqual([i["name"] for i in r["resolved"][0]["ingredients"]], ["dapoxetine"])
            self.assertEqual(r["unresolved"], [{"line_id": "L0", "text": "Tadalfil", "reason": "name_only_no_pairs",
                                                "part_of_line": True, "did_you_mean": []}])

    def test_domperidone_rabeprazole_ketoconazole(self):
        for d in self.t:
            r = self.chk(d, ["Domperidone + Rabeprazole", "ketoconazole"])
            self.assertIn("contraindicated", [a["grade"] for a in r["alerts"]])
            self.assertEqual(r["unresolved"], [])

    def test_abhope(self):
        for d in self.t:
            r = self.chk(d, ["ABHOPE 50 MG INJ"])
            self.assertEqual([i["name"] for i in r["resolved"][0]["ingredients"]], ["amphotericin B"])
            self.assertTrue(all(u["part_of_line"] and u["line_id"] == "L0" for u in r["unresolved"]))

    def test_whole_line_unresolved_has_no_part_flag(self):
        for d in self.t:
            r = self.chk(d, ["xyzzy"])
            self.assertEqual(len(r["unresolved"]), 1)
            self.assertNotIn("part_of_line", r["unresolved"][0])

    def test_e4_still_alert(self):
        for d in self.t:
            for a, b in E4:
                self.assertTrue(self.chk(d, [a, b])["alerts"], (a, b))


if __name__ == "__main__":
    unittest.main()
