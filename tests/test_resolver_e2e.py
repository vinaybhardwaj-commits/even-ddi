"""Resolver + engine end to end on a real table: no resolver-invented form may silence an alert (G1/G2)."""
import unittest

import resolver
from tests.resolver_testlib import discover_table

TABLE = discover_table()
try:
    import engine
except Exception:       # engine-v1 not merged
    engine = None
_why = "no real table" if TABLE is None else ("engine package absent" if engine is None else None)
if _why:
    print("test_resolver_e2e: SKIPPED, " + _why)


@unittest.skipIf(_why, _why or "")
class E2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)
        cls.E = engine.load(TABLE)

    def run_pair(self, a, b):
        lines = []
        for i, t in enumerate((a, b)):
            o = self.R.resolve(t)
            lines.append({"line_id": "L%d" % i, "ingredients": o["ingredients"], "form": o["form"],
                          "route": o["route"], "dose": None})
        return self.E.check(lines), lines

    def test_g1_strings_still_alert(self):
        for a, b in (("Tacrolimus 1mg BD", "Clarithromycin 500 mg"), ("Fusidic acid 500 mg", "Atorvastatin 40 mg"),
                     ("Moxifloxacin 400 mg OD", "Amiodarone 200 mg"), ("Omeprazole + Domperidone", "Clopidogrel 75 mg")):
            res, lines = self.run_pair(a, b)
            self.assertIsNone(lines[0]["form"], a)
            self.assertIsNone(lines[0]["route"], a)
            self.assertTrue(res["alerts"], (a, b, res.get("suppressed")))
            self.assertFalse(res.get("suppressed", {}).get("local_route", 0), (a, b))

    def test_h_strings_alert(self):
        for a, b in (("Magnesium sulphate 50% inj", "Nifedipine 10 mg"), ("Premarin 0.625 mg tab", "Rifampicin 450 mg"),
                     ("Aluminium Hydroxide Gel", "Ciprofloxacin 500 mg"), ("Magaldrate gel", "Levothyroxine 100 mcg"),
                     ("Mucaine gel", "Doxycycline 100 mg"), ("Dextromethorphan + Menthol", "Linezolid 600 mg"),
                     ("Diphenhydramine + Menthol", "Alprazolam 0.5 mg"), ("Chlorpheniramine Maleate + Menthol", "Tramadol 50 mg")):
            res, lines = self.run_pair(a, b)
            if a == "Mucaine gel" and not lines[0]["ingredients"]:
                # brand rows (aluminium hydroxide + oxethazaine) and the formulary item (magnesium +
                # aluminium + oxethazaine) disagree -> could not check (never a silent local / no-alert result)
                self.assertEqual(self.R.resolve(a)["unresolved_reason"], "ambiguous")
                continue
            self.assertTrue(res["alerts"], (a, b, lines[0]["form"], lines[0]["route"]))
            self.assertFalse(res.get("suppressed", {}).get("local_route", 0), (a, b))

    def test_g2_injection_not_oral(self):
        res, lines = self.run_pair("Lidocaine solution for injection", "Propranolol 40 mg")
        self.assertEqual((lines[0]["form"], lines[0]["route"]), ("injection", "parenteral"))
        self.assertFalse(res.get("suppressed", {}).get("form_condition_not_met", 0))


if __name__ == "__main__":
    unittest.main()
