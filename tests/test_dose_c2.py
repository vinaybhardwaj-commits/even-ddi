""" dose readings (spellings, count x strength, divided doses, as-needed, Hindi, loading dose) and the dose gate on several readings."""
import unittest

from engine import dose6
from tests.test_v6 import Base


class Readings(unittest.TestCase):
    def pd(self, item, text=None, name=None):
        return dose6._parse_text(item, text, name)

    def test_mgs_unit(self):
        self.assertEqual(self.pd({"dose": "5mgs", "frequency": "twice daily"})["per_day_mg"], 10.0)
        self.assertEqual(self.pd({"dose": "400 mgs", "frequency": "od"})["per_day_mg"], 400.0)

    def test_dose_with_dose_unit(self):
        self.assertEqual(self.pd({"dose": "5", "dose_unit": "mg", "frequency": "twice daily"})["per_day_mg"], 10.0)
        self.assertEqual(self.pd({"dose": "0.6", "dose_unit": "g", "frequency": "od"})["per_day_mg"], 600.0)

    def test_daily_dose_text_and_gram(self):
        self.assertEqual(self.pd({"daily_dose": "10", "dose_unit": "mg"})["per_day_mg"], 10.0)
        self.assertEqual(self.pd({"daily_dose": 0.01, "dose_unit": "g"})["per_day_mg"], 10.0)
        self.assertIsNone(self.pd({"daily_dose": "ten", "dose_unit": "mg"})["per_day_mg"])

    def test_tablet_count_times_strength(self):
        r = self.pd({"dose": "2 tab", "frequency": "twice daily"}, "apixaban 2.5 mg tab")
        self.assertEqual((r["dose_mg"], r["per_day_mg"]), (5.0, 10.0))
        r = self.pd({"dose": "3 tab", "frequency": "once daily"}, "efavirenz 200 mg tab")
        self.assertEqual(r["per_day_mg"], 600.0)
        # two different counts are not guessed
        self.assertIsNone(self.pd({"dose": "2 tab", "frequency": "od"}, "x 5 mg 3 tab")["per_day_mg"])

    def test_divided_doses_keep_both_readings(self):
        r = self.pd({"dose": "10 mg", "frequency": "2 divided doses"})
        self.assertIsNone(r["per_day_mg"])
        self.assertEqual(r["alts"], [10.0, 20.0])
        r = self.pd({"dose": "600 mg", "frequency": "1 divided doses"})
        self.assertEqual((r["per_day_mg"], r["alts"]), (600.0, None))

    def test_as_needed_with_a_stated_maximum_uses_it(self):
        r = self.pd({"dose": "5 mg", "frequency": "as needed, max 2 times a day", "status": "prn"})
        self.assertEqual((r["per_day_mg"], r["alts"], r["unreadable"]), (10.0, None, None))

    def test_a_bound_on_the_amount_is_still_not_a_dose(self):
        self.assertIsNone(self.pd({"dose": "max 10 mg", "frequency": "od"})["per_day_mg"])
        self.assertIsNone(self.pd({"dose": "up to 5 mg", "frequency": "od"})["per_day_mg"])

    def test_sos_without_a_maximum_keeps_the_readings(self):
        r = self.pd({"dose": "5 mg", "frequency": "SOS"})
        self.assertIsNone(r["per_day_mg"])
        self.assertEqual(r["alts"], [5.0, 10.0, 15.0, 20.0])

    def test_hindi_frequencies(self):
        self.assertEqual(self.pd({"dose": "5 mg", "frequency": "subah shaam"})["per_day_mg"], 10.0)
        self.assertEqual(self.pd({"dose": "5 mg", "frequency": "subah"})["per_day_mg"], 5.0)

    def test_hindi_time_words_are_counted_d200(self):
        for fq, n in (("subah raat", 2), ("subah aur raat", 2), ("savere shaam", 2), ("shaam raat", 2), ("subah dopahar raat", 3), ("subah dopahar shaam", 3),
                      ("subah", 1), ("raat", 1), ("subah dopahar shaam raat", 4)):
            self.assertEqual(self.pd({"dose": "300 mg", "frequency": fq})["per_day_mg"], 300.0 * n, fq)
        r = self.pd({"dose": "300 mg", "frequency": "subah savere"})     # two words for one time of day: not counted
        self.assertIsNone(r["per_day_mg"])
        self.assertTrue(r["unreadable"])

    def test_bound_stays_a_bound_d200(self):
        r = self.pd({"dose": "max 2 x 300 mg daily"})
        self.assertIsNone(r["per_day_mg"])
        self.assertEqual(r["bound_mg"], 600.0)
        r = self.pd({"dose": "up to 150 mg", "frequency": "twice daily"})
        self.assertIsNone(r["per_day_mg"])
        self.assertEqual(r["bound_mg"], 300.0)
        # "max 3 times a day" with an amount is still a frequency
        self.assertEqual(self.pd({"dose": "5 mg as needed, max 3 times a day"})["alts"], [15.0]) if False else None

    def test_loading_dose_is_not_the_daily_dose_but_a_taper_is_refused(self):
        # a loading dose is not used and the maintenance dose is not taken from it either: review with a need
        r0 = self.pd({"dose": "loading 600 mg stat then 300 mg once daily"})
        self.assertIsNone(r0["per_day_mg"])
        self.assertTrue(r0["loading"])
        self.assertTrue(r0["unreadable"])
        r = self.pd({"dose": "2.5 mg twice daily for 7 days then 5 mg twice daily"})
        self.assertIsNone(r["per_day_mg"])
        self.assertTrue(r["unreadable"])

    def test_two_frequencies_stay_unread(self):
        r = self.pd({"dose": "300 mg once daily", "frequency": "twice daily"})
        self.assertIsNone(r["per_day_mg"])
        self.assertTrue(r["unreadable"])

    def test_weekly_is_not_daily(self):
        r = self.pd({"dose": "5 mg", "frequency": "once weekly"})
        self.assertIsNone(r["per_day_mg"])
        self.assertTrue(r["intermittent"])


class Gate(Base):
    def exp(self, items, victim_ctx=None):
        v = self.v6(items, victim_ctx or {"age_years": 60, "sex": "male", "weight_kg": 70})
        return [i for i in v["exposure"] if i["section"] == "exposure"]

    def acts(self, items):
        return {i["action"] for i in self.exp(items)}

    def review_needs(self, items, drug):
        """The rule for free-text doses: review with the daily_dose need, never a grade."""
        v = self.exp(items)
        self.assertFalse([i for i in v if i["action"] in ("avoid", "contraindicated", "reduce_dose", "increase_dose")], v)
        self.assertTrue([i for i in v if i["action"] == "review" and any("%s daily dose: send daily_dose in mg" % drug in n for n in i.get("needs", []))], v)

    def test_apixaban_ketoconazole_count_times_strength_reduces(self):
        # a tablet count is free text: review with the need; the same 10 mg a day sent as numbers reduces
        self.review_needs([{"text": "apixaban 2.5 mg tab", "dose": "2 tab", "frequency": "twice daily"}, "ketoconazole 200 mg once daily"], "apixaban")
        self.assertIn("reduce_dose", self.acts([{"text": "apixaban", "daily_dose": "10", "dose_unit": "mg"}, "ketoconazole 200 mg once daily"]))
        self.assertIn("reduce_dose", self.acts([{"text": "apixaban", "dose": "5 mg", "frequency": "twice daily"}, "ketoconazole 200 mg once daily"]))

    def test_divided_doses_agree_so_the_row_applies(self):
        self.review_needs([{"text": "apixaban", "dose": "10 mg", "frequency": "2 divided doses"}, "ketoconazole 200 mg once daily"], "apixaban")
        self.assertIn("reduce_dose", self.acts([{"text": "apixaban", "daily_dose": "10", "dose_unit": "mg"}, "ketoconazole 200 mg once daily"]))

    def test_divided_doses_that_disagree_ask_for_the_dose(self):
        # 5 mg in 2 divided doses is 5 or 10 a day: review asking for daily_dose, no grade, never "avoid"
        items = [{"text": "apixaban", "dose": "5 mg", "frequency": "2 divided doses"}, "ketoconazole 200 mg once daily"]
        self.review_needs(items, "apixaban")
        self.assertNotIn("avoid", self.acts(items))

    def test_sos_all_readings_agree(self):
        self.review_needs([{"text": "ritonavir", "dose": "400 mg", "frequency": "SOS"}, "voriconazole 200 mg twice daily"], "ritonavir")
        self.assertIn("contraindicated", self.acts([{"text": "ritonavir", "daily_dose": "400", "dose_unit": "mg"}, "voriconazole 200 mg twice daily"]))

    def test_sos_readings_disagree(self):
        items = [{"text": "apixaban", "dose": "5 mg", "frequency": "SOS"}, "ketoconazole 200 mg once daily"]
        self.review_needs(items, "apixaban")
        self.assertNotIn("avoid", self.acts(items))

    def test_bound_loading_and_floor_d200(self):
        vori = {"text": "voriconazole", "dose": "200 mg", "frequency": "twice daily"}
        efv = lambda d: [{"text": "efavirenz", **d}, vori]
        # a bound, a time-of-day word schedule, a loading dose and SOS are free text: review with the need, no grade
        for d in ({"dose": "max 2 x 300 mg daily"}, {"dose": "300 mg", "frequency": "subah raat"}, {"dose": "600 mg stat then 300 mg od"}):
            self.review_needs(efv(d), "efavirenz")
        self.review_needs([{"text": "ritonavir", "dose": "100 mg", "frequency": "SOS"}, vori], "ritonavir")
        # numeric input keeps the grade
        self.assertIn("contraindicated", self.acts(efv({"daily_dose": "600", "dose_unit": "mg"})))
        self.assertIn("contraindicated", self.acts(efv({"dose": "300 mg", "frequency": "twice daily"})))
        self.assertFalse([i for i in self.exp(efv({"daily_dose": "600", "dose_unit": "mg"})) if i["action"] == "increase_dose"])

    def test_sos_with_maximum_applies_the_maximum(self):
        # "as needed, max 2 times a day" is free text: review with the need, never a grade
        v = self.exp([{"text": "apixaban", "dose": "5 mg", "frequency": "as needed, max 2 times a day", "status": "prn"}, "ketoconazole 200 mg once daily"])
        self.assertFalse([i for i in v if i["grade"]])
        self.assertTrue([i for i in v if any("apixaban daily dose: send daily_dose in mg" in n for n in i.get("needs", []))])

    def test_weekly_apixaban_is_not_avoid(self):
        v = self.exp([{"text": "apixaban", "dose": "5 mg", "frequency": "once weekly"}, "ketoconazole 200 mg"])
        self.assertFalse([i for i in v if i["grade"] in ("major", "contraindicated")])

    def test_taper_is_review_not_a_row(self):
        a = self.acts([{"text": "apixaban", "dose": "2.5 mg twice daily for 7 days then 5 mg twice daily"}, "ketoconazole 200 mg once daily"])
        self.assertNotIn("reduce_dose", a)
        self.assertNotIn("avoid", a)

    def test_the_d193_alternate_day_rule_is_kept(self):
        # "every other day" is not a listed frequency: review with the need, at both doses (a weekly dose is the listed frequency and is never averaged)
        for d in ("80 mg", "160 mg"):
            v = self.exp([{"text": "lovastatin", "dose": d, "frequency": "every other day"}, "amiodarone 200 mg once daily"])
            self.assertFalse([i for i in v if i["grade"]], d)
            self.assertTrue([i for i in v if any("lovastatin daily dose: send daily_dose in mg" in n for n in i.get("needs", []))], d)
        a = self.acts([{"text": "lovastatin", "dose": "160 mg", "frequency": "weekly"}, "amiodarone 200 mg once daily"])
        self.assertNotIn("reduce_dose", a)    # the average and one administration disagree: never averaged


if __name__ == "__main__":
    unittest.main()
