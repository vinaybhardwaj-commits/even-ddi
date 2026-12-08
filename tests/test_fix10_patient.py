""" items 1-3 (fix10-patient): unreadable gestational age is a need; trimester/weeks conflict keeps all-pregnancy rows;
Beers class members keep the row's grade; no "review: review:" wording. Runs the new probes against the real V6 pack."""
import glob
import json
import os
import sys
import unittest

HOME = os.path.expanduser("~")
PACK = sorted(glob.glob(HOME + "/v6/v6-build8/out/pack/*.ddipack"))
SCORER = HOME + "/v6/v6-frozen/out/tools"
PROBES = os.path.join(os.path.dirname(__file__), "..", "..", "out", "new_probes.jsonl")


@unittest.skipUnless(PACK and os.path.isdir(SCORER) and os.path.isfile(PROBES) and os.environ.get("DDI_V6_PACK"), "needs the real packs (env6.sh) and out/new_probes.jsonl")
class D200Patient(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, SCORER)
        import score_frozen as S
        cls.S = S
        cls.C = S.load_checker(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")), PACK[0])
        cls.probes = [json.loads(l) for l in open(PROBES) if l.strip()]

    def test_probes(self):
        for p in self.probes:
            st, body = self.C.check_status(p["request"])
            its = self.S.flat(body.get("v6") or {})
            for a in p["assertions"]:
                self.assertTrue(self.S.check(a, st, body, its), p["probe"])

    def items(self, req):
        st, body = self.C.check_status(req)
        self.assertEqual(st, 200)
        return self.S.flat(body.get("v6") or {}), body

    def test_unreadable_weeks_is_a_need_not_a_conflict(self):
        its, body = self.items(self.probes[0]["request"])
        it = [i for i in its if i["section"] == "pregnancy"][0]
        self.assertEqual(it["grade"], "contraindicated")
        self.assertTrue(any("gestational age" in n for n in it["needs"]))
        self.assertFalse(any("Contradictory" in n for n in body["v6"].get("notes", [])))

    def test_no_double_review(self):
        req = {"items": [{"line_id": "L0", "text": "chlorpromazine 100 mg"}], "context": {"age_years": 78, "sex": "male", "as_of": "2026-12-08"}, "options": {"v6": True}}
        its, _ = self.items(req)
        for i in its:
            self.assertNotIn("review: review", str(i.get("action")))


if __name__ == "__main__":
    unittest.main()
