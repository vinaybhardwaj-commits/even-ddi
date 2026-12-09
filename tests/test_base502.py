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


def grades(out, a, b):
    return sorted({x["grade"] for x in out["alerts"] if {x["name_a"], x["name_b"]} == {a, b}})


class TestFix3(Real):
    """v601-fix3: B1 (oral NSAID with the word gel), B2 (several medicines on one line are never one product), B3 (bare lithium),
    Entresto with sig words, a line of separators, and the DR data files."""
    MTX = "methotrexate 15 mg weekly"

    def mtx(self, text):
        return self.ask(text, self.MTX)

    # ---- B1
    def test_b1_oral_nsaid_gel_words_still_alert(self):
        for t in ("ibuprofen gel caps 400 mg", "ibuprofen gel capsule 400 mg", "Brufen 400 gel caps", "naproxen gel tab 500",
                  "ibuprofen softgel 400", "ibuprofen gelcaps 400", "ibuprofen liqui-gel 200", "ibuprofen gel cap 400"):
            with self.subTest(t=t):
                out = self.mtx(t)
                self.assertIn("major", grades(out, "ibuprofen" if "bru" in t.lower() or "ibu" in t.lower() else "naproxen", "methotrexate"))

    def test_b1_mixed_line_decided_per_part_in_either_order(self):
        for t in ("diclofenac gel + diclofenac 50 mg tablet", "diclofenac 50 mg tablet + diclofenac gel",
                  "ketoprofen gel + ketoprofen tab"):
            with self.subTest(t=t):
                mol = t.split()[0]
                out = self.mtx(t)
                self.assertIn("major", grades(out, mol, "methotrexate"))

    def test_b1_real_topical_gel_keeps_6_0_1_behaviour(self):
        out = self.mtx("diclofenac gel")
        self.assertEqual(grades(out, "diclofenac", "methotrexate"), [])
        self.assertEqual(out["suppressed"].get("local_route"), 1)
        out = self.mtx("Voveran emulgel")
        self.assertEqual(out["unresolved"], [])
        self.assertEqual(out["suppressed"].get("local_route"), 1)
        out = self.mtx("Volini gel")                       # as in 6.0.1: a skin line
        self.assertEqual(out["unresolved"], [])
        self.assertEqual(out["resolved"][0]["route"], "topical")

    # ---- B2
    def test_b2_same_molecule_parts_split(self):
        out = self.ask("Tab Warfarin 5mg, Tab Warfarin 1mg, Tab Fluconazole 150mg")
        self.assertIn("major", grades(out, "fluconazole", "warfarin"))
        self.assertEqual(len(out["resolved"]), 3)
        out = self.ask("Phenelzine 15 + Phenelzine 15 + Sertraline 50")
        self.assertEqual(grades(out, "phenelzine", "sertraline"), ["contraindicated"])
        out = self.ask("Sorbitrate 10 + Sorbitrate 5 + Viagra 50")
        self.assertIn("contraindicated", [a["grade"] for a in out["alerts"]])

    def test_b2_combination_brand_beside_its_ingredient(self):
        out = self.ask("Septran DS, Trimethoprim 100, Methotrexate 10")
        self.assertIn("contraindicated", grades(out, "methotrexate", "trimethoprim"))

    def test_b2_misspelt_part_follows_assumed_behaviour(self):
        for t, a, b, g in (("clarithromicin + simvastatin", "clarithromycin", "simvastatin", "contraindicated"),
                           ("clarithromycin + simvastatn 40", "clarithromycin", "simvastatin", "contraindicated"),
                           ("warfarinn + aspirin", "aspirin", "warfarin", "major")):
            with self.subTest(t=t):
                out = self.ask(t)
                self.assertIn(g, grades(out, a, b))

    def test_b2_numeric_slash_never_splits(self):
        out = self.ask("insulin 30/70")
        self.assertNotIn("split_lines", out)
        out = self.ask("paracetamol 500mg/5ml suspension")
        self.assertNotIn("split_lines", out)
        self.assertEqual(len(out["resolved"]), 1)

    def test_b2_new_separators(self):
        for t in ("Tab Simvastatin 40mg / Tab Clarithromycin 500mg", "simvastatin/clarithromycin", "simvastatin / clarithromycin",
                  "simvastatin plus clarithromycin", "simvastatin ＋ clarithromycin", "simvastatin | clarithromycin",
                  "simvastatin - clarithromycin", "simvastatin\nclarithromycin", "Tab Simvastatin 40mg Tab Clarithromycin 500mg"):
            with self.subTest(t=t):
                out = self.ask(t)
                self.assertEqual(grades(out, "clarithromycin", "simvastatin"), ["contraindicated"])
        out = self.ask("warfarin 5mg/aspirin 75mg")
        self.assertIn("major", grades(out, "aspirin", "warfarin"))

    def test_b2_known_combinations_and_numbers_never_split(self):
        for t in ("sacubitril/valsartan", "lopinavir/ritonavir", "amoxicillin/clavulanate", "sacubitril/valsartan 49/51 mg",
                  "Entresto 49/51 mg tablet", "Tab Augmentin 625"):
            with self.subTest(t=t):
                out = self.ask(t)
                self.assertNotIn("split_lines", out)
                self.assertEqual(len(out["resolved"]), 1)
                self.assertEqual(out["unresolved"], [])

    def test_b2_fallback_checks_every_pair_and_lists_the_line(self):
        r = self.c.service.resolver
        self.assertFalse(r.one_product("warfarin aspirin", {r.alias["warfarin"][0][0], r.alias["aspirin"][0][0]}))
        self.assertTrue(r.one_product("Septran DS", set(r.resolve("Septran DS")["ingredients"][i]["mol_id"] for i in (0, 1))))

    def test_b2_readable_part_checked_unreadable_part_listed(self):
        for t in ("aspirin, xyzzolam", "Tab Ecosprin 75 + Tab Zzqx 10"):
            with self.subTest(t=t):
                out = self.ask(t, "warfarin 5 mg")
                self.assertIn("major", grades(out, "aspirin", "warfarin"))
                self.assertTrue(out["unresolved"])
                self.assertNotIn("no_match", [u["reason"] for u in out["unresolved"]])
        out = self.ask("Cap Zzqx 150 + Tab Qwertyx", "warfarin 5 mg")
        self.assertEqual([u["reason"] for u in out["unresolved"]], [Service.SPLIT_REASON] * 2)

    def test_b2_clopilet_is_clopidogrel_alone(self):
        for t in ("Clopilet 75", "Tab Clopilet 75", "Clopilet 150", "Clopilet"):
            with self.subTest(t=t):
                self.assertEqual(names(self.ask(t)), {"clopidogrel"})
        self.assertEqual(names(self.ask("Clopilet A 75")), {"aspirin", "clopidogrel"})
        self.assertEqual(names(self.ask("Clopitab-A")), {"aspirin", "clopidogrel"})
        out = self.ask("Ecosprin 75; Clopilet 75; Acitrom 2")
        self.assertTrue(grades(out, "aspirin", "acenocoumarol"))
        self.assertTrue(grades(out, "aspirin", "clopidogrel"))       # Ecosprin and Clopilet are two products: their pair is checked

    # ---- B3
    def test_b3_bare_lithium_is_lithium_carbonate(self):
        for t in ("lithium", "lithium 300 mg", "Tab Lithium"):
            with self.subTest(t=t):
                self.assertEqual(names(self.ask(t)), {"lithium carbonate"})
        for other in ("diclofenac 50", "losartan 50", "fluoxetine 20", "piroxicam 20"):
            with self.subTest(other=other):
                a = self.ask("lithium", other)
                b = self.ask("lithium carbonate", other)
                self.assertEqual(sorted((x["grade"], x["name_b"]) for x in a["alerts"]), sorted((x["grade"], x["name_b"]) for x in b["alerts"]))
                self.assertTrue(a["alerts"])

    # ---- notes
    def test_entresto_with_sig_words(self):
        for t in ("Entresto 50 mg BD", "Tab. Entresto 50 mg twice daily", "Entresto 50 mg OD", "Entresto 50 mg 1-0-1", "tab Entresto 50 mg"):
            with self.subTest(t=t):
                out = self.ask(t, "enalapril 5 mg")
                self.assertEqual(out["unresolved"], [])
                self.assertEqual(grades(out, "enalapril", "sacubitril"), ["contraindicated"])
        out = self.ask("enalapril 5 mg + Entresto 50 mg")
        self.assertEqual(grades(out, "enalapril", "sacubitril"), ["contraindicated"])

    def test_line_of_separators_resolves_to_nothing(self):
        out = self.ask(" + , ; & and with ", "warfarin")
        self.assertEqual([i["name"] for r in out["resolved"] for i in r.get("ingredients") or []], ["warfarin"])
        self.assertEqual(out["alerts"], [])

    # ---- DR data
    def test_dr_files_exist_and_are_loaded(self):
        r = self.c.service.resolver
        self.assertGreater(len(r._dr_alias), 1000)
        self.assertGreater(len(r._dr_combo), 1000)
        self.assertIn("clopilet", r._dr_fix)

    def test_dr_alias_never_overrides_a_reading(self):
        r = self.c.service.resolver
        # a name the checker reads keeps its reading, with or without a DR alias
        self.assertEqual([i["name"] for i in r.resolve("Dolo 650")["ingredients"]], ["acetaminophen"])
        self.assertEqual([i["name"] for i in r.resolve("Clopitab-A")["ingredients"]], ["aspirin", "clopidogrel"])
        # a DR-only name resolves from the alias, flagged
        got = r.resolve("Arney 100")
        self.assertEqual(sorted(i["name"] for i in got["ingredients"]), ["sacubitril", "valsartan"])
        self.assertTrue(all(i.get("dr_alias") for i in got["ingredients"]))
        # a line nothing reads stays unread
        self.assertEqual(r.resolve("zzqxy 10")["status"], "unresolved")

    def test_dr_stem_with_two_compositions_is_not_an_alias(self):
        r = self.c.service.resolver
        self.assertNotIn("sorbitrate", r._dr_alias)          # Sorbitrate is isosorbide dinitrate and (CR) nitroglycerin in DR
        self.assertIn("valentas d", r._dr_alias)
        self.assertEqual(len(r._dr_alias["valentas d"]), 3)

    def test_dr_forms_file_classes(self):
        from resolver.core import _tsv, _ORAL_WORDS
        cls = {r[0]: r[1] for r in _tsv("dr_forms.tsv")}
        self.assertEqual(cls["tablet"], "oral")
        self.assertEqual(cls["soft gelatin capsule"], "oral")
        self.assertEqual(cls["gel"], "topical")
        self.assertEqual(cls["eye drop"], "ophthalmic")
        self.assertEqual(cls["injection"], "injection")
        self.assertIn("softgel", _ORAL_WORDS)
        self.assertNotIn("gel", _ORAL_WORDS)
        self.assertNotIn("for", _ORAL_WORDS)
