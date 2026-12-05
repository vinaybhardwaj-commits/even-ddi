"""The canary golden set, in the suite. Needs the released table (DDI_TABLE_DIR set to the .ddipack or folder)."""
import os
import unittest

from canary.__main__ import LOCKED, cases, floor_of, judge, run

SSRIS = ("citalopram", "dapoxetine", "escitalopram", "fluoxetine", "fluvoxamine", "paroxetine", "sertraline")


class Golden(unittest.TestCase):
    def test_shape(self):
        got = cases()
        self.assertGreaterEqual(len(got), 80)
        self.assertEqual(len({c["id"] for c in got}), len(got))
        locked = [c for c in got if c["group"] == "locked"]
        for key, floor in LOCKED.items():  # each locked pair is there, and asserts its floor
            mine = [c for c in locked if c["id"].startswith("locked-" + key)]
            self.assertTrue(mine, key)
            for c in mine:
                self.assertEqual(floor_of(c["id"]), floor)
                self.assertTrue(c["expect"]["at_least"], c["id"])
        for drug in SSRIS:
            self.assertTrue(any(c["id"].startswith("locked-linezolid-every-%s-" % drug) for c in locked), drug)
        self.assertTrue({"locked", "egfr", "needs", "check_sentence", "brands", "safe", "spelling", "unreadable"}
                        <= {c["group"] for c in got})

    def test_a_lower_grade_fails_a_locked_case(self):
        for key, floor in LOCKED.items():
            case = next(c for c in cases() if c["id"].startswith("locked-" + key))
            pair = case["expect"]["at_least"][0]["pair"]
            lower = {"contraindicated": "major", "major": "moderate"}[floor]
            out = {"alerts": [{"name_a": pair[0], "name_b": pair[1], "grade": lower}],
                   "unresolved": [{"line_id": x} for x in case["expect"]["unresolved"]]}
            self.assertTrue(judge(case, 200, out), key)
            out["alerts"][0]["grade"] = floor
            self.assertEqual(judge(case, 200, out), [], key)
            edited = dict(case, expect=dict(case["expect"], at_least=[{"pair": pair, "grade": lower}]))
            self.assertTrue(judge(edited, 200, out), key)


class AgainstTheTable(unittest.TestCase):
    def test_every_case_passes(self):
        table = os.environ.get("DDI_TABLE_DIR")
        if not table or not os.path.exists(table):
            raise unittest.SkipTest("needs the released table: set DDI_TABLE_DIR to the .ddipack file")
        from api.lib import open_checker
        with open_checker(table, no_pin=True) as checker:
            rows, _ = run(checker)
        self.assertEqual([(i, bad) for i, _, bad in rows if bad], [])


if __name__ == "__main__":
    unittest.main()
