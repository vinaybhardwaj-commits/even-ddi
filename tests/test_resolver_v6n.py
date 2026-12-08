"""v6n: the name rescue (resolver/v6n.py): release / product words, a salt beside the generic, a brand beside its
generic, a brand with a bare number, the components of a combination.  Runs on the real table; skipped without one."""
import unittest

import resolver
from resolver import v6n
from tests.resolver_testlib import discover_table

TABLE = discover_table()


class Words(unittest.TestCase):
    def test_release_words(self):
        t, got = v6n._drop_release("diclofenac delayed release 75 mg")
        self.assertEqual(t, "diclofenac 75 mg")
        self.assertEqual(got, ["delayed release"])
        self.assertEqual(v6n._drop_release("lamotrigine dt 50mg")[0], "lamotrigine 50mg")
        self.assertEqual(v6n._drop_release("lamotrigine 50mg"), (None, []))

    def test_salt_words_only_beside_a_name(self):
        self.assertEqual(v6n._drop_salt("pravastatin calcium 40 mg")[0], "pravastatin 40 mg")
        self.assertEqual(v6n._drop_salt("escitalopram hydrobromide 10 mg")[0], "escitalopram 10 mg")
        self.assertEqual(v6n._drop_salt("calcium carbonate"), (None, []))      # nothing but ions: no medicine left
        self.assertEqual(v6n._drop_salt("calcium"), (None, []))


@unittest.skipIf(TABLE is None, "no real table")
class Rescue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)
        cls._scope = v6n.active(True)           # the rescue is a V6-path change; these tests are the V6 path
        cls._scope.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls._scope.__exit__(None, None, None)

    def test_off_switch_no_rescue_outside_v6(self):
        with v6n.active(False):
            r = self.R.resolve("diclofenac delayed release 75 mg")
        self.assertEqual(r["status"], "unresolved", r)
        self.assertFalse(v6n.is_active() is False)

    def names(self, text):
        r = self.R.resolve(text)
        return r, sorted(i["name"] for i in r["ingredients"])

    def test_release_and_product_words_after_a_generic(self):
        for text, mol in (("diclofenac delayed release 75 mg", "diclofenac"),
                          ("carbamazepine controlled release 200 mg", "carbamazepine"),
                          ("tapentadol extended release 100 mg", "tapentadol"), ("lamotrigine DT 50mg", "lamotrigine"),
                          ("diclofenac depot", "diclofenac"), ("metformin plus", "metformin")):
            r, names = self.names(text)
            self.assertEqual((r["status"], names), ("resolved", [mol]), (text, r))
            self.assertTrue(r["ignored_words"], (text, r))

    def test_plus_says_a_second_ingredient_may_be_meant(self):
        r, _ = self.names("metformin plus")
        self.assertIn("plus", [u["text"] for u in r["unchecked_parts"]])

    def test_salt_ester_hydrate_beside_the_generic(self):
        for text, mol in (("pravastatin calcium 40 mg", "pravastatin"), ("escitalopram hydrobromide 10 mg", "escitalopram"),
                          ("erythromycin estolate 500 mg", "erythromycin")):
            r, names = self.names(text)
            self.assertEqual((r["status"], names), ("resolved", [mol]), (text, r))

    def test_a_salt_word_does_not_turn_an_ion_into_a_medicine(self):
        for text in ("calcium estolate", "magnesium estolate 10 mg", "sodium chloride estolate"):
            self.assertEqual(self.R.resolve(text)["status"], "unresolved", text)

    def test_brand_beside_its_generic(self):
        r, names = self.names("Zocor simvastatin 20 mg")
        self.assertEqual((r["status"], names), ("resolved", ["simvastatin"]), r)
        r, names = self.names("Prozac fluoxetine 20 mg")             # a word the table does not hold is never a brand
        self.assertEqual((r["status"], r["unresolved_reason"]), ("unresolved", "no_match"), r)
        r, names = self.names("Paracetamol blorp")
        self.assertEqual(r["status"], "unresolved", r)

    def test_a_brand_beside_another_drug_stays_unread(self):
        r, names = self.names("Zocor warfarin 20 mg")
        self.assertNotIn("simvastatin", names, r)

    def test_brand_with_a_bare_number(self):
        for text, mol in (("Zocor 20", "simvastatin"), ("Clavix 75", "clopidogrel"), ("Betaloc 50", "metoprolol"),
                          ("Zocon 150", "fluconazole"), ("Allegra 120", "fexofenadine"), ("Zifi 200", "cefixime")):
            r, names = self.names(text)
            self.assertEqual((r["status"], names), ("resolved", [mol]), (text, r))
            self.assertEqual(r["unit_assumed"], "mg")

    def test_an_abbreviation_with_a_number_stays_could_not_check(self):
        for text in ("NAC SR 100", "Tab AZT 500", "Tab Rpm 5mg", "Tab Pio 15mg", "Inj Dex 4mg"):
            r, _ = self.names(text)
            self.assertEqual((r["status"], r["unresolved_reason"]), ("unresolved", "ambiguous"), (text, r))

    def test_a_strength_chain_needs_two_numbers_joined(self):
        r, _ = self.names("Inj Iron S 100mg in 100ml NS")
        self.assertEqual(r["status"], "unresolved", r)

    def test_a_bare_number_no_product_holds_stays_ambiguous(self):
        r, names = self.names("Zocor 25")
        self.assertEqual((r["status"], r["unresolved_reason"], names), ("unresolved", "ambiguous", []), r)
        self.assertTrue(r["candidate_sets"])
        r, _ = self.names("Taxim 200")                      # cefotaxime and cefixime both: never guessed
        self.assertEqual(r["status"], "unresolved", r)

    def test_a_line_that_resolved_is_not_touched(self):
        for text in ("Zocor 20 mg", "tacrolimus XL", "diclofenac SR", "metformin forte", "pravastatin 40 mg"):
            on = self.R.resolve(text)
            v6n.ENABLED = False
            try:
                off = self.R.resolve(text)
            finally:
                v6n.ENABLED = True
            self.assertEqual(on, off, text)

    def test_components_of_a_combination(self):
        r, names = self.names("Rosuvastatin+asprin Capsule 10mg+75mg")
        self.assertEqual((r["status"], names), ("resolved", ["rosuvastatin"]), r)
        self.assertEqual([(u["text"], u["reason"]) for u in r["unchecked_parts"]],
                         [("asprin", "combination_component_unresolved")])
        r, names = self.names("pregabalin nt 75/10")
        self.assertEqual((r["status"], names), ("resolved", ["pregabalin"]), r)
        self.assertEqual([u["text"] for u in r["unchecked_parts"]], ["nt"])

    def test_no_reading_without_a_generic(self):
        for text in ("Cetaphil Pro Oil Control Moisturizing Lotion", "Vicks Vaporub", "Montair LC Kid Strawberry Tablet DT 2.5mg+4mg",
                     "Knoll ORS Sachet", "The Ordinary Niacinamide 10% + Zinc 1%"):
            r = self.R.resolve(text)
            v6n.ENABLED = False
            try:
                off = self.R.resolve(text)
            finally:
                v6n.ENABLED = True
            self.assertEqual(r, off, text)

    def test_the_item_code_keeps_its_own_read(self):
        r = self.R.resolve("diclofenac delayed release 75 mg", code="no-such-code")
        self.assertEqual(r["status"], "resolved", r)


if __name__ == "__main__":
    unittest.main()
