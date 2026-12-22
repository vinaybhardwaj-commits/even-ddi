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

    def test_fix21_a_nitrate_spray_is_never_emptied(self):
        for t, mol in (("Angised Spray", "nitroglycerin"), ("Angispan Spray", "nitroglycerin"), ("Nitrocontin Spray", "nitroglycerin"),
                       ("Isordil Spray", "isosorbide dinitrate"), ("Nitrogard Spray", "nitroglycerin"), ("Nitrocin Spray", "nitroglycerin"),
                       ("Nitrolingual Spray", "nitroglycerin"), ("GTN Spray", "nitroglycerin"), ("Sorbitrate Spray", "isosorbide dinitrate")):
            with self.subTest(t=t):
                self.assertIn(mol, self.names(t))

    def test_fix21_the_nitrate_guard_covers_every_skin_word(self):
        for w in ("Gel", "Cream", "Topical Spray"):
            with self.subTest(word=w):
                self.assertIn("nitroglycerin", self.names("Angised " + w))

    @unittest.skipUnless(os.environ.get("DDI_DR_CONSTITUENTS"), "set DDI_DR_CONSTITUENTS to the DR constituent file")
    def test_fix21_a_gel_dr_knows_reads_dr_composition(self):
        for t in ("Ack Ack Gel", "Dion Gel"):
            with self.subTest(t=t):
                got = self.names(t)
                self.assertIn("diclofenac", got)
                self.assertFalse({"serratiopeptidase", "acetaminophen"} & got)

    @unittest.skipUnless(os.environ.get("DDI_DR_CONSTITUENTS"), "set DDI_DR_CONSTITUENTS to the DR constituent file")
    def test_fix21_a_spray_dr_knows_never_takes_the_tablet(self):
        self.assertNotIn("dapoxetine", self.names("Long Drive Spray"))


@unittest.skipUnless(TABLE and (Path(TABLE) / "RELEASE.json").is_file() and os.environ.get("DDI_DR_CONSTITUENTS"),
                     "set DDI_TABLE_DIR and DDI_DR_CONSTITUENTS")
class RouteCarry(unittest.TestCase):
    """fix 22: a line the gate emptied keeps its skin route when its composition comes from DR."""

    @classmethod
    def setUpClass(cls):
        from api.lib import open_checker
        cls.C = open_checker(os.environ["DDI_TABLE_DIR"])
        cls.R = cls.C.service.resolver

    def check(self, text):
        out = self.C.check({"items": [{"text": text, "line_id": "L0"}, {"text": "Tab Lithium 300mg", "line_id": "L1"}]})
        majors = [a for a in out.get("alerts", []) if a.get("grade") == "major"]
        return out["resolved"][0], majors

    def test_the_spray_lines_are_skin_lines_and_capped(self):
        for t in ("Systaflam Spray", "Raligesic Spray"):
            with self.subTest(t=t):
                line, majors = self.check(t)
                self.assertIn("diclofenac", {i["name"] for i in line["ingredients"]})
                self.assertEqual(line["route"], "topical")
                self.assertEqual(majors, [])

    def test_lines_that_are_not_skin_lines_get_no_topical_route(self):
        for t in ("Rexol Mouth Gel", "Rexol Dental Gel", "Nitrocin Spray", "Nitrolingual Spray", "GTN Spray", "Sorbitrate Spray",
                  "Digene Gel"):
            with self.subTest(t=t):
                self.assertNotEqual(self.R.resolve(t).get("route"), "topical")

    def test_a_gate_emptied_spray_with_no_dr_composition_is_unchanged(self):
        r = self.R.resolve("Chymera Spray")
        self.assertEqual((r["status"], r["form"], r["route"]), ("unresolved", "spray", None))

    def test_fix23_a_gate_emptied_line_needs_dr_evidence_of_a_skin_product(self):
        for t in ("Capsy 50mg Gel", "Tridolo Gel", "Tofadoz Gel", "Tofadoz 20mg Gel", "Tiraj 0.5% Gel", "EV Active Gel",
                  "Prostium E 0.06% Gel", "Minagest Gel", "Chinvas Gel"):
            with self.subTest(t=t):
                self.assertNotEqual(self.R.resolve(t).get("route"), "topical")

    def test_fix23_the_two_sprays_stay_marked_and_capped(self):
        for t in ("Systaflam Spray", "Raligesic Spray"):
            with self.subTest(t=t):
                self.assertEqual(self.R.resolve(t).get("route"), "topical")
                for partner in ("Tab Lithium 300mg", "Tab Methotrexate 7.5mg"):
                    out = self.C.check({"items": [{"text": t, "line_id": "L0"}, {"text": partner, "line_id": "L1"}]})
                    self.assertEqual([a for a in out.get("alerts", []) if a.get("grade") == "major"], [])

    def test_fix23_nitrate_sprays_stay_contraindicated_with_sildenafil(self):
        for t in ("Nitrocin Spray", "Nitrolingual Spray", "GTN Spray", "Sorbitrate Spray"):
            with self.subTest(t=t):
                out = self.C.check({"items": [{"text": t, "line_id": "L0"}, {"text": "Tab Sildenafil 50mg", "line_id": "L1"}]})
                self.assertTrue([a for a in out.get("alerts", []) if a.get("grade") == "contraindicated"])

    def test_fix24_skin_line_kind_rule(self):
        mol = {n: m for m, n in self.R.names.items()}
        k = lambda form, route, *drugs, amt=None: self.R.skin_line_kind(
            [dict({"mol_id": mol[d]}, **({"dr_amount": amt} if amt else {})) for d in drugs], form, route)
        self.assertTrue(k("powder", "topical", "clotrimazole"))
        self.assertTrue(k("Anti-Fungal Dusting Powder", None, "clotrimazole"))
        self.assertTrue(k("topical solution", None, "diclofenac", amt="1% w/w"))
        self.assertTrue(k("spray", None, "diclofenac", "menthol"))
        self.assertFalse(k("gel", None, "diclofenac", amt="50mg"))            # an absolute per-dose amount
        self.assertFalse(k("gel", None, "capecitabine"))                     # L
        self.assertFalse(k("gel", None, "estradiol"))                        # G03
        self.assertFalse(k("gel", None, "tramadol"))                         # N02A
        self.assertFalse(k("vaginal gel", "topical", "clotrimazole"))        # a way-in word beats the route
        self.assertFalse(k("oral solution", None, "diclofenac"))
        self.assertFalse(k("tablet", None, "diclofenac"))

    def test_fix24_a_catalogue_style_skin_line_is_a_skin_line(self):
        # the shape a client catalogue row gives a line: a skin form and the topical route as client fields
        for form, drug, partner in (("powder", "clotrimazole", "amiodarone"), ("solution", "diclofenac", "lithium")):
            with self.subTest(form=form):
                out = self.C.check({"items": [{"form": form, "route": "topical", "generic_name": drug, "line_id": "L0"},
                                              {"text": partner, "line_id": "L1"}]})
                self.assertEqual(out["resolved"][0]["local_kind"], "skin")
                self.assertEqual([a for a in out["alerts"] if a.get("grade") == "major"], [])
                self.assertEqual(out["suppressed"]["local_route"], 1)

    def test_fix24_a_swallowed_form_gains_nothing(self):
        out = self.C.check({"items": [{"form": "tablet", "generic_name": "diclofenac", "line_id": "L0"}, {"text": "lithium", "line_id": "L1"}]})
        self.assertIsNone(out["resolved"][0]["local_kind"])
        self.assertTrue([a for a in out["alerts"] if a.get("grade") == "major"])

    def test_fix24_skin_lines_of_fix23_keep_their_alerts(self):
        out = self.C.check({"items": [{"text": "Capsy 50mg Gel", "line_id": "L0"}, {"text": "Tab Phenytoin 100mg", "line_id": "L1"}]})
        self.assertIsNone(out["resolved"][0]["local_kind"])
        self.assertTrue([a for a in out["alerts"] if a.get("grade") == "major"])

    def test_the_gated_spray_rule(self):
        mol = {n: m for m, n in self.R.names.items()}
        rule = lambda *n: self.R._gated_spray_is_skin([mol[x] for x in n])
        self.assertTrue(rule("diclofenac", "menthol", "methyl salicylate", "linseed oil"))
        self.assertFalse(rule("menthol", "linseed oil"))                  # no skin drug
        self.assertFalse(rule("diclofenac", "dapoxetine"))                # a swallowed drug
        self.assertFalse(rule("diclofenac", "budesonide"))                # a lung drug, D code or not


if __name__ == "__main__":
    unittest.main()
