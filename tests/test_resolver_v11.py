"""Round 2 / v1.1: topical-ophthalmic-otic forms, ingredient_rule, route vocabulary, salts, no-pair fuzzy, noise."""
import unittest

import resolver
from resolver import normalise as N
from tests.resolver_testlib import FIXTURE


def names(x):
    return [i["name"] for i in x["ingredients"]]


class V11(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = resolver.load(FIXTURE)

    def test_skin_only_ingredient_rule(self):
        for t in ("Diclofenac+Linseed+Menthol+Methyl Salicylate", "Benzyl Nicotinate+Heparin",
                  "Diclofenac+Linseed Oil+Menthol+Methyl Salicylate"):
            x = self.r.resolve(t)
            self.assertEqual(x["status"], "resolved", t)
            self.assertEqual((x["form"], x["route"], x["form_source"]), ("topical", "topical", "ingredient_rule"), t)
        x = self.r.resolve("Diclofenac+Menthol", form="tablet")        # request wins
        self.assertEqual((x["form"], x["form_source"]), ("tablet", "request"))

    def test_eye_and_ear(self):
        x = self.r.resolve("Ciprofloxacin 0.3 %")                      # a bare % never implies an eye drop
        self.assertEqual((x["status"], x["form"], x["route"], x["form_source"]), ("resolved", None, None, None))
        x = self.r.resolve("Ciprofloxacin eye drops")
        self.assertEqual((x["status"], x["form"], x["route"]), ("resolved", "eye drops", "ophthalmic"))
        x = self.r.resolve("Ciprofloxacin ear drops")
        self.assertEqual((x["form"], x["route"]), ("ear drops", "otic"))
        x = self.r.resolve("Ciprofloxacin 500 mg tablet")
        self.assertEqual((x["form"], x["route"]), ("tablet", "oral"))
        self.assertEqual(self.r.resolve("Ciprofloxacin")["form"], None)

    def test_route_vocabulary(self):
        self.assertIsNone(N.canonical_route("parenteral"))
        self.assertEqual(N.canonical_route("inhalation"), "inhaled")
        self.assertEqual(N.canonical_route("intravenous"), "iv")
        self.assertEqual(N.canonical_form("eye"), "ophthalmic")
        self.assertEqual(N.canonical_form("nasal"), "nasal")
        self.assertEqual(N.canonical_form("gel"), "topical")

    def test_release_suffix_is_not_a_combination(self):
        for t in ("Metformin MR", "Metformin SR 500", "metformin XR", "Metformin ER tab", "Metformin ODT", "metformin LA"):
            x = self.r.resolve(t)
            self.assertEqual((x["status"], names(x)), ("resolved", ["metformin"]), t)
        self.assertEqual(self.r.resolve("Metformin MR")["form"], "tablet")
        self.assertEqual(self.r.resolve("Metformin ODT")["form"], "dispersible")
        for t in ("Telmisartan H", "Telmisartan D", "Ecosprin DSR"):          # ingredient-bearing suffix
            self.assertEqual(self.r.resolve(t)["unresolved_reason"], "ambiguous", t)

    def test_noise_before_tiers(self):
        for t in ("Paracetamol 500 mg 1-0-1 after food x 5 days", "tab paracetamol 500mg bd (after food)",
                  "Paracetamol (325Mg) SOS", "Paracetamol 500 mg  TDS before food", "PARACETAMOL tab qty 10",
                  "cap. paracetamol 500mg HS"):
            x = self.r.resolve(t)
            self.assertEqual((x["status"], names(x)), ("resolved", ["paracetamol"]), t)
        self.assertEqual(self.r.resolve("Paracetamol blorp")["status"], "unresolved")     # truly unknown word
        self.assertEqual(self.r.resolve("Dolo 650 tab")["ingredients"][0]["name"], "paracetamol")

    def test_digit_slash_digit_is_not_a_split(self):
        x = self.r.resolve("Paracetamol+Amoxicillin 30/70")
        self.assertEqual(sorted(names(x)), ["amoxicillin", "paracetamol"])

    def test_brackets_do_not_split(self):
        x = self.r.resolve("Paracetamol (500Mg+Amoxicillin)")
        self.assertEqual(x["status"], "resolved")

    def test_salts_parent_first(self):
        x = self.r.resolve("cefoperazone sodium")
        i = x["ingredients"][0]
        self.assertEqual((i["name"], i["has_pairs"], i.get("salt_stripped")), ("cefoperazone", True, True))
        x = self.r.resolve("Diclofenac diethylamine")
        self.assertEqual((names(x), x["ingredients"][0].get("salt_stripped")), (["diclofenac"], True))
        x = self.r.resolve("Paracetamol 500 Mg+Cefoperazone Sodium")
        self.assertIn("cefoperazone", names(x))
        # remainder is not a molecule: keep the full name
        x = self.r.resolve("sodium picosulfate")
        self.assertEqual((names(x), x["ingredients"][0].get("salt_stripped")), (["sodium picosulfate"], None))
        # the salt word alone never resolves anything
        self.assertEqual(self.r.resolve("sodium")["status"], "unresolved")
        # an explicit V link is not overridden by the salt rule
        self.assertEqual(self.r.resolve("estrone sulfate")["ingredients"][0]["match"], "interaction_link")

    def test_no_pairs_fuzzy_upgrade(self):
        x = self.r.resolve("Rivaroxiban")
        i = x["ingredients"][0]
        self.assertEqual((i["name"], i["match"], i["has_pairs"], i["fuzzy_from_no_data_mol"]),
                         ("rivaroxaban", "fuzzy", True, 25))
        self.assertEqual(self.r.resolve("Propranlol")["ingredients"][0]["name"], "propranolol")
        x = self.r.resolve("zzqname")                       # no near candidate: stays, has_pairs false
        i = x["ingredients"][0]
        self.assertEqual((i["name"], i["has_pairs"], i["mol_status"], i["match"]), ("zzqname", False, "name_only", "exact_alias"))
        self.assertNotIn("fuzzy_from_no_data_mol", i)
        self.assertTrue(self.r.resolve("rivaroxaban")["ingredients"][0]["has_pairs"])
        x = self.r.resolve("Rivaroxiban + Paracetamol")      # also inside a combination
        self.assertEqual(sorted(names(x)), ["paracetamol", "rivaroxaban"])
        self.assertEqual(next(i for i in x["ingredients"] if i["name"] == "rivaroxaban")["match"], "fuzzy")

    def test_spelling_from_table_confirmed_fix(self):
        x = self.r.resolve("Torasemide")
        self.assertEqual((names(x), x["ingredients"][0]["match"]), (["torsemide"], "confirmed_fix"))


if __name__ == "__main__":
    unittest.main()
