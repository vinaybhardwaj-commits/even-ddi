"""The three states of a pair or drug: GRADED, UNGRADED (mechanism known, no severity), NO_DATA (no row)."""
import hashlib
import json
import os
import shutil
import tempfile
import unittest

from api.serve import load_service
from tests.test_api_support import FIXTURE, real_table
from tests.grading_legacy import legacy


def post(svc, *texts):
    body = {"items": [{"line_id": "L%d" % i, "text": t} for i, t in enumerate(texts)]}
    st, o, _ = svc.check(json.dumps(body).encode())
    assert st == 200, o
    return o


def nodata(o):
    return {n["name"]: n["reason"] for n in o["no_interaction_data"]}


class ThreeStatesFixture(unittest.TestCase):
    """The api fixture table plus one molecule (10) whose only row is ungraded."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="ddi-ungraded-")
        table = os.path.join(cls.tmp, "table")
        shutil.copytree(FIXTURE, table)
        for name, row in (("molecules.csv", "10,quercetin,name_only,,,true,true"),
                          ("pairs.csv", "2,10,aspirin,quercetin,insufficient,imputed_class,false,,,,,"
                                        "fixture ungraded mechanism,none,none,,,false,fixture:1"),
                          ("aliases.csv", "quercetin,10,preferred,")):
            with open(os.path.join(table, name), encoding="utf-8") as f:
                text = f.read().rstrip("\n")
            with open(os.path.join(table, name), "w", encoding="utf-8") as f:
                f.write(text + "\n" + row + "\n")
        mols = os.path.join(table, "molecules.csv")  # a real drug with no row, not a name-only label
        with open(mols, encoding="utf-8") as f:
            text = f.read().replace("9,dabigatran,name_only", "9,dabigatran,anchored_rxnorm")
        with open(mols, "w", encoding="utf-8") as f:
            f.write(text)
        rel_path = os.path.join(table, "RELEASE.json")  # re-hash the edited copy
        with open(rel_path, encoding="utf-8") as f:
            rel = json.load(f)
        for name in rel["sha256"]:
            with open(os.path.join(table, name), "rb") as f:
                rel["sha256"][name] = hashlib.sha256(f.read()).hexdigest()
        rel["counts"]["pairs"]["insufficient"] += 1
        with open(rel_path, "w", encoding="utf-8") as f:
            json.dump(rel, f)
        cls.svc = load_service(table, no_pin=True)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_graded(self):
        o = post(self.svc, "warfarin", "aspirin")
        self.assertEqual([a["grade"] for a in o["alerts"]], ["major"])
        self.assertEqual((o["ungraded_pairs"], o["no_interaction_data"]), ([], []))

    def test_ungraded_only_drug_is_stated_and_not_silent(self):
        o = post(self.svc, "quercetin", "aspirin")
        self.assertEqual((o["alerts"], o["information"]), ([], []))
        [u] = o["ungraded_pairs"]
        self.assertEqual((u["state"], u["severity"], u["source_grades_pair"], u["mechanism"]),
                         ("ungraded", None, False, "fixture ungraded mechanism"))
        self.assertNotIn("grade", u)
        self.assertIn("fixture ungraded mechanism", u["statement"])
        self.assertEqual(nodata(o), {"quercetin": "no graded table rows"})

    def test_ungraded_pair_of_drugs_graded_elsewhere(self):
        o = post(self.svc, "tramadol", "ciprofloxacin")
        self.assertEqual([(u["mol_a"], u["mol_b"]) for u in o["ungraded_pairs"]], [(6, 7)])
        self.assertEqual((o["alerts"], o["no_interaction_data"]), ([], []))

    def test_ungraded_row_does_not_silence_a_pair_with_no_row(self):
        o = post(self.svc, "quercetin", "warfarin")
        self.assertEqual(o["ungraded_pairs"], [])
        self.assertEqual(nodata(o), {"quercetin": "no graded table rows"})

    @legacy

    def test_no_data(self):
        o = post(self.svc, "dabigatran", "aspirin")
        self.assertEqual((o["alerts"], o["ungraded_pairs"]), ([], []))
        self.assertEqual(nodata(o), {"dabigatran": "no table rows"})


_REAL, _WHY = real_table()


@unittest.skipIf(_REAL is None, "real-table test skipped: " + _WHY)
class ThreeStatesRealTable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.svc = load_service(_REAL, no_pin=True)

    def test_teneligliptin_quercetin_is_ungraded(self):
        o = post(self.svc, "teneligliptin", "quercetin")
        if not o["suppressed_pairs"]:
            self.skipTest("this table has no teneligliptin x quercetin row")
        [u] = o["ungraded_pairs"]
        self.assertEqual({u["name_a"], u["name_b"]}, {"teneligliptin", "quercetin"})
        self.assertEqual((u["state"], u["severity"], u["source_grades_pair"]), ("ungraded", None, False))
        self.assertIn("P-gp substrate", u["mechanism"])
        self.assertEqual(o["alerts"], [])
        self.assertEqual(nodata(o), {"teneligliptin": "no graded table rows", "quercetin": "no graded table rows"})

    def test_pair_with_no_row_is_no_data(self):
        o = post(self.svc, "allantoin", "camphor")
        self.assertEqual((o["alerts"], o["ungraded_pairs"], o["suppressed_pairs"]), ([], [], []))
        self.assertEqual(nodata(o), {"allantoin": "no table rows", "camphor": "no table rows"})


if __name__ == "__main__":
    unittest.main()
