"""Emission contract on a real table: every provenance field on every interaction record (null when absent), every
table column carried, the external assessment beside our own grade, and the three states still apart:
graded / flagged_ungraded / no_data."""
import csv
import json
import os
import unittest

from engine.emit import EXTERNAL_FIELDS, PROVENANCE_FIELDS, carry, scrub
from engine.public import publish
from tests.test_api_support import real_table

LISTS = ("alerts", "information", "ungraded_pairs", "suppressed_pairs")


class Carry(unittest.TestCase):
    def test_absent_is_null_never_omitted(self):
        r = carry({"grade": "major"}, (), None)
        for k in PROVENANCE_FIELDS:
            self.assertIn(k, r)
            self.assertIsNone(r[k], k)
        self.assertEqual(r["table_fields"], {})


class RealTable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        table, why = real_table()
        if table is None:
            raise unittest.SkipTest(why)
        from api.serve import load_service
        cls.svc = load_service(table, no_pin=True)
        cls.engine = cls.svc.engine
        cls.rows = {}
        with open(os.path.join(table, "pairs.csv"), encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                cls.rows[(int(r["mol_a"]), int(r["mol_b"]))] = r

    def pair(self, k):
        """The engine's answer for the two molecules of k, one per line, form unknown."""
        return self.engine.check([{"line_id": "L%d" % i, "ingredients": [{"mol_id": m}]} for i, m in enumerate(k)])

    def check_record(self, a, public=False):
        """public: the record left through the API, so its table_fields hold the public spelling."""
        row = self.rows.get((a["mol_a"], a["mol_b"]), {})
        for k in PROVENANCE_FIELDS:
            self.assertIn(k, a)
        for c in self.engine.pair_columns:
            if c in ("mol_a", "mol_b", "grade"):
                continue
            self.assertTrue(c in a or c in a["table_fields"], c)
            if c in a["table_fields"]:
                want = scrub(row.get(c) or None)
                if public:
                    want = publish({"mol_a": a["mol_a"], "mol_b": a["mol_b"], "table_fields": {c: want}})
                    want = want["table_fields"][c]
                self.assertEqual(a["table_fields"][c], want, c)

    def test_external_assessment_sits_beside_our_grade(self):
        keys = [k for k, r in sorted(self.rows.items()) if r.get("conflicting_assessment")]
        if not keys:
            self.skipTest("this table carries no conflicting_assessment")
        seen = 0
        for k in keys:
            out = self.pair(k)
            recs = [a for a in out["alerts"] + out["suppressed_pairs"] if (a["mol_a"], a["mol_b"]) == k]
            self.assertTrue(recs, k)
            for a in recs:
                self.check_record(a)
                want = json.loads(self.rows[k]["conflicting_assessment"])
                self.assertEqual(a["grade"], self.rows[k]["grade"])  # ours stays
                got = a["conflicting_assessment"]
                for f in EXTERNAL_FIELDS:
                    self.assertEqual(got[f], want[f], f)  # the French tier verbatim
                self.assertIs(got["source_maintained"], False)
                seen += 1
        self.assertGreaterEqual(seen, len(keys))

    def ungraded_only(self):
        mols = sorted(self.engine.ungraded_only_mols())
        keys = [k for k, r in sorted(self.rows.items()) if r["grade"] == "insufficient"
                and (k[0] in mols or k[1] in mols)]
        if not keys:
            self.skipTest("this table has no molecule whose rows are all ungraded")
        return keys, set(mols)

    def test_ungraded_row_is_flagged_never_graded_and_never_silences_no_data(self):
        keys, only = self.ungraded_only()
        done = 0
        for k in keys:
            body = {"items": [{"line_id": "L%d" % i, "text": self.engine.mol_names[m]} for i, m in enumerate(k)],
                    "options": {"include_minor": True}}
            st, out, _ = self.svc.check(json.dumps(body).encode())
            self.assertEqual(st, 200)
            got = [sorted(i["mol_id"] for i in r.get("ingredients") or []) for r in out["resolved"]]
            if got != [[k[0]], [k[1]]]:
                continue  # the name does not resolve to exactly this molecule
            self.assertEqual((out["alerts"], out["information"]), ([], []), k)  # never a graded alert
            self.assertEqual(len(out["ungraded_pairs"]), 1, k)
            u = out["ungraded_pairs"][0]
            self.check_record(u, public=True)
            self.assertEqual((u["state"], u["severity"]), ("ungraded", None))
            for bad in ("grade", "alert_id", "action", "action_text", "signed"):
                self.assertNotIn(bad, u)
            self.assertNotIn("grade", u["table_fields"])
            flagged = {n["mol_id"] for n in out["no_interaction_data"] if n["reason"] == "no graded table rows"}
            self.assertEqual(flagged, only & set(k), k)  # the notice stays beside the ungraded row
            done += 1
            if done == 25:
                break
        self.assertGreater(done, 0)

    def test_no_data_molecule(self):
        paired = {m for k in self.rows for m in k} | set(self.engine._pair_mols())
        for m in sorted(set(self.engine.mol_names) - paired):
            st, out, _ = self.svc.check(json.dumps({"items": [{"text": self.engine.mol_names[m]},
                                                              {"text": "warfarin"}]}).encode())
            self.assertEqual(st, 200)
            if [i["mol_id"] for i in out["resolved"][0].get("ingredients") or []] != [m]:
                continue
            self.assertIn((m, "no table rows"), [(n["mol_id"], n["reason"]) for n in out["no_interaction_data"]])
            self.assertEqual((out["alerts"], out["ungraded_pairs"]), ([], []))
            return
        self.skipTest("every resolvable molecule has table rows")


if __name__ == "__main__":
    unittest.main()
