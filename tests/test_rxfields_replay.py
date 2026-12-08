"""rxfields over the real EMR replay (skipped when the replay file is absent):
no crash on any med line, per-field coverage floors, and pulse_vocab.csv agrees with the parser."""
import csv
import json
import os
import unittest
from collections import Counter

from engine import rxfields as R

REPLAY = os.environ.get("RXFIELDS_REPLAY", os.path.expanduser("~/v6/base/replay/in/REPLAY-FULL.jsonl"))
VOCAB = os.path.join(os.path.dirname(os.path.dirname(__file__)), "engine", "data", "pulse_vocab.csv")
FN = {"frequency": R.parse_frequency, "dosage": R.parse_dosage, "strength": R.parse_strength,
      "duration": R.parse_duration}
# floors are the measured coverage (of non-empty values), not the 99.5% target; REPORT.md explains the gap
FLOOR = {"frequency": 0.99, "dosage": 0.97, "strength": 0.98, "duration": 0.98}


@unittest.skipUnless(os.path.exists(REPLAY), "replay file not present")
class ReplaySweep(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.counts = {f: Counter() for f in FN}
        cls.lines = []
        with open(REPLAY) as fh:
            for ln in fh:
                for m in json.loads(ln)["meds"]:
                    cls.lines.append(m)
                    for f in FN:
                        cls.counts[f][m.get(f)] += 1

    def test_every_line_parses(self):
        for m in self.lines:
            r = R.parse_med(m)
            self.assertIn(r["schedule"]["kind"], ("regular", "weekly", "alternate_days", "periodic", "prn",
                                                    "stat", "once", "unreadable"))
            for i in r["ingredients"]:
                if i["daily_amount"] is None:
                    self.assertTrue(i["amount_reason"], m)

    def test_coverage_floors(self):
        for f, fn in FN.items():
            ok = tot = 0
            for v, c in self.counts[f].items():
                r = fn(v)
                if r.get("empty"):
                    continue
                tot += c
                ok += c if r["read"] else 0
            self.assertGreaterEqual(ok / tot, FLOOR[f], f)

    def test_vocab_matches_parser(self):
        self.assertTrue(os.path.exists(VOCAB), VOCAB)
        rows = list(csv.DictReader(open(VOCAB, newline="")))
        seen = {(r["field"], r["value"]): r for r in rows}
        for f, fn in FN.items():
            for v, c in self.counts[f].items():
                row = seen[(f, "" if v is None else v)]
                self.assertEqual(int(row["lines"]), c)
                r = fn(v)
                if r.get("empty"):
                    want = "unreadable: empty (field absent)"
                else:
                    want = "read" if r["read"] else "unreadable: " + r["reason"]
                self.assertEqual(row["status"], want, (f, v))


if __name__ == "__main__":
    unittest.main()
