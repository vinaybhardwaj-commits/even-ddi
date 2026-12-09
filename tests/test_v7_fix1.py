"""V7 fix1: form is never guessed (B1), wrong DR product readings (B2/B3), food/supplement/herb constituents reach the table (B4/B5)."""
import unittest

from api import drconst


class _Svc:
    @staticmethod
    def _classify(form, route, _x):
        return {"local": (form or "").lower() in ("gel", "cream", "ointment", "lotion")}


class _Res:
    alias = {"caffeine": ((117,), "exact_alias"), "melatonin": ((478,), "exact_alias"), "iron": ((1391,), "exact_alias"), "amb": (None, "exact_alias")}
    names = {117: "caffeine"}

    @staticmethod
    def has_pairs(m):
        return m != 1391


class TestFix1(unittest.TestCase):
    def test_form_not_copied_on_bare_or_mixed(self):
        for rec in ({"full_name": False, "all_forms": ["Lotion"], "product_form": "Lotion"},
                    {"full_name": True, "all_forms": ["Gel", "Tablet"], "product_form": "Gel"},
                    {"full_name": True, "all_forms": ["Gel", ""], "product_form": "Gel"}):
            r2 = {}
            drconst._dr_form(_Svc, r2, rec)
            self.assertFalse(r2.get("form"), rec)

    def test_form_copied_when_all_local_and_full_name(self):
        r2 = {}
        drconst._dr_form(_Svc, r2, {"full_name": True, "all_forms": ["Gel", "Cream"], "product_form": "Gel"})
        self.assertEqual(r2.get("form"), "gel")

    def test_name_mismatch(self):
        tokens = frozenset({"voglibose", "diltiazem", "calcium", "gelatin"})
        rec = {"name": "Voglibose M 500mg Tablet", "constituents": [{"kind": "molecule", "target_id": "9", "name": "metformin", "raw": "metformin"}]}
        self.assertEqual(drconst.name_mismatch(rec, tokens), "voglibose")
        rec["constituents"].append({"kind": "molecule", "target_id": "10", "name": "voglibose", "raw": ""})
        self.assertIsNone(drconst.name_mismatch(rec, tokens))
        self.assertIsNone(drconst.name_mismatch({"name": "X Soft Gelatin Capsule", "constituents": []}, tokens))

    def test_table_mol(self):
        self.assertEqual(drconst._table_mol(_Res, "Melatonin"), 478)
        self.assertIsNone(drconst._table_mol(_Res, "iron"))     # no pair rows: nothing to check in the table
        self.assertIsNone(drconst._table_mol(_Res, "amb"))      # ambiguous alias
        self.assertIsNone(drconst._table_mol(_Res, "unknown thing"))

    def test_food_route(self):
        self.assertEqual(drconst._food_route("Green coffee bean extract"), ("table", "caffeine"))
        self.assertIsNone(drconst._food_route("decaf coffee"))
        self.assertEqual(drconst._food_route("grapefruit"), ("v5", "grapefruit"))
        self.assertEqual(drconst._food_route("soya beej"), ("v5", "soy"))
        self.assertIsNone(drconst._food_route("soyabean oil"))
        self.assertIsNone(drconst._food_route("whey protein"))


if __name__ == "__main__":
    unittest.main()
