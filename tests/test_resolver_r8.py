""": C1 no fuzzy molecule, C2 brand-family collapse, C3 shadow entities, C4 bare 'insulin'.
Runs on the table in DDI_TABLE_DIR / data/tables/CURRENT; skipped when none is published."""
import unittest

import resolver
from tests.resolver_testlib import discover_table

TABLE = discover_table()


def names(x):
    return {i["name"] for i in x["ingredients"]}


@unittest.skipIf(TABLE is None, "no real DDI table published yet")
class Round8(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = resolver.load(TABLE)

    def test_c1_no_fuzzy_molecule(self):
        for t in ("INSUGEN 30/70", "paracetmol", "telmisartn", "Rivaroxiban + Paracetamol", "AMONG", "ABHOPE"):
            x = self.r.resolve(t)
            self.assertNotIn("fuzzy", [i["match"] for i in x["ingredients"]], t)
        x = self.r.resolve("paracetmol")
        self.assertEqual((x["status"], x["ingredients"], x["unresolved_reason"]), ("unresolved", [], "no_match"))
        self.assertNotIn("diosmin", names(self.r.resolve("INSUGEN 30/70")))

    def test_c2_variant_lines_never_collapse_to_a_subset(self):
        full = {"ZERODOL MR": {"aceclofenac", "tizanidine"}, "DEPLATT CV": {"aspirin", "clopidogrel", "atorvastatin"},
                "TELMA CT": {"telmisartan", "chlorthalidone"}, "OLVANCE H": {"olmesartan", "hydrochlorothiazide"},
                "PREGABA D": {"pregabalin", "duloxetine"}, "MIRAGO S": {"mirabegron", "solifenacin"},
                "HIFENAC P": {"aceclofenac", "acetaminophen"}, "MEFTAL SPAS": {"dicyclomine", "mefenamate"},
                "SYNCAPONE": {"carbidopa", "levodopa", "entacapone"}, "TELMAXX": {"telmisartan", "metoprolol"}}
        for t, want in full.items():
            x = self.r.resolve(t)
            if x["status"] == "resolved":
                self.assertTrue(names(x) >= want or not (names(x) < want), (t, names(x)))
                self.assertFalse(names(x) < want, (t, names(x)))       # never a strict subset
            else:
                self.assertEqual(x["unresolved_reason"], "ambiguous", t)
                self.assertTrue(x.get("candidates"), t)

    def test_c2_ambiguous_family_lists_candidates(self):
        x = self.r.resolve("SYNCAPONE")
        self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "ambiguous"))
        self.assertIn(["carbidopa", "levodopa", "entacapone"], x["candidates"])
        self.assertEqual(self.r.resolve("Telma H")["status"], "resolved")

    def test_c2_plain_brand_still_resolves(self):
        base = {i["mol_id"] for i in self.r.resolve("paracetamol")["ingredients"]}
        for t in ("Dolo 650",):
            self.assertEqual({i["mol_id"] for i in self.r.resolve(t)["ingredients"]}, base, t)
        # res11d (C): the bare stem 'Crocin' names a family (Advance, Pain Relief, Cold & Flu Max) whose sets differ
        x = self.r.resolve("Crocin")           # also "Crocin 500 tab" (a bare stem + form + a strength no sibling carries)
        self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "ambiguous"))

    def test_c3_shadow_entities_do_not_hide_anchored(self):
        for t in ("XARELTO", "DOFAQ", "KENADION", "HUMINSULIN", "ACTRAPID", "MIXTARD 30 HM", "SEROFLO AUTOHALER 250",
                  "LUPRIDE DEPOT", "XOLINIC", "RAZO D", "VELOZ D", "AVIL INJ"):
            x = self.r.resolve(t)
            if x["status"] == "resolved":
                for i in x["ingredients"]:
                    self.assertTrue(i["has_pairs"] or i["mol_status"] != "name_only", (t, i["name"]))
            else:
                self.assertIn(x["unresolved_reason"], ("name_only_no_pairs", "ambiguous", "no_match"), t)
        self.assertEqual(names(self.r.resolve("XARELTO")), {"rivaroxaban"})
        self.assertEqual(self.r.resolve("XOLINIC")["unresolved_reason"], "name_only_no_pairs")

    def test_c4_bare_insulin_next_to_named_insulin(self):
        x = self.r.resolve("insulin -NOVORAPID FLEXPEN")
        self.assertEqual(len(x["ingredients"]), 1)
        self.assertIn("aspart", x["ingredients"][0]["name"])


if __name__ == "__main__":
    unittest.main()
