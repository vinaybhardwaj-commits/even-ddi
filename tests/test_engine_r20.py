"""ENGINE r20 (v1.0.1): at most one alert per (line pair, molecule pair after merge)."""
import hashlib
import json
import os
import unittest

import engine

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "engine_merged_table")


def L(lid, mols):
    return {"line_id": lid, "ingredients": [{"mol_id": m, "name": ""} for m in mols],
            "form": "tablet", "route": "oral", "form_source": "request"}


def alert_ids(res):
    """Sorted alert_ids as the API computes them (copy of api.core.alert_id, recipe 2; api is not on this branch)."""
    info = {d["line_id"]: d for d in res["lines"]}
    out = []
    for a in res["alerts"]:
        p = [2] + [a[k] for k in ("mol_a", "mol_b", "grade", "action", "action_text", "form_condition")]
        p += [info[a[s]][k] for s in ("line_a", "line_b") for k in ("form_known", "local_kind")]
        out.append(hashlib.sha256(json.dumps(p, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()[:16])
    return sorted(out)


def both_orders(e, first, second):
    """The two lines forward and reversed, ids L0, L1 by position (the API default)."""
    return [e.check([dict(ln, line_id="L%d" % i) for i, ln in enumerate(order)], timing=False)
            for order in ((first, second), (second, first))]


def combo(mols, form=None):
    ln = {"ingredients": [{"mol_id": m, "name": ""} for m in mols], "form": form, "route": None,
          "form_source": "line_word" if form else "none"}
    if form:
        ln["form_word"] = form
    return ln


class R20(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e = engine.load(FIX)

    def alerts(self, *lines):
        return self.e.check(list(lines), timing=False)["alerts"]

    def check_order_free(self, e, first, second, pair):
        fwd, rev = both_orders(e, first, second)
        self.assertEqual([a["id"] for a in fwd["alerts"]], [pair])
        self.assertEqual(sorted(d["form_known"] for d in fwd["lines"]), [False, True])
        self.assertEqual(alert_ids(fwd), alert_ids(rev))

    def test_alert_id_ignores_line_order_with_default_ids(self):
        self.check_order_free(self.e, combo([4, 3], "eye drops"), combo([3, 4]), "3-4")

    def test_alert_id_ignores_line_order_real_table(self):
        # reviewer's rnd5 (F1): 'vorapaxar + somatropin eye drops' / 'somatropin + vorapaxar', v1.0.5 pair 1287-4203
        d = os.environ.get("DDI_TABLE_DIR") or os.path.expanduser("~/ddi-tables/ddi-table-v1.0.5-be889b9e")
        if not os.path.isfile(os.path.join(d, "RELEASE.json")):
            self.skipTest("no table")
        e = engine.load(d)
        if e.mol_names.get(1287) != "somatropin" or e.mol_names.get(4203) != "vorapaxar" or not e.lookup(1287, 4203):
            self.skipTest("table has no 1287-4203")
        self.check_order_free(e, combo([4203, 1287], "eye drops"), combo([1287, 4203]), "1287-4203")

    def test_only_mutual_aliases_merge(self):
        self.assertEqual(self.e.merged, {1: 1, 2: 1})

    def test_one_alert_worst_grade_either_id_and_either_order(self):
        for partner, grade, kept in ((3, "major", "2-3"), (6, "major", "1-6")):
            for lines in ((L("t", [1, 2]), L("p", [partner])), (L("p", [partner]), L("t", [2, 1]))):
                al = self.alerts(*lines)
                self.assertEqual([(a["id"], a["grade"]) for a in al], [(kept, grade)])
                self.assertEqual(al[0]["merged_ids"], ["1-%d" % partner, "2-%d" % partner])

    def test_tie_is_deterministic_lowest_ids(self):
        al = self.alerts(L("t", [2, 1]), L("p", [7]))
        self.assertEqual([(a["id"], a["action_text"]) for a in al], [("1-7", "Same A")])

    def test_different_molecules_all_kept(self):
        al = self.alerts(L("d", [4, 5]), L("m", [3]))  # one-way alias: not merged
        self.assertEqual([(a["id"], a["grade"]) for a in al], [("3-4", "moderate"), ("3-5", "minor")])
        self.assertTrue(all("merged_ids" not in a for a in al))
        al = self.alerts(L("t", [1, 2]), L("c", [3, 6, 7]))
        self.assertEqual([(a["id"], a["grade"]) for a in al], [("1-6", "major"), ("2-3", "major"), ("1-7", "moderate")])

    def test_other_line_pairs_keep_their_own_alert(self):
        al = self.alerts(L("t", [1, 2]), L("m1", [3]), L("m2", [3]))
        self.assertEqual(sorted((a["line_a"], a["line_b"]) for a in al), [("t", "m1"), ("t", "m2")])

    def test_twins_on_different_lines_are_different_line_pairs(self):
        al = self.alerts(L("a", [1]), L("b", [2]), L("m", [3]))
        self.assertEqual([(a["id"], a["line_a"]) for a in al], [("2-3", "b"), ("1-3", "a")])

    def test_same_pair_swapped_between_two_combination_lines(self):
        al = self.alerts(L("x", [3, 7]), L("y", [3, 7]))
        self.assertEqual(al, [])  # no 3-7 row
        al = self.alerts(L("x", [3, 4]), L("y", [3, 4]))
        self.assertEqual([(a["id"], a["line_a"], a["line_b"]) for a in al], [("3-4", "x", "y")])
        self.assertNotIn("merged_ids", al[0])


if __name__ == "__main__":
    unittest.main()
