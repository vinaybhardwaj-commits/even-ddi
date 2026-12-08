""" fallback: a dose-dependent row is decided only from numeric structured fields."""
import unittest
from engine import dose6


def P(**kw):
    return dose6.parse(kw, None, "efavirenz")


class Fallback(unittest.TestCase):
    def test_daily_dose_is_used(self):
        r = P(daily_dose=600, dose_unit="mg")
        self.assertEqual(r["per_day_mg"], 600.0)

    def test_numeric_dose_with_listed_frequency(self):
        self.assertEqual(P(dose=300, dose_unit="mg", frequency="BD")["per_day_mg"], 600.0)
        self.assertEqual(P(dose="300 mg", frequency="once daily")["per_day_mg"], 300.0)
        self.assertEqual(P(dose="200", dose_unit="mg", frequency="q8h")["per_day_mg"], 600.0)

    def test_free_text_is_not_read(self):
        for dose, freq in (("300 mg", "subah raat"), ("300 mg", "mane nocte"), ("max 2 x 300 mg daily", None), ("300 mg", "SOS"),
                           ("2 goli", "daily"), ("300 mg", "twice daily with food"), ("600 mg stat then 300 mg", "od"), ("300 mg 1-2 times daily", None)):
            r = P(dose=dose, frequency=freq)
            self.assertIsNone(r["per_day_mg"], (dose, freq))
            self.assertIsNone(r["alts"])
            self.assertIsNone(r["intermittent"])
            self.assertIsNone(r["bound_mg"])
            self.assertTrue(r["unreadable"])

    def test_weekly_listed(self):
        self.assertTrue(P(dose="70 mg", frequency="weekly")["intermittent"])


if __name__ == "__main__":
    unittest.main()
