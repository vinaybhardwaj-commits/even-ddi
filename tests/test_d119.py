"""A line that cannot be read, products of one name with different ingredients, and a locked pair with no row.
The request tests need the released table (DDI_TABLE_DIR set to the .ddipack or folder)."""
import os
import unittest

from canary.__main__ import torsades_floor


class _Table:
    def __init__(self, pairs):
        self.pairs = pairs

    def _table(self, name, full):
        if name == "molecules":
            return ["mol_id", "preferred_name", "class_tags"], [("1", "a", "qt_known"), ("2", "b", "qt_known"),
                                                                ("3", "c", "qt_known")]
        return ["mol_a", "mol_b", "grade", "qt_category_a", "qt_category_b", "name_a", "name_b"], self.pairs


def _row(a, b, grade="major"):
    return (a, b, grade, "", "", "m" + a, "m" + b)


class LockedPairs(unittest.TestCase):
    def test_a_missing_pair_fails_as_a_low_one_does(self):
        full = [_row("1", "2"), _row("1", "3"), _row("2", "3")]
        self.assertEqual(torsades_floor(_Table(full)), [])
        [missing] = torsades_floor(_Table(full[:2]))
        self.assertIn("1 locked pairs have no row: b+c", missing)
        [low] = torsades_floor(_Table(full[:2] + [_row("2", "3", "moderate")]))
        self.assertIn("below major", low)


class Requests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        table = os.environ.get("DDI_TABLE_DIR")
        if not table or not os.path.exists(table):
            raise unittest.SkipTest("needs the released table: set DDI_TABLE_DIR to the .ddipack file")
        from api.lib import open_checker
        cls.checker = open_checker(table, no_pin=True)
        if "rozavel f" not in cls.checker.service.resolver._bf_index():
            raise unittest.SkipTest("not a table with these names")

    @classmethod
    def tearDownClass(cls):
        cls.checker.close()

    def post(self, *lines):
        status, out = self.checker.check_status(
            {"items": [{"line_id": "L%d" % i, "text": t} for i, t in enumerate(lines)]})
        self.assertEqual(status, 200, out)
        return out

    def pairs(self, out):
        return {frozenset((a["name_a"], a["name_b"])): a["grade"] for a in out["alerts"]}

    def test_generic_and_misspelt_brand_lines_are_read_beside_the_other_alerts(self):
        out = self.post("Rosuvastatin Rozavell F Tab", "amoxicillin auugmentin duo tab", "Tab Warfarin 5mg",
                        "Tab Fluconazole 150mg")
        self.assertEqual(self.pairs(out)[frozenset(("warfarin", "fluconazole"))], "major")
        first, second = out["resolved"][:2]
        self.assertEqual(first["spelling_assumed"][0]["read_as"], "rozavel f")
        self.assertEqual(second["spelling_assumed"][0]["read_as"], "augmentin duo")

    def test_a_line_whose_read_fails_is_unresolved_and_drops_nothing(self):
        resolver = self.checker.service.resolver
        real = resolver._brand_form

        def broken(text, r, code=None):
            if "broken" in text:
                raise TypeError("planted")
            return real(text, r, code)

        resolver._brand_form = broken
        try:
            with self.assertLogs("ddi.resolver", "ERROR"):
                out = self.post("broken line", "Tab Warfarin 5mg", "Tab Fluconazole 150mg")
        finally:
            del resolver._brand_form
        self.assertEqual([(u["line_id"], u["reason"]) for u in out["unresolved"]], [("L0", "read_error")])
        self.assertIn(frozenset(("warfarin", "fluconazole")), self.pairs(out))

    def test_products_of_one_name_with_different_ingredients_are_not_picked_by_nearest_strength(self):
        out = self.post("Syrup acemiz plus 3.15 mg")
        [line] = out["resolved"]
        self.assertEqual((line["status"], line["unresolved_reason"], line["ingredients"]),
                         ("unresolved", "ambiguous_product", []))
        self.assertGreater(len(line["candidate_sets"]), 1)

    def test_ruled_pairs(self):
        out = self.post("Tab Vardenafil 10mg", "Tab Isosorbide mononitrate 20mg", "Tab Isosorbide dinitrate 10mg",
                        "Tab Nitroglycerin 2.6mg")
        for nitrate in ("isosorbide", "isosorbide dinitrate", "nitroglycerin"):
            self.assertEqual(self.pairs(out)[frozenset(("vardenafil", nitrate))], "contraindicated")
        out = self.post("Tab Spironolactone 25mg", "Tab Potassium sulfate", "Syrup Potassium aspartate")
        for salt in ("potassium sulfate", "potassium aspartate"):
            self.assertEqual(self.pairs(out)[frozenset(("spironolactone", salt))], "major")
        out = self.post("Tab Roxid 150", "Tab Domstal 10")
        self.assertEqual(self.pairs(out)[frozenset(("roxithromycin", "domperidone"))], "major")


if __name__ == "__main__":
    unittest.main()
