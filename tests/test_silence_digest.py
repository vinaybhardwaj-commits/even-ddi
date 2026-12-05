"""Silence digest: weekly counts from the request log; no client or patient field in the output."""
import importlib.util
import json
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("silence_digest", os.path.join(ROOT, "scripts", "silence_digest.py"))
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)


def rec(ts, **kw):
    return json.dumps(dict({"ts": ts, "path": "/v1/check", "status": 200, "client_ref": "REFMARK", "key_id": "KEYMARK",
                            "context_present": True, "n_unresolved": 0, "unresolved": [], "no_data": [],
                            "no_row_pairs": []}, **kw))


LOG = [rec("2026-11-30T01:00:00Z", n_unresolved=1, unresolved=["TYPEDMARK"], no_data=["mupirocin"],
           no_row_pairs=[[1, 33]], minor_withheld=2, needs_input={"needs eGFR": 3}),
       rec("2026-12-06T23:00:00Z", no_row_pairs=[[1, 33]], no_row_pairs_total=250, needs_input={"needs eGFR": 1}),
       rec("2026-12-07T01:00:00Z"), rec("2026-12-07T02:00:00Z", status=400, n_unresolved=9), "not json", ""]


class Digest(unittest.TestCase):
    def test_weekly_counts(self):
        weeks, bad = D.collect(LOG)
        r = D.report(weeks, bad)
        self.assertEqual([w["week"] for w in r["weeks"]], ["2026-W49", "2026-W50"])
        a, b = r["weeks"]
        self.assertEqual((a["requests"], a["unread_lines"], a["requests_with_unread"], a["no_data_pairs"],
                          a["withheld_minors"], a["needs_input"]), (2, 1, 1, 251, 2, {"needs eGFR": 4}))
        self.assertEqual(a["no_data_pairs_top"], [{"pair": [1, 33], "n": 2}])
        self.assertEqual((b["requests"], b["unread_lines"], r["log_lines_not_read"]), (1, 0, 1))

    def test_no_client_field_and_no_typed_text_by_default(self):
        weeks, bad = D.collect(LOG)
        for out in (D.render(D.report(weeks, bad)), json.dumps(D.report(weeks, bad))):
            for mark in ("REFMARK", "KEYMARK", "TYPEDMARK", "context"):
                self.assertNotIn(mark, out)
        self.assertIn("TYPEDMARK", D.render(D.report(weeks, bad, show_text=True)))


if __name__ == "__main__":
    unittest.main()
