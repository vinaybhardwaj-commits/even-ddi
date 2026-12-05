"""The signed limits on predicted interactions: never above major + avoid; laboratory data only never above moderate."""
import copy
import json
import os
import unittest

from engine import predicted
from tests.test_no_internal_strings import hits

POLICY = predicted.load()


def raw(name):
    with open(os.path.join(predicted.HERE, name), encoding="utf-8") as f:
        return json.load(f)


class Limits(unittest.TestCase):
    def test_nothing_exceeds_major_avoid(self):
        for g in predicted.GRADES:
            for a in predicted.ACTIONS + ("contraindicated", "do not use", None):
                for lab in (False, True):
                    got = POLICY.cap(g, a, lab)
                    self.assertLessEqual(predicted.GRADES.index(got["grade"]), predicted.GRADES.index("major"))
                    self.assertLessEqual(predicted.GRADES.index(got["grade"]), predicted.GRADES.index(g))
                    self.assertIn(got["action"], predicted.ACTIONS)
                    self.assertTrue(got["predicted"])

    def test_contraindicated_becomes_major_avoid(self):
        got = POLICY.cap("contraindicated", "contraindicated")
        self.assertEqual((got["grade"], got["action"], got["capped"]), ("major", "avoid", True))

    def test_laboratory_data_only(self):
        for g in ("major", "contraindicated"):
            got = POLICY.cap(g, "avoid", True)
            self.assertEqual((got["grade"], got["action"], got["confidence"], got["alert_text"]),
                             ("moderate", "review", "low", "laboratory data only"))
        self.assertEqual(POLICY.cap("minor", "monitor", True)["grade"], "minor")

    def test_unknown_input_refused(self):
        for args in (("severe", "avoid"), ("major", "avoid", "yes")):
            self.assertRaises(predicted.PolicyError, POLICY.cap, *args)


class Data(unittest.TestCase):
    def test_120_signed_rules_all_within_limits(self):
        self.assertEqual(len(POLICY.rules), 120)
        for r in POLICY.rules.values():
            self.assertTrue(r["signed_on"])
            for t in [r] + r["tiers"]:
                self.assertIn(t["grade"], ("none", "minor", "moderate", "major"), r["rule_id"])

    def test_orchestrator_rulings_present(self):
        def tiers(rid):
            return {t["case"]: (t["grade"], t["action"]) for t in POLICY.rules[rid]["tiers"]}
        by = {rid.split(";")[0]: rid for rid in POLICY.rules}
        self.assertEqual(tiers(by["PD-NEPH-02"]), {"over 65, eGFR <60 or dehydrated": ("major", "avoid"),
                                                   "none of these": ("major", "review")})
        self.assertEqual(tiers(by["PKE-PRODRUG-01"])["weak inhibitor"], ("moderate", "review"))
        self.assertEqual(tiers(by["PKE-NTI-01"])["strong or moderate inducer"], ("major", "avoid"))

    def test_loosened_data_is_refused(self):
        p, m, x = raw("predicted_policy.json"), raw("predicted_matrix.json"), raw("predicted_modifiers.json")
        for pid, key, val in (("POL-CEILING", "max_predicted_grade", "contraindicated"),
                              ("POL-INVITRO", "max_grade", "major"),
                              ("POL-ONE-STEP-CAP", "max_total_patient_factor_step_up", 2),
                              ("POL-NO-BLANKET-STEPDOWN", "blanket_step_down", True)):
            bad = copy.deepcopy(p)
            next(x for x in bad["policies"] if x["id"] == pid)["rule"][key] = val
            self.assertRaises(predicted.PolicyError, predicted.Policy, bad, m, x)
        bad = copy.deepcopy(m)
        bad["rules"][0]["grade"] = "contraindicated"
        self.assertRaises(predicted.PolicyError, predicted.Policy, p, bad, x)
        bad = copy.deepcopy(m)
        lab = next(r for r in bad["rules"] if "INVITRO" in r["rule_id"])
        lab["grade"] = "major"
        self.assertRaises(predicted.PolicyError, predicted.Policy, p, bad, x)

    def test_shipped_data_holds_no_internal_string(self):
        got = hits({"p": raw("predicted_policy.json"), "m": raw("predicted_matrix.json"),
                    "x": raw("predicted_modifiers.json")})
        # signed wording writes "level/INR" and the like, which the walker takes for paths; nothing else may be found
        self.assertEqual([h for h in got if " (path): " not in h], [])


def rid(prefix):
    return next(r for r in POLICY.rules if r.split(";")[0] == prefix)


OLD = {"age_years": 80, "egfr": 25, "crcl": 25, "sex": "female", "potassium": 3.0, "vitals": {"heart_rate": 40}}
YOUNG = {"age_years": 30, "egfr": 100, "crcl": 110, "sex": "male", "potassium": 4.0, "vitals": {"heart_rate": 70}}


class Executed(unittest.TestCase):
    def test_no_rule_ever_exceeds_the_ceiling_with_every_modifier_true(self):
        for r, rule in POLICY.rules.items():
            fact = {"modifiers": {m["modifier"]: True for m in POLICY.modifiers.get(r, [])},
                    "effects": ["sedation", "bleeding", "QT"], "anticoagulant_pair": True}
            for case in [None] + [t["case"] for t in rule["tiers"]]:
                got = POLICY.grade(r, dict(fact, case=case) if case else fact, OLD)
                self.assertLessEqual(predicted.GRADES.index(got["grade"]), predicted.GRADES.index("major"), r)
                if "INVITRO" in r:
                    self.assertLessEqual(predicted.GRADES.index(got["grade"]), predicted.GRADES.index("moderate"))
                    self.assertNotEqual(got["action"], "avoid")

    def test_label_wins(self):
        self.assertEqual(POLICY.grade(rid("PKE-1A2-01"), {"label_entry": True}, OLD),
                         {"predicted": False, "superseded_by_label": True})

    def test_patient_factors_add_one_step_in_total(self):
        r = rid("PDA-ACH-CHEI")
        base = predicted.GRADES.index(POLICY.rules[rid("PDA-ACH-CHEI")]["grade"])
        got = POLICY.grade(r, {"effects": ["anticholinergic"], "anticoagulant_pair": True,
                                                 "modifiers": {"Trospium": False}}, OLD)
        self.assertEqual(predicted.GRADES.index(got["grade"]), base + 1)
        self.assertGreater(len(got["applied"]), 1, r)

    def test_vancomycin_piptazobactam(self):
        r = rid("PDA-NEPH-VANC-PTZ")
        self.assertEqual(POLICY.grade(r, {}, OLD)["grade"], "major")
        got = POLICY.grade(r, {}, YOUNG)
        self.assertEqual((got["grade"], got["action"]), ("moderate", "monitor"))
        self.assertEqual(got["needs"], ["Sepsis", "Dehydration", "Recent contrast"])
        self.assertIn("eGFR <60", POLICY.grade(r, {}, {})["needs"])

    def test_trospium_steps_down(self):
        got = POLICY.grade(rid("PDA-ACH-CHEI"), {"modifiers": {"Trospium": True}}, YOUNG)
        self.assertEqual(got["grade"], "minor")

    def test_nsaid_triple_whammy_ruling(self):
        r = next(x for x, v in POLICY.rules.items()
                 if [t["case"] for t in v["tiers"]][:1] == ["over 65, eGFR <60 or dehydrated"])
        self.assertEqual(POLICY.grade(r, {}, OLD)["action"], "avoid")
        young = POLICY.grade(r, {"modifiers": {"Dehydration": False}}, YOUNG)
        self.assertEqual((young["grade"], young["action"]), ("major", "review"))
        self.assertIn("over 65, eGFR <60 or dehydrated", POLICY.grade(r, {}, {})["needs"])

    def test_potassium_tier_from_the_request(self):
        r = rid("PD-K-01")
        self.assertEqual(POLICY.grade(r, {}, dict(YOUNG, potassium=5.4))["grade"], "major")
        self.assertEqual(POLICY.grade(r, {}, YOUNG)["grade"], "moderate")

    def test_boosting(self):
        fact = {"deliberate_boosting": True, "victim_antiretroviral": True, "perpetrator": "ritonavir"}
        r = rid("PKE-1A2-01")
        self.assertEqual(POLICY.grade(r, fact, OLD)["grade"], "none")
        for k, v in (("victim_antiretroviral", False), ("deliberate_boosting", False), ("perpetrator", "itraconazole")):
            self.assertNotEqual(POLICY.grade(r, dict(fact, **{k: v}), OLD)["grade"], "none")

    def test_clearance_share_age_and_kidney(self):
        r = rid("PKE-1A2-01")
        self.assertEqual(POLICY.grade(r, {"affected_clearance_fraction": 0.2}, YOUNG)["grade"], "moderate")
        self.assertEqual(POLICY.grade(r, {"affected_clearance_fraction": 0.3}, YOUNG)["grade"], "major")
        r = rid("PKE-1A2-02")                       # an enzyme rule: age alone never steps it up
        self.assertEqual(POLICY.grade(r, {"effects": ["QT"]}, OLD)["grade"], "moderate")
        self.assertEqual(POLICY.grade(r, {"kidney_group": "metformin"}, OLD)["grade"], "major")
        self.assertIn("kidney impairment: metformin", POLICY.grade(r, {"kidney_group": "metformin"}, {})["needs"])

    def test_laboratory_data_assigns_no_strength_class(self):
        self.assertRaises(predicted.PolicyError, POLICY.grade, rid("PKE-PRODRUG-01"),
                          {"case": "strong inhibitor", "in_vitro_only": True}, {})

    def test_a_misspelt_input_is_refused(self):
        for fact in ({"in_vitro": True}, {"modifiers": {"Age over sixty": True}}, {"case": "no such"}):
            self.assertRaises(predicted.PolicyError, POLICY.grade, rid("PKE-1A2-01"), fact, {})


if __name__ == "__main__":
    unittest.main()
