"""r15g: an ambiguous brand whose candidates share ingredients checks the shared ones and lists the rest.  Also: the
part fallback never covers a part (F3a), ' plus ' joins two drugs, and words after a bracket are listed (F3b)."""
import unittest

import resolver
from tests.resolver_testlib import code_of, discover_table, shared_only

TABLE = discover_table()

SHARED = (("Domstal", "domperidone"), ("Domstal 10mg tab", "domperidone"), ("Ondem 4", "ondansetron"),
          ("Azithral 500", "azithromycin"), ("Brufen 400", "ibuprofen"), ("Voveran 50", "diclofenac"),
          ("Pantocid 40", "pantoprazole"), ("Levoflox 500", "levofloxacin"), ("Ciplox 500", "ciprofloxacin"),
          ("Hifenac 100", "aceclofenac"), ("Naprosyn 500", "naproxen"), ("Losar 50", "losartan"),
          ("Cardace 5", "ramipril"), ("Nexito 10", "escitalopram"))
URSO = ("Ursodiol (Ursodeoxycholic Acid) plus Warfarin", "Mecobalamin (Methylcobalamin) plus Warfarin 5mg")


@unittest.skipIf(TABLE is None, "no real table")
class R15g(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)

    def names(self, r):
        return sorted(i["name"] for i in r["ingredients"])

    def unchecked(self, r):
        return [u["text"] for u in r.get("unchecked_parts", ())]

    def test_ambiguous_brand_checks_only_the_shared_ingredient(self):
        for t, mol in SHARED:
            for r in (self.R.resolve(t), self.R.resolve_fields(brand_name=t)):
                self.assertEqual(self.names(r), [mol], (t, r))       # a table that settles the brand lists nothing else
                self.assertNotIn(mol, self.unchecked(r), t)
                full = self.R._resolve(t)
                if not full["ingredients"]:                          # ambiguous below: partly checked, the rest named
                    self.assertTrue(self.unchecked(r), (t, r))
                    for c in full["candidate_sets"]:
                        self.assertIn(mol, c["names"], (t, c))
                        self.assertTrue(set(c["names"]) - {mol} <= set(self.unchecked(r)), (t, c))

    def test_nothing_shared_or_no_candidates_stays_could_not_check(self):
        for t in ("Dolonex 20", "Nise 100", "Omez 20", "S amlodipine", "Daily Iron", "PREGA"):
            r = self.R.resolve(t)
            if r["status"] != "resolved":
                self.assertEqual(r["ingredients"], [], t)
            else:                                                    # only a table that settles the brand itself
                self.assertTrue(self.R._resolve(t)["ingredients"], (t, r))
        full = self.R._resolve("Nucoxia 90")                         # v1.0.5: no candidates, so nothing is checked
        if not full.get("candidate_sets"):
            self.assertEqual(self.R.resolve("Nucoxia 90"), full)
        else:
            shared_only(self, self.R, "Nucoxia 90")

    def test_extra_drug_is_never_lost_in_a_shared_read(self):
        for t in ("Domstal + Warfarin", "Domstal plus Warfarin", "Domstal with Warfarin", "Domstal Warfarin"):
            r = self.R.resolve(t)
            self.assertTrue(not r["ingredients"] or "warfarin" in self.names(r) or "warfarin" in str(self.unchecked(r)).lower(),
                            (t, r))

    def test_code_matched_item_keeps_its_own_rules(self):
        code = code_of(self.R, "URSOCOL 150MG TAB")
        self.assertEqual(self.R.resolve("Domstal", code=code), self.R._resolve("Domstal", code=code))

    def test_brand_field_inside_the_generic_is_no_disagreement(self):
        if self.R._resolve("Domstal")["ingredients"]:
            self.skipTest("this table settles Domstal")
        r = self.R.resolve_fields(generic_name="domperidone", brand_name="Domstal")
        self.assertEqual((self.names(r), r.get("sources_disagree")), (["domperidone"], None), r)
        r = self.R.resolve_fields(generic_name="naproxen", brand_name="Domstal")
        self.assertEqual((self.names(r), r.get("sources_disagree")), (["domperidone", "naproxen"], True), r)
        self.assertNotIn("naproxen", self.unchecked(r))

    def test_f3b_plus_joins_two_drugs(self):
        ursocol = code_of(self.R, "URSOCOL 150MG TAB")
        if ursocol is None:                       # any item that is ursodeoxycholate alone, else any one-drug non-warfarin item
            one = sorted((i for i in self.R.item_code.values() if i.code and len(i.mols) == 1
                          and self.R.names[i.mols[0]] != "warfarin" and self.R._item_bad(i) is None),
                         key=lambda i: (self.R.names[i.mols[0]] != "ursodeoxycholate", i.code))
            ursocol = one[0].code
        for t in URSO:
            for s in (t, t.replace(" plus ", " Plus "), t.replace(" plus ", " with ")):
                self.assertIn("warfarin", self.names(self.R.resolve(s)), s)
                for r in (self.R.resolve(s, code=ursocol), self.R.resolve_fields(brand_name=s, code=ursocol)):
                    self.assertTrue(r.get("sources_disagree"), (s, r))

    def test_f3b_bracket_trailer_is_never_silent(self):
        for t in ("Human Chorionic Gonadotrophin (Hcg) with Warfarin", "Human Chorionic Gonadotrophin (Hcg) Warfarin",
                  "Gamma Benzene Hexachloride(Lindane) Warfarin"):
            r = self.R.resolve(t)
            self.assertTrue(not r["ingredients"] or "warfarin" in self.names(r)
                            or "warfarin" in str(self.unchecked(r)).lower(), (t, r))

    def test_plus_stays_a_name_word_before_form_words(self):
        for t in ("Spasmonil Plus Tab", "Renerve Plus Capsule", "Pantocid Plus 40 Tab"):
            self.assertEqual(len([p for p in self.R._split_parts(t.lower()) if p.strip()]), 1, t)

    def test_f3a_scabex_extra_drug_is_never_silent(self):
        items = sorted((i for i in self.R.item_code.values()           # by product and generic: texts differ by table
                        if "scabex" in i.text.lower() and "lindane" in i.generic.lower()), key=lambda i: i.code)
        if not items:                             # the same shape: items whose generic carries a bracketed second name
            items = sorted((i for i in self.R.item_code.values() if i.code and i.mols and "(" in i.generic
                            and self.R._item_bad(i) is None), key=lambda i: i.code)[:5]
        self.assertTrue(items)
        for it in items:
            code = it.code
            for tail in (" Warfarin", " with Digoxin", " - Warfarin", "\nWarfarin"):
                for r in (self.R.resolve(it.text + tail, code=code),
                          self.R.resolve_fields(brand_name=it.text + tail, code=code),
                          self.R.resolve_fields(generic_name=it.generic + tail, code=code)):
                    self.assertTrue(r.get("sources_disagree") or r.get("unchecked_parts")
                                    or {"warfarin", "digoxin"} & set(self.names(r)), (code, tail, r))


if __name__ == "__main__":
    unittest.main()
