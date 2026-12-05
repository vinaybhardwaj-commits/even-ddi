"""v1.0.1: ingredient-less brand names stay could-not-check; brand stems never overrule a deliberate could-not-check;
every could-not-check result carries `candidate_sets`; the name fields never read less than plain text."""
import unittest

import resolver
from resolver import normalise as N
from tests.resolver_testlib import bare_brands, code_of, confirmed_fix, discover_table, shared_only

TABLE = discover_table()


@unittest.skipIf(TABLE is None, "no real table")
class V101(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)

    def names(self, r):
        return sorted(i["name"] for i in r["ingredients"])

    def assertUnchecked(self, r):
        self.assertEqual((r["status"], r["ingredients"]), ("unresolved", []), r)

    def assertUncheckedUnlessOwnRow(self, t):
        """Could-not-check; a table that gives the brand of exactly this name its ingredients reads exactly those."""
        own = self.R._brand_sets(N.light(t))
        for r in (self.R.resolve(t), self.R.resolve_fields(brand_name=t)):
            if len(own) == 1:
                self.assertEqual(tuple(sorted(i["mol_id"] for i in r["ingredients"])), own[0], r)
            else:
                self.assertUnchecked(r)

    def test_brand_without_ingredients_is_never_a_word_sharing_molecule(self):
        for t in ("Elm 0.5mg", "Elm 0.5mg Tablet", "ELM 0.5mg Tablet", "Elm 0.25mg Tablet", "Elm 1.5mg Tablet CR",
                  "Epa 50mg", "Epa 50mg Tablet MR"):
            self.assertUncheckedUnlessOwnRow(t)
        for t in bare_brands(self.R):                 # and brands this table lists without ingredients
            self.assertUnchecked(self.R.resolve(t))
            self.assertUnchecked(self.R.resolve_fields(brand_name=t))

    def test_stem_does_not_overrule_could_not_check(self):
        for t in ("Amfy Gel", "Alwel 10mg Tablet", "Cap Fole", "Syp Coldex"):
            self.assertUncheckedUnlessOwnRow(t)
        shared_only(self, self.R, "NEORELAX MR 8MG TAB")     # r15g: both candidates hold aceclofenac + thiocolchicoside

    def test_tusq_x_is_never_the_wrong_sibling(self):
        # could-not-check (v1.0.5); a table that fixes the item (v1.1.2) may read the item's own dextromethorphan
        self.assertIn(self.names(self.R.resolve("TUSQ X 100ML SYP")), ([], ["dextromethorphan"]))

    def test_bone_c_is_never_the_two_drug_sibling(self):
        # could-not-check (v1.0.5); a table that fills the item's molecules (v1.1.2) reads the whole item
        got = self.names(self.R.resolve("BONE C CAP"))
        self.assertTrue(not got or len(got) > 2, got)

    def test_tenglyn_is_never_the_wrong_sibling(self):
        self.assertIn(self.names(self.R.resolve("TENGLYN")), ([], ["teneligliptin"]))

    def test_exact_formulary_text_beats_a_disagreeing_stem(self):
        self.assertEqual(self.names(self.R.resolve("ASCORIL LS 100ML SYP")), ["ambroxol", "guaifenesin", "levalbuterol"])

    def test_own_item_text_with_code_keeps_both_drugs(self):
        code = code_of(self.R, "AMLONG H TAB")
        if code is None:
            self.skipTest("item not in this table")
        r = self.R.resolve("AMLONG H TAB", code=code)
        self.assertTrue({"amlodipine", "hydrochlorothiazide"} <= set(self.names(r)), r)

    def test_generic_field_never_reads_less_than_text(self):
        for g in ("Paracetamol / Acetaminophen+Tramadol", "Aspirin/Acetylsalicylic Acid+Glycine",
                  "Budesonide And Formoterol Fumarate"):
            a, b = self.R.resolve(g), self.R.resolve_fields(generic_name=g)
            self.assertTrue(set(self.names(a)) <= set(self.names(b)), (g, b))

    def test_the_older_candidates_list_keeps_its_shape_and_place(self):
        # older clients read lists of names, on ambiguous lines only; candidate_sets is the added field
        for t in ("Cap Fole", "qwertyzzz"):
            r = self.R.resolve(t)
            if "candidates" in r:
                self.assertEqual(r["unresolved_reason"], "ambiguous", (t, r))
                self.assertTrue(r["candidates"] and len(r["candidates"]) <= 6, (t, r))
                self.assertTrue(all(isinstance(c, list) and all(isinstance(n, str) for n in c)
                                    for c in r["candidates"]), (t, r))
        self.assertIn("candidates", self.R.resolve("Cap Fole"))
        self.assertNotIn("candidates", self.R.resolve("qwertyzzz"))
        self.assertNotIn("candidates", self.R.resolve_fields(brand_name="Cap Fole"))

    def test_candidates_on_every_could_not_check(self):
        for t in ("Elm", "Cap Fole", "doxepin tab", "qwertyzzz", "", "Cream", "Elm 0.5mg Tablet"):
            for r in (self.R.resolve(t), self.R.resolve_fields(brand_name=t or "x", generic_name=None)):
                if r["status"] == "resolved":
                    continue
                self.assertIn("candidate_sets", r, t)
                self.assertLessEqual(len(r["candidate_sets"]), 5)
                for c in r["candidate_sets"]:
                    self.assertEqual(c["names"], [self.R.names[m] for m in c["mol_ids"]])
        self.assertTrue(self.R.resolve("Cap Fole")["candidate_sets"])
        self.assertEqual(self.R.resolve("qwertyzzz")["candidate_sets"], [])

    def test_unread_brand_name_is_listed_beside_a_read_generic(self):
        unread = [t for t in ["Elm 0.5mg Tablet"] + bare_brands(self.R) if not self.R._brand_sets(N.light(t))]
        for t in unread + ["Qwertyzzz 0.5mg Tablet"]:      # the last is on no table: unread everywhere
            r = self.R.resolve_fields(generic_name="paracetamol", brand_name=t)
            self.assertIn(t, [u["text"] for u in r.get("unchecked_parts", ())], r)


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(TABLE is None, "no real table")
class V101Stems(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)

    def test_sig_words_do_not_let_a_stem_pick(self):
        for t in ("Opra x 5 days", "AEROPAN X 5 DAYS", "GUTCUS 250 MG 1-0-1 X 5 DAYS", "mlo x 5 days",
                  "MP 250 mg 1-0-1", "A2B 1-0-1 x 5 days", "TMN 1-0-1 X 5 DAYS", "O 1g 1-0-1 x 5 days"):
            r = self.R._resolve(t)                           # no stem picks a set ...
            self.assertEqual((r["status"], r["ingredients"]), ("unresolved", []), (t, r))
            shared_only(self, self.R, t)                     # ... r15g: only what every candidate holds


@unittest.skipIf(TABLE is None, "no real table")
class V101R15b(unittest.TestCase):
    """Wrong-drug item texts, cut names, double salts, short keys."""
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)

    def got(self, t, **kw):
        r = self.R.resolve(t, **kw)
        return r, {i["name"] for i in r["ingredients"]}

    def cnc(self, t, *want):
        r, n = self.got(t)
        self.assertEqual((r["status"], n), ("unresolved", set()), (t, r))
        shown = {x for c in r["candidate_sets"] for x in c["names"]}
        self.assertTrue(set(want) <= shown, (t, r))
        return r

    def test_item_text_never_reads_a_drug_its_generic_does_not_name(self):
        self.cnc("PREGA", "pregabalin")
        for t, bad in (("PREGA", "pregabalin"), ("PENTAGON", "pantoprazole")):
            self.assertNotIn(bad, self.got(t)[1], t)
            for it in self.R.item_text.get(t.lower(), ()):
                self.assertNotIn(bad, self.got(t, code=it.code)[1], (t, it.code))

    def test_unreadable_or_label_generic_keeps_the_name_read(self):
        for t, d in (("AMLONG H TAB", "hydrochlorothiazide"), ("ALLERCET M TAB", "montelukast"),
                     ("DAFLON 500MG TAB", "diosmin"), ("RABIPUR 2.5ML INJ", "rabies virus vaccine flury-lep strain")):
            if t.lower() in self.R.item_text:
                self.assertIn(d, self.got(t)[1], t)

    def test_generic_that_reads_to_other_drugs_contradicts(self):
        if "grilinctus bm 100 ml syp" in self.R.item_text:
            self.assertNotIn("terbutaline", self.got("GRILINCTUS BM 100 ML SYP")[1])

    def test_misspelt_generic_still_names_its_drug(self):
        for t, d in (("XARELTO", "rivaroxaban"), ("EMESET MD 4MG TAB", "ondansetron")):
            if t.lower() in self.R.item_text:
                self.assertIn(d, self.got(t)[1], t)

    def test_s_amlodipine_is_never_bare_amlodipine(self):
        for t in ("Tab S amlodipine 5 mg OD", "Cap S amlodipine", "Tab S amlodipine 5 mg 1-0-0",
                  "S amlodipine 2.5 mg 0-0-1"):
            r, n = self.got(t)
            self.assertTrue(n == {"levamlodipine"} or (not n and r["candidate_sets"]), (t, r))
        self.assertEqual(self.got("Tab Amlodipine 5 mg OD")[1], {"amlodipine"})

    def test_iron_s_and_daily_iron(self):
        self.cnc("Inj Iron S 100 mg stat", "iron sucrose")
        self.assertNotEqual(self.got("Inj Iron S 100mg in 100ml NS")[1], {"iron"})
        self.cnc("Tab Daily Iron 1-0-0 x 30 days", "ferrous ascorbate", "levomefolate")

    def test_dex_with_a_strength_stays_could_not_check(self):
        # no formulary item has the text "Dex 3" / "Inj Dex 3 mg": the short-abbreviation rule applies
        self.assertNotIn("inj dex 3 mg", self.R.item_text)
        self.cnc("Inj Dex 3 mg", "dexamethasone", "dextromethorphan")

    def test_stray_salt_words_never_leave_the_bare_ion(self):
        self.cnc("zinc sulfate sodium maleate", "zinc sulfate")
        t = "sodium chloride hydrochloride maleate"
        if confirmed_fix(self.R, t):                                    # the table has a fix row for this whole text
            self.assertEqual(self.got(t)[1], {"sodium chloride"})      # that salt, never a bare ion
        else:
            self.cnc(t, "sodium chloride")
        self.assertEqual(self.got("metformin hydrochloride 500 SR")[1], {"metformin"})

    def test_rl_lists_every_reading(self):
        self.cnc("RL", "Ringer Lactate", "ramipril", "potassium chloride")


@unittest.skipIf(TABLE is None, "no real table")
class V101R15d(unittest.TestCase):
    """Code + disagreeing text, fields never below text, candidates."""
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)

    def mols(self, r):
        return {i["mol_id"] for i in r["ingredients"]}

    def cnc(self, r):
        self.assertEqual((r["status"], r["unresolved_reason"], r["ingredients"]), ("unresolved", "sources_disagree", []), r)
        self.assertTrue(r["sources_disagree"] and r["candidate_sets"], r)
        self.assertNotEqual(r.get("resolved_by"), "code", r)

    def test_f1_repro_lines(self):
        c = code_of(self.R, "GARDASIL 9 INJ")              # a label-only item
        if c is None:
            self.skipTest("item not in this table")
        self.assertEqual(self.R.resolve("", code=c)["status"], "unresolved")
        self.cnc(self.R.resolve("DOLO 650 TAB", code=c))
        self.cnc(self.R.resolve_fields(code=c, brand_name="DOLO 650 TAB"))
        self.cnc(self.R.resolve_fields(code=c, generic_name="Warfarin"))

    def test_f1_label_only_items_never_read_the_texts_drug(self):
        texts = ("DOLO 650 TAB", "Warfarin", "Tab Amlodipine 5 mg OD", "Metformin")
        reads = [t for t in texts if self.R.resolve(t)["ingredients"]]
        self.assertTrue(reads)
        n = 0
        for it in list(self.R.item_code.values()):
            if self.R._checkable(it.mols):
                continue
            n += 1
            for t in reads:
                for r in (self.R.resolve(t, code=it.code), self.R.resolve_fields(code=it.code, generic_name=t),
                          self.R.resolve_fields(code=it.code, brand_name=t)):
                    self.assertEqual((r["status"], r["ingredients"]), ("unresolved", []), (it.code, t, r))
        self.assertTrue(n)

    def test_f1_agreeing_text_keeps_the_code(self):
        for it in self.R.item_code.values():
            if self.R._item_bad(it) is None and it.mols:
                names = [self.R.names[m] for m in it.mols]
                t = " + ".join(names)
                if self.mols(self.R.resolve(t)) == set(it.mols):
                    r = self.R.resolve(t, code=it.code)
                    self.assertTrue(set(it.mols) <= self.mols(r), (it.code, t, r))
                    r = self.R.resolve_fields(code=it.code, generic_name=t)
                    self.assertEqual(r.get("resolved_by"), "code", (it.code, t, r))
                    return

    def test_own_name_or_generic_with_the_code_is_not_a_disagreement(self):
        for n, it in enumerate(self.R.item_code.values()):
            for t in (it.text, it.generic):
                if not t:
                    continue
                for r in (self.R.resolve(t, code=it.code), self.R.resolve_fields(code=it.code, generic_name=t),
                          self.R.resolve_fields(code=it.code, brand_name=t)):
                    self.assertNotEqual(r.get("unresolved_reason"), "sources_disagree", (it.code, t, r))
            if n >= 400:
                break

    def test_code_with_own_generic_and_name_never_drops_a_drug(self):
        for t, g in (("ASPISOL 150MG TAB", "Aspirin/Acetylsalicylic Acid+Glycine"),
                     ("AMLONG H TAB", "Amlodipine+Hydrothiazide")):
            code = code_of(self.R, t)
            it = self.R.item_code.get(code.lower()) if code else None
            if it is None or it.generic != g:
                continue
            alone = self.mols(self.R.resolve(g)) | self.mols(self.R.resolve(t))
            r = self.R.resolve_fields(code=code, generic_name=g, brand_name=t)
            self.assertTrue(alone <= self.mols(r), (t, r))
            self.assertTrue(self.mols(self.R.resolve(g)) <= self.mols(self.R.resolve(g, code=code)), (g, code))

    def never_silent(self, r):
        names = {i["name"] for i in r["ingredients"]}
        listed = " ".join(u["text"].lower() for u in r.get("unchecked_parts", ()))
        self.assertTrue(r["status"] == "unresolved" or "warfarin" in names or "warfarin" in listed, r)

    def test_f2_reviewer_lines_are_never_silent(self):
        for t, item in (("ALLEGRA 120MG TAB + Warfarin", "ALLEGRA 120MG TAB"),
                        ("Cefoperazone + Salbactum + Warfarin", "MAGNEX FORTE 3GM INJ"),
                        ("Tab Warfarin 5mg", "ALLEGRA 120MG TAB")):
            code = code_of(self.R, item)
            if code:
                self.never_silent(self.R.resolve(t, code=code))
                self.never_silent(self.R.resolve_fields(code=code, generic_name=t))
                self.never_silent(self.R.resolve_fields(code=code, brand_name=t))

    def test_f2_new_inputs_are_never_silent(self):
        stems = ("FERRONEMIA PLUS", "PEGEZE PLUS", "MAGNEX FORTE", "CORECTIA", "TELMA AM H", "TELMA-AM H")
        n = 0
        for it in list(self.R.item_code.values()):
            if any(x in it.text.upper() for x in stems):
                for t in (it.text, it.generic):
                    if t:
                        n += 1
                        x = t + " + Warfarin"
                        self.never_silent(self.R.resolve(x, code=it.code))
                        self.never_silent(self.R.resolve_fields(code=it.code, generic_name=x))
                        self.never_silent(self.R.resolve_fields(code=it.code, generic_name=t, brand_name=x))
        self.assertTrue(n)

    def test_own_text_rule_keeps_the_item_text_rule(self):
        for t, bad in (("PREGA", "pregabalin"), ("PENTAGON", "pantoprazole")):
            for it in self.R.item_text.get(t.lower(), ()):
                for x in (it.text, it.generic):
                    self.assertNotIn(bad, [i["name"] for i in self.R.resolve(x, code=it.code)["ingredients"]], (t, x))

    def test_n2_brand_field_never_reads_less_than_text(self):
        for t in ("Tab Flunil 10 OD", "Syp Bronki sugar free 5 ml TDS", "Epa 50mg", "Tab S amlodipine 5 mg OD"):
            a, b = self.R.resolve(t), self.R.resolve_fields(brand_name=t)
            self.assertTrue(self.mols(a) <= self.mols(b), (t, a, b))
            if not a["ingredients"]:
                got = [c["mol_ids"] for c in b.get("candidate_sets", ())]
                self.assertTrue(all(c["mol_ids"] in got for c in a["candidate_sets"]), (t, a, b))

    def test_n1_contradiction_lists_the_generics_reading(self):
        if "grilinctus bm 100 ml syp" not in self.R.item_text:
            self.skipTest("item not in this table")
        r = self.R.resolve("GRILINCTUS BM 100 ML SYP")
        if r["status"] == "unresolved":
            shown = {n for c in r["candidate_sets"] for n in c["names"]}
            self.assertTrue({"terbutaline", "dextromethorphan"} <= shown, r)

    def test_n3_no_match_with_candidates_is_ambiguous(self):
        for t in ("RL IV", "Inj RL 500 ml IV", "Tab MP 4mg", "PCM 500"):
            r = self.R.resolve(t)
            self.assertFalse(r["unresolved_reason"] == "no_match" and r["candidate_sets"], (t, r))
