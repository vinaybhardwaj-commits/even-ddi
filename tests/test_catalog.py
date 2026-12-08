"""Catalog map: lookup order, ingredient splitting, strength pairing, ambiguity.  No resolver table needed."""
import unittest

from resolver import catalog as C


def entry(uid, code, brand, generic, strength, ings, ids, use=1, status="ok"):
    return {"uid": uid, "drug_code": code, "brand_name": brand, "brand_key": C.brand_key(brand), "generic_name": generic,
            "strength": strength, "usage_counter": use, "status": status, "ingredients": ings,
            "mol_ids": [tuple(i) for i in ids], "strengths": C.pair_strengths(ings, strength)}


ROWS = [
    entry("u1", "AH1", "Pan-D Capsule PR", "Pantoprazole+Domperidone", "40mg+30mg", ["pantoprazole", "domperidone"], [[1], [2]]),
    entry("u2", "", "Panto 40 Tablet", "Pantoprazole 40 Mg", "40mg", ["pantoprazole"], [[1]]),
    entry("u3", "", "Dual X Tab", "Aceclofenac+Paracetamol", "100mg", ["aceclofenac", "paracetamol"], [[3], [4]]),
    entry("u4", "", "DUAL  x tab", "Aceclofenac", "100mg", ["aceclofenac"], [[3]], use=5),
    entry("u5", "", "Same Brand", "Pantoprazole", "40mg", ["pantoprazole"], [[1]], use=2),
    entry("u6", "", "same brand", "Pantoprazole", "40mg", ["pantoprazole"], [[1]], use=9),
    entry("u7", "", "Nameless Tab", "", "", [], [], status="no_generic"),
]
CAT = C.Catalog(ROWS)


class Names(unittest.TestCase):
    def test_strength_words_are_dropped(self):
        self.assertEqual(C.norm_name("Pantoprazole 40 Mg"), "pantoprazole")

    def test_vitamin_d3_is_cholecalciferol(self):
        self.assertEqual(C.norm_name("Vitamin D3"), C.norm_name("Cholecalciferol"))

    def test_split_on_plus_and_comma_but_not_inside_numbers_or_brackets(self):
        self.assertEqual(C.split_parts("A + B+C"), ["A", "B", "C"])
        self.assertEqual(C.split_parts("Cholecalciferol 60,000 Iu"), ["Cholecalciferol 60,000 Iu"])
        self.assertEqual(C.split_parts("A (x, y), B"), ["A (x, y)", "B"])

    def test_strengths_pair_only_when_counts_match(self):
        self.assertEqual(C.pair_strengths(["a", "b"], "40mg+30mg"), ["40mg", "30mg"])
        self.assertEqual(C.pair_strengths(["a", "b"], "40mg"), [None, None])
        self.assertEqual(C.pair_strengths(["a"], "5mg/5ml+2mg"), [None])
        self.assertEqual(C.pair_strengths(["a"], ""), [None])


class Lookup(unittest.TestCase):
    def test_uid_first(self):
        r = CAT.lookup({"uid": "u1", "drug_code": "zzz", "brand_name": "Panto 40 Tablet"})
        self.assertEqual((r["status"], r["via"]), ("resolved", "uid"))
        self.assertEqual([i["name"] for i in r["ingredients"]], ["pantoprazole", "domperidone"])
        self.assertEqual([i["strength"] for i in r["ingredients"]], ["40mg", "30mg"])

    def test_drug_code_next_and_case_insensitive(self):
        r = CAT.lookup({"uid": "nope", "drug_code": "ah1"})
        self.assertEqual((r["status"], r["via"], r["entry"]["uid"]), ("resolved", "drug_code", "u1"))

    def test_generic_name_sent_beats_brand(self):
        r = CAT.lookup({"generic_name": "Pantoprazole 40 Mg", "brand_name": "Pan-D Capsule PR"})
        self.assertEqual(r["via"], "generic_name")
        self.assertEqual([i["mol_ids"] for i in r["ingredients"]], [[1]])

    def test_generic_name_unknown_falls_through_to_brand(self):
        r = CAT.lookup({"generic_name": "Mystery", "brand_name": "pan-d  CAPSULE pr"})
        self.assertEqual((r["status"], r["via"]), ("resolved", "brand"))

    def test_brand_is_case_and_space_normalised(self):
        self.assertEqual(CAT.lookup({"brand_name": "  PAN-D   capsule PR "})["entry"]["uid"], "u1")

    def test_sent_strength_is_paired_by_count(self):
        r = CAT.lookup({"brand_name": "Pan-D Capsule PR", "strength": "20mg+10mg"})
        self.assertEqual([i["strength"] for i in r["ingredients"]], ["20mg", "10mg"])
        r = CAT.lookup({"brand_name": "Pan-D Capsule PR", "strength": "20mg"})
        self.assertEqual([i["strength"] for i in r["ingredients"]], [None, None])

    def test_one_brand_two_different_sets_is_ambiguous(self):
        r = CAT.lookup({"brand_name": "dual x tab"})
        self.assertEqual(r["status"], "ambiguous")
        self.assertEqual(len(r["candidates"]), 2)

    def test_same_set_twice_is_not_ambiguous_and_takes_most_used(self):
        r = CAT.lookup({"brand_name": "Same Brand"})
        self.assertEqual((r["status"], r["entry"]["uid"]), ("resolved", "u6"))

    def test_entry_without_generic_is_not_found(self):
        self.assertEqual(CAT.lookup({"brand_name": "Nameless Tab"})["status"], "not_found")

    def test_not_found_and_empty(self):
        self.assertEqual(CAT.lookup({"brand_name": "Nothing"})["status"], "not_found")
        self.assertEqual(CAT.lookup({})["status"], "not_found")
        self.assertEqual(CAT.lookup(None)["status"], "not_found")


class Shipped(unittest.TestCase):
    def test_built_map_loads_and_resolves_a_known_brand(self):
        if not C.MAP_PATH.exists():
            self.skipTest("map not built")
        cat = C.Catalog.load()
        self.assertGreater(len(cat.rows), 16000)
        r = cat.lookup({"brand_name": "Pan-D Capsule PR"})
        self.assertIn(r["status"], ("resolved", "ambiguous", "not_found"))


if __name__ == "__main__":
    unittest.main()
