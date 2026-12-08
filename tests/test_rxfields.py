"""rxfields: unit tests.  The Even-parity half is a port of
the reference dose_aggregation tests (cases noted per test); every deliberate
difference from Even's Go logic is asserted here AND listed in REPORT.md."""
import unittest

from engine.rxfields import (parse_dosage, parse_duration, parse_frequency, parse_med,
                             parse_strength, strength_token_to_mg, units_per_dose)


def _sched(freq):
    return parse_frequency(freq)


def _ing(m, name):
    return next(i for i in m["ingredients"] if (i["name"] or "").lower() == name.lower())


def _aggregate(meds, molecule):
    """Σ daily_amount of one molecule across meds (the Go AggregateDailyDose, for readable lines)."""
    tot = 0.0
    for fields in meds:
        r = parse_med(fields)
        for i in r["ingredients"]:
            if (i["name"] or "").lower() == molecule and i["daily_amount"] is not None:
                tot += i["daily_amount"]
    return tot


class EvenParity(unittest.TestCase):
    # TestParseFrequencyGridSumsSlots
    def test_grid_sums_slots(self):
        for f, n in [("1-0-1", 2), ("1-1-1", 3), ("1-1-0", 2), ("0-0-1", 1), ("1-0-1-1", 3), ("1-1-1-1", 4)]:
            r = _sched(f)
            self.assertEqual((r["kind"], r["doses_per_day"]), ("regular", n), f)

    # TestParseFrequencyKeywords
    def test_keywords(self):
        for f, n in [("TID", 3), ("BD", 2), ("once a day", 1), ("HS", 1), ("every 8 hours", 3), ("QID", 4),
                     ("q8h", 3), ("twice daily", 2), ("OD", 1), ("2 TIMES A DAY", 2)]:
            r = _sched(f)
            self.assertEqual((r["kind"], r["doses_per_day"]), ("regular", n), f)

    # TestParseFrequencySosIsACeiling: SOS has no fixed dose; the cap is reported, not a daily amount
    def test_sos_is_a_ceiling(self):
        bare = _sched("as needed")
        self.assertEqual((bare["kind"], bare["doses_per_day"], bare["prn_cap_per_day"]), ("prn", None, None))
        self.assertEqual(_sched("sos for fever max TID three times a day")["prn_cap_per_day"], 3)
        self.assertEqual(_sched("SOS max 2")["prn_cap_per_day"], 2)
        self.assertEqual(_sched("0-0-1 SOS")["kind"], "prn")

    # TestParseFrequencyUnknown
    def test_unknown(self):
        self.assertFalse(_sched("")["read"])
        self.assertFalse(_sched("take with water")["read"])

    # TestUnitsPerDose (the Even port, plus the field parser)
    def test_units_per_dose(self):
        self.assertEqual(units_per_dose("1 tablet"), 1.0)
        self.assertEqual(units_per_dose("2 caps"), 2.0)
        self.assertEqual(units_per_dose(""), 1.0)
        self.assertEqual(units_per_dose("1-0-1"), 1.0)
        self.assertEqual(units_per_dose("2 tsp"), 1.0)
        self.assertEqual(units_per_dose("10ml (2 tsp)"), 1.0)
        self.assertEqual(units_per_dose("2 tablet"), 2.0)
        self.assertEqual(parse_dosage("2 caps")["amount"], 2)
        self.assertEqual(parse_dosage("2 tablet")["amount"], 2)

    # TestStrengthTokenToMg
    def test_strength_token_to_mg(self):
        self.assertEqual(strength_token_to_mg("325mg"), 325.0)
        self.assertEqual(strength_token_to_mg("650 MG"), 650.0)
        self.assertEqual(strength_token_to_mg("1 g"), 1000.0)
        self.assertEqual(strength_token_to_mg("500mcg"), 0.5)
        self.assertIsNone(strength_token_to_mg("abc"))

    # TestMoleculesOfAlignsCombinationStrengths
    def test_combination_alignment(self):
        m = parse_med({"generic": "Aceclofenac+Paracetamol+Serratiopeptidase", "brand": "Zerodol-SP",
                       "strength": "100mg+325mg+15mg", "dosage": "1 tab", "frequency": "1-0-1"})
        self.assertEqual(_ing(m, "paracetamol")["strength_value"], 325)
        self.assertEqual(_ing(m, "aceclofenac")["strength_value"], 100)
        self.assertEqual(_ing(m, "paracetamol")["daily_amount"], 650)

    # TestMoleculesOfParentheticalStrengthList
    def test_parenthetical_strength_list(self):
        m = parse_med({"generic": "Dicyclomine+Paracetamol (20Mg+500Mg)", "brand": "Cyclopam",
                       "strength": "20MG+500MG", "dosage": "1 tablet", "frequency": "1-0-1"})
        self.assertEqual(_ing(m, "paracetamol")["strength_value"], 500)
        self.assertEqual(len(m["ingredients"]), 2)

    # misaligned parts: Even leaves the strength unread; so do we, with a reason
    def test_misaligned_parts_unreadable(self):
        m = parse_med({"generic": "A+B+C", "strength": "5mg+10mg", "dosage": "1 tab", "frequency": "OD"})
        self.assertTrue(all(i["daily_amount"] is None for i in m["ingredients"]))
        self.assertIn("2 strength parts for 3 ingredients", m["ingredients"][0]["amount_reason"])

    # TestCaseAParacetamolStacking: 1950 + 975 + 1500 = 4425 mg
    def test_case_a_paracetamol_stacking(self):
        meds = [
            {"generic": "Paracetamol", "brand": "Dolo 650", "strength": "650mg", "dosage": "1 tab", "frequency": "1-1-1"},
            {"generic": "Mefenamic Acid+Paracetamol", "brand": "Meftal-Forte", "strength": "500mg+325mg",
             "dosage": "1 tab", "frequency": "1-1-1"},
            {"generic": "Chlorpheniramine Maleate+Paracetamol+Phenylephrine", "brand": "Sinarest New",
             "strength": "2mg+500mg+10mg", "dosage": "1 tablet", "frequency": "1-1-1"},
        ]
        self.assertEqual(round(_aggregate(meds, "paracetamol")), 4425)

    # TestSosOnlyExceedanceIsASofterAdvisory: the SOS line adds nothing to the fixed total
    def test_sos_adds_no_daily_amount(self):
        meds = [
            {"generic": "Paracetamol", "strength": "650mg", "dosage": "1 tab", "frequency": "1-1-1"},
            {"generic": "Paracetamol", "strength": "1000mg", "dosage": "1 tab", "frequency": "sos max TID"},
        ]
        self.assertEqual(_aggregate(meds, "paracetamol"), 1950)
        sos = parse_med(meds[1])
        self.assertEqual(sos["schedule"]["kind"], "prn")
        self.assertEqual(sos["schedule"]["prn_cap_per_day"], 3)
        self.assertIn("PRN", sos["ingredients"][0]["amount_reason"])

    # TestSameMoleculeWithinCeilingIsInformational: 1000 + 650
    def test_same_molecule_two_products(self):
        meds = [
            {"generic": "Paracetamol", "strength": "500mg", "dosage": "1 tab", "frequency": "1-0-1"},
            {"generic": "Aceclofenac+Paracetamol", "strength": "100mg+325mg", "dosage": "1 tab", "frequency": "1-0-1"},
        ]
        self.assertEqual(_aggregate(meds, "paracetamol"), 1650)

    # TestMetforminStackWithinAndOverCeiling
    def test_metformin_stack(self):
        within = [{"generic": "Metformin", "strength": "500mg", "dosage": "1 tab", "frequency": "OD"},
                  {"generic": "Metformin", "strength": "500mg", "dosage": "1 tab", "frequency": "0-0-1"}]
        self.assertEqual(_aggregate(within, "metformin"), 1000)
        over = [{"generic": "Metformin", "strength": "750mg", "dosage": "1 tab", "frequency": "BD"},
                {"generic": "Metformin", "strength": "1000mg", "dosage": "1 tab", "frequency": "BD"}]
        self.assertEqual(_aggregate(over, "metformin"), 3500)

    # TestNaproxenFirstDayCeiling / Etoricoxib: single-line daily amounts + duration
    def test_single_line_amounts_and_duration(self):
        r = parse_med({"generic": "Naproxen", "strength": "1250mg", "dosage": "1 tab", "frequency": "OD", "duration": "1 day"})
        self.assertEqual((r["ingredients"][0]["daily_amount"], r["duration_days"]), (1250, 1))
        r = parse_med({"generic": "Etoricoxib", "strength": "120mg", "dosage": "1 tab", "frequency": "OD"})
        self.assertEqual(r["ingredients"][0]["daily_amount"], 120)

    # TestParseDurationDaysSharedParser (days None where Even returns -1)
    def test_duration_parser(self):
        for s, d in [("5 days", 5), ("1 week", 7), ("1 month", 30), ("30 days", 30), ("3 months", 90)]:
            self.assertEqual(parse_duration(s)["days"], d, s)
        for s in ["to continue", "sos", "when needed", "", "3 more days"]:
            self.assertIsNone(parse_duration(s)["days"], s)
        self.assertFalse(parse_duration("3 more days")["read"])
        self.assertTrue(parse_duration("to continue")["read"])
        self.assertEqual(parse_duration("to continue")["kind"], "open_ended")

    # TestSyrupVolumeIsNeverATabletCount: the volume is a volume (Even: excluded; we compute mL x mg/mL)
    def test_syrup_volume_is_not_a_tablet_count(self):
        d = parse_dosage("10ml (2 tsp)")
        self.assertEqual((d["form"], d["amount"], d["unit"]), ("volume", 10, "ml"))
        m = parse_med({"brand": "Ascoril D Plus Syrup", "strength": "5mg+2mg+10mg", "dosage": "10ml (2 tsp)", "frequency": "1-0-1"})
        self.assertTrue(all(i["daily_amount"] is None for i in m["ingredients"]))  # plain strength + volume: refuse
        # TestPaediatricSuspensionIsExcluded: 250mg/5ml, 5ml QID is 1000 mg/day, not Even's tablet-model 5000
        c = parse_med({"generic": "Paracetamol", "brand": "Calpol 250mg Paediatric Suspension",
                       "strength": "250mg/5ml", "dosage": "5 ml", "frequency": "1-1-1-1"})
        self.assertEqual(c["ingredients"][0]["daily_amount"], 1000)
        self.assertEqual(c["ingredients"][0]["per_ml"], 50)


class EvenDisagreements(unittest.TestCase):
    """Cases where we deliberately differ from dose_aggregation.go.  See REPORT.md."""

    def test_once_a_week_is_weekly_not_daily(self):  # Even ParseFrequency: 1/day via keyword "once"
        r = _sched("once a week")
        self.assertEqual((r["kind"], r["per_week"], r["doses_per_day"]), ("weekly", 1, None))
        m = parse_med({"generic": "Alendronate", "strength": "70mg", "dosage": "1 tab", "frequency": "once a week"})
        self.assertIsNone(m["ingredients"][0]["daily_amount"])
        self.assertEqual(m["ingredients"][0]["per_week_amount"], 70)

    def test_fraction_grid(self):  # Even's gridRe reads "1/2-0-1/2" as 2-0-1 = 3
        self.assertEqual(_sched("1/2-0-1/2")["doses_per_day"], 1)
        self.assertEqual(_sched("0.5")["doses_per_day"], 0.5)
        self.assertEqual(_sched("1/2-0-1")["doses_per_day"], 1.5)

    def test_alternate_days(self):  # Even: Unknown
        r = _sched("On alternate days")
        self.assertEqual((r["kind"], r["interval_days"]), ("alternate_days", 2))

    def test_bare_strength_number_is_unreadable(self):  # Even: bare number = mg
        self.assertFalse(parse_strength("5")["read"])
        self.assertEqual(strength_token_to_mg("5"), 5.0)  # the Go helper itself is ported unchanged

    def test_count_over_20_is_unreadable(self):  # Even: silently 1
        self.assertFalse(parse_dosage("30")["read"])
        self.assertEqual(units_per_dose("30"), 1.0)

    def test_daily_keyword(self):  # Even: Unknown
        self.assertEqual(_sched("daily")["doses_per_day"], 1)


class Fields(unittest.TestCase):
    def test_frequency_forms(self):
        cases = {
            "1-1-1-1": ("regular", 4), "1,1,1": ("regular", 3), "2-0-2": ("regular", 4), "1--0-1": ("regular", 2),
            "1-o-1": ("regular", 2), "1-0-1 before food": ("regular", 2), "1-1-1-": ("regular", 3),
            "Weekly once": ("weekly", None), "once a week (Sundays)": ("weekly", None),
            "Thrice a week": ("weekly", None), "twice weekly": ("weekly", None), "once a month": ("periodic", None),
            "SOS ( As required)": ("prn", None), "AFTER EACH LOOSE MOTION OR VOMIT": ("prn", None),
            "FOR FEVER": ("prn", None), "stat": ("stat", None), "IV STAT": ("stat", None),
            "6 hourly": ("regular", 4), "at night": ("regular", 1), "ONCE AT NIGHT FOR RUNNY NOSE": ("regular", 1),
            "2 TIMES A DAY- 10 MIN BEFORE FOOD": ("regular", 2), "TID three times a day": ("regular", 3),
        }
        for f, (k, n) in cases.items():
            r = _sched(f)
            self.assertEqual(r["kind"], k, f)
            if n is not None:
                self.assertEqual(r["doses_per_day"], n, f)
        self.assertEqual(_sched("Thrice a week")["per_week"], 3)
        self.assertEqual(_sched("Mon wed fri")["per_week"], 3)

    def test_frequency_unreadable_has_reason(self):
        for f in ["", "?", "as advised", "1-0-1 for 5 days then 0-0-1 for 5 days", "1-0-0 from monday to friday",
                  "0-01", "1-0-1 TWICE A WEEK", "12 units at 9pm", "5 days"]:
            r = _sched(f)
            self.assertFalse(r["read"], f)
            self.assertEqual(r["kind"], "unreadable")
            self.assertTrue(r["reason"])

    def test_frequency_ranges(self):
        r = _sched("2-3 TIMES A DAY")
        self.assertEqual((r["doses_min"], r["doses_max"], r["doses_per_day"]), (2, 3, None))
        r = _sched("every 4-6 hours")
        self.assertEqual((r["doses_min"], r["doses_max"]), (4, 6))

    def test_slot_units(self):
        r = _sched("0-0-10ml")
        self.assertEqual((r["slot_unit"], r["slot_total"], r["doses_per_day"]), ("ml", 10, 1))

    def test_dosage_forms(self):
        self.assertEqual(parse_dosage("1 tab")["amount"], 1)
        self.assertEqual(parse_dosage("Tablet")["amount"], 1)
        self.assertEqual(parse_dosage("1/2 tablet")["amount"], 0.5)
        self.assertEqual(parse_dosage("1.5 ML")["amount"], 1.5)
        self.assertEqual(parse_dosage("2 tsp")["amount"], 10)
        self.assertEqual(parse_dosage("40MG")["form"], "mass")
        self.assertEqual(parse_dosage("100-150 ML")["form"], "range")
        self.assertEqual(parse_dosage("As directed")["form"], "as_directed")
        self.assertEqual(parse_dosage("0-0-1")["form"], "misfiled_frequency")
        self.assertFalse(parse_dosage("30")["read"])

    def test_strength_forms(self):
        p = parse_strength("5mg+10mg")["parts"]
        self.assertEqual([(x["value"], x["unit"]) for x in p], [(5, "mg"), (10, "mg")])
        for s in ("60K", "60000IU", "60000 iu"):
            x = parse_strength(s)["parts"][0]
            self.assertEqual((x["value"], x["unit"]), (60000, "iu"), s)
        x = parse_strength("500mcg")["parts"][0]
        self.assertEqual((x["value"], x["unit"]), (0.5, "mg"))
        x = parse_strength("1 g")["parts"][0]
        self.assertEqual((x["value"], x["unit"]), (1000, "mg"))
        c = parse_strength("30mg/5ml+1mg/5ml")["parts"]
        self.assertEqual([x["per_ml"] for x in c], [6, 0.2])
        self.assertEqual(parse_strength("2.5 MG- 5 ML")["parts"][0]["per_ml"], 0.5)
        self.assertEqual(parse_strength("2% w/v")["parts"][0]["per_ml_mg"], 20)
        self.assertFalse(parse_strength("5")["read"])
        self.assertFalse(parse_strength("")["read"])

    def test_combination_split_rule(self):
        # no generic: ingredients come from the strength parts, names unknown
        m = parse_med({"brand": "Montek LC Tablet", "strength": "5mg+10mg", "frequency": "0-0-1", "dosage": "1 tablet"})
        self.assertEqual([i["daily_amount"] for i in m["ingredients"]], [5, 10])
        self.assertEqual([i["name"] for i in m["ingredients"]], [None, None])
        # one strength for a 2-ingredient generic: unreadable, not guessed
        m = parse_med({"generic": "A+B", "strength": "500mg", "frequency": "OD", "dosage": "1 tab"})
        self.assertTrue(all(i["daily_amount"] is None for i in m["ingredients"]))

    def test_liquid_concentration(self):
        m = parse_med({"brand": "Lupituss CPM Syrup", "strength": "20mg/5ml+4mg/5ml", "dosage": "5ML", "frequency": "1-1-1"})
        self.assertEqual([i["daily_amount"] for i in m["ingredients"]], [60, 12])
        m = parse_med({"brand": "x syrup", "strength": "30mg/5ml", "dosage": "10 ml", "frequency": "1-0-1"})
        self.assertEqual(m["ingredients"][0]["daily_amount"], 120)
        m = parse_med({"brand": "x syrup", "strength": "30mg/5ml", "frequency": "1-0-1"})
        self.assertIsNone(m["ingredients"][0]["daily_amount"])  # no volume: not guessed

    def test_weekly_and_prn_have_no_daily_amount(self):
        m = parse_med({"brand": "Uprise-D3 60K Capsule", "strength": "60K", "dosage": "1 capsule", "frequency": "Weekly once"})
        i = m["ingredients"][0]
        self.assertEqual((i["daily_amount"], i["per_week_amount"], i["amount_unit"]), (None, 60000, "iu"))
        for f in ("SOS", "stat", "after each loose motion"):
            m = parse_med({"strength": "500mg", "dosage": "1 tab", "frequency": f})
            self.assertIsNone(m["ingredients"][0]["daily_amount"], f)
            self.assertTrue(m["ingredients"][0]["amount_reason"], f)

    def test_aliases_emr(self):
        a = parse_med({"brand_name": "B", "generic_molecule": "Paracetamol", "strength": "500mg", "dosage": "2 tab",
                       "frequency": "1-0-1", "duration_days": "5 days", "route_of_administration": "oral", "drug_code": "D1"})
        b = parse_med({"brand": "B", "generic": "Paracetamol", "strength": "500mg", "dosage": "2 tab",
                       "frequency": "1-0-1", "duration": "5 days", "route": "oral", "drug_code": "D1"})
        self.assertEqual(a, b)
        self.assertEqual((a["ingredients"][0]["daily_amount"], a["duration_days"], a["route"], a["drug_code"]), (2000, 5, "oral", "D1"))
        c = parse_med({"generic_name": "Paracetamol", "strength": "500mg", "frequency": "OD"})
        self.assertEqual(c["ingredients"][0]["name"], "Paracetamol")

    def test_never_raises(self):
        for f in [None, {}, {"strength": None, "frequency": 3, "dosage": 1.5}, {"strength": "+++", "generic": "+"},
                  {"frequency": "\x00––", "duration": "9" * 400}]:
            parse_med(f)

    def test_slot_amounts_with_count_is_ambiguous(self):
        m = parse_med({"strength": "10mg", "dosage": "2 tablets", "frequency": "2-0-2"})
        self.assertIsNone(m["ingredients"][0]["daily_amount"])
        m = parse_med({"strength": "10mg", "dosage": "1 tablet", "frequency": "2-0-2"})
        self.assertEqual(m["ingredients"][0]["daily_amount"], 40)


if __name__ == "__main__":
    unittest.main()
