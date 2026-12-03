"""ENGINE: a STRUCTURED (form_source request) local route ignores ingredients with no pair rows.
Oracle: docs/product/engine-notes.md."""
import os
import unittest

import engine
from tests.resolver_testlib import named_table_dir

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABLES = ("ddi-table-v1.0.4-00ec364c", "ddi-table-v1.0.3-f7886242")


def tables():
    for name in TABLES:
        d = named_table_dir(name)
        if os.path.isfile(os.path.join(d, "RELEASE.json")):
            e = engine.load(d)
            yield e, {v.lower(): k for k, v in e.mol_names.items()}


def line(ids, names, lid, form, route, src):
    return {"line_id": lid, "ingredients": [{"mol_id": ids[n]} for n in names], "form": form, "route": route, "form_source": src}


class R18(unittest.TestCase):
    def go(self, names, form, route, src, partner="ibuprofen"):
        out = []
        for e, ids in tables():
            A = line(ids, names, "A", form, route, src)
            B = line(ids, [partner], "B", "tablet", "oral", "request")
            out.append((e, e.check([A, B], timing=False), ids))
        if not out:
            self.skipTest("no table")
        return out

    def test_no_pair_row_ingredients_do_not_block(self):
        for e, r, ids in self.go(["diclofenac", "linseed oil", "menthol"], "gel", "Topical", "request"):
            self.assertNotIn(ids["linseed oil"], e._pair_mols())
            self.assertNotIn(ids["menthol"], e._pair_mols())
            self.assertFalse(r["alerts"])
            self.assertTrue(any(s["local_kind"] == "skin" and s["reason"] == "local_route" for s in r["suppressed_pairs"]))

    def test_without_route_alert_kept(self):
        for e, r, ids in self.go(["diclofenac", "linseed oil", "menthol"], None, None, "none"):
            self.assertTrue(r["alerts"])

    def test_ingredient_with_pair_rows_not_local_blocks(self):
        # warfarin HAS pair rows and is not in the skin local set -> alert kept even with 'Topical'
        for e, r, ids in self.go(["diclofenac", "linseed oil", "warfarin"], "gel", "Topical", "request"):
            self.assertTrue(r["alerts"])
            self.assertTrue(any("not a locally acting drug" in (a["form_note"] or "") for a in r["alerts"]))

    def test_line_word_gets_no_relaxation(self):
        for e, r, ids in self.go(["diclofenac", "linseed oil", "menthol"], "gel", None, "line_word"):
            self.assertTrue(r["alerts"])
        for e, r, ids in self.go(["diclofenac", "linseed oil", "menthol"], "cream", None, "line_word"):
            self.assertTrue(r["alerts"])  # diclofenac+linseed+menthol: relaxation is request-only

    def test_missing_or_unknown_form_alerts(self):
        for src in (None, "none", "bogus"):
            for e, r, ids in self.go(["diclofenac", "linseed oil", "menthol"], "gel", "Topical", src):
                self.assertTrue(r["alerts"])

    def test_exception_still_fires(self):
        for e, ids in tables():
            A = line(ids, ["clotrimazole"], "A", "troche", "oromucosal", "request")
            B = line(ids, ["tacrolimus"], "B", "capsule", "oral", "request")
            r = e.check([A, B], timing=False)
            self.assertTrue(r["alerts"])

    def test_pulse_product_with_methyl_salicylate_documented(self):
        # methyl salicylate HAS pair rows and no ATC code: by the structured-route rule it still blocks
        for e, r, ids in self.go(["diclofenac", "linseed oil", "methyl salicylate", "menthol"], "gel", "Topical", "request"):
            self.assertIn(ids["methyl salicylate"], e._pair_mols())
            self.assertTrue(r["alerts"])


if __name__ == "__main__":
    unittest.main()
