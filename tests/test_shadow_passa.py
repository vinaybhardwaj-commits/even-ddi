"""FINAL replay pass A: engine r17 / resolver r10 interface (form_source carried, unchecked_parts, 089a cost line)."""
import os
import unittest

from shadow import core, replay
from tests.shadow_fakes import FakeResolver
from tests.test_shadow_round3 import TABLE, tmp


class Unchecked(FakeResolver):
    """Fake resolver that reports one part of 'Warfarin' as not checkable, as resolver r10 does."""
    def resolve(self, text, code=None, form=None, route=None):
        out = super().resolve(text, code, form, route)
        if out["status"] == "resolved" and text.lower() == "ketoconazole":
            out["unchecked_parts"] = [{"text": "some excipient", "reason": "not_checkable_component"}]
        return out


class PassA(unittest.TestCase):
    def test_line_carries_form_source(self):
        ln = core._line("A", {"ingredients": [], "form": "cream", "route": "topical", "form_source": "line_word"})
        self.assertEqual(ln["form_source"], "line_word")
        self.assertEqual(core._line("A", {"ingredients": [], "form": None, "route": None})["form_source"], "none")  # engine r17: missing is none

    def test_unchecked_reasons(self):
        self.assertEqual(core.unchecked_reasons({"unchecked_parts": [{"reason": "x"}]}, {}), ["x"])

    def test_form_b_unchecked_part_is_not_checked_not_no_interaction(self):
        import engine
        p = tmp(self, "b.csv", "drug_a,drug_b,n_prescriptions_12m\nketoconazole,metformin,7\nwarfarin,metformin,3\n")
        _, r = replay.run(TABLE, p, loaders=(Unchecked, engine.load))
        part = r["n_not_checked_part"]
        self.assertEqual(part, 7)
        self.assertEqual(part, sum(x["n"] for x in r["not_checked_part_rows"]))
        self.assertEqual(r["n_no_alert"] + part + sum(r["by_grade"].values()) + r["n_unresolved"], r["n_total"])
        for x in r["not_checked_part_rows"]:
            self.assertEqual(x["reasons"], ["not_checkable_component"])

    def test_cost_line_counts_unknown_form_and_silenced_upper_bound(self):
        import engine
        p = tmp(self, "c.tsv", "ref_grade\titem_a\titem_b\tn\nmoderate\tDiclofenac\tEtoricoxib\t5\n")
        _, r = replay.run(TABLE, p, loaders=(FakeResolver, engine.load))
        row = r["rows"][0]
        self.assertTrue(row["ours_grade"])
        self.assertTrue(row.get("form_unknown_alert"))
        self.assertIn("silenced_if_local", row)
        self.assertEqual(len(r["cost_rows"]), 1)

    def test_report_has_cost_and_not_checked_lines(self):
        import engine
        p = tmp(self, "c.tsv", "ref_grade\titem_a\titem_b\tn\nmoderate\tDiclofenac\tEtoricoxib\t5\n")
        md, _ = replay.run(TABLE, p, loaders=(FakeResolver, engine.load))
        self.assertIn("Cost line", md)
        self.assertIn("Not checked", md)


if __name__ == "__main__":
    unittest.main()
