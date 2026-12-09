"""6.0.1 (rest): the V6 bug-report items that are code changes. Same service as tests/test_v6.py; the potassium test needs the 6.0.1 V6 pack."""
import unittest

from tests.test_v6 import Base, RANK


def sections(v, name):
    for it in v["patient"].get(name, []):
        yield it


class Rest(Base):
    # 1. Tisdale
    def test_tisdale_reads_icd_strings(self):
        v = self.v6(["ondansetron", "citalopram"], {"age_years": 70, "sex": "female", "potassium": 4.0, "qtc_ms": 430,
                                                   "diagnoses": ["I21.9", "A41.9", "I50.9"]})
        pts = v["patient"]["qt"]["tisdale"]["points"]
        self.assertTrue({"acute_mi", "sepsis", "heart_failure"} <= set(pts), pts)
        self.assertTrue(v["patient"]["qt"]["tisdale"]["exact"])

    def test_tisdale_not_exact_when_a_diagnosis_cannot_be_read(self):
        v = self.v6(["ondansetron", "citalopram"], {"age_years": 70, "sex": "female", "potassium": 4.0, "qtc_ms": 430,
                                                   "diagnoses": [{"code": "not a code"}, "I50.9"]})
        t = v["patient"]["qt"]["tisdale"]
        self.assertFalse(t["exact"])
        v = self.v6(["ondansetron", "citalopram"], {"age_years": 70, "sex": "female", "potassium": 4.0, "qtc_ms": 430,
                                                   "diagnoses": ["suspected sepsis"]})
        self.assertFalse(v["patient"]["qt"]["tisdale"]["exact"])

    # 2. genotypes
    def pgx(self, drugs, gen=None, hla=None):
        ctx = {}
        if gen:
            ctx["genotypes"] = gen
        if hla:
            ctx["hla"] = hla
        return self.v6(drugs, ctx)["pgx"]["items"]

    def test_wild_type_diplotype_is_read(self):
        its = self.pgx(["clopidogrel"], [{"gene": "CYP2C19", "diplotype": "wild type/*2"}])
        self.assertTrue(any(i["grade"] == "major" and "Intermediate" in i["why"] for i in its), its)

    def test_two_alleles_in_one_entry_is_a_need(self):
        its = self.pgx(["carbamazepine", "abacavir"], [{"gene": "HLA-B", "result": "HLA-B*15:02 and *57:01 positive"}])
        self.assertTrue(its and all(i["grade"] is None for i in its), its)
        self.assertTrue(any(i.get("unreadable") for i in its))

    def test_allele_key_is_read(self):
        its = self.pgx(["carbamazepine"], [{"gene": "HLA-B", "allele": "*15:02", "result": "positive"}])
        self.assertTrue(any(i["grade"] == "contraindicated" for i in its), its)

    def test_no_result_is_a_need_and_never_echoed(self):
        for txt in ("No Result", "No HLA-B Result"):
            its = self.pgx(["abacavir"], [{"gene": "HLA-B", "result": txt}])
            self.assertTrue(its and all(i["grade"] is None for i in its), its)
            self.assertTrue(all(txt.lower() not in i["why"].lower() for i in its), its)

    # 3. as_of
    def test_as_of_out_of_range_has_a_note(self):
        for d in ("1999-05-01", "2999-05-01"):
            out = self.v6(["fluconazole"], {"as_of": d})
            self.assertTrue(any("context.as_of" in n for n in out["notes"]), out["notes"])
        out = self.v6(["fluconazole"], {"as_of": "2026-12-08"})
        self.assertFalse(any("context.as_of" in n for n in out["notes"]))

    def test_start_after_stop_is_a_note_and_unreadable_dates(self):
        out = self.ask([{"text": "fluconazole", "start": "2026-06-01", "stop": "2026-01-01"}, "simvastatin"])["v6"]
        self.assertTrue(any("dates of fluconazole were not used" in n for n in out["notes"]), out["notes"])
        self.assertTrue(any(i["action"] == "needs correct dates" for i in out["timing"]["items"]))

    # 4. notes and sources
    def test_one_note_per_unreadable_value(self):
        out = self.v6(["warfarin", "ibuprofen"], {"pregnant": "yes", "breastfeeding": "yes"})
        for n in out["notes"]:
            self.assertEqual(out["notes"].count(n), 1)
        self.assertEqual(len([n for n in out["notes"] if n.startswith("context.pregnant")]), 1, out["notes"])

    def test_needs_items_from_a_row_carry_quote_and_source(self):
        out = self.v6(["dabigatran", "metformin", "diazepam", "ibuprofen", "warfarin", "methotrexate"], {"pregnant": True})
        n = 0
        for it in self.flat(out):
            if it["grade"] is None and it.get("needs") and it.get("rows_used"):
                n += 1
                self.assertTrue(it.get("quote") and it.get("source_url"), it)
        self.assertGreater(n, 0)

    # 5. stacks
    def test_larger_stack_is_not_graded_lower_than_its_pair(self):
        out = self.v6(["morphine", "alprazolam", "gabapentin"])
        pair = [i for i in out["stacks"] if sorted(i["drugs"]) == ["alprazolam", "morphine"]]
        self.assertTrue(pair and pair[0]["grade"] == "major")
        for i in out["stacks"]:
            if {"morphine", "alprazolam"} <= set(i["drugs"]):
                self.assertLessEqual(RANK[i["grade"]], RANK["major"], i)

    def test_potassium_stack_new_raisers(self):
        for names in (["lisinopril", "spironolactone"], ["losartan", "trimethoprim"], ["enalapril", "triamterene"],
                      ["ramipril", "amiloride"], ["lisinopril", "potassium chloride"]):
            out = self.v6(names)
            self.assertTrue(any(i.get("stack") == "potassium" for i in out["stacks"]), (names, out["stacks"]))

    def test_triple_whammy_stays_off(self):
        out = self.v6(["lisinopril", "ibuprofen", "furosemide"])
        self.assertFalse(any(i.get("stack") == "triple_whammy" for i in out["stacks"]))

    # 6. salts
    def test_lithium_carbonate_reaches_lithium_rows(self):
        a = self.v6(["lithium carbonate"], {"crcl": 25, "age_years": 70})
        b = self.v6(["lithium"], {"crcl": 25, "age_years": 70})
        sa = sorted((i["section"], i["grade"]) for i in self.flat(a) if "lithium" in i["drugs"])
        sb = sorted((i["section"], i["grade"]) for i in self.flat(b) if "lithium" in i["drugs"])
        self.assertTrue(sb)
        self.assertEqual(sa, sb)

    # 7. kidney
    def test_dabigatran_no_recommendation_is_a_review_item(self):
        out = self.v6(["dabigatran"], {"crcl": 12, "age_years": 70})
        its = [i for i in out["patient"]["renal"] if i["drugs"] == ["dabigatran"]]
        self.assertEqual(len(its), 1)
        self.assertIsNone(its[0]["grade"])
        self.assertIn("cannot be provided", its[0]["quote"])
        self.assertTrue(its[0]["source_url"])
        out = self.v6(["dabigatran"], {"crcl": 40, "age_years": 70})
        self.assertFalse([i for i in out["patient"]["renal"] if i["drugs"] == ["dabigatran"]])


if __name__ == "__main__":
    unittest.main()
