"""Round 3 (REFUTATION-RESOLVER r1 F1-F5 + nits).  Fixture tests; the real-table twins are in test_resolver_real."""
import unittest

import resolver
from tests.resolver_testlib import FIXTURE


def names(x):
    return [i["name"] for i in x["ingredients"]]


class Fix1(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = resolver.load(FIXTURE)

    def test_f1_salt_with_pairs_is_kept(self):
        i = self.r.resolve("Potassium chloride")["ingredients"][0]
        self.assertEqual((i["name"], i["has_pairs"], i.get("salt_stripped")), ("potassium chloride", True, None))
        i = self.r.resolve("cefoperazone sodium")["ingredients"][0]     # salt mol without pairs -> parent with pairs
        self.assertEqual((i["name"], i.get("salt_stripped")), ("cefoperazone", True))

    def test_f2_anchored_no_pairs_is_not_rerouted(self):
        i = self.r.resolve("Bimekizumab")["ingredients"][0]
        self.assertEqual((i["name"], i["has_pairs"], i["match"], i["mol_status"]), ("bimekizumab", False, "exact_alias", "anchored_rxnorm"))
        self.assertNotIn("fuzzy_from_no_data_mol", i)
        self.assertEqual(self.r.resolve("Rivaroxiban")["ingredients"][0]["name"], "rivaroxaban")
        self.assertEqual(self.r.resolve("Propranlol")["ingredients"][0]["name"], "propranolol")

    def test_f3_form_word_beats_skin_rule(self):
        x = self.r.resolve("Dextromethorphan+Paracetamol+Menthol syrup")
        self.assertEqual((x["form"], x["route"], x["form_source"]), ("syrup", "oral", "text"))
        x = self.r.resolve("Paracetamol+Menthol tab")
        self.assertEqual((x["form"], x["route"], x["form_source"]), ("tablet", "oral", "text"))
        x = self.r.resolve("Menthol+Paracetamol+Amoxicillin")           # mostly systemic: no skin rule, no form
        self.assertEqual((x["form"], x["route"], x["form_source"]), (None, None, None))
        x = self.r.resolve("Diclofenac+Menthol")                        # no form word, no item: the rule
        self.assertEqual((x["form"], x["route"], x["form_source"]), ("topical", "topical", "ingredient_rule"))
        for t, f in (("paracetamol suspension", "suspension"),
                     ("paracetamol drops", "drops"), ("paracetamol elixir", "elixir"), ("paracetamol granules", "granules"),
                     ("paracetamol linctus", "syrup")):
            x = self.r.resolve(t)
            self.assertEqual((x["form"], x["route"]), (f, "oral"), t)

    def test_f4_brand_fuzzy_needs_the_head_word(self):
        x = self.r.resolve("ASTYMIN FORTE CAP")
        self.assertEqual(x["status"], "unresolved")
        self.assertNotIn("betamethasone", names(x))
        self.assertEqual(self.r.resolve("Stemn Forte")["status"], "unresolved")      # brand fuzzy is OFF (round 4)
        self.assertEqual(self.r.resolve("Zzemin Forte")["status"], "unresolved")

    def test_nits(self):
        x = self.r.resolve("Miconazole oral gel")
        self.assertEqual((x["form"], x["route"]), ("oral gel", "oral"))
        for t in ("Cream", "Amp", "Tab", "Tablets", "500 mg"):
            x = self.r.resolve(t)
            self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "empty"), t)
        x = self.r.resolve("Ecosprin and Paracetamol")                  # brand family inside a combination part
        self.assertEqual(sorted(names(x)), ["aspirin", "paracetamol"])
        self.assertEqual(self.r.resolve("Eye gel")["unresolved_reason"], "non_drug")


class Fix2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = resolver.load(FIXTURE)

    def test_g1_no_generic_text_inference(self):
        for t in ("Menthol+Paracetamol+Amoxicillin", "Paracetamol 500 mg BD", "paracetamol", "Diclofenac 50 mg"):
            x = self.r.resolve(t)
            self.assertEqual((x["form"], x["route"], x["form_source"]), (None, None, None), t)
        x = self.r.resolve("SINAREST SYP")                       # a matched formulary item still supplies its form
        self.assertEqual((x["form"], x["route"], x["form_source"]), ("syrup", "oral", "formulary_item"))
        x = self.r.resolve("x", code="F011")
        self.assertEqual((x["form"], x["form_source"]), ("syrup", "formulary_item"))

    def test_g2_injection_words_beat_solution(self):
        for t in ("Diclofenac solution for injection", "Diclofenac 2% solution inj", "Diclofenac injection solution",
                  "Diclofenac solution vial", "Diclofenac iv solution", "Diclofenac infusion", "Diclofenac amp"):
            x = self.r.resolve(t)
            self.assertEqual(x["form"], "injection", t)
            self.assertIn(x["route"], ("parenteral", "iv"), t)
        self.assertEqual(self.r.resolve("Diclofenac solution for injection")["route"], "parenteral")
        x = self.r.resolve("Diclofenac 2% solution")
        self.assertEqual((x["form"], x["route"]), ("solution", None))
        x = self.r.resolve("Diclofenac oral solution")
        self.assertEqual((x["form"], x["route"]), ("solution", "oral"))
        x = self.r.resolve("Diclofenac drops")
        self.assertEqual((x["form"], x["route"]), ("drops", "oral"))
        self.assertEqual(self.r.resolve("Diclofenac eye drops")["route"], "ophthalmic")

    def test_g3_brand_fuzzy_off_and_suggestions(self):
        x = self.r.resolve("Stemn Forte")
        self.assertEqual((x["status"], x["unresolved_reason"], x["ingredients"]), ("unresolved", "no_match", []))
        self.assertEqual(x["suggestions"], ["stemin forte"])
        self.assertEqual(self.r.resolve("Stemin Forte")["ingredients"][0]["name"], "betamethasone")   # exact brand
        self.assertNotIn("suggestions", self.r.resolve("zzzzzzzz9"))
        # generic-name typos still work
        self.assertEqual(self.r.resolve("paracetmol")["ingredients"][0]["match"], "fuzzy")

    def test_g3_brand_without_ingredients(self):
        x = self.r.resolve("Orphanbrand Tablet")
        self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "brand_without_ingredients"))
        x = self.r.resolve("Paracetamol + Orphanbrand Tablet")
        self.assertEqual(x["unresolved_reason"], "brand_without_ingredients")

    def test_nit_mouthwash_is_a_form(self):
        x = self.r.resolve("Chlorhexidine mouthwash")
        self.assertNotIn("mouthwash", [i["name"].lower() for i in x["ingredients"]])
        self.assertEqual(self.r.resolve("Paracetamol mouthwash")["form"], "mouth wash")


class Fix2Item6(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = resolver.load(FIXTURE)

    def test_kind_words_are_kept(self):
        x = self.r.resolve("Paracetamol", form="nasal spray", route="nasal")
        self.assertEqual((x["form"], x["route"], x["form_source"]), ("nasal spray", "nasal", "request"))
        for text, form, route in (("Paracetamol nasal spray", "nasal spray", "nasal"), ("Paracetamol eye drops", "eye drops", "ophthalmic"),
                                  ("Paracetamol ear drops", "ear drops", "otic"), ("Paracetamol nasal drops", "nasal drops", "nasal"),
                                  ("Paracetamol mouth wash", "mouth wash", None), ("Paracetamol mouthwash", "mouth wash", None),
                                  ("Paracetamol oral gel", "oral gel", "oral"), ("Paracetamol vaginal cream", "vaginal cream", "vaginal")):
            x = self.r.resolve(text)
            self.assertEqual((x["form"], x["route"]), (form, route), text)
            self.assertNotEqual(x["form"], "spray")


if __name__ == "__main__":
    unittest.main()
