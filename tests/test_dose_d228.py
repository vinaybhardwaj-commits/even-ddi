"""D-228: the shown grade of four pairs follows the dose on the line (engine/dose_rules.py). Real-table classes need
DDI_TABLE_DIR and are skipped without it; the unit tests of the dose readers always run."""
import unittest

from engine import dose_rules as D
from tests.test_base502 import Real
from tests.grading_legacy import legacy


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


class Readers5A(unittest.TestCase):
    def ln(self, strength=None, dosage=None, freq=None, generic=None, text=None, dose=None, mols=(69,)):
        return {"dose": dose, "ingredients": [{"mol_id": m} for m in mols],
                "rx": {"frequency": freq, "strength": strength, "dosage": dosage, "generic": generic, "text": text},
                "geri": {"daily_dose": None, "dose_unit": None}}

    def test_units_per_dose_multiplies_the_strength(self):      # DB1
        for dosage, want in (("2 tablets", 150.0), ("2 tab", 150.0), ("1/2 tab", 37.5), ("half tablet", 37.5), ("2", 150.0), ("1 tablet", 75.0)):
            with self.subTest(dosage=dosage):
                self.assertEqual(D.per_dose_mg(self.ln("75 mg", dosage, "OD"), D.ASPIRIN), want)
        self.assertEqual(D.per_dose_mg(self.ln("75 mg", "2 caps", "OD"), D.ASPIRIN), 150.0)

    def test_unreadable_count_is_unknown(self):
        self.assertIsNone(D.per_dose_mg(self.ln("75 mg", "as directed", "OD"), D.ASPIRIN))
        self.assertIsNone(D.per_dose_mg(self.ln("75 mg", "75", "OD"), D.ASPIRIN))

    def test_volume_against_a_per_5_ml_strength(self):
        self.assertEqual(D.per_dose_mg(self.ln("100 mg/5 ml", "10 ml", "OD"), D.ASPIRIN), 200.0)
        self.assertIsNone(D.per_dose_mg(self.ln("100 mg/5 ml", "2 tablets", "OD"), D.ASPIRIN))

    def test_grid_largest_slot_for_the_dose_and_sum_for_the_day(self):   # DB2
        l = self.ln("2.5 mg", None, "2-0-2", mols=(2308,))
        self.assertEqual(D.per_dose_mg(l, D.RIVAROXABAN), 5.0)
        self.assertEqual(D.daily_mg(l, D.RIVAROXABAN), 10.0)
        l = self.ln("20 mg", None, "0-0-2", mols=(1639,))
        self.assertEqual(D.per_dose_mg(l, D.ROSUVASTATIN), 40.0)
        self.assertEqual(D.daily_mg(self.ln("75 mg", None, "1-1-1"), D.ASPIRIN), 225.0)
        self.assertEqual(D.per_dose_mg(self.ln("75 mg", None, "1-1-1"), D.ASPIRIN), 75.0)

    def test_slash_strength_goes_to_the_names_in_order(self):            # DB3
        l = self.ln("150/75 mg", None, "0-0-1", generic="aspirin + clopidogrel")
        self.assertEqual(D.per_dose_mg(l, D.ASPIRIN), 150.0)
        l = self.ln("40/10 mg", None, "0-0-1", generic="rosuvastatin + ezetimibe", mols=(1639,))
        self.assertEqual(D.per_dose_mg(l, D.ROSUVASTATIN), 40.0)
        l = self.ln("75/150 mg", None, "0-0-1", generic="clopidogrel + aspirin")
        self.assertEqual(D.per_dose_mg(l, D.ASPIRIN), 150.0)

    def test_slash_strength_that_cannot_be_given_is_unread(self):
        self.assertIsNone(D.per_dose_mg(self.ln("150/75 mg", None, "0-0-1", generic="aspirin"), D.ASPIRIN))     # counts differ
        self.assertIsNone(D.per_dose_mg(self.ln("150/75 mg", None, "0-0-1"), D.ASPIRIN))                         # no names
        self.assertIsNone(D.per_dose_mg(self.ln("150/75 mg", None, "0-0-1", generic="clopidogrel + prasugrel"), D.ASPIRIN))

    def test_dosing_day_is_not_averaged(self):                           # m6
        self.assertEqual(D.daily_mg(self.ln("150 mg", None, "alternate days"), D.ASPIRIN), 150.0)
        self.assertEqual(D.daily_mg(self.ln("325 mg", None, "once weekly"), D.ASPIRIN), 325.0)

    def test_administrations(self):                                      # m8
        for f, n in (("1-0-1", 2), ("BD", 2), ("q12h", 2), ("twice daily", 2), ("OD", 1), ("1-0-0", 1), ("2-0-2", 2), ("TDS", 3)):
            with self.subTest(f=f):
                self.assertEqual(D.administrations(self.ln("2.5 mg", None, f)), n)
        self.assertIsNone(D.administrations(self.ln("2.5 mg", None, "SOS")))
        self.assertIsNone(D.administrations(self.ln("2.5 mg")))

    def test_aspirin_total_over_lines(self):                             # DB4
        a = self.ln("75 mg", None, "1-0-0")
        b = self.ln("75 mg", None, "0-0-1")
        self.assertEqual(D.aspirin_daily_total([a, b]), 150.0)
        self.assertIsNone(D.aspirin_daily_total([a, self.ln("75 mg")]))   # one aspirin line with no frequency
        self.assertIsNone(D.aspirin_daily_total([self.ln("2.5 mg", mols=(2308,))]))   # no aspirin at all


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

    @legacy

    def test_fenofibrate_rosuvastatin(self):
        feno = {"text": "fenofibrate"}
        self.check(feno, {"text": "rosuvastatin", "dose": "40 mg", "frequency": "OD"}, "contraindicated")
        self.check(feno, {"text": "rosuvastatin", "dose": "20 mg", "frequency": "OD"}, "moderate")
        self.check(feno, {"text": "rosuvastatin", "dose": "5 mg"}, "moderate")
        self.check(feno, {"text": "rosuvastatin"}, "contraindicated")                      # dose missing: the higher branch
        self.check(feno, {"text": "rosuvastatin 40 mg"}, "contraindicated")
        self.check(feno, {"text": "rosuvastatin 10 mg tablet"}, "moderate")

    @legacy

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

    def many(self, *items):
        q = {"items": [dict({"line_id": "L%d" % i}, **x) for i, x in enumerate(items)], "options": {"v6": True}}
        st, out = self.c.check_status(q)
        self.assertEqual(st, 200, out)
        return [(a["grade"], a.get("decision")) for a in out["alerts"] if a.get("decision")], out

    @legacy

    def test_5a_tablet_counts(self):                                      # DB1
        tic = {"generic_name": "ticagrelor", "strength": "90 mg", "frequency": "1-0-1"}
        g, _ = self.many({"generic_name": "aspirin", "strength": "75 mg", "dosage": "2 tablets", "frequency": "1-0-0"}, tic)
        self.assertEqual(g, [("major", "D-228")])
        g, _ = self.many({"generic_name": "aspirin", "strength": "75 mg", "dose": "2 tab", "frequency": "1-0-0"}, tic)
        self.assertEqual(g, [("major", "D-228")])
        asa = {"generic_name": "aspirin", "strength": "75 mg", "frequency": "1-0-0"}
        g, _ = self.many({"generic_name": "rivaroxaban", "strength": "2.5 mg", "dosage": "2 tablets", "frequency": "1-0-1"}, asa)
        self.assertEqual(g, [("major", "D-228")])
        fen = {"generic_name": "fenofibrate", "strength": "160 mg", "frequency": "0-0-1"}
        g, _ = self.many({"generic_name": "rosuvastatin", "strength": "20 mg", "dosage": "2 tablets", "frequency": "0-0-1"}, fen)
        self.assertEqual(g, [("contraindicated", "D-228")])

    @legacy

    def test_5a_grid(self):                                               # DB2
        asa = {"generic_name": "aspirin", "strength": "75 mg", "frequency": "1-0-0"}
        g, _ = self.many({"generic_name": "rivaroxaban", "strength": "2.5 mg", "frequency": "2-0-2"}, asa)
        self.assertEqual(g, [("major", "D-228")])
        fen = {"generic_name": "fenofibrate", "strength": "160 mg", "frequency": "0-0-1"}
        g, _ = self.many({"generic_name": "rosuvastatin", "strength": "20 mg", "frequency": "0-0-2"}, fen)
        self.assertEqual(g, [("contraindicated", "D-228")])

    @legacy

    def test_5a_slash_strength(self):                                     # DB3
        tic = {"generic_name": "ticagrelor", "strength": "90 mg", "frequency": "1-0-1"}
        for brand, gen, st in (("Clopitab A 150", "aspirin + clopidogrel", "150/75 mg"), ("Ecosprin AV 150", "aspirin + atorvastatin", "150/10 mg")):
            with self.subTest(brand=brand):
                g, _ = self.many({"brand_name": brand, "generic_name": gen, "strength": st, "frequency": "0-0-1"}, tic)
                self.assertEqual(g, [("major", "D-228")])
        g, _ = self.many({"brand_name": "Rosuvas EZ 40", "generic_name": "rosuvastatin + ezetimibe", "strength": "40/10 mg"},
                         {"generic_name": "fenofibrate", "strength": "160 mg"})
        self.assertEqual(g, [("contraindicated", "D-228")])
        g, out = self.many({"brand_name": "Rosuvas F 40", "generic_name": "rosuvastatin + fenofibrate", "strength": "40/160 mg"})
        self.assertEqual(g, [])       # m7: no pair inside one combination product (as 7.0.1)

    def test_5a_aspirin_is_summed_over_lines(self):                       # DB4
        a1 = {"generic_name": "aspirin", "strength": "75 mg", "frequency": "1-0-0"}
        a2 = {"brand_name": "Ecosprin 75", "generic_name": "aspirin", "strength": "75 mg", "frequency": "0-0-1"}
        tic = {"generic_name": "ticagrelor", "strength": "90 mg", "frequency": "1-0-1"}
        g, _ = self.many(a1, a2, tic)
        self.assertEqual(sorted(g), [("major", "D-228"), ("major", "D-228")])
        riv = {"generic_name": "rivaroxaban", "strength": "2.5 mg", "frequency": "1-0-1"}
        g, _ = self.many(riv, a1, a2)
        self.assertEqual(sorted(g), [("major", "D-228"), ("major", "D-228")])
        g, _ = self.many(riv, a1)
        self.assertEqual(g, [("moderate", "D-228")])
        g, out = self.many(a1, tic)
        self.assertEqual(g, [])
        g, out = self.many({"text": "Ecosprin 75 mg 1-0-0"}, {"text": "Ecosprin 75 mg 0-0-1"}, {"text": "ticagrelor 90 mg 1-0-1"})
        self.assertEqual(sorted(g), [("major", "D-228"), ("major", "D-228")])

    def test_5a_dosing_day_not_averaged(self):                            # m6
        tic = {"generic_name": "ticagrelor", "strength": "90 mg", "frequency": "1-0-1"}
        for f, st in (("alternate days", "150 mg"), ("once weekly", "325 mg")):
            g, _ = self.many({"generic_name": "aspirin", "strength": st, "frequency": f}, tic)
            self.assertEqual(g, [("major", "D-228")], f)

    def test_5a_rivaroxaban_needs_twice_daily(self):                      # m8
        asa = {"generic_name": "aspirin", "strength": "75 mg", "frequency": "1-0-0"}
        for f, want in (("1-0-1", "moderate"), ("BD", "moderate"), ("q12h", "moderate"), ("twice daily", "moderate"),
                        ("1-0-0", "major"), ("OD", "major"), ("TDS", "major"), ("SOS", "major"), (None, "major")):
            with self.subTest(f=f):
                riv = {"generic_name": "rivaroxaban", "strength": "2.5 mg"}
                if f:
                    riv["frequency"] = f
                g, _ = self.many(riv, asa)
                self.assertEqual(g, [(want, "D-228")])

    def test_other_pairs_keep_their_rows(self):
        got, _ = self.grades({"text": "warfarin"}, {"text": "aspirin"})
        self.assertTrue(got and all(g[1:] == (got[0][1], None) for g in got), got)
        self.assertNotEqual(got[0][1], "signed_dose_rule")


if __name__ == "__main__":
    unittest.main()
