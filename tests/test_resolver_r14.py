"""r14: the separate fields (generic_name, brand_name, code, route) and the route spellings.
Fixture molecules: 1 paracetamol, 2 amoxicillin, 3 clavulanic acid, 4 aspirin, 12 diclofenac, 13 cetirizine ..."""
import shutil
import tempfile
import unittest
from pathlib import Path

import resolver
from resolver import normalise as N
from tests.resolver_testlib import FIXTURE

PRODUCTS = [
    (9101, "Zerodol-SP Tablet", [1, 12]),
    (9102, "Dolo 650 Tablet", [1]),
    (9103, "Electral Powder", [4]),
    (9104, "Twin Tablet", [1]),
    (9105, "Twin Syrup", [2]),
]


class Routes(unittest.TestCase):
    def test_new_spellings(self):
        cr = N.canonical_route
        for v, want in [("per oral", "oral"), ("po", "oral"), ("s.c", "sc"), ("iv", "iv"), ("intramuscular-deltoid", "im"),
                        ("intra muscular-deltoid", "im"), ("inhalational", "inhaled"), ("intranasal", "nasal"),
                        ("per vaginal", "vaginal"), ("topical application", "topical"), ("local", "topical"),
                        ("local application", "topical"), ("external use only", "topical"), ("on the wound", "topical"),
                        ("topical full face", "topical"), ("gargle and spit", "gargle"),
                        ("topical gargle and spit", "gargle"), ("Topical  Application", "topical")]:
            self.assertEqual(cr(v), want, v)

    def test_timing_notes_are_no_route(self):
        for v in ("before food", "after meals", "After Food", "with meals", "empty stomach"):
            self.assertIsNone(N.canonical_route(v), v)
        self.assertEqual(N.canonical_route("oral, after meals"), "oral")
        self.assertEqual(N.canonical_route("oral after food"), "oral")

    def test_old_routes_unchanged(self):
        self.assertIsNone(N.canonical_route("?"))
        self.assertIsNone(N.canonical_route("parenteral"))
        self.assertEqual(N.canonical_route("local infiltration"), "local infiltration")
        self.assertIsNone(N.canonical_route(None))


class Lines(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def ids(self, r):
        return sorted(i["mol_id"] for i in r["ingredients"])

    def test_no_name_fields_is_plain_resolve(self):
        a = self.R.resolve_fields("paracetamol 500 tab", code="F001", route="oral")
        b = self.R.resolve("paracetamol 500 tab", code="F001", route="oral")
        self.assertEqual(a, b)
        self.assertNotIn("code_unknown", a)

    def test_generic_plus_list_doses_and_brackets_stripped(self):
        r = self.R.resolve_fields(generic_name="paracetamol 500mg (acetaminophen) + diclofenac 50 mg", route="per oral")
        self.assertEqual((r["status"], self.ids(r), r["route"]), ("resolved", [1, 12], "oral"), r)
        self.assertEqual(r["resolved_by"], "generic_name")
        self.assertNotIn("sources_disagree", r)

    def test_brand_only_exact_stem(self):
        r = self.R.resolve_fields(brand_name="dolo 650 tab")
        self.assertEqual((r["status"], self.ids(r), r["resolved_by"]), ("resolved", [1], "brand_name"), r)

    def test_text_after_pipe_dropped(self):
        r = self.R.resolve_fields(brand_name="electral powder | ors for replenishing body fluids & electrolytes | flavour")
        self.assertEqual((r["status"], self.ids(r)), ("resolved", [4]), r)

    def test_brand_field_reads_as_the_same_text(self):
        # the field never reads less than resolve() on the same words
        r, t = self.R.resolve_fields(brand_name="dolo 6 tablet"), self.R.resolve("dolo 6 tablet")
        self.assertEqual((r["status"], self.ids(r)), (t["status"], self.ids(t)), r)

    def test_both_agree(self):
        r = self.R.resolve_fields(generic_name="paracetamol+diclofenac", brand_name="zerodol-sp tablet")
        self.assertEqual((self.ids(r), r["resolved_by"]), ([1, 12], "generic_name+brand_name"), r)
        self.assertNotIn("sources_disagree", r)

    def test_disagree_is_union_never_smaller(self):
        r = self.R.resolve_fields(generic_name="paracetamol", brand_name="zerodol-sp tablet")
        self.assertEqual(self.ids(r), [1, 12], r)
        self.assertIs(r.get("sources_disagree"), True, r)
        r = self.R.resolve_fields(generic_name="aspirin+diclofenac", brand_name="dolo 650 tablet")
        self.assertEqual(self.ids(r), [1, 4, 12], r)
        self.assertIs(r.get("sources_disagree"), True, r)

    def test_generic_part_that_does_not_resolve_is_listed_not_dropped(self):
        r = self.R.resolve_fields(generic_name="paracetamol+qwertyzzz")
        self.assertEqual((r["status"], self.ids(r)), ("resolved", [1]), r)
        self.assertEqual([u["text"] for u in r["unchecked_parts"]], ["qwertyzzz"], r)

    def test_nothing_resolves(self):
        r = self.R.resolve_fields(generic_name="qwertyzzz", brand_name="nonesuch 5 tab")
        self.assertEqual((r["status"], r["unresolved_reason"]), ("unresolved", "no_match"), r)

    def test_ambiguous_brand_stem_not_resolved(self):
        r = self.R.resolve_fields(brand_name="twin tab")
        self.assertEqual((r["status"], r["unresolved_reason"]), ("unresolved", "ambiguous"), r)

    def test_known_code_with_disagreeing_field_is_could_not_check(self):
        r = self.R.resolve_fields(generic_name="aspirin", brand_name="dolo 650 tablet", code="F001")
        self.assertEqual((r["status"], r["unresolved_reason"]), ("unresolved", "sources_disagree"), r)
        self.assertIs(r.get("sources_disagree"), True, r)
        self.assertNotIn("code_unknown", r)

    def test_unknown_code_formats_fall_through(self):
        for code in ("AH12345", "DRG-123", "other_kx_medicine", "ITEM-1879"):
            r = self.R.resolve_fields(generic_name="paracetamol", brand_name="dolo 650 tablet", code=code)
            self.assertEqual((r["status"], self.ids(r)), ("resolved", [1]), (code, r))
            self.assertIs(r.get("code_unknown"), True, (code, r))

    def test_unknown_code_nothing_else_resolves(self):
        r = self.R.resolve_fields(generic_name="qwertyzzz", code="DRG-001")
        self.assertEqual(r["status"], "unresolved", r)
        self.assertIs(r.get("code_unknown"), True, r)

    def test_empty_code_is_no_code(self):
        r = self.R.resolve_fields(generic_name="paracetamol", code="  ")
        self.assertNotIn("code_unknown", r)

    def test_timing_route_gives_no_route_and_form_from_product(self):
        r = self.R.resolve_fields(generic_name="paracetamol", brand_name="dolo 650 tablet", route="before food")
        self.assertEqual((r["form"], r["route"]), ("tablet", "oral"), r)     # from the product's own words, not the note
        r = self.R.resolve_fields(generic_name="paracetamol", route="after meals")
        self.assertIsNone(r["route"], r)
        r = self.R.resolve_fields(generic_name="paracetamol", route="oral, after meals")
        self.assertEqual(r["route"], "oral", r)

    def test_local_route_spellings_reach_the_answer(self):
        for v, want in (("external use only", "topical"), ("on the wound", "topical"), ("gargle and spit", "gargle")):
            r = self.R.resolve_fields(generic_name="paracetamol", route=v)
            self.assertEqual(r["route"], want, (v, r))


if __name__ == "__main__":
    unittest.main()
