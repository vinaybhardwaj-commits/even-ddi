"""Explicit tables, never 'the last v1.0.4 sorted'."""
import os
import unittest

import engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABLES = ("ddi-table-v1.0.4-00ec364c", "ddi-table-v1.0.3-f7886242")


def _t(name):
    d = os.path.join(ROOT, "data", "tables", name)
    return d if os.path.isfile(os.path.join(d, "RELEASE.json")) else None


class R16(unittest.TestCase):
    def each(self, fn):
        ran = 0
        for name in TABLES:
            d = _t(name)
            if d is None:
                continue
            e = engine.load(d)
            ids = {v.lower(): k for k, v in e.mol_names.items()}
            fn(e, lambda n: [{"mol_id": ids[n]}])
            ran += 1
        if not ran:
            self.skipTest("no named table present")

    def alerts(self, e, ing, a, form, route, b, src="request"):
        r = e.check([{"line_id": "A", "ingredients": ing(a), "form": form, "route": route, "form_source": src},
                     {"line_id": "B", "ingredients": ing(b), "form": "tablet", "route": "oral", "form_source": "request"}], timing=False)
        return r

    def test_f1_systemic_subgroups_never_local(self):
        cases = [("cabergoline", "vaginal tablet", "vaginal", "clarithromycin"), ("acetazolamide", "eye drops", "ophthalmic", "lithium"),
                 ("methylergonovine", "vaginal", "vaginal", "clarithromycin"), ("acitretin", "topical", "topical", "methotrexate"),
                 ("flibanserin", "vaginal", "vaginal", "ketoconazole"), ("abrocitinib", "topical", "topical", "fluconazole"),
                 ("verteporfin", "eye", "ophthalmic", "warfarin")]

        def fn(e, ing):
            for a, f, r, b in cases:
                with self.subTest(table=e.table_id, case=a):
                    self.assertTrue(self.alerts(e, ing, a, f, r, b)["alerts"], (a, b))
        self.each(fn)

    def test_f1_set(self):
        for c in ("D05B", "D10B", "D11AH05", "D11AH07", "D11AH08", "D11AH10", "S01EC01", "S01EC05", "S01LA01", "G02AB", "G02CB", "G02CX02"):
            self.assertIn(c, engine.core.Engine.NEVER_LOCAL_ATC)

    def test_f2_non_listed_route_contradicts_local_form(self):
        routes = ["intra-articular", "intravitreal", "intralesional", "intradermal", "intracameral", "subconjunctival", "retrobulbar",
                  "periocular", "epidural", "intrathecal", "infiltration", "local infiltration", "nerve block", "nebulised", "PEG",
                  "intrauterine", "unknown", "other", "NA", "?", "oral", "iv"]
        for r in routes:
            for f in ("topical", "cream", "ointment", "eye drops", "ophthalmic", "eye"):
                self.assertIsNone(engine.core.line_local_kind(f, r, "request"), (f, r))
        self.assertEqual(engine.core.line_local_kind("cream", "topical", "request"), "skin")
        self.assertEqual(engine.core.line_local_kind("eye drops", "ophthalmic", "request"), "eye")

        def fn(e, ing):
            for a, f, r, b in (("triamcinolone", "topical", "intra-articular", "ritonavir"), ("triamcinolone", "ophthalmic", "intravitreal", "ritonavir"),
                               ("triamcinolone", "eye drops", "intravitreal", "clarithromycin"), ("triamcinolone", "cream", "intralesional", "ritonavir"),
                               ("triamcinolone", "ointment", "intradermal", "ritonavir"), ("lidocaine", "cream", "epidural", "amiodarone"),
                               ("lidocaine", "ointment", "local infiltration", "amiodarone"), ("lidocaine", "cream", "infiltration", "amiodarone"),
                               ("triamcinolone", "cream", "unknown", "ritonavir"), ("triamcinolone", "cream", "NA", "ritonavir"),
                               ("triamcinolone", "cream", "?", "ritonavir")):
                with self.subTest(table=e.table_id, case=(a, f, r)):
                    res = self.alerts(e, ing, a, f, r, b)
                    self.assertTrue(res["alerts"], (a, f, r, b))
                    self.assertFalse(res["lines"][0]["form_known"])
        self.each(fn)

    def test_form_word_field(self):
        self.assertEqual(engine.core.line_local_kind("eye drops", None, "line_word"), "eye")
        self.assertIsNone(engine.core.line_local_kind(None, None, "none"))

    def test_soap_and_wash_local_skin(self):
        from resolver import normalise as N
        for form in ("soap", "body wash", "bodywash", "face wash", "facewash", "hand wash", "handwash"):
            self.assertEqual(engine.core.line_local_kind(form, None, "line_word"), "skin")
            self.assertEqual(engine.core.line_local_kind(form, None, "request"), "skin")
        self.assertEqual(N.line_word_form(N.light("KZ PLUS SOAP 75GM").split()), ("ok", "soap"))
        self.assertEqual(N.line_word_form(N.light("Keto Soap").split()), ("ok", "soap"))
        self.assertEqual(N.line_word_form(N.light("Zoltyl Ketoconazole 2% Soap").split()), ("ok", "soap"))
        self.assertEqual(N.line_word_form(N.light("Ketoconazole 2% Body Wash").split()), ("ok", "body wash"))
        self.assertEqual(N.line_word_form(N.light("Ketoconazole 2% Scalp Shampoo").split()), ("ok", "shampoo"))
        self.assertEqual(N.line_word_form(N.light("Ketoconazole Topical Shampoo").split()), ("ok", "shampoo"))
        self.assertEqual(N.line_word_form(N.light("Ketoconazole shampoo 200 mg tab").split()), ("ambiguous", None))
        self.assertEqual(engine.core.line_local_kind("soap", "LOCALLY", "request"), "skin")
        self.assertEqual(engine.core.line_local_kind("cream", "LOCAL", "request"), "skin")
        self.assertEqual(engine.core.line_local_kind(None, "LOCALLY", "request"), "skin")
        self.assertIsNone(engine.core.line_local_kind("tablet", "oral", "request"))
        self.assertIsNone(engine.core.line_local_kind("soap", "oral", "request"))
        self.assertIsNone(engine.core.line_local_kind("soap", "local anaesthetic injection", "request"))

    def test_soap_and_local_routes_suppress_systemic_alert(self):
        e = engine.load(os.path.join(ROOT, "tests", "fixtures", "engine_table"))
        ids = {v.lower(): k for k, v in e.mol_names.items()}
        ing = lambda n: [{"mol_id": ids[n]}]
        # soap with no route (line_word) -> suppressed as local_route
        r = self.alerts(e, ing, "ciprofloxacin", "soap", None, "tizanidine", src="line_word")
        self.assertEqual(r["alerts"], [])
        self.assertEqual(r["suppressed"].get("local_route"), 1)
        # soap + LOCALLY -> suppressed as local_route
        r = self.alerts(e, ing, "ciprofloxacin", "soap", "LOCALLY", "tizanidine", src="request")
        self.assertEqual(r["alerts"], [])
        self.assertEqual(r["suppressed"].get("local_route"), 1)
        # cream + LOCAL -> suppressed as local_route
        r = self.alerts(e, ing, "ciprofloxacin", "cream", "LOCAL", "tizanidine", src="request")
        self.assertEqual(r["alerts"], [])
        self.assertEqual(r["suppressed"].get("local_route"), 1)
        # oral tablet -> stays contraindicated
        r = self.alerts(e, ing, "ciprofloxacin", "tablet", "oral", "tizanidine", src="request")
        self.assertEqual([a["grade"] for a in r["alerts"]], ["contraindicated"])


if __name__ == "__main__":
    unittest.main()
