import json
import unittest

import resolver
from resolver import normalise as N
from tests.resolver_testlib import FIXTURE


def mols(r):
    return [i["mol_id"] for i in r["ingredients"]]


class ResolverFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = resolver.load(FIXTURE)

    def test_table_id(self):
        self.assertEqual(self.r.table_id, "fixture-resolver-0")

    def test_paracetamol_dolo_crocin_one_molecule(self):
        for t in ("paracetamol", "Paracetamol IP", "Acetaminophen", "Dolo 650", "DOLO-650 tab",
                  "Crocin", "crocin 500 mg tablet", "Calpol"):
            x = self.r.resolve(t)
            self.assertEqual(mols(x), [1], t)
            self.assertEqual(x["status"], "resolved")
        self.assertEqual(self.r.resolve("Dolo 650")["ingredients"][0]["match"], "brand")
        self.assertEqual(self.r.resolve("paracetamol")["ingredients"][0]["match"], "exact_alias")
        self.assertEqual(self.r.resolve("paracetamol")["ingredients"][0]["name"], "paracetamol")

    def test_formulary_code_and_text(self):
        x = self.r.resolve("anything at all", code="f005")
        self.assertEqual((mols(x), x["ingredients"][0]["match"]), ([2, 3], "formulary_code"))
        x = self.r.resolve("AMOX+CLAV 625 TAB")
        self.assertEqual((mols(x), x["ingredients"][0]["match"]), ([2, 3], "formulary_code"))
        x = self.r.resolve("NEOMYCIN OINTMENT")        # item without a code
        self.assertEqual(mols(x), [9])
        self.assertEqual(x["form"], "topical")

    def test_combination_splits(self):
        for t in ("paracetamol + amoxicillin", "Paracetamol & Amoxicillin", "paracetamol, amoxicillin",
                  "paracetamol/amoxicillin", "Paracetamol 500mg and Amoxicillin 250 mg",
                  "tab amoxicillin 500 mg + clavulanic acid 125 mg"):
            x = self.r.resolve(t)
            self.assertEqual(x["status"], "resolved", t)
            self.assertTrue(all(i["match"] == "combination" for i in x["ingredients"]), t)
        self.assertEqual(mols(self.r.resolve("paracetamol + amoxicillin")), [1, 2])
        self.assertEqual(mols(self.r.resolve("telmisartan and hydrochlorothiazide")), [6, 7])
        self.assertEqual(mols(self.r.resolve("syp paracetamol 125mg/5ml + amoxicillin")), [1, 2])

    def test_combination_with_one_bad_part_is_unresolved(self):
        x = self.r.resolve("paracetamol + qqqqqqq")
        self.assertEqual((x["status"], x["ingredients"], x["unresolved_reason"]),
                         ("unresolved", [], "no_match"))

    def test_fdc_suffix_never_guessed(self):
        self.assertEqual(mols(self.r.resolve("Telma H")), [6, 7])          # brand knows it
        self.assertEqual(mols(self.r.resolve("Ecosprin AV")), [4, 5])
        for t in ("Telmisartan H", "Ecosprin DSR", "Telma LS"):
            x = self.r.resolve(t)
            self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "ambiguous"), t)

    def test_fuzzy_lengths(self):
        x = self.r.resolve("paracetmol")                     # 10 chars, 1 edit
        self.assertEqual((x["status"], mols(x)), ("resolved", [1]))       # one edit, one drug: read, and said
        self.assertEqual(x["spelling_assumed"][0]["read_as"], "paracetamol")
        self.assertEqual(mols(self.r.resolve("lithiu")), [19])       # 6 chars, 1 edit
        self.assertEqual(self.r.resolve("senne")["unresolved_reason"], "no_match")   # 5 chars: never fuzzy
        self.assertEqual(self.r.resolve("senn")["status"], "unresolved")
        self.assertEqual(mols(self.r.resolve("ibuprfoen")), [14])               # a swap of neighbours is one edit
        self.assertEqual(self.r.resolve("ibuprfoem")["status"], "unresolved")  # 2 edits: never read
        self.assertEqual(mols(self.r.resolve("neomycin sulphate")), [9])       # exact salt-parent rule, not fuzzy
        self.assertEqual(mols(self.r.resolve("amoxycilin")), [])

    def test_fuzzy_tie_is_ambiguous_not_a_guess(self):
        x = self.r.resolve("nimedipine")
        self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "ambiguous"))
        self.assertEqual(mols(self.r.resolve("nixedipine")), [21])     # one edit off nifedipine only; nimodipine is two

    def test_never_inside_a_word(self):
        self.assertEqual(self.r.resolve("cassenna")["status"], "unresolved")
        self.assertEqual(self.r.resolve("sennaxyz")["status"], "unresolved")
        self.assertEqual(self.r.resolve("tab senna")["ingredients"][0]["mol_id"], 20)

    def test_token_longest(self):
        x = self.r.resolve("Tab Metformin Hydrochloride Prolonged Release 500")
        self.assertEqual((mols(x), x["ingredients"][0]["match"]), ([11], "token_longest"))
        # an unknown extra word must stop it: an ingredient may not be dropped silently
        self.assertEqual(self.r.resolve("metformin hydrochloride mystery")["status"], "unresolved")

    def test_unresolved_is_explicit(self):
        for t, why in (("zzzzzz", "no_match"), ("", "empty"), ("   ", "empty"), ("500 mg bd", "empty"),
                       ("xyloflam", "ambiguous"), ("Doloflam", "ambiguous"), (None, "empty")):
            x = self.r.resolve(t)
            self.assertEqual(x["status"], "unresolved", t)
            self.assertEqual(x["ingredients"], [], t)
            self.assertEqual(x["unresolved_reason"], why, t)
        x = self.r.resolve("paracetamol")
        self.assertIsNone(x["unresolved_reason"])

    def test_formulary_conflict_is_terminal(self):
        x = self.r.resolve("DUPITEM TAB")
        self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "ambiguous"))
        self.assertEqual(x["form"], "tablet")
        self.assertEqual(self.r.resolve("x", code="F009")["ingredients"][0]["mol_id"], 1)

    def test_non_drug(self):
        for t in ("Vitamins", "vitamins syrup", "Physiotherapy", "Vitamin"):
            x = self.r.resolve(t)
            self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "non_drug"), t)
        x = self.r.resolve("paracetamol + vitamins")      # 'vitamins' is a listed supplement word
        self.assertEqual((x["status"], [i["name"] for i in x["ingredients"]]), ("resolved", ["paracetamol"]))
        self.assertEqual([u["reason"] for u in x["unchecked_parts"]], ["not_checkable_component"])

    def test_neomycin_never_framycetin(self):
        self.assertEqual(mols(self.r.resolve("neomycin")), [9])
        self.assertEqual(mols(self.r.resolve("Neomycin sulphate")), [9])
        self.assertEqual(mols(self.r.resolve("framycetin")), [10])

    def test_confirmed_fix_and_interaction_link(self):
        x = self.r.resolve("Amoxycillin 500mg")
        self.assertEqual((mols(x), x["ingredients"][0]["match"]), ([2], "confirmed_fix"))
        x = self.r.resolve("Estrone sulfate")
        self.assertEqual((mols(x), x["ingredients"][0]["match"]), ([8], "interaction_link"))
        self.assertEqual(x["ingredients"][0]["name"], "estrone")

    def test_byte_identical_twice(self):
        lines = ["paracetamol", "Dolo 650", "paracetamol + amoxicillin", "paracetmol", "Vitamins",
                 "Telmisartan H", "zzzzzz", "", "Voveran gel", "Tab Metformin Hydrochloride SR 500"]
        a = json.dumps([self.r.resolve(t, form="tab") for t in lines], sort_keys=True)
        b = json.dumps([self.r.resolve(t, form="tab") for t in lines], sort_keys=True)
        c = json.dumps([resolver.load(FIXTURE).resolve(t, form="tab") for t in lines], sort_keys=True)
        self.assertEqual(a, b)
        self.assertEqual(a, c)

    def test_result_shape(self):
        x = self.r.resolve("Dolo 650")
        self.assertEqual(sorted(x), ["form", "form_source", "ingredients", "input", "route",
                                     "status", "unresolved_reason"])
        self.assertEqual(sorted(x["ingredients"][0]), ["has_pairs", "match", "mol_id", "mol_status", "name"])
        self.assertEqual(x["input"], "Dolo 650")

    def test_form_precedence(self):
        # request > formulary item > brand > text
        x = self.r.resolve("TAB PARACETAMOL 500MG", form="syrup", route="iv")
        self.assertEqual((x["form"], x["form_source"], x["route"]), ("syrup", "request", "iv"))
        x = self.r.resolve("syp paracetamol", code="F001")             # item beats text
        self.assertEqual((x["form"], x["form_source"], x["route"]), ("tablet", "formulary_code", "oral"))
        x = self.r.resolve("Voveran tab")                              # a form word in the line beats a partial brand match
        self.assertEqual((x["form"], x["form_source"], x["route"]), ("tablet", "line_word", "oral"))
        x = self.r.resolve("tab paracetamol")                          # text only
        self.assertEqual((x["form"], x["form_source"], x["route"]), ("tablet", "line_word", "oral"))
        x = self.r.resolve("paracetamol")
        self.assertEqual((x["form"], x["form_source"]), (None, "none"))
        x = self.r.resolve("Dolo 650", form="Dispersible Tablet")      # request normalised
        self.assertEqual((x["form"], x["form_source"]), ("dispersible", "request"))
        x = self.r.resolve("Zerodol")                                  # brand forms conflict -> no brand form
        self.assertEqual(x["form_source"], "none")
        x = self.r.resolve("DICLOFENAC GEL")
        self.assertEqual((x["form"], x["form_source"], x["route"]), ("gel", "formulary_exact", "topical"))

    def test_text_form_parse(self):
        cases = {"paracetamol tab": "tablet", "paracetamol tablets": "tablet", "amoxicillin cap": "capsule",
                 "paracetamol syp": "syrup", "paracetamol syrup": "syrup", "ceftriaxone inj": "injection",
                 "azithromycin susp": "suspension", "azithromycin dispersible tablet": "dispersible",
                 "ibuprofen chewable tab": "chewable", "ofloxacin eye drops": "eye drops",
                 "diclofenac cream": "cream", "diclofenac gel": "gel", "neomycin oint": "topical",
                 "cetirizine oral solution": "solution", "cetirizine elixir": "elixir",
                 "cetirizine caplet": "caplet", "metformin MR": "tablet", "metformin XL": "tablet"}
        for t, f in cases.items():
            self.assertEqual(self.r.resolve(t)["form"], f, t)
        # a form token inside a word is not a form
        self.assertIsNone(self.r.resolve("tabletop")["form"])
        self.assertIsNone(self.r.resolve("capital")["form"])


class Normalisation(unittest.TestCase):
    def test_light(self):
        self.assertEqual(N.light("  Paracetamol-IP, (500mg) "), "paracetamol ip 500mg")
        self.assertEqual(N.light("Crème Brûlée"), "creme brulee")
        self.assertEqual(N.light("already light 1"), "already light 1")
        self.assertEqual(N.light("AMOX+CLAV"), "amox clav")

    def test_variants(self):
        self.assertEqual(N.variants("dolo 650 tab bd"), ["dolo 650 tab bd", "dolo 650", "dolo"])
        self.assertEqual(N.stripped("syp paracetamol 125mg/5ml 1-0-1 x 5 days"), "paracetamol")
        self.assertEqual(N.stripped("vitamin d3 1000 iu"), "vitamin d3")
        self.assertEqual(N.stripped("diclofenac 1% w/w gel"), "diclofenac")

    def test_missing_release_json(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                resolver.load(d)


if __name__ == "__main__":
    unittest.main()
