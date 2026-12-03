"""A line without form_source is 'none' (fail-safe)."""
import os
import unittest

import engine
from engine.core import line_local_kind

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABLES = ("ddi-table-v1.0.4-00ec364c", "ddi-table-v1.0.3-f7886242")

CASES = [("moxifloxacin", "eye", "ophthalmic", "amiodarone"), ("ketoconazole", "topical", "topical", "atorvastatin"),
         ("metronidazole", "pv", "vaginal", "warfarin"), ("ciprofloxacin", "ear", "otic", "tizanidine"),
         ("clotrimazole", "local", "topical", "tacrolimus")]


class R17(unittest.TestCase):
    def test_missing_form_source_is_none(self):
        self.assertIsNone(line_local_kind("eye drops", "ophthalmic"))
        self.assertIsNone(line_local_kind("eye drops", "ophthalmic", None))
        self.assertEqual(line_local_kind("eye drops", "ophthalmic", "request"), "eye")

    def test_lines_without_form_source_alert(self):
        ran = 0
        for name in TABLES:
            d = os.path.join(ROOT, "data", "tables", name)
            if not os.path.isfile(os.path.join(d, "RELEASE.json")):
                continue
            e = engine.load(d)
            ids = {v.lower(): k for k, v in e.mol_names.items()}
            for a, f, r, b in CASES:
                for order in (0, 1):
                    A = {"line_id": "A", "ingredients": [{"mol_id": ids[a]}], "form": f, "route": r}  # NO form_source
                    B = {"line_id": "B", "ingredients": [{"mol_id": ids[b]}], "form": "tablet", "route": "oral", "form_source": "request"}
                    res = e.check([A, B] if order == 0 else [B, A], timing=False)
                    with self.subTest(table=e.table_id, case=a, order=order):
                        self.assertTrue(res["alerts"], (a, b))
                        info = {x["line_id"]: x for x in res.get("line_info", res.get("lines", []))} if isinstance(res.get("line_info", res.get("lines")), list) else {}
                        if "A" in info:
                            self.assertFalse(info["A"]["form_known"])
                    # an explicit 'request' still silences a genuinely local, locally-acting line (unchanged behaviour)
            ran += 1
        if not ran:
            self.skipTest("no named table present")


if __name__ == "__main__":
    unittest.main()
