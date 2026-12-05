"""r13: brand stem matching (one trailing form word stripped, '+' = 'plus'), exact stem only,
same-ingredient rule.  No fuzzy, no substring, no edit distance."""
import shutil
import tempfile
import unittest
from pathlib import Path

import resolver
from resolver import normalise as N
from tests.resolver_testlib import FIXTURE, codes_of, discover_table

# product_id, brand_name, [mol_ids]   (molecules 1 paracetamol, 2 amoxicillin, 3 ... see fixture)
PRODUCTS = [
    (9001, "Pantocid DSR Capsule", [1, 2]),
    (9002, "Ascoril D Plus Syrup", [2, 3]),
    (9003, "Zerodol PT Tablet", [1, 2, 3]),
    (9004, "Zerodol-S Tablet", [1, 3]),
    (9005, "Twinrix Tablet", [1]),         # same stem, same set -> match
    (9006, "Twinrix 500mg Tablet", [1]),
    (9007, "Clash Tablet", [1]),           # same stem, different sets -> ambiguous
    (9008, "Clash Syrup", [2]),
    (9009, "Gammax MR Tablet", [1]),
]


class Stem(unittest.TestCase):
    def test_stem_rule(self):
        S = N.brand_stem
        self.assertEqual(S("Pantocid DSR Capsule"), "pantocid dsr")
        self.assertEqual(S("pantocid dsr tab"), "pantocid dsr")
        self.assertEqual(S("ascoril d + syp"), S("Ascoril D Plus Syrup"))
        self.assertEqual(S("ascoril d + syp"), "ascoril d plus")
        self.assertEqual(S("Zerodol-P Tablet"), "zerodol p")
        self.assertNotEqual(S("zerodol p tab"), S("Zerodol PT Tablet"))
        self.assertEqual(S("Esmo 40mg Tablet"), "esmo")
        self.assertEqual(S("Gammax MR Tablet"), "gammax mr")          # variant words are part of the stem
        self.assertNotEqual(S("gammax tab"), S("gammax mr tab"))
        self.assertEqual(S("Foo Tablet Tablet"), "foo tablet")        # ONE trailing form word only
        self.assertEqual(S("tab"), "")


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        d = Path(cls.tmp) / "t"
        shutil.copytree(FIXTURE, d)
        with open(d / "brands.csv", "a", encoding="utf-8") as f:
            for pid, name, _ in PRODUCTS:
                f.write('%d,%s,%s,tablet,oral\n' % (pid, name, N.light(name)))
        with open(d / "brand_ingredients.csv", "a", encoding="utf-8") as f:
            for pid, _, mols in PRODUCTS:
                for m in mols:
                    f.write("%d,%d,\n" % (pid, m))
        cls.R = resolver.load(d)
        cls.nm = cls.R.names

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def mols(self, text):
        r = self.R.resolve(text)
        return r, sorted(i["mol_id"] for i in r["ingredients"])

    def test_pantocid(self):
        r, m = self.mols("pantocid dsr tab")
        self.assertEqual((r["status"], m), ("resolved", [1, 2]), r)

    def test_plus_equals_plus_sign(self):
        for t in ("ascoril d + syp", "ascoril d plus syp", "Ascoril D Plus Syrup", "ascoril d+syp"):
            r, m = self.mols(t)
            self.assertEqual((r["status"], m), ("resolved", [2, 3]), (t, r))

    def test_p_is_not_pt(self):
        r, m = self.mols("zerodol p tab")                 # no product with stem 'zerodol p' here
        self.assertNotEqual(m, [1, 2, 3], r)
        r, m = self.mols("zerodol pt tab")
        self.assertEqual(m, [1, 2, 3], r)

    def test_same_stem_same_set_matches(self):
        r, m = self.mols("twinrix tab")
        self.assertEqual((r["status"], m), ("resolved", [1]), r)

    def test_same_stem_different_sets_is_ambiguous_with_candidates(self):
        r, m = self.mols("clash tab")
        self.assertEqual((r["status"], r["unresolved_reason"]), ("unresolved", "ambiguous"), r)
        self.assertEqual(len(r["candidate_sets"]), 2, r)
        self.assertEqual(sorted(r["candidate_products"]), ["Clash Syrup", "Clash Tablet"], r)

    def test_variant_suffix_never_dropped(self):
        r, m = self.mols("gammax mr tab")
        self.assertEqual(m, [1], r)
        r, m = self.mols("gammax xr tab")                 # XR is not MR: no stem match
        self.assertNotEqual(r.get("candidate_products"), ["Gammax MR Tablet"], r)

    def test_exact_name_keeps_precedence(self):
        r = self.R.resolve("Clash Tablet")
        self.assertEqual(r["status"], "resolved", r)


class CodeVsText(unittest.TestCase):
    """A request's item CODE and TEXT that disagree on ingredients: could-not-check, sources_disagree true, nothing is
    checked from either source.  Fixture: F001 TAB PARACETAMOL (mol 1), F004 ASPIRIN (mol 4), F005 AMOX+CLAV (2;3),
    F011 SINAREST SYP (1;30, partial combination)."""

    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(FIXTURE)

    def ids(self, r):
        return sorted(i["mol_id"] for i in r["ingredients"])

    def cnc(self, r, *sets):
        # could-not-check, both sets among the candidates
        self.assertEqual((r["status"], r["unresolved_reason"], self.ids(r)), ("unresolved", "sources_disagree", []), r)
        self.assertIs(r.get("sources_disagree"), True, r)
        got = [sorted(c["mol_ids"]) for c in r["candidate_sets"]]
        self.assertTrue(all(s in got for s in sets), r)

    def test_text_naming_another_drug_is_could_not_check(self):
        self.cnc(self.R.resolve("aspirin 75mg tab", code="F001"), [4], [1])

    def test_text_naming_more_is_could_not_check(self):
        self.cnc(self.R.resolve("amoxicillin + paracetamol + aspirin", code="F005"), [1, 2, 4], [2, 3])

    def test_agreeing_code_and_text_not_flagged(self):
        r = self.R.resolve("TAB PARACETAMOL 500MG", code="F001")
        self.assertEqual(self.ids(r), [1], r)
        self.assertNotIn("sources_disagree", r)

    def test_unresolvable_text_is_not_a_disagreement(self):
        r = self.R.resolve("zzzz qqqq", code="F001")
        self.assertEqual(self.ids(r), [1], r)
        self.assertNotIn("sources_disagree", r)

    def test_text_only_line_unchanged(self):
        r = self.R.resolve("aspirin 75mg tab")
        self.assertEqual(self.ids(r), [4], r)
        self.assertNotIn("sources_disagree", r)

    def test_partial_item_with_text_keeps_code_molecules_and_lists_the_rest(self):
        r = self.R.resolve("sinarest syp extra", code="F011")
        self.assertEqual(r["status"], "resolved", r)
        self.assertEqual(self.ids(r), [1, 30], r)


@unittest.skipIf(discover_table() is None, "no real table")
class T7Weaker(unittest.TestCase):
    """The 'code+text weaker than text alone' cases, v1.0.4/v1.0.3 formulary items.
    MEGAHEAL (two items of that name) and SALDAN are partial combinations whose code alone is unresolved
    (ambiguous).  With the item's own text and code, its checkable molecule is checked, the unresolved component is listed
    (part_of_line) and the line takes the item's form (gel / shampoo, topical).  The engine then records the systemic x
    topical pair as suppressed (local_route), so there is no alert but also no silent miss; text alone has no form, is read as
    systemic and alerts.  DEBRIFREE is the same shape (text alone alerts)."""

    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(discover_table())
        try:
            import engine
            cls.E = engine.load(discover_table())
        except Exception:
            cls.E = None
        cls.by = {}
        for i, n in cls.R.names.items():
            cls.by.setdefault(n.lower(), []).append(i)

    CASES = [("MEGAHEAL", "silver", "collagenase clostridium histolyticum", "gel"),
             ("SALDAN", "ketoconazole", "ergotamine", "shampoo"),
             ("DEBRIFREE", "urea", "dinoprostone", "topical")]

    def test_code_text_is_checked_listed_and_never_silent(self):
        cases = [(code, c) for c in self.CASES for code in codes_of(self.R, c[0])]
        if {c[0] for _, c in cases} != {c[0] for c in self.CASES}:
            self.skipTest("items not in this table")
        for code, (text, own, partner, form) in cases:
            r = self.R.resolve(text, code=code)
            self.assertEqual(r["status"], "resolved", (code, r))        # own item text 
            self.assertIn(own, [i["name"].lower() for i in r["ingredients"]], (code, r))
            self.assertTrue(r.get("unchecked_parts"), (code, r))           # the unresolved component is listed, not dropped
            self.assertEqual(r["form"], form, (code, r))
            self.assertEqual(r["form_source"], "formulary_code", (code, r))
            if self.E is not None and self.by.get(partner) and self.by.get(own):
                a = {"line_id": "I", "ingredients": [{"mol_id": i["mol_id"], "name": i["name"]} for i in r["ingredients"]],
                     "form": r["form"], "route": r["route"], "form_source": r["form_source"]}
                b = {"line_id": "P", "ingredients": [{"mol_id": self.by[partner][0], "name": partner}], "form": "tablet",
                     "route": "oral", "form_source": "request"}
                chk = self.E.check([a, b])
                hit = any({x["mol_a"], x["mol_b"]} & set(self.by[own]) and {x["mol_a"], x["mol_b"]} & set(self.by[partner])
                          for x in chk["alerts"])
                supp = bool(chk.get("suppressed_pairs"))
                self.assertTrue(hit or supp, "SILENT: %s %s" % (code, text))


@unittest.skipIf(discover_table() is None, "no real table")
class Real(unittest.TestCase):
    def test_every_resolution_has_a_reason_or_molecules(self):
        R = resolver.load(discover_table())
        for t in ("pantocid dsr tab", "ascoril d + syp", "zerodol p tab", "zerodol pt tab", "becosules z capsule"):
            r = R.resolve(t)
            self.assertTrue(r["ingredients"] or r["unresolved_reason"], (t, r))


if __name__ == "__main__":
    unittest.main()
