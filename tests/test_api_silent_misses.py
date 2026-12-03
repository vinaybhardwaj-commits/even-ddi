"""The 15 silent-miss inputs of tests/fixtures/silent_misses_v104.tsv through /v1/check with their
partners, both orders, both tables. Every row must ALERT on the (missed molecule x partner) pair or be could-not-check
(unresolved[] or unchecked part with part_of_line true): never silent."""
import csv
import os
import unittest

from api.lib import open_checker
from tests.test_api_r8 import tables
from tests.test_api_support import ROOT

TSV = os.path.join(ROOT, "tests", "fixtures", "silent_misses_v104.tsv")


def rows():
    with open(TSV, encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter="\t"))


class ApiSilentMisses(unittest.TestCase):
    def setUp(self):
        self.t = tables()
        if not self.t:
            self.skipTest("no named table present")

    def test_fixture_has_the_15_inputs(self):
        self.assertEqual(len({r["input"] for r in rows()}), 15)

    def test_never_silent(self):
        for d in self.t:
            c = open_checker(d, no_pin=True)
            for r in rows():
                mm, pm = r["missed_molecule"].lower(), r["partner"].lower()
                for items in ([r["input"], r["partner"]], [r["partner"], r["input"]]):
                    with self.subTest(table=d[-8:], text=r["input"], missed=mm, partner=pm, first=items[0]):
                        out = c.check({"items": [{"text": x} for x in items]})
                        names = {}
                        for x in out["resolved"]:
                            for i in x.get("ingredients") or []:
                                names[i["mol_id"]] = (i.get("name") or "").lower()
                        hit = any(names.get(a["mol_a"]) == mm and names.get(a["mol_b"]) == pm
                                  or names.get(a["mol_b"]) == mm and names.get(a["mol_a"]) == pm
                                  for a in out["alerts"])
                        cnc = any(u["line_id"] == out["resolved"][items.index(r["input"])]["line_id"]
                                  for u in out["unresolved"])
                        self.assertTrue(hit or cnc, ("SILENT", r["input"], mm, pm, items[0]))
