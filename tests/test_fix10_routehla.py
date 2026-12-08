""" items 4, 6, 7 (fix10-routehla): route words, HLA unreadable need, A*31:01, B*1502 spellings. Pack-backed tests are skipped without the packs."""
import os
import unittest

from engine import v6

def _table():
    import glob
    v5 = os.environ.get("DDI_V5_PACK") or ""
    c = glob.glob(os.path.join(os.path.dirname(os.path.dirname(v5)), "table", "*.ddipack")) if v5 else []
    return c[0] if c else None


_ENV = {k: os.environ.get(k) for k in ("DDI_TABLE_DIR", "DDI_V4_PACK", "DDI_V5_PACK", "DDI_V6_PACK")}   # other test modules rewrite the env
_ENV["DDI_TABLE_DIR"] = _table()


class RouteWords(unittest.TestCase):
    def test_slash_notations(self):
        for r in ("i/v", "I/V", "p/o", "P/O", "s/c", "i/m", "s/l"):
            self.assertEqual(v6.route_field_kind(r), ("systemic", None), r)
        self.assertEqual(v6.route_field_kind("a/a"), ("local", "skin"))

    def test_form_word_beats_site_words(self):
        self.assertIsNone(v6.route_kind(["Tab clarithromycin 500 mg (nasal sinusitis)"], "oral", ["clarithromycin"]))
        self.assertIsNone(v6.route_kind(["Tab ciprofloxacin 500 mg (ear infection)"], "oral", ["ciprofloxacin"]))
        self.assertIsNone(v6.route_kind(["Tab ciprofloxacin 500 mg (ear infection)"], None, ["ciprofloxacin"]))
        self.assertIsNone(v6.route_kind(["Tab clarithromycin 500 mg"], "oral", []))
        self.assertEqual(v6.route_kind(["ciprofloxacin 0.3% eye drops"], "oral", []), "unknown")

    def test_form_word_with_local_route_is_conflict(self):
        self.assertEqual(v6.route_kind(["Tab clarithromycin 500 mg"], "a/a", []), "unknown")
        self.assertEqual(v6.route_kind(["Tab clarithromycin 500 mg"], "topical", []), "unknown")
        self.assertEqual(v6.route_kind(["clarithromycin vaginal tablet"], "vaginal", []), "vaginal")
        self.assertEqual(v6.route_kind(["diclofenac gel"], "topical", []), "skin")


class HlaRead(unittest.TestCase):
    def test_spellings(self):
        for s in ("HLA-B*1502 positive", "B1502", "B*1502", "HLA-B*15:02", "B*15:02 pos"):
            self.assertEqual(v6.Layer._hla(s)["phenotype"], "HLA-B*15:02 positive", s)
        for a in ("5801", "5701"):
            self.assertIn("*%s:%s" % (a[:2], a[2:]), v6.Layer._hla("B*%s" % a)["phenotype"])
        self.assertEqual(v6.Layer._hla("B*5801 negative")["result"], "negative")

    def test_unreadable_is_none(self):
        self.assertIsNone(v6.Layer._hla({"allele": "B*15:02", "result": "positive", "detected": False}))
        self.assertIsNone(v6.Layer._hla({"allele": "B*15:02", "positive": "1"}))
        self.assertEqual(v6.Layer._hla_unread(["B*15:02", "positive"])["allele"], "B*15:02")


@unittest.skipUnless(all(_ENV.values()) and os.path.exists(str(_ENV["DDI_TABLE_DIR"]) + ".sha256"), "no packs")
class WithPack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from api.lib import open_checker

        def pin(p):
            return [l.split()[1] for l in open(p + ".sha256") if l.startswith("content_sha256")][0]
        e = _ENV
        cls.C = open_checker(e["DDI_TABLE_DIR"], pin(e["DDI_TABLE_DIR"]), v4_path=e["DDI_V4_PACK"], v4_expect_content_sha256=pin(e["DDI_V4_PACK"]),
                             v5_path=e["DDI_V5_PACK"], v5_expect_content_sha256=pin(e["DDI_V5_PACK"]),
                             v6_path=e["DDI_V6_PACK"], v6_expect_content_sha256=pin(e["DDI_V6_PACK"]))

    def run_(self, items, extra=None):
        ctx = dict({"age_years": 50, "sex": "male", "as_of": "2026-12-08"}, **(extra or {}))
        st, b = self.C.check_status({"items": items, "context": ctx, "options": {"v6": True}})
        self.assertEqual(st, 200)
        return b["v6"]

    def v6_items(self, v):
        return v["exposure"] + v["stacks"] + v["pgx"]["items"] + [i for x in v["patient"].values() for i in (x if isinstance(x, list) else x.get("items", []))]

    def exposure_grade(self, items):
        v = self.run_(items)
        return [i.get("grade") for i in v["exposure"] if set(i["drugs"]) >= {"clarithromycin", "simvastatin"}], v

    def test_b2_and_notations(self):
        sim = {"line_id": "L0", "text": "simvastatin 40 mg tablet"}
        for line in ({"text": "Tab clarithromycin 500 mg (nasal sinusitis)", "route": "oral"}, {"text": "Tab clarithromycin 500 mg (nasal sinusitis)"},
                     {"text": "clarithromycin 500 mg bd", "route": "i/v"}, {"text": "clarithromycin 500 mg bd", "route": "p/o"},
                     {"text": "clarithromycin 500 mg bd", "route": "s/c"}, {"text": "clarithromycin 500 mg bd", "route": "i/m"}):
            g, v = self.exposure_grade([sim, dict(line, line_id="L1")])
            self.assertEqual(g, ["contraindicated"], line)

    def test_conflict_is_review_check_route(self):
        sim = {"line_id": "L0", "text": "simvastatin 40 mg tablet"}
        for r in ("a/a", "topical"):
            g, v = self.exposure_grade([sim, {"line_id": "L1", "text": "Tab clarithromycin 500 mg", "route": r}])
            self.assertEqual(g, [None], r)
            self.assertTrue(any("check route" in (i.get("action") or "") for i in v["exposure"]), r)

    def test_hla_unreadable_gives_needs(self):
        for h in ({"allele": "B*15:02", "result": "positive", "detected": False}, {"allele": "B*15:02", "positive": "1"},
                  {"allele": "B*15:02", "result": "positive", "status": "negative"}):
            v = self.run_([{"line_id": "L1", "text": "carbamazepine 200 mg bd"}, {"line_id": "L2", "text": "phenytoin 100 mg tds"}], {"hla": [h]})
            for d in ("carbamazepine", "phenytoin"):
                its = [i for i in v["pgx"]["items"] if i["drugs"] == [d] and i.get("unreadable")]
                self.assertTrue(its and its[0]["needs"] and its[0]["grade"] is None, (h, d))

    def test_a3101_and_b1502_spellings(self):
        for h in ("HLA-A*31:01", "HLA-B*1502 positive", "B1502", "B*1502"):
            v = self.run_([{"line_id": "L1", "text": "carbamazepine 200 mg bd"}], {"hla": [h]})
            self.assertTrue(any(i["drugs"] == ["carbamazepine"] and i["grade"] in ("contraindicated", "major") for i in v["pgx"]["items"]), h)


if __name__ == "__main__":
    unittest.main()
