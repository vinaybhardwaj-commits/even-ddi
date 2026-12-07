"""V5.0.1 build5d: the name part of a bare-strength methotrexate line is ONLY a known methotrexate name; route and form
fields reach the high-dose check. Function tests need nothing; the table test needs DDI_TABLE_DIR; the API tests need
DDI_TABLE_DIR, DDI_V5_PACK and DDI_V5_CONTENT_SHA256."""
import collections
import csv
import os
import re
import unittest

from engine import core

PACK = os.environ.get("DDI_V5_PACK")
PIN = os.environ.get("DDI_V5_CONTENT_SHA256")
TABLE = os.environ.get("DDI_TABLE_DIR")

ALERT = ["Methotrexate two tab 10", "Folitrax two tab 10", "Methotrexate tab one one one 5", "Tab Methotrexate qhs 7.5",
         "Methotrexate tab eod 10", "Methotrexate dly tab 10", "Methotrexate chemo tab 10", "Methotrexate high tab 10",
         "Methotrexate tab sixhourly 10", "Brandx 10", "Brandx Methotrexate 10", "Methotrexate Brandx 10",
         "Methotrexate Folitrax 10", "Methotrexate 10 tab daily", "Methotrexate 7.5 xyz",
         "Rheumatrex 10", "Methotrexate sodium 10", "Folitrax 10 1x10", "Folitrax 10 10's", "Folitrax 10 5s",
         "Methotrexate 10 chemo", "Methotrexate 10 high", "Methotrexate three 10", "Folitrax ten 10", "10 Methotrexate 5"]
SILENT = ["Folitrax 7.5 Tab tablet", "Folitrax 7.5 Tab", "Folitrax 12.5", "Imutrex 10", "Mexate 7.5", "Tab Methotrexate 10", "Mexate 10 tablets",
          "Tab. Folitrax 15", "Methotrexate tabs 10", "Folitrax tablets 10", "Tablets Methotrexate 10", "RA Mex 10 tab",
          "Metho ML 10", "Methotrexate 10 mg", "METHOTREXATE 10 MG TAB", "10 mg Methotrexate", "Mtx 5",
          "Methotrexate 10 mg weekly", "Methotrexate 10 mg once a week", "Folitrax 15 once weekly",
          "Imutrex 7.5 per week", "Methotrexate 15 mg every Sunday"]


class NameIsKnownNameOnly(unittest.TestCase):
    def test_other_words_mean_not_low_dose(self):
        for t in ALERT:
            self.assertFalse(core.methotrexate_low_dose(t), t)

    def test_known_name_lines_are_low_dose(self):
        for t in SILENT:
            self.assertTrue(core.methotrexate_low_dose(t), t)

    def test_form_words_allowed(self):
        for f in ("tab", "tabs", "tablet", "tablets", "Tab."):
            self.assertTrue(core.methotrexate_low_dose("Mexate 10 " + f), f)
            self.assertTrue(core.methotrexate_low_dose(f + " Mexate 10"), f)
        self.assertTrue(core.methotrexate_low_dose("Folitrax 7.5 Tab tablet"))  # the line plus the matched form, as the V5 layer joins them

    def test_dose_field(self):
        self.assertTrue(core.methotrexate_low_dose("Imutrex 10", "1 tab"))
        self.assertFalse(core.methotrexate_low_dose("Imutrex 10", "two"))
        self.assertFalse(core.methotrexate_low_dose("Imutrex 10", "qhs"))

    def test_weekly_path_unchanged(self):
        self.assertTrue(core.methotrexate_low_dose("Brandx 10 mg weekly"))
        self.assertFalse(core.methotrexate_low_dose("Methotrexate 10 mg weekly daily"))
        self.assertFalse(core.methotrexate_low_dose("Methotrexate 40 mg weekly"))


class RouteAndForm(unittest.TestCase):
    """R1: the line's route and form fields (the words after the first) go through the high-dose and unit checks."""

    def test_route_iv_keeps_the_alert(self):
        for r in ("iv", "IV", "intravenous", "intrathecal", "infusion", "g/m2"):
            self.assertFalse(core.methotrexate_low_dose("Methotrexate 10", None, r), r)
            self.assertFalse(core.methotrexate_low_dose("Methotrexate 15 mg", None, r), r)
            self.assertFalse(core.line_excluded([("lowdose", 496)], set(), ["Methotrexate 10", None, r]), r)

    def test_weekly_line_with_route_iv_alerts(self):  # an iv or intrathecal route keeps the alert, weekly too
        for r in ("iv", "IV", "intravenous", "intrathecal", "IV bolus", "iv infusion"):
            self.assertFalse(core.methotrexate_low_dose("Methotrexate 10 mg weekly", None, r), r)

    def test_oral_and_weekly_stay_silent(self):
        for r in ("oral", "Oral", "tablet", ""):
            self.assertTrue(core.methotrexate_low_dose("Methotrexate 10", None, r), r)
            self.assertTrue(core.methotrexate_low_dose("Methotrexate 10 mg weekly", None, r), r)
        self.assertTrue(core.line_excluded([("lowdose", 496)], set(), ["Methotrexate 10", "tablet", "oral"]))
        self.assertTrue(core.line_excluded([("lowdose", 496)], set(), ["Methotrexate 15 mg weekly", None, "oral"]))

    def test_form_injection_still_alerts(self):
        for f in ("injection", "infusion"):
            self.assertFalse(core.line_excluded([("lowdose", 496)], set(), ["Methotrexate 10", f, "oral"]), f)


@unittest.skipUnless(TABLE, "needs DDI_TABLE_DIR")
class NamesMatchTable(unittest.TestCase):
    def test_names_are_the_generic_and_the_table_brands_of_methotrexate_alone(self):
        d = TABLE
        brands = {r["product_id"]: r["brand_name"] for r in csv.DictReader(open(os.path.join(d, "brands.csv"), encoding="utf-8"))}
        ing = collections.defaultdict(set)
        for r in csv.DictReader(open(os.path.join(d, "brand_ingredients.csv"), encoding="utf-8")):
            ing[r["product_id"]].add(r["mol_id"])
        names = {"methotrexate"}
        for p, m in ing.items():
            if m == {"496"}:
                n = re.sub(r"\s+\d.*$", "", brands[p].lower())
                names.add(re.sub(r"\s+(?:tablet|injection|gel)$", "", n).strip())
        self.assertEqual(set(core._MTX_NAMES), names)


@unittest.skipUnless(PACK and PIN and TABLE, "needs DDI_TABLE_DIR, DDI_V5_PACK and DDI_V5_CONTENT_SHA256")
class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from api.lib import open_checker
        cls.c = open_checker(TABLE, no_pin=True, v5_path=PACK, v5_expect_content_sha256=PIN)

    @classmethod
    def tearDownClass(cls):
        cls.c.close()

    def fires(self, t, d=None, route=None, form=None):
        it = {"text": t}
        for k, v in (("dose", d), ("route", route), ("form", form)):
            if v is not None:
                it[k] = v
        st, b = self.c.check_status({"items": [it, {"text": "Folic acid 5 mg tablet"}], "options": {"v5": True}})
        self.assertEqual(st, 200, b)
        for lst in (b["alerts"], b["v5"]["alerts"], b["v5"]["table_alerts"]):
            for a in lst:
                n = " ".join(str(a.get(k) or "") for k in ("name_a", "name_b", "substance")).lower()
                if "methotrexate" in n and "folic" in n:
                    return True
        return False

    def test_route_iv_lines_alert(self):  # ref5c M7-FX1/FX2/FX4/FX7
        self.assertTrue(self.fires("Methotrexate 10", route="iv"))
        self.assertTrue(self.fires("Methotrexate 10", route="intravenous"))
        self.assertTrue(self.fires("Methotrexate 10", route="intrathecal"))
        self.assertTrue(self.fires("Methotrexate 15 mg", route="IV"))

    def test_route_oral_and_bare_lines_silent(self):
        self.assertFalse(self.fires("Methotrexate 10", route="oral"))
        self.assertFalse(self.fires("Methotrexate 10 mg weekly", route="oral"))
        for t in ("Folitrax 7.5 Tab", "Folitrax 12.5", "Imutrex 10", "Mexate 7.5", "Tab Methotrexate 10",
                  "Mexate 10 tablets", "Tab. Folitrax 15"):
            self.assertFalse(self.fires(t), t)

    def test_word_lines_alert(self):
        for t in ("Methotrexate two tab 10", "Tab Methotrexate qhs 7.5", "Methotrexate high tab 10",
                  "Methotrexate tab sixhourly 10", "Methotrexate chemo tab 10"):
            self.assertTrue(self.fires(t), t)
