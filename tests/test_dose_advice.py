"""Patient-parameter dose advice on real shipped rules: fixed requests, no table needed for the unit level."""
import json
import os
import unittest

from engine.dosing import Advisor, cockcroft_gault, parse_context
from tests.test_api_support import real_table
from tests.test_no_internal_strings import hits

ADVISOR = Advisor()
RULES = [r for rs in ADVISOR._by_mol.values() for r in rs]


def ask(name, context=None):
    mol = next(r["mol_id"] for r in RULES if r["molecule"] == name)
    return ADVISOR.advise([{"line_id": "L1", "ingredients": [{"mol_id": mol, "name": name}]}], context)[0]


def pick(entries, **want):
    return [e for e in entries
            if all((e["threshold"]["high"] if k == "high" else e[k]) == v for k, v in want.items())]


class RenalThreshold(unittest.TestCase):
    """pentoxifylline: below CrCl 30, reduce dose."""

    def probe(self, **ctx):
        return pick(ask("pentoxifylline", dict(age_years=60, **ctx)), organ="renal", action="reduce_dose",
                    parameter="CrCl", high=30.0)

    def test_20_meets(self):
        (e,) = self.probe(crcl=20)
        self.assertEqual((e["status"], e["patient_value"]["value"], e["action_value"]), ("applies", 20.0, 400.0))

    def test_30_and_45_do_not(self):
        self.assertEqual(self.probe(crcl=30), [])   # the label says below 30
        self.assertEqual(self.probe(crcl=45), [])

    def test_no_value_is_not_silence(self):
        (e,) = self.probe()
        self.assertEqual((e["status"], e["decided_by"], e["patient_value"]), ("needs_value", ["CrCl"], None))

    def test_egfr_only_is_never_used_as_crcl(self):
        (e,) = self.probe(egfr=20)
        self.assertEqual(e["status"], "measure_differs")
        self.assertIn("measures differ", e["note"])
        self.assertEqual(e["patient_value"]["text"], "eGFR 20.0 mL per min per 1.73 m2")

    def test_calculated_from_creatinine(self):
        (e,) = self.probe(weight_kg=60, sex="female", serum_creatinine=3.0)
        self.assertEqual((e["status"], e["patient_value"]["value"]), ("applies", 18.9))
        self.assertIn("Cockcroft-Gault", e["note"])
        self.assertIn("weight 60 kg", e["note"])


class CockcroftGault(unittest.TestCase):
    def test_hand_worked(self):
        # male, 60 y, 72 kg, 1.0 mg per dL: (140-60) x 72 / (72 x 1.0) = 80; female: 80 x 0.85 = 68
        self.assertAlmostEqual(cockcroft_gault(60, 72, 1.0, "male"), 80.0, places=9)
        self.assertAlmostEqual(cockcroft_gault(60, 72, 1.0, "female"), 68.0, places=9)

    def test_umol(self):
        p, _ = parse_context({"age_years": 60, "weight_kg": 72, "sex": "male",
                              "serum_creatinine": {"value": 88.4, "unit": "µmol/L"}})
        self.assertAlmostEqual(p["crcl"], 80.0, places=9)

    def test_refusals(self):
        for ctx in ({"age_years": 10, "weight_kg": 30, "sex": "male", "serum_creatinine": 1},
                    {"age_years": 60, "weight_kg": 72, "serum_creatinine": 1},
                    {"age_years": 60, "weight_kg": 72, "sex": "male", "serum_creatinine": 150},
                    {"age_years": 60, "weight_kg": 72, "sex": "male", "serum_creatinine": 1, "serum_creatinine_unit": "g"}):
            p, notes = parse_context(ctx)
            self.assertNotIn("crcl", p, ctx)
            self.assertTrue(notes, ctx)

    def test_junk_never_raises(self):
        p, notes = parse_context({"age_years": "old", "crcl": True, "egfr": 10 ** 400, "child_pugh": "Z", "x": 1})
        self.assertEqual(p, {})
        self.assertEqual(len(notes), 5)


class Hepatic(unittest.TestCase):
    """tapentadol: Child-Pugh class C, avoid."""

    def probe(self, **ctx):
        return pick(ask("tapentadol", dict(age_years=50, **ctx)), organ="hepatic", parameter="Child-Pugh",
                    action="avoid")

    def test_a_b_c_missing(self):
        self.assertEqual(self.probe(child_pugh="A"), [])
        self.assertEqual(self.probe(child_pugh="B"), [])
        (c,) = self.probe(child_pugh="C")
        self.assertIn(c["status"], ("applies", "check_sentence"))
        (m,) = self.probe()
        self.assertEqual((m["status"], m["decided_by"]), ("needs_value", ["child_pugh"]))

    def test_score(self):
        self.assertEqual(self.probe(child_pugh=9), [])
        self.assertEqual(len(self.probe(child_pugh=10)), 1)


class NoAdjustment(unittest.TestCase):
    """risedronate: no adjustment at CrCl 30 or more; not recommended below."""

    def test_returned_when_it_applies(self):
        got = ask("risedronate", {"age_years": 70, "crcl": 45})
        (e,) = pick(got, action="no_adjustment", parameter="CrCl")
        self.assertEqual(e["status"], "applies")
        self.assertEqual(pick(got, action="avoid", parameter="CrCl"), [])
        low = ask("risedronate", {"age_years": 70, "crcl": 29})
        self.assertEqual(pick(low, action="no_adjustment", parameter="CrCl"), [])
        self.assertEqual(len(pick(low, action="avoid", parameter="CrCl")), 1)


class AgeGroups(unittest.TestCase):
    def test_child_rule_never_for_an_adult(self):
        self.assertEqual(pick(ask("loperamide", {"age_years": 40}), organ="age", parameter="age_years", high=2.0), [])
        (e,) = pick(ask("loperamide", {"age_years": 1}), organ="age", parameter="age_years", high=2.0)
        self.assertEqual(e["status"], "applies")

    def test_adult_rules_never_applied_to_a_child(self):
        for r in RULES:
            if r["applies_to"] in ("adult", "elderly", "not_stated") and r["organ"] != "age":
                for e in ask(r["molecule"], {"age_years": 6, "crcl": 5, "child_pugh": "C"}):
                    if e["action"] == "check_sentence":  # shown, never applied
                        self.assertEqual(e["status"], "check_sentence")
                    elif e["organ"] != "age" and e["applies_to"] != "child" and e["applies_to"] != "adult_and_child":
                        self.assertIn(e["status"], ("not_for_this_age_group",), (r["molecule"], e))

    def test_no_age_is_flagged(self):
        (e,) = pick(ask("pentoxifylline", {"crcl": 20}), parameter="CrCl", high=30.0, action="reduce_dose")
        self.assertEqual(e["status"], "applies_if_adult")


class EveryRule(unittest.TestCase):
    def test_no_renal_or_hepatic_rule_is_silent_without_values(self):
        got = ADVISOR.advise([{"line_id": "L%d" % m, "ingredients": [{"mol_id": m}]} for m in sorted(ADVISOR._by_mol)])[0]
        self.assertEqual(len(got), len(RULES))
        decided = [e for e in got if e["action"] != "check_sentence"]
        self.assertEqual({e["status"] for e in decided}, {"needs_value"})
        self.assertTrue(all(e["needs"].startswith("needs ") for e in decided))
        self.assertEqual({(e["status"], e["needs"]) for e in got if e["action"] == "check_sentence"},
                         {("check_sentence", None)})

    def test_nothing_outgoing_holds_an_internal_string(self):
        lines = [{"line_id": "L%d" % m, "ingredients": [{"mol_id": m}]} for m in sorted(ADVISOR._by_mol)]
        for ctx in (None, {"age_years": 70, "weight_kg": 60, "sex": "female", "serum_creatinine": 4, "child_pugh": "C"},
                    {"age_years": 5, "egfr": 20, "pregnant": True}, {"crcl": 10, "child_pugh": 6}):
            out, rep = ADVISOR.advise(lines, ctx)
            self.assertEqual(hits({"dose_advice": out, "dose_advice_context": rep}), [])


class ThroughTheApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        table, why = real_table()
        if table is None:
            raise unittest.SkipTest(why)
        from api.serve import load_service
        cls.svc = load_service(table, no_pin=True)

    def post(self, **extra):
        body = dict({"items": [{"line_id": "a", "text": "pentoxifylline"}, {"line_id": "b", "text": "warfarin"}]}, **extra)
        st, out, _ = self.svc.check(json.dumps(body).encode())
        self.assertEqual(st, 200, out.get("error"))
        out.pop("timing_ms")
        return out

    def test_additive_only(self):
        plain = self.post()
        full = self.post(context={"age_years": 60, "crcl": 20})
        self.assertNotIn("dose_advice_context", plain)
        advice, full_advice = plain.pop("dose_advice"), full.pop("dose_advice")
        full.pop("dose_advice_context")
        self.assertEqual(plain, full)
        self.assertEqual({e["status"] for e in advice if e["action"] != "check_sentence"}, {"needs_value"})
        self.assertTrue(pick(full_advice, line_id="a", status="applies", action="reduce_dose"))
        self.assertEqual(hits({"dose_advice": full_advice}), [])


if __name__ == "__main__":
    unittest.main()
