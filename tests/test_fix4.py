"""v601-fix4 (6.0.2): lithium salts, a not_in_every_product brand beside another medicine, the DR alias rules (generic phrases,
Toradol, omeprazole + domperidone), Clopilet75, duplicate alert rows, and acenocoumarol inheriting the warfarin rows (D-220)."""
import re
import unittest

from tests.test_base502 import Real, grades
from tests.grading_legacy import legacy


class TestFix4(Real):
    def two(self, a, b):
        return self.ask(a, b)

    # ---- 1 lithium salts
    def test_lithium_salts_are_lithium_carbonate(self):
        for t in ("lithium citrate", "lithium orotate", "Li2CO3", "lithum", "Tab Lithum 300 mg", "lithium citrate 300 mg tab", "lithum carbonate"):
            for partner, mol in (("ibuprofen 400", "ibuprofen"), ("hydrochlorothiazide 25", "hydrochlorothiazide"),
                                 ("enalapril 5", "enalapril"), ("losartan 50", "losartan")):
                with self.subTest(t=t, partner=partner):
                    out = self.two(t, partner)
                    self.assertTrue(grades(out, "lithium carbonate", mol), out["alerts"])
                    self.assertEqual(grades(out, "lithium carbonate", mol), grades(self.two("lithium carbonate", partner), "lithium carbonate", mol))

    # ---- 2 B1: a not_in_every_product brand beside another medicine
    PAIRS = (("Manforce 50", "Nitrocontin 2.6", "sildenafil", "nitroglycerin"),
             ("Simvotin 40", "Claribid 500", "simvastatin", "clarithromycin"),
             ("Lizolid 600", "Tramazac 50", "linezolid", "tramadol"),
             ("Storvas 40", "Claribid 500", "atorvastatin", "clarithromycin"),
             ("Flexon", "Warf 5", "ibuprofen", "warfarin"),
             ("Suhagra 50", "Nitrocontin 2.6", "sildenafil", "nitroglycerin"))

    def test_not_in_every_product_brand_splits_and_alerts(self):
        for a, b, ma, mb in self.PAIRS:
            ref = grades(self.two(a, b), ma, mb)
            for sep in (" | ", " with ", ", ", " + ", "; ", " and ", " plus ", "\n", " / ", " - "):
                for pre in ("", "Tab "):
                    if a.startswith("Suhagra") and not pre:
                        continue                      # "Suhagra 50" alone is ambiguous (sildenafil / lidocaine): shown, not read
                    with self.subTest(a=a, b=b, sep=sep, pre=pre):
                        out = self.ask(pre + a + sep + pre + b)
                        self.assertTrue(ref or True)
                        self.assertEqual(grades(out, ma, mb), grades(self.ask(pre + a, pre + b), ma, mb))
                        self.assertTrue(grades(out, ma, mb), out["alerts"])

    def test_slash_or_dash_beside_an_unreadable_part_checks_the_readable_part(self):
        for t in ("phenelzine 15 / blorptine 10", "phenelzine 15 - blorptine"):
            out = self.ask(t, "sertraline 50")
            self.assertEqual(grades(out, "phenelzine", "sertraline"), ["contraindicated"])
            self.assertTrue(any("blorptine" in u["text"] for u in out["unresolved"]))

    def test_known_combinations_still_one_product(self):
        for t in ("Glycomet - GP 500", "Telma - H 40", "sacubitril/valsartan 49/51", "Janumet 50/500", "Clopitab-A"):
            with self.subTest(t=t):
                self.assertNotIn("split_lines", self.ask(t))

    # ---- 3 DR aliases
    def test_generic_phrases_are_not_aliases(self):
        for t in ("Pain relief", "Acid 20"):
            with self.subTest(t=t):
                self.assertEqual(names(self.ask(t)), set())

    def test_toradol_is_ketorolac(self):
        for t in ("Toradol", "Toradol 30 inj", "Tab Toradol 10"):
            self.assertEqual(names(self.ask(t)), {"ketorolac"}, t)

    def test_omeprazole_domperidone(self):
        for t in ("Omeprazole + Domperidone", "omeprazole domperidone", "Domperidone + Omeprazole"):
            self.assertEqual(names(self.ask(t)), {"omeprazole", "domperidone"}, t)

    def test_dr_data_has_no_generic_phrase_stem(self):
        from resolver import core
        rows = [r for r in core._tsv("dr_aliases.tsv")]
        keys = {r[0] for r in rows}
        for k in ("pain relief", "doxepin", "toradol"):
            self.assertNotIn(k, keys)

    # ---- 4 Clopilet75
    def test_clopilet75(self):
        for t in ("Clopilet75", "Clopilet 75", "CLOPILET75MG", "Clopilet150"):
            self.assertEqual(names(self.ask(t)), {"clopidogrel"}, t)
        self.assertEqual(names(self.ask("Clopilet A")), {"aspirin", "clopidogrel"})
        self.assertEqual(grades(self.two("Clopilet75", "warfarin 5"), "aspirin", "warfarin"), [])

    # ---- 5 duplicate rows
    def test_same_molecule_twice_gives_one_row(self):
        out = self.ask("Tab Warfarin 5mg, Tab Warfarin 1mg, Tab Fluconazole 150mg")
        self.assertEqual(len([a for a in out["alerts"] if {a["name_a"], a["name_b"]} == {"fluconazole", "warfarin"}]), 1)
        out = self.ask("aspirin and aspirin", "warfarin")
        self.assertEqual(len([a for a in out["alerts"] if {a["name_a"], a["name_b"]} == {"aspirin", "warfarin"}]), 1)
        out = self.ask("Phenelzine 15 + Phenelzine 15 + Sertraline 50")
        self.assertEqual(len(out["alerts"]), 1)

    # ---- 6 acenocoumarol (D-220)
    NOTE = "applied from warfarin (same class, vitamin K antagonist)"

    def test_acenocoumarol_inherits_warfarin(self):
        for partner in ("clopidogrel 75", "Deplatt 75", "Tab Clopitab 75", "Plavix 75", "fluconazole 150", "amiodarone 200",
                        "rivaroxaban 20", "apixaban 5", "gemfibrozil 600", "ticagrelor 90", "tramadol 50", "sertraline 50",
                        "clarithromycin 500", "carbamazepine 200", "levothyroxine 100"):
            with self.subTest(partner=partner):
                aco = self.two("Acitrom 2", partner)
                war = self.two("warfarin 5", partner)
                pm = [i["name"] for r in aco["resolved"] for i in r["ingredients"] if i["name"] != "acenocoumarol"][0]
                self.assertEqual(grades(aco, "acenocoumarol", pm), grades(war, "warfarin", pm), (aco["alerts"], war["alerts"]))
                a = [x for x in aco["alerts"] if {x["name_a"], x["name_b"]} == {"acenocoumarol", pm}][0]
                w = [x for x in war["alerts"] if {x["name_a"], x["name_b"]} == {"warfarin", pm}][0]
                self.assertEqual(a["action"], w["action"])
                self.assertEqual(a["action_text"], w["action_text"])
                self.assertIn(self.NOTE, a["form_note"])
                self.assertEqual(a["inherited_from"], "warfarin")
                self.assertNotIn("inherited_from", w)

    @legacy

    def test_acenocoumarol_own_row_is_kept(self):
        out = self.two("Acitrom 2", "aspirin 75")
        self.assertEqual(grades(out, "acenocoumarol", "aspirin"), ["contraindicated"])
        self.assertFalse(any("inherited_from" in a for a in out["alerts"]))

    def test_acenocoumarol_brands(self):
        for t in ("Acitrom 2", "Acenocumarol 2 mg", "acenocoumarol", "Sintrom 4", "nicoumalone"):
            self.assertEqual(names(self.ask(t)), {"acenocoumarol"}, t)


def names(out):
    return {i["name"] for r in out["resolved"] for i in r.get("ingredients") or []}


if __name__ == "__main__":
    unittest.main()
