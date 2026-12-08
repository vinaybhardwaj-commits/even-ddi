""": C1 no fuzzy molecule, C2 brand-family collapse, C3 shadow entities, C4 bare 'insulin'.
Runs on the table in DDI_TABLE_DIR / data/tables/CURRENT; skipped when none is published."""
import unittest

import resolver
from tests.resolver_testlib import discover_table, listed_sets, shared_only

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
        x = self.r.resolve("paracetmol")          # one edit, one drug: read as an assumption, never as fuzzy
        self.assertEqual([i["match"] for i in x["ingredients"]], ["spelling_assumed"])
        x = self.r.resolve("parcetmol")
        self.assertEqual((x["status"], x["ingredients"], x["unresolved_reason"]), ("unresolved", [], "no_match"))
        self.assertNotIn("diosmin", names(self.r.resolve("INSUGEN 30/70")))

    def test_c2_variant_lines_never_collapse_to_a_subset(self):
        full = {"ZERODOL MR": {"aceclofenac", "tizanidine"}, "DEPLATT CV": {"aspirin", "clopidogrel", "atorvastatin"},
                "TELMA CT": {"telmisartan", "chlorthalidone"}, "OLVANCE H": {"olmesartan", "hydrochlorothiazide"},
                "PREGABA D": {"pregabalin", "duloxetine"}, "MIRAGO S": {"mirabegron", "solifenacin"},
                "HIFENAC P": {"aceclofenac", "acetaminophen"}, "MEFTAL SPAS": {"dicyclomine", "mefenamate"},
                "SYNCAPONE": {"carbidopa", "levodopa", "entacapone"}, "TELMAXX": {"telmisartan", "metoprolol"}}
        for t, want in full.items():
            x = self.r._resolve(t)                    # the tiers still never collapse a family to a subset
            shared_only(self, self.r, t)              # r15g: a shared read names every other candidate as unchecked
            if x["status"] == "resolved":
                self.assertTrue(names(x) >= want or not (names(x) < want), (t, names(x)))
                self.assertFalse(names(x) < want, (t, names(x)))       # never a strict subset
            else:
                self.assertEqual(x["unresolved_reason"], "ambiguous", t)
                self.assertTrue(x.get("candidates") or listed_sets(x), t)

    def test_c2_ambiguous_family_lists_candidates(self):
        x = self.r._resolve("SYNCAPONE")
        shared_only(self, self.r, "SYNCAPONE")
        if self.r._brand_sets("syncapone"):     # the table has a product of exactly this name: all of it, never a subset
            self.assertEqual(names(x), {"carbidopa", "levodopa", "entacapone"})
        else:
            self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "ambiguous"))
            self.assertIn(["carbidopa", "levodopa", "entacapone"], x["candidates"])
        self.ambiguous_family_lists_candidates()
        self.assertEqual(self.r.resolve("Telma H")["status"], "resolved")

    def test_c2_plain_brand_still_resolves(self):
        base = {i["mol_id"] for i in self.r.resolve("paracetamol")["ingredients"]}
        for t in ("Dolo 650",):
            self.assertEqual({i["mol_id"] for i in self.r.resolve(t)["ingredients"]}, base, t)
        # res11d (C): the bare stem 'Crocin' names a family (Advance, Pain Relief, Cold & Flu Max) whose sets differ
        shared_only(self, self.r, "Crocin")
        x = self.r._resolve("Crocin")          # also "Crocin 500 tab" (a bare stem + form + a strength no sibling carries)
        own = self.r._brand_sets("crocin")
        if own:                                # the table has a product of exactly this name: its own set
            self.assertEqual([tuple(sorted(i["mol_id"] for i in x["ingredients"]))], own)
        else:
            self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "ambiguous"))
        self.ambiguous_family_lists_candidates()

    def ambiguous_family_lists_candidates(self):
        """A family with no product of the bare name stays ambiguous and lists its readings."""
        self.assertFalse(self.r._brand_sets("fole"))
        x = self.r._resolve("Cap Fole")
        self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "ambiguous"))
        self.assertIn(["fluconazole"], x["candidates"])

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
        x = self.r.resolve("XOLINIC")                     # a label in older tables; later ones hold the real molecule
        if x["status"] == "resolved":
            self.assertEqual(names(x), {"zoledronic acid"})
        else:
            self.assertEqual(x["unresolved_reason"], "name_only_no_pairs")
        r = self.r                                        # and labels this table does hold, picked by that property
        labels = [i for i in sorted(r.item_code.values(), key=lambda i: i.code)
                  if i.mols and i.reason != "non_drug" and i.text.lower() not in r.alias
                  and all(r.status.get(m) == "name_only" and not r.has_pairs(m) for m in i.mols)][:20]
        got = [r.resolve(i.text) for i in labels]
        for x in got:
            self.assertTrue(all(i["has_pairs"] or i["mol_status"] != "name_only" for i in x["ingredients"]), x)
        self.assertTrue(labels)
        self.assertIn("name_only_no_pairs", [x["unresolved_reason"] for x in got])

    def test_c4_bare_insulin_next_to_named_insulin(self):
        x = self.r.resolve("insulin -NOVORAPID FLEXPEN")
        got = names(x)
        self.assertTrue(any("aspart" in n for n in got), x)
        # a table whose formulary item of this very text lists another insulin: both, flagged; else aspart alone
        listed = {self.r.names[m] for i in self.r.item_text.get("insulin novorapid flexpen", ()) for m in i.mols}
        self.assertEqual(got, {n for n in got if "aspart" in n} | listed, x)
        self.assertEqual(len(got), 1 + len({n for n in listed if "aspart" not in n}), x)
        if len(got) > 1:
            self.assertTrue(x.get("sources_disagree"), x)


if __name__ == "__main__":
    unittest.main()
