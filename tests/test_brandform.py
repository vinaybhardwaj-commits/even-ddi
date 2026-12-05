"""Strength-tolerant brand reading and "no silent partial read".  Needs the released table (DDI_TABLE_DIR)."""
import unittest

import resolver
from resolver import normalise as N
from resolver.brandform import Line, chain_length
from tests.resolver_testlib import discover_table

TABLE = discover_table()


class Parsing(unittest.TestCase):
    def test_a_strength_chain_is_counted_and_pack_text_is_not(self):
        self.assertEqual(chain_length("rutosin d tablet 48mg+90mg+100mg+50mg"), 4)
        self.assertEqual(chain_length("syp 5mg/5ml+2mg/5ml 100ml"), 2)
        self.assertEqual(chain_length("budecort 1mg respules (2ml each)"), 0)

    def test_name_words_form_and_strength_are_taken_apart(self):
        line = Line(N.fold("Meftal-Spas Tablet 10mg+250mg"))
        self.assertEqual((line.words, line.form), (["meftal", "spas"], "tab"))
        self.assertEqual(Line(N.fold("Ascoril D + Syp")).words, ["ascoril", "d", "plus"])


@unittest.skipIf(TABLE is None, "no real table")
class Reading(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)
        if "metformin" not in cls.R.alias:
            raise unittest.SkipTest("not a table with these names")
        cls.R.warm()
        if "nucoxia mr tablet" not in cls.R.brand_idx:
            raise unittest.SkipTest("not a table with these names")

    def read(self, line):
        r = self.R.resolve(line)
        return r, {i["name"] for i in r["ingredients"]}

    def test_a_held_brand_with_its_form_is_read(self):
        for line, names in (("Nucoxia MR Tablet 60mg+4mg", {"etoricoxib", "thiocolchicoside"}),
                            ("Pulmoclear Tablet 100mg+600mg", {"acetylcysteine", "ambroxol acefyllinate"}),
                            ("Ondem 8 Tablet 8mg", {"ondansetron"}),
                            ("Escitalopram Oxalate 5 Mg Nexito 5 Mg Tab", {"escitalopram"})):
            r, got = self.read(line)
            self.assertEqual((r["status"], got), ("resolved", names), line)

    def test_an_unheld_strength_reads_the_nearest_and_says_so(self):
        r, got = self.read("Gaba Plus 100mg/500mcg Tablet")
        self.assertEqual(got, {"gabapentin", "mecobalamin"})
        self.assertTrue(r["strength_not_matched"])

    def test_another_way_in_is_never_borrowed(self):
        r, got = self.read("Inj dextra 40")
        self.assertEqual((r["status"], got), ("unresolved", set()))

    def test_a_partial_read_says_what_was_not_checked(self):
        for line in ("Rutosin D Tablet", "Rutosin D Tablet 48mg+90mg+100mg+50mg", "Dapanorm Trio Tablet ER",
                     "Ascoril D Junior Cough Syrup", "Mucaine Gel Mint Sugar Free",
                     "Unienzyme Tablet with Activated Charcoal"):
            r, _ = self.read(line)
            self.assertTrue(r.get("unchecked_parts"), line)

    def test_the_named_cases_with_every_ingredient(self):
        self.assertLessEqual({"cyclobenzaprine", "diclofenac"}, self.read("Flexabenz Spray")[1])
        self.assertLessEqual({"bromhexine", "guaifenesin", "terbutaline", "menthol"},
                             self.read("Bro-Zedex Syrup")[1])


if __name__ == "__main__":
    unittest.main()
