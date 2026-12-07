"""V5.0.1 build5c: methotrexate low-dose read as an ALLOW list. The function tests need nothing; the API tests
need DDI_TABLE_DIR, DDI_V5_PACK and DDI_V5_CONTENT_SHA256."""
import os
import unittest

from engine import core

PACK = os.environ.get("DDI_V5_PACK")
PIN = os.environ.get("DDI_V5_CONTENT_SHA256")
TABLE = os.environ.get("DDI_TABLE_DIR")

# every must-alert line of the two reviewer probe sets (ref5b_mtx, ref5b_mtx2) as (line, dose field)
MUST_ALERT = [('Methotrexate 7.5 1-0-1', None), ('Folitrax 10 0-0-1', None), ('Imutrex 7.5 1 - 0 - 1', None), ('Methotrexate 10 q8h', None), ('Methotrexate 10 q 8 hrs', None), ('Methotrexate 10 every 8 hours', None), ('Methotrexate 10 8 hourly', None), ('Folitrax 7.5 x 3 days', None), ('Mexate 5 x5 days', None), ('Methotrexate 2.5 5x3', None), ('Folitrax 10 for 7 days', None), ('Methotrexate 7.5 for one week', None), ('Methotrexate 7.5 OD', None), ('Folitrax 7.5 bd', None), ('Imutrex 10 TDS', None), ('Methotrexate 5 QID', None), ('Methotrexate 7.5 HS', None), ('Folitrax 10 mane', None), ('Methotrexate 10 nocte', None), ('Mexate 7.5 daily', None), ('Methotrexate 7.5 everyday', None), ('Folitrax 10 alternate day', None), ('Methotrexate 7.5 b.d.', None), ('Methotrexate 7.5 o.d.', None), ('Methotrexate 7.5 BDS', None), ('Methotrexate 7.5 1OD', None), ('Methotrexate 7.5 mg daily for a week', None), ('Methotrexate 7.5 mg x 7 days a week', None), ('Methotrexate 7.5 at bedtime', None), ('Methotrexate 7.5 every evening', None), ('Methotrexate 2.5 mg TID', None), ('Methotrexate 2.5 mg 1-0-1', None), ('Methotrexate 2.5 mg q12h', None), ('Methotrexate 1 gms', None), ('Methotrexate 2 gm', None), ('Methotrexate 12 mg/m2', None), ('Methotrexate 0.4 mg/kg', None), ('Methotrexate 15 mg per m2', None), ('Methotrexate 25 mg/sqm', None), ('Methotrexate 15 mg/m²', None), ('Methotrexate 7.5 1-0-1 x 5 days', None), ('Methotrexate 7.5 OD x 7 days', None), ('Folitrax 7.5 once daily', None), ('Methotrexate 10 1 tab twice a day', None), ('Methotrexate 7.5', '1-0-1'), ('Folitrax 10', 'daily'), ('Methotrexate 2.5 mg', 'x 7 days'), ('Imutrex 10', 'BD'), ('Folitrax 7.5', 'q12h'), ('Methotrexate 10', '1 tab OD for 5 days'), ('Methotrexate 7.5 1BD', None), ('Methotrexate 7.5 1TDS', None), ('Methotrexate 7.5 bedtime', None), ('Methotrexate 7.5 after dinner', None), ('Methotrexate 10 q6hrs', None), ('Methotrexate 10 12 hourly', None), ('Methotrexate 7.5 t.d.s.', None), ('Methotrexate 7.5 h.s.', None), ('Methotrexate 7.5 three times', None), ('Folitrax 10 OAD', None), ('Methotrexate 7.5 x one week', None), ('Tab Methotrexate 7.5 b.d.', None), ('Tab Methotrexate 10 every 8 hours', None), ('Tab Methotrexate 10 q 8 hrs', None), ('Tab Folitrax 10 BDS', None), ('Tab Methotrexate 7.5 1OD', None), ('Folitrax 7.5 1OD', None), ('Imutrex 10 1BD', None), ('Mexate 7.5 at bedtime', None), ('Folitrax 10 every evening', None), ('Tab Methotrexate 7.5 o.d.', None), ('Methotrexate 7.5 tab o.d.', None), ('Methotrexate 7.5 tab every 8 hours', None), ('Methotrexate 7.5 tab 12 hourly', None), ('Methotrexate 10 tab daily for a week', None), ('Folitrax 7.5 1TDS', None), ('Methotrexate 7.5 tab h.s.', None)]
# lines of the set that the base table does not read at all (no methotrexate line, so no pair to alert on; the same on
# build4 and build5b): the function says not low dose, the API cannot alert
UNREAD = ['Methotrexate 10 q 8 hrs', 'Methotrexate 10 every 8 hours', 'Methotrexate 10 8 hourly', 'Methotrexate 7.5 for one week', 'Methotrexate 7.5 everyday', 'Folitrax 10 alternate day', 'Methotrexate 7.5 b.d.', 'Methotrexate 7.5 o.d.', 'Methotrexate 7.5 BDS', 'Methotrexate 7.5 mg daily for a week', 'Methotrexate 7.5 mg x 7 days a week', 'Methotrexate 7.5 every evening', 'Methotrexate 15 mg per m2', 'Methotrexate 25 mg/sqm', 'Methotrexate 10 12 hourly', 'Methotrexate 7.5 t.d.s.', 'Methotrexate 7.5 h.s.', 'Methotrexate 7.5 three times', 'Folitrax 10 OAD', 'Methotrexate 7.5 x one week', 'Imutrex 10 1BD', 'Folitrax 10 every evening']
# the weekly and bare-strength lines of the same sets: no alert
SILENT = [('Methotrexate 7.5 weekly', None), ('Folitrax 10 once a week', None), ('Methotrexate 15 mg every Sunday', None), ('Imutrex 7.5 per week', None), ('Methotrexate 2.5 mg 3 tab once a week', None), ('Folitrax 15 every Monday', None), ('Methotrexate 10 mg /week', None), ('Methotrexate 7.5 1-0-0 weekly', None), ('Mexate 10 once weekly', None), ('Methotrexate 2.5 mg 1-0-1 every Sunday', None), ('Folitrax 7.5 weekly on Sunday', None), ('Folitrax 7.5 Tab', None), ('Folitrax 12.5', None), ('Imutrex 10', None), ('Mexate 7.5', None), ('Tab Methotrexate 10', None), ('Folitrax 10', 'once a week'), ('Methotrexate 7.5 mg', 'weekly')]
# 40 more of our own, both ways
OWN_ALERT = ["Methotrexate 5 mg bedtime", "Mexate 10 tab after meals", "Folitrax 7.5 tab 1 OD", "Methotrexate 7.5 mg q.i.d.",
             "Imutrex 10 b.i.d.", "Methotrexate 2.5 mg 4 hourly", "Methotrexate 7.5 every other day",
             "Methotrexate 5 with breakfast", "Folitrax 7.5 mg at night", "Methotrexate 10 mg for 3 months",
             "Methotrexate 7.5 weekly for 12 weeks", "Methotrexate 7.5 mg once weekly daily", "Methotrexate 7.5 stat",
             "Methotrexate 12.5 x 3 weeks", "Methotrexate 7.5 IP", "Methotrexate-7.5", "Methotrexate 40 weekly",
             "Methotrexate 7.5 mg 2 tabs", "Methotrexate 5 1 tab daily", "Methotrexate 7.5 3 tab", "Methotrexate 30",
             "Methotrexate 1.5", "Folitrax 7.5 mg twice weekly", "Folitrax 10 weekly x 5 days", "Methotrexate 7.5 tabs sos",
             "Methotrexate 7.5 1x10", "Methotrexate 2.5 mg 3 times a week", "Mexate 5 OAD",
             "Methotrexate 7.5 in the evening", "Methotrexate 10 2 tab", "Imutrex 7.5 mg after lunch"]
OWN_SILENT = ["Methotrexate 2.5 mg tab", "Methotrexate 25 mg Tab", "Mexate 5 Tabs", "Mexate 2.5mg", "Folitrax 15",
              "METHOTREXATE 10 MG TAB", "Imutrex 7.5 mg", "Biotrexate 10", "Oncotrex 2.5",
              "Methotrexate 10 mg once weekly on Sunday", "Folitrax 15 q week", "Methotrexate 7.5 qwk",
              "Methotrexate 7.5 mg every Wednesday", "Methotrexate 17.5 mg weekly", "Methotrexate 7.5 on Sundays",
              "Methotrexate 20 mg /wk", "Folitrax 7.5 per week", "Methotrexate 2.5 mg 4 tabs once a week",
              "Imutrex 10 every week", "Methotrexate 25 every Friday", "Methotrexate once weekly"]


class MethotrexateAllowList(unittest.TestCase):
    def test_probe_set_lines_that_must_alert_are_not_low_dose(self):
        for t, d in MUST_ALERT:
            self.assertFalse(core.methotrexate_low_dose(t, d), (t, d))

    def test_probe_set_weekly_and_bare_lines_are_low_dose(self):
        for t, d in SILENT:
            self.assertTrue(core.methotrexate_low_dose(t, d), (t, d))

    def test_own_lines_both_ways(self):
        for t in OWN_ALERT:
            self.assertFalse(core.methotrexate_low_dose(t), t)
        for t in OWN_SILENT:
            self.assertTrue(core.methotrexate_low_dose(t), t)

    def test_dose_field_other_than_empty_or_one_tab_is_not_low_dose(self):
        for d in ("1-0-1", "2", "1 tab daily", "x 5 days", "BD", "1 tab OD", "10", "1 tablet", "1 tabs"):
            self.assertFalse(core.methotrexate_low_dose("Folitrax 10", d), d)
        for d in (None, "", "1", "1 tab", "1  TAB"):
            self.assertTrue(core.methotrexate_low_dose("Folitrax 10", d), d)
        self.assertTrue(core.methotrexate_low_dose("Folitrax 10", "once weekly"))
        self.assertFalse(core.methotrexate_low_dose("Folitrax 10", "daily for a week"))

    def test_units_are_never_low_dose_even_weekly(self):
        for t in ("Methotrexate 1 g weekly", "Methotrexate 2 gm", "Methotrexate 12 mg/m2 weekly", "Methotrexate 0.4 mg/kg",
                  "Methotrexate 25 mg/sqm", "Methotrexate 15 mg per m2"):
            self.assertFalse(core.methotrexate_low_dose(t), t)

    def test_daily_is_checked_before_weekly(self):
        for t in ("Methotrexate 7.5 mg daily for a week", "Methotrexate 7.5 mg x 7 days a week",
                  "Methotrexate 7.5 mg once a day every week"):
            self.assertFalse(core.methotrexate_low_dose(t), t)


@unittest.skipUnless(PACK and PIN and TABLE, "needs DDI_TABLE_DIR, DDI_V5_PACK and DDI_V5_CONTENT_SHA256")
class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from api.lib import open_checker
        cls.c = open_checker(TABLE, no_pin=True, v5_path=PACK, v5_expect_content_sha256=PIN)

    @classmethod
    def tearDownClass(cls):
        cls.c.close()

    def fires(self, t, d=None):
        it = {"text": t} if d is None else {"text": t, "dose": d}
        st, b = self.c.check_status({"items": [it, {"text": "Folic acid 5 mg tablet"}], "options": {"v5": True}})
        self.assertEqual(st, 200, b)
        v = b["v5"]
        for lst in (b["alerts"], v["alerts"], v["table_alerts"]):
            for a in lst:
                n = " ".join(str(a.get(k) or "") for k in ("name_a", "name_b", "substance")).lower()
                if "methotrexate" in n and "folic" in n:
                    return True
        return False

    def test_probe_lines_that_must_alert_alert(self):
        for t, d in MUST_ALERT:
            if t not in UNREAD:
                self.assertTrue(self.fires(t, d), (t, d))

    def test_weekly_and_bare_lines_stay_silent(self):
        for t, d in SILENT:
            self.assertFalse(self.fires(t, d), (t, d))
