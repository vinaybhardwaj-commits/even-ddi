"""D-228: the shown grade of four pairs follows the dose on the line (engine/dose_rules.py). Real-table classes need
DDI_TABLE_DIR and are skipped without it; the unit tests of the dose readers always run."""
import unittest

from engine import dose_rules as D
from tests.test_base502 import Real


class Readers(unittest.TestCase):
    def ln(self, dose=None, freq=None, text=None, strength=None, daily=None, unit=None):
        return {"dose": dose, "rx": {"frequency": freq, "text": text, "strength": strength},
                "geri": {"daily_dose": daily, "dose_unit": unit}}

    def test_daily_is_dose_times_frequency(self):
        self.assertEqual(D.daily_mg(self.ln("75 mg", "1-0-1"), D.ASPIRIN), 150.0)
        self.assertEqual(D.daily_mg(self.ln("75 mg", "OD"), D.ASPIRIN), 75.0)
        self.assertEqual(D.daily_mg(self.ln("0.1 g", "once daily"), D.ASPIRIN), 100.0)

    def test_daily_dose_field_wins(self):
        self.assertEqual(D.daily_mg(self.ln(daily=150, unit="mg"), D.ASPIRIN), 150.0)
        self.assertEqual(D.daily_mg(self.ln(daily=75000, unit="microgram"), D.ASPIRIN), 75.0)

    def test_missing_pieces_are_none(self):
        self.assertIsNone(D.daily_mg(self.ln("75 mg"), D.ASPIRIN))          # no frequency
        self.assertIsNone(D.daily_mg(self.ln(None, "OD"), D.ASPIRIN))       # no dose
        self.assertIsNone(D.per_dose_mg(self.ln("75"), D.ASPIRIN))          # a bare number in the dose field has no unit

    def test_combination_strength_uses_the_named_medicine(self):
        self.assertEqual(D.per_dose_mg(self.ln(text="Rosuvastatin 20 mg + Fenofibrate 160 mg"), D.ROSUVASTATIN), 20.0)
        self.assertEqual(D.per_dose_mg(self.ln(text="fenofibrate 160 mg rosuvastatin 40"), D.ROSUVASTATIN), 40.0)
        self.assertEqual(D.per_dose_mg(self.ln(strength="40 mg", text="Rosuvastatin"), D.ROSUVASTATIN), 40.0)
        self.assertIsNone(D.per_dose_mg(self.ln(text="10 mg + 160 mg tablet"), D.ROSUVASTATIN))   # two amounts, no name beside either


class Rules(Real):
    def alert(self, a, b, opt=None):
        q = {"items": [dict(line_id="A", **a), dict(line_id="B", **b)], "options": {"v6": True}}
        st, out = self.c.check_status(q)
        self.assertEqual(st, 200, out)
        return out

    def grades(self, a, b):
        out = self.alert(a, b)
        return [(x["grade"], x.get("grade_basis"), x.get("decision")) for x in out["alerts"]], out

    def check(self, a, b, grade):
        got, out = self.grades(a, b)
        self.assertTrue(got and {g[0] for g in got} == {grade}, got)   # a line split in two parts may alert once per part
        self.assertEqual({g[1:] for g in got}, {("signed_dose_rule", "D-228")})
        return out["alerts"][0]

    def test_rivaroxaban_aspirin(self):
        asa = {"text": "aspirin", "dose": "75 mg", "frequency": "OD"}
        a = self.check(asa, {"text": "rivaroxaban", "dose": "2.5 mg", "frequency": "BD"}, "moderate")
        self.assertIn("2.5 mg per dose", a["action_text"])
        self.check(asa, {"text": "rivaroxaban", "dose": "5 mg", "frequency": "BD"}, "major")
        self.check(asa, {"text": "rivaroxaban", "dose": "20 mg", "frequency": "OD"}, "major")
        self.check({"text": "aspirin", "dose": "75 mg", "frequency": "1-0-1"}, {"text": "rivaroxaban", "dose": "2.5 mg", "frequency": "BD"}, "major")  # 150 mg/day
        self.check({"text": "aspirin", "dose": "100 mg", "frequency": "OD"}, {"text": "rivaroxaban", "dose": "2.5 mg", "frequency": "BD"}, "moderate")

    def test_rivaroxaban_aspirin_dose_missing_is_major(self):
        self.check({"text": "aspirin"}, {"text": "rivaroxaban", "dose": "2.5 mg", "frequency": "BD"}, "major")
        self.check({"text": "aspirin", "dose": "75 mg", "frequency": "OD"}, {"text": "rivaroxaban"}, "major")
        self.check({"text": "aspirin 75 mg"}, {"text": "rivaroxaban 2.5 mg"}, "major")     # no frequency: the daily aspirin is not known

    def test_apixaban_aspirin_is_major_at_every_dose(self):
        for d in ({}, {"dose": "2.5 mg", "frequency": "BD"}, {"dose": "5 mg", "frequency": "BD"}):
            with self.subTest(d=d):
                a = self.check({"text": "aspirin", "dose": "75 mg", "frequency": "OD"}, dict({"text": "apixaban"}, **d), "major")
                self.assertIn("every dose", a["action_text"])

    def test_fenofibrate_rosuvastatin(self):
        feno = {"text": "fenofibrate"}
        self.check(feno, {"text": "rosuvastatin", "dose": "40 mg", "frequency": "OD"}, "contraindicated")
        self.check(feno, {"text": "rosuvastatin", "dose": "20 mg", "frequency": "OD"}, "moderate")
        self.check(feno, {"text": "rosuvastatin", "dose": "5 mg"}, "moderate")
        self.check(feno, {"text": "rosuvastatin"}, "contraindicated")                      # dose missing: the higher branch
        self.check(feno, {"text": "rosuvastatin 40 mg"}, "contraindicated")
        self.check(feno, {"text": "rosuvastatin 10 mg tablet"}, "moderate")

    def test_fdc_strength(self):
        # the combination line holds both medicines (no pair inside it); its rosuvastatin strength decides against a separate fenofibrate
        self.check({"text": "fenofibrate"}, {"text": "Rosuvastatin 20 mg + Fenofibrate 160 mg"}, "moderate")
        self.check({"text": "fenofibrate"}, {"text": "Rosuvastatin 40 mg + Fenofibrate 160 mg"}, "contraindicated")
        self.check({"text": "fenofibrate"}, {"text": "Rosuvastatin + Fenofibrate"}, "contraindicated")   # no strength
        # a combination written as one line is read as its two medicines: each keeps the strength written beside its own name
        got, _ = self.grades({"text": "Rosuvastatin 20 mg + Fenofibrate 160 mg"}, {"text": "paracetamol"})
        self.assertEqual({g[0] for g in got if g[2] == "D-228"}, {"moderate"})
        got, _ = self.grades({"text": "Rosuvastatin 40 mg + Fenofibrate 160 mg"}, {"text": "paracetamol"})
        self.assertEqual({g[0] for g in got if g[2] == "D-228"}, {"contraindicated"})

    def test_aspirin_ticagrelor(self):
        tic = {"text": "ticagrelor", "dose": "90 mg", "frequency": "BD"}
        out = self.alert({"text": "aspirin", "dose": "75 mg", "frequency": "OD"}, tic)
        self.assertEqual(out["alerts"], [])
        self.assertEqual(out["suppressed"]["dose_rule_no_alert"], 1)
        sp = [p for p in out["suppressed_pairs"] if p["reason"] == "dose_rule_no_alert"]
        self.assertEqual(len(sp), 1)
        self.assertEqual(sp[0]["decision"], "D-228")
        self.check({"text": "aspirin", "dose": "75 mg", "frequency": "1-0-1"}, tic, "major")   # 150 mg/day
        self.check({"text": "aspirin", "dose": "325 mg", "frequency": "OD"}, tic, "major")
        self.check({"text": "aspirin"}, tic, "major")
        self.check({"text": "aspirin", "dose": "75 mg"}, tic, "major")                      # no frequency

    def test_aspirin_ticagrelor_at_100_a_day_has_no_alert(self):
        out = self.alert({"text": "aspirin", "dose": "100 mg", "frequency": "OD"}, {"text": "ticagrelor"})
        self.assertEqual(out["alerts"], [])
        out = self.alert({"text": "aspirin", "daily_dose": 100, "dose_unit": "mg"}, {"text": "ticagrelor"})
        self.assertEqual(out["alerts"], [])

    def test_other_pairs_keep_their_rows(self):
        got, _ = self.grades({"text": "warfarin"}, {"text": "aspirin"})
        self.assertTrue(got and all(g[1:] == (got[0][1], None) for g in got), got)
        self.assertNotEqual(got[0][1], "signed_dose_rule")


if __name__ == "__main__":
    unittest.main()
