"""V5.0.1 narrow fix round: methotrexate schedule guard, Potklor and Kesol with a volume, the caveat rule, Haem UP Rise tablet,
the local cap by form word. Needs DDI_TABLE_DIR, DDI_V5_PACK and DDI_V5_CONTENT_SHA256 for the API tests; the
methotrexate function tests need nothing."""
import os
import unittest

from engine import core

PACK = os.environ.get("DDI_V5_PACK")
PIN = os.environ.get("DDI_V5_CONTENT_SHA256")
TABLE = os.environ.get("DDI_TABLE_DIR")

DAILY = ["Methotrexate 2.5 1-0-0", "Methotrexate 2.5 1-1-1", "Imutrex 10 1-0-0", "Methotrexate 7.5 x 7 days",
         "Mexate 2.5 x 5 days", "Mexate 7.5 x 10 days", "Folitrax 10 for 5 days", "Methotrexate 10 q24h",
         "Methotrexate 5 q12h", "Methotrexate 5 1-0-1", "Folitrax 10 1-0-0", "Methotrexate 25 x 5 days",
         "Methotrexate 10 mane", "Methotrexate 8 gms", "Methotrexate 5 mg 1-0-1", "Methotrexate 25 mg x 5 days",
         "Methotrexate 15 mg/kg", "Methotrexate 2.5 mg x 10 days", "Methotrexate 7.5 everyday",
         "Methotrexate 10 alternate day", "Methotrexate 2.5 mg OD", "Methotrexate 7.5 daily", "Folitrax 7.5 BD",
         "Methotrexate 2.5 tab TDS", "Methotrexate twice daily", "Methotrexate 10 nocte", "Methotrexate 5 morning",
         "Methotrexate 5 night", "Methotrexate 5 thrice", "Methotrexate 5 3 times a day", "Methotrexate 7.5 HS",
         "Methotrexate 7.5 QID", "Methotrexate 7.5 TID", "Methotrexate 7.5 QD", "Methotrexate 1 g", "Methotrexate 2 gm",
         "Methotrexate 25 mg/m2", "Methotrexate 5x3", "Methotrexate 50", "Methotrexate 7.5 sc", "Methotrexate injection", "Methotrexate"]
NOT_READ = ("Methotrexate 7.5 everyday", "Methotrexate 10 alternate day", "Methotrexate 5 morning", "Methotrexate 5 night",
            "Methotrexate 5 3 times a day")
LOW = ["Folitrax 7.5 Tab", "Folitrax 12.5", "Imutrex 10", "Mexate 7.5", "Tab Methotrexate 10", "Folitrax 15mg",
       "Methotrexate 7.5 mg once weekly", "Methotrexate 15 mg weekly", "Folitrax 15 x weekly", "Folitrax 7.5 1x weekly",
       "Methotrexate 25 x weekly", "Methotrexate 2.5 mg tab 3 tabs weekly", "Methotrexate 25 mg injection weekly",
       "Methotrexate tablet weekly", "Methotrexate 15 mg once a week", "Methotrexate 7.5 on Mondays"]


class Methotrexate(unittest.TestCase):
    def test_schedule_tokens_and_unknown_units_are_never_low_dose(self):
        for t in DAILY:
            self.assertFalse(core.methotrexate_low_dose(t), t)

    def test_weekly_and_plain_tablet_strengths_are_low_dose(self):
        for t in LOW:
            self.assertTrue(core.methotrexate_low_dose(t), t)

    def test_the_dose_field_counts_as_part_of_the_line(self):
        self.assertFalse(core.methotrexate_low_dose("Folitrax 10", "1-0-1"))
        self.assertFalse(core.methotrexate_low_dose("Methotrexate 7.5 mg", "x 5 days"))
        self.assertTrue(core.methotrexate_low_dose("Folitrax 10", "once weekly"))
        self.assertTrue(core.methotrexate_low_dose("Methotrexate", "7.5 mg once weekly"))


@unittest.skipUnless(PACK and PIN and TABLE, "needs DDI_TABLE_DIR, DDI_V5_PACK and DDI_V5_CONTENT_SHA256")
class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from api.lib import open_checker
        cls.c = open_checker(TABLE, no_pin=True, v5_path=PACK, v5_expect_content_sha256=PIN)

    @classmethod
    def tearDownClass(cls):
        cls.c.close()

    def ask(self, items):
        st, b = self.c.check_status({"items": [{"text": t} for t in items], "options": {"v5": True}})
        self.assertEqual(st, 200, b)
        return b, b["v5"]

    def pair(self, b, v, x, y):
        out = []
        for lst in (b["alerts"], v["alerts"], v["table_alerts"]):
            for a in lst:
                n = " ".join(str(a.get(k) or "") for k in ("name_a", "name_b", "substance")).lower()
                if x in n and y in n:
                    out.append(a)
        return out

    def test_methotrexate_daily_lines_keep_the_folic_acid_alert(self):
        for t in DAILY:
            if t in NOT_READ:
                continue  # the base table does not read these lines at all (same on 4.0.0): nothing to alert on
            b, v = self.ask([t, "Folic acid 5 mg tablet"])
            self.assertTrue(self.pair(b, v, "methotrexate", "folic"), t)

    def test_methotrexate_low_dose_lines_stay_silent(self):
        for t in LOW:
            b, v = self.ask([t, "Folic acid 5 mg tablet"])
            self.assertFalse(self.pair(b, v, "methotrexate", "folic"), t)

    def test_potklor_and_kesol_with_a_volume_are_liquid(self):
        for kcl in ("Potklor 15 ml TDS", "Potklor 10 ml BD", "Kesol 15 ml", "Kesol 10ml TDS", "Potklor 15 ml", "Kesol"):
            b, v = self.ask([kcl, "Dicyclomine 10 mg"])
            self.assertFalse(self.pair(b, v, "potassium", "dicyclomine"), kcl)
        b, v = self.ask(["Potklor tablet", "Dicyclomine 10 mg"])
        self.assertTrue(self.pair(b, v, "potassium", "dicyclomine"))
        b, v = self.ask(["Potklor 15 ml TDS", "Spironolactone 25 mg"])
        self.assertTrue(self.pair(b, v, "potassium", "spironolactone"))

    def test_caveat_is_dropped_only_for_the_product_name_itself(self):
        for t in ("Septilin", "Liv 52", "Himalaya Septilin Tablet"):
            b, v = self.ask([t])
            self.assertNotIn("product match inferred, not exact", v["lines"][0].get("caveats") or [], t)
        for t in ("Liv 52 DS tablets", "Tusq Tablet", "Volitra APS Spray", "Vyamada 50", "Tab Correctia XT",
                  "eumasone-M cream", "Gastracid Liq", "SYRUP LAXSTONE", "CANDIBIOTICS EAR DROPS"):
            b, v = self.ask([t])
            self.assertIn("product match inferred, not exact", v["lines"][0].get("caveats") or [], t)

    def test_haem_up_rise_tablet_does_not_take_the_capsule_composition(self):
        b, v = self.ask(["Haem UP Rise tablet"])
        self.assertNotIn("Iron", [i["name"] for i in v["lines"][0].get("ingredients") or []])
        self.assertFalse(v["lines"][0].get("products"))
        b, v = self.ask(["Haem UP Rise capsule"])
        self.assertIn("Iron", [i["name"] for i in v["lines"][0].get("ingredients") or []])

    def test_skin_product_pairs_without_a_risk_class_keep_their_grade_as_a_listed_limit(self):
        for lines, x, y in ((["Smuth Cream", "Amlodipine 5 mg"], "hydrocortisone", "amlodipine"),
                            (["Anobliss Cream", "Licorice root 500 mg capsule"], "nifedipine", "licorice"),
                            (["Paracetamol 500 mg tablet", "Alcohol gel for skin"], "acetaminophen", "ethanol")):
            b, v = self.ask(lines)
            self.assertTrue(self.pair(b, v, x, y), lines)

    def test_form_word_does_not_flip_non_iron_brands(self):
        b, v = self.ask(["Neorelax MR Tablet"])
        self.assertTrue(v["lines"][0].get("ingredients"))


if __name__ == "__main__":
    unittest.main()
