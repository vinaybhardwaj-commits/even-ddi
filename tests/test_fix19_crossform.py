"""7.0.3 fix 19 (Addendum D): a local-form line never takes a molecule from a same-brand product that exists only in an oral form."""
import os
import unittest
from pathlib import Path

TABLE = os.environ.get("DDI_TABLE_DIR")


@unittest.skipUnless(TABLE and (Path(TABLE) / "RELEASE.json").is_file(), "set DDI_TABLE_DIR to the real table folder")
class CrossForm(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from resolver.core import load
        cls.R = load(Path(TABLE))

    def names(self, text):
        return {i["name"] for i in self.R.resolve(text).get("ingredients", [])}

    def test_gel_line_never_reads_the_tablet_composition(self):
        for t in ("Rexol Gel", "Rexol + Gel"):
            with self.subTest(t=t):
                self.assertNotIn("acetaminophen", self.names(t))

    def test_the_tablet_still_reads(self):
        self.assertIn("acetaminophen", self.names("Rexol 650mg Tablet"))

    def test_a_brand_with_a_local_product_is_kept(self):
        self.assertIn("diclofenac", self.names("Powergesic Gel"))

    def test_wash_line_does_not_take_a_tablet(self):
        self.assertFalse({"acetaminophen", "diclofenac"} & self.names("V Wash Plus 20ml"))

    def test_fix20_freeflex_emulgel_never_reads_the_tablet(self):
        for code in (None, "clPheLNjQJwdA7wBCB4U"):
            with self.subTest(code=code):
                got = {i["name"] for i in self.R.resolve("Freeflex Emulgel", code=code).get("ingredients", [])}
                self.assertFalse({"diclofenac", "metaxalone"} & got)

    def test_fix20_every_skin_word_guards_the_tablet(self):
        for w in ("Emulgel", "Liniment", "Spray", "Oint", "Topical"):
            with self.subTest(word=w):
                self.assertNotIn("acetaminophen", self.names("Rexol " + w))

    def test_fix20_a_molecule_stem_still_reads_with_the_new_words(self):
        for w in ("Emulgel", "Spray"):
            with self.subTest(word=w):
                self.assertIn("diclofenac", self.names("diclofenac " + w))

    def test_fix20_an_oral_powder_is_not_a_skin_line(self):
        self.assertIn("acetaminophen", self.names("Rexol Powder"))


if __name__ == "__main__":
    unittest.main()
