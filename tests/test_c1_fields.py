"""C1: duration / "to continue" tails in the name rescue, and the V6 dose / status / date reading in api parse."""
import unittest

import resolver
from resolver import v6n
from tests.resolver_testlib import discover_table
from api import core

TABLE = discover_table()


class Tails(unittest.TestCase):
    def test_tail_words(self):
        self.assertEqual(v6n._drop_tail("apixaban 2.5 mg bd for a month"), ("apixaban 2.5 mg bd", ["for a month"]))
        self.assertEqual(v6n._drop_tail("apixaban 2.5 mg bd to continue")[0], "apixaban 2.5 mg bd")
        self.assertEqual(v6n._drop_tail("warfarin 5 mg x 5 days")[0], "warfarin 5 mg")
        self.assertEqual(v6n._drop_tail("warfarin 5 mg"), (None, []))
        self.assertEqual(v6n._drop_release("nifedipine 10 mg immediate release")[0], "nifedipine 10 mg")


@unittest.skipIf(TABLE is None, "no real table")
class Rescue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)
        cls._scope = v6n.active(True)
        cls._scope.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls._scope.__exit__(None, None, None)

    def test_tails_resolve_with_words_listed(self):
        for text in ("apixaban 2.5 mg BD for a month", "apixaban 2.5 mg BD to continue", "apixaban 2.5 mg for 2 weeks"):
            r = self.R.resolve(text)
            self.assertEqual(r["status"], "resolved", (text, r))
            self.assertEqual([i["name"] for i in r["ingredients"]], ["apixaban"])
            # "for 2 weeks" is read by the base resolver and carries no ignored_words key; the key is present only when the rescue dropped words
            if "weeks" not in text:
                self.assertTrue(r.get("ignored_words"), (text, r))

    def test_a_tail_never_rescues_an_unknown_name(self):
        r = self.R.resolve("zzqxy 5 mg for a month")
        self.assertEqual(r["status"], "unresolved", r)


class Parse(unittest.TestCase):
    def p(self, **kw):
        import json
        it = dict({"line_id": "a", "text": "warfarin 5 mg"}, **kw)
        raw = json.dumps({"items": [it], "options": {"v6": True}}).encode()
        return core.Service.parse(None, raw)["items"][0]

    def test_dose_rule(self):
        r = self.p(daily_dose="10", dose_unit="mg")
        self.assertEqual((r["daily_dose"], r["dose_unit"]), (10.0, "mg"))
        r = self.p(daily_dose="2.5", dose_unit="g")
        self.assertEqual((r["daily_dose"], r["dose_unit"]), (2500.0, "mg"))
        r = self.p(daily_dose=0.5, dose_unit="G")
        self.assertEqual((r["daily_dose"], r["dose_unit"]), (500.0, "mg"))
        r = self.p(daily_dose=200, dose_unit="mcg")
        self.assertEqual((r["daily_dose"], r["dose_unit"]), (200, "microgram"))
        for bad in ("1e3", "-5", "10 mg", "", "abc", True):
            r = self.p(daily_dose=bad, dose_unit="mg")
            self.assertIsNone(r["daily_dose"], bad)

    def test_status_and_datetime(self):
        r = self.p(status="Active", start="2026-12-01 10:30:00", stop="2026-12-05 08:00")
        self.assertEqual((r["status"], r["start"], r["stop"]), ("active", "2026-12-01T10:30:00", "2026-12-05T08:00"))
        with self.assertRaises(core.BadRequest):
            self.p(status="Actif")
        with self.assertRaises(core.BadRequest):
            self.p(start="2026-13-01 10:30:00")

    def test_repeated_key_refused_on_raw_body(self):
        raw = b'{"items":[{"line_id":"a","text":"warfarin 5 mg","text":"x"}],"options":{"v6":true}}'
        with self.assertRaises(core.BadRequest):
            core.Service.parse(None, raw)

    def test_v4_path_unchanged(self):
        import json
        raw = json.dumps({"items": [{"line_id": "a", "text": "warfarin", "status": "Active"}]}).encode()
        with self.assertRaises(core.BadRequest):
            core.Service.parse(None, raw)


if __name__ == "__main__":
    unittest.main()
