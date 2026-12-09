"""Base fixes: (A) two medicines on one free-text line are read as two lines, (B) no excipient name is an alias of an active,
(C) a bare class word is never a guessed molecule, (D) HEAD of /v1/health and /v1/version answers 200 with no body."""
import unittest

from api.lib import open_checker
from tests.test_api_support import FakeEngine, FakeResolver, FIXTURE, real_table
from api.core import Service
import json


def names(out):
    return {i["name"] for r in out["resolved"] for i in r.get("ingredients") or []}


def pairs(out):
    return {tuple(sorted((a["name_a"], a["name_b"]))) for a in out["alerts"]}


class Real(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t, why = real_table()
        if not t:
            raise unittest.SkipTest(why)
        cls.c = open_checker(t, no_pin=True)

    def ask(self, *texts, **opt):
        q = {"items": [{"line_id": "L%d" % i, "text": x} for i, x in enumerate(texts)]}
        if opt:
            q["options"] = opt
        st, out = self.c.check_status(q)
        self.assertEqual(st, 200)
        return out


class TestSplit(Real):
    def test_two_medicines_each_separator(self):
        for sep in (", ", " + ", "; ", " & ", " and ", " with "):
            with self.subTest(sep=sep):
                out = self.ask("warfarin" + sep + "aspirin")
                self.assertIn(("aspirin", "warfarin"), pairs(out))
                self.assertEqual([r["line_id"] for r in out["resolved"]], ["L0.1", "L0.2"])
                self.assertEqual(out["split_lines"][0]["line_id"], "L0")
                self.assertEqual([p["line_id"] for p in out["split_lines"][0]["parts"]], ["L0.1", "L0.2"])
                self.assertIn("separate lines", out["split_lines"][0]["note"])
                self.assertEqual(out["unresolved"], [])

    def test_matches_two_lines(self):
        a = self.ask("warfarin, aspirin")
        b = self.ask("warfarin", "aspirin")
        self.assertEqual(pairs(a), pairs(b))

    def test_known_combinations_stay_one_product(self):
        for t in ("amoxicillin + clavulanic acid", "sacubitril/valsartan", "losartan + hydrochlorothiazide", "paracetamol and caffeine"):
            with self.subTest(t=t):
                out = self.ask(t)
                self.assertNotIn("split_lines", out)
                self.assertEqual([r["line_id"] for r in out["resolved"]], ["L0"])
                self.assertGreaterEqual(len(out["resolved"][0]["ingredients"]), 2)

    def test_part_that_does_not_resolve_is_listed(self):
        out = self.ask("warfarin, qqzzx, aspirin")
        self.assertIn(("aspirin", "warfarin"), pairs(out))
        un = [u for u in out["unresolved"] if u["text"] == "qqzzx"]
        self.assertEqual(len(un), 1)
        self.assertEqual(un[0]["reason"], "more than one medicine on one line; send one medicine per line")
        self.assertEqual(un[0]["line_id"], "L0.2")

    def test_one_medicine_with_sig_words_is_not_split(self):
        for t in ("metformin 500mg, 1 tab, twice daily", "metformin 500 mg with food", "paracetamol, acetaminophen"):
            with self.subTest(t=t):
                out = self.ask(t)
                self.assertNotIn("split_lines", out)
                self.assertEqual([r["line_id"] for r in out["resolved"]], ["L0"])

    def test_line_id_clash_and_v6_note(self):
        q = {"items": [{"line_id": "L0.1", "text": "digoxin"}, {"line_id": "L0", "text": "warfarin, aspirin"}]}
        st, out = self.c.check_status(q)
        self.assertEqual(st, 200)
        ids = [r["line_id"] for r in out["resolved"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids[0], "L0.1")

    def test_name_fields_and_codes_are_not_split(self):
        st, out = self.c.check_status({"items": [{"text": "warfarin, aspirin", "generic_name": "warfarin"}]})
        self.assertEqual(st, 200)
        self.assertNotIn("split_lines", out)

    def test_split_lines_absent_without_a_split(self):
        self.assertNotIn("split_lines", self.ask("warfarin", "aspirin"))


class TestExcipient(Real):
    def test_dimethyl_isosorbide_is_not_isosorbide(self):
        out = self.ask("dimethyl isosorbide", "sildenafil")
        self.assertEqual(out["alerts"], [])
        self.assertEqual([u["text"] for u in out["unresolved"]], ["dimethyl isosorbide"])
        self.assertNotIn("isosorbide", names(out))

    def test_real_isosorbide_still_alerts(self):
        out = self.ask("isosorbide mononitrate", "sildenafil")
        self.assertIn(("isosorbide", "sildenafil"), pairs(out))

    def test_alias_removed_from_resolver(self):
        from resolver.core import EXCIPIENT_ALIASES
        r = self.c.service.resolver
        for k in EXCIPIENT_ALIASES:
            self.assertNotIn(k, r.alias)
            self.assertIn(k, r.nondrug)


class TestClassWords(Real):
    def test_bare_class_words_are_unresolved(self):
        for t, cls in (("Insulin", "insulin"), ("insulin injection", "insulin"), ("INSULIN 10 units", "insulin"), ("insulin pen", "insulin"),
                       ("statin", "statin"), ("Statins 20 mg tab", "statin"), ("antibiotic", "antibiotic"), ("antibiotics", "antibiotic")):
            with self.subTest(t=t):
                out = self.ask(t)
                self.assertEqual(out["resolved"][0]["ingredients"], [])
                self.assertEqual(out["unresolved"][0]["reason"], "which %s? name the product" % cls)
                self.assertEqual(out["unresolved"][0].get("did_you_mean"), [])

    def test_named_products_still_resolve(self):
        for t in ("insulin glargine", "atorvastatin", "amoxicillin", "insulin isophane", "Insulin Regular"):
            with self.subTest(t=t):
                out = self.ask(t)
                self.assertEqual(out["unresolved"], [], t)

    def test_class_word_in_name_field(self):
        st, out = self.c.check_status({"items": [{"text": "", "generic_name": "insulin"}]})
        self.assertEqual(st, 200)
        self.assertEqual(out["unresolved"][0]["reason"], "which insulin? name the product")


class TestNsaidGels(Real):
    @unittest.skip("change E reverted for 6.0.1 under D-215")
    def test_nsaid_gel_is_topical(self):
        for m in ("diclofenac", "ketoprofen", "piroxicam", "aceclofenac", "ibuprofen", "naproxen"):
            with self.subTest(m=m):
                out = self.ask(m + " gel", "methotrexate")
                self.assertEqual(out["alerts"], [])
                self.assertEqual(out["resolved"][0]["route"], "topical")
                self.assertEqual(out["resolved"][0]["local_kind"], "skin")

    def test_nsaid_tablet_still_alerts(self):
        for m in ("ketoprofen", "naproxen", "diclofenac"):
            with self.subTest(m=m):
                self.assertEqual(len(self.ask(m + " tablet", "methotrexate")["alerts"]), 1)


class TestStubUnaffected(unittest.TestCase):
    def test_resolver_without_split_support(self):
        svc = Service(FakeResolver(), FakeEngine(), FIXTURE)
        st, out, _ = svc.check(json.dumps({"items": [{"text": "a, b"}]}).encode())
        self.assertEqual(st, 200)
        self.assertNotIn("split_lines", out)


if __name__ == "__main__":
    unittest.main()


class TestFix2(Real):
    """v601-fix2: a split form with form words and strengths is split; a declined multi-medicine line is never silent;
    sacubitril/valsartan brands resolve."""

    def test_form_word_and_strength_parts_split(self):
        for t in ("Tab Warfarin 5mg + Tab Aspirin 75mg", "Cap Warfarin 5 mg, Tab Aspirin 75 mg", "T. Warfarin + T. Aspirin",
                  "Tab Warfarin 5mg and Tab Aspirin 75mg", "Tab Warfarin 5mg; Tab Aspirin 75mg"):
            with self.subTest(t=t):
                out = self.ask(t)
                self.assertIn(("aspirin", "warfarin"), pairs(out))
                self.assertEqual([r["line_id"] for r in out["resolved"]], ["L0.1", "L0.2"])

    def test_declined_multi_medicine_line_is_listed(self):
        r = self.c.service.resolver
        self.assertFalse(r.multi_unknown("Tab Warfarin 5mg"))
        self.assertFalse(r.multi_unknown("sacubitril/valsartan"))
        self.assertTrue(r.multi_unknown("Warfarin + Aspirin"))

    def test_sacubitril_valsartan_brands(self):
        for b in ("Entresto", "Vymada", "Azmarda", "Sacurise", "Valentas"):
            with self.subTest(b=b):
                out = self.ask("%s 49/51 mg tablet" % b)
                self.assertEqual(out["unresolved"], [])
                self.assertEqual(names(out), {"sacubitril", "valsartan"})

    def test_enalapril_entresto_contraindicated(self):
        out = self.ask("enalapril", "Entresto 49/51 mg tablet")
        self.assertIn(("enalapril", "sacubitril"), pairs(out))
        self.assertEqual([a["grade"] for a in out["alerts"] if {a["name_a"], a["name_b"]} == {"enalapril", "sacubitril"}], ["contraindicated"])
