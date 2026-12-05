"""Patient fields of the request, the eGFR calculation (parity with the reference calculation), "needs <input>",
check_sentence rules, and no call to another system at run time."""
import json
import socket
import unittest
from unittest import mock

from engine import egfr
from engine.dosing import Advisor, parse_context

ADVISOR = Advisor()
RULES = [r for rs in ADVISOR._by_mol.values() for r in rs]

# parity cases: (age, creatinine mg per dL, sex, weight kg) -> (CKD-EPI 2021, Cockcroft-Gault, stage)
PARITY = [
    ((60, 1.0, "male", 72), (86.2, 80.0, "G2")),
    ((60, 1.0, "female", 72), (64.5, 68.0, "G2")),
    ((30, 0.7, "female", 55), (119.2, 102.0, "G1")),
    ((75, 1.8, "male", 60), (38.8, 30.1, "G3b")),
    ((82, 1.4, "female", 48), (37.6, 23.5, "G3b")),
    ((50, 4.5, "male", 70), (15.1, 19.4, "G4")),
    ((68, 6.0, "female", None), (7.1, None, "G5")),
    ((45, 0.9, "male", None), (107.3, None, "G1")),
]


class Egfr(unittest.TestCase):
    def test_parity_cases(self):
        for (age, scr, sex, wt), (ckd, cg, stage) in PARITY:
            got = egfr.ckd_epi_2021(age, scr, sex)
            self.assertEqual((got, egfr.cockcroft_gault(age, wt, scr, sex), egfr.stage(got)), (ckd, cg, stage),
                             (age, scr, sex, wt))

    def test_stage_cut_points(self):
        for v, want in ((90, "G1"), (89.9, "G2"), (60, "G2"), (59.9, "G3a"), (45, "G3a"), (44.9, "G3b"),
                        (30, "G3b"), (29.9, "G4"), (15, "G4"), (14.9, "G5")):
            self.assertEqual(egfr.stage(v), want, v)

    def test_rounding_is_half_away_from_zero(self):
        self.assertEqual((egfr.round1(0.25), egfr.round1(2.25), egfr.round1(-0.25)), (0.3, 2.3, -0.3))
        self.assertEqual((egfr.umol_to_mgdl(88.4), egfr.umol_to_mgdl(150)), (1.0, 1.7))


class Context(unittest.TestCase):
    BASE = {"age_years": 60, "sex": "male", "serum_creatinine": {"value": 1.0, "unit": "mg/dL", "date": "2026-11-30"}}

    def report(self, ctx):
        return ADVISOR.advise([], ctx)[1]

    def test_egfr_without_weight(self):
        k = self.report(self.BASE)["kidney_function"]
        self.assertEqual((k["ckd_epi_2021"], k["stage"], k["cockcroft_gault"], k["conservative"]),
                         (86.2, "G2", None, 86.2))
        self.assertEqual((k["needs"], k["serum_creatinine_date"]), (["needs weight"], "2026-11-30"))

    def test_both_with_weight(self):
        k = self.report(dict(self.BASE, weight_kg=72))["kidney_function"]
        self.assertEqual((k["ckd_epi_2021"], k["cockcroft_gault"], k["conservative"], k["needs"]),
                         (86.2, 80.0, 80.0, []))

    def test_no_creatinine(self):
        k = self.report({"age_years": 60, "sex": "male", "weight_kg": 72})["kidney_function"]
        self.assertIsNone(k["ckd_epi_2021"])
        self.assertEqual(k["needs"], ["needs serum creatinine"])

    def test_supplied_egfr_lower_wins_and_both_are_shown(self):
        k = self.report(dict(self.BASE, egfr=25))["kidney_function"]
        self.assertEqual((k["used_for_rules"]["value"], k["supplied"], k["ckd_epi_2021"]), (25.0, 25.0, 86.2))
        k = self.report(dict(self.BASE, egfr=120))["kidney_function"]
        self.assertEqual((k["used_for_rules"]["value"], k["supplied"]), (86.2, 120.0))

    def test_child_is_not_calculated(self):
        k = self.report(dict(self.BASE, age_years=10, weight_kg=30))["kidney_function"]
        self.assertEqual((k["ckd_epi_2021"], k["cockcroft_gault"]), (None, None))

    def test_implausible_creatinine_is_not_used(self):
        for v in (0.08, 150):
            p, notes = parse_context(dict(self.BASE, serum_creatinine=v))
            self.assertNotIn("egfr", p, v)
            self.assertTrue(notes)

    def test_other_fields_accepted_and_not_echoed_in_notes(self):
        r = self.report({"potassium": 5.4, "sodium": 131, "height_cm": 170,
                         "diagnoses": [{"code": "N18.4"}, "PRIVATEWORDS", {"code": "nonsense"}],
                         "vitals": {"systolic_bp": 150, "diastolic_bp": 90, "heart_rate": 55}})
        self.assertEqual((r["used"]["potassium"], r["used"]["sodium"], r["used"]["diagnoses_read"]), (5.4, 131.0, 2))
        self.assertEqual(r["used"]["vitals"]["heart_rate"], 55.0)
        self.assertNotIn("PRIVATEWORDS", json.dumps(r))
        self.assertTrue(any("not used by any rule yet" in n for n in r["notes"]))

    def test_junk_never_raises(self):
        for ctx in ({"diagnoses": "x"}, {"diagnoses": [1, None]}, {"vitals": [1]}, {"vitals": {"heart_rate": "fast"}},
                    {"potassium": 10 ** 400}, {"serum_creatinine": {"value": 10 ** 400}},
                    {"serum_creatinine": {"value": 1, "date": "yesterday"}}):
            self.assertTrue(parse_context(ctx)[1], ctx)


class Needs(unittest.TestCase):
    def advise(self, name, ctx=None):
        mol = next(r["mol_id"] for r in RULES if r["molecule"] == name)
        return ADVISOR.advise([{"line_id": "a", "ingredients": [{"mol_id": mol, "name": name}]}], ctx)[0]

    def test_no_creatinine_needs_egfr(self):
        got = self.advise("metformin", {"age_years": 60, "sex": "male"})
        self.assertIn("needs eGFR", {e["needs"] for e in got})
        e = next(e for e in got if e["needs"] == "needs eGFR")
        self.assertIn("serum_creatinine", e["missing_fields"])

    def test_every_check_sentence_rule_is_shown_whatever_the_patient(self):
        marked = [r for r in RULES if r["action"] == "check_sentence"]
        self.assertEqual(len(marked), 26)
        lines = [{"line_id": "L%d" % m, "ingredients": [{"mol_id": m}]} for m in sorted({r["mol_id"] for r in marked})]
        for ctx in (None, {"age_years": 3}, {"age_years": 90, "egfr": 5, "crcl": 5, "child_pugh": "C"},
                    {"age_years": 40, "egfr": 120, "child_pugh": "A"}):
            got = [e for e in ADVISOR.advise(lines, ctx)[0] if e["action"] == "check_sentence"]
            self.assertEqual(len(got), 26, ctx)
            self.assertEqual({(e["status"], e["needs"], e["patient_value"]) for e in got},
                             {("check_sentence", None, None)})
            self.assertTrue(all(e["evidence_quote"] for e in got))


class NoOtherSystem(unittest.TestCase):
    def test_advice_opens_no_connection(self):
        boom = mock.Mock(side_effect=AssertionError("network call"))
        with mock.patch.object(socket.socket, "connect", boom), mock.patch.object(socket, "getaddrinfo", boom):
            lines = [{"line_id": "L%d" % m, "ingredients": [{"mol_id": m}]} for m in sorted(ADVISOR._by_mol)]
            ADVISOR.advise(lines, {"age_years": 70, "sex": "female", "weight_kg": 50, "serum_creatinine": 2})
        boom.assert_not_called()


if __name__ == "__main__":
    unittest.main()
