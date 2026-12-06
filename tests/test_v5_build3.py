"""V5.0 fixes: one test per fix, each written to FAIL on the build before. Three assertions follow
later fixes (marked).
Needs DDI_TABLE_DIR (the build3 table folder), DDI_V5_PACK and DDI_V5_CONTENT_SHA256; the line-rule tests need nothing."""
import csv
import json
import os
import re
import unittest

from engine import v5, v5_rules as R

PACK = os.environ.get("DDI_V5_PACK")
PIN = os.environ.get("DDI_V5_CONTENT_SHA256")
TABLE = os.environ.get("DDI_TABLE_DIR")
csv.field_size_limit(10**9)

B1_STRINGS = ["Enoxaparin 40mg Prefilled Syringe", "Clexane 40 mg prefilled syringe", "Insulin Glargine 100IU Syringe",
              "Cremaffin Liquid Paraffin Syrup", "Nizral Shampoo", "Tetmosol Soap", "Fentanyl patch 25 mcg",
              "Nitroglycerin patch 5 mg", "Tacrolimus ointment 0.1%", "Digoxin oral solution", "Lithium oral solution",
              "Morphine oral solution", "Ciclosporin oral solution", "Timolol eye drops"]


class Rules(unittest.TestCase):
    """Line rules that need no data."""

    def kinds(self, *texts):
        return {k: m for k, _, m, _b in R.warnings(list(texts))}

    def test_4_false_rasa_triggers_removed(self):  #
        for t in ("Naga Keshar churna", "Nagkesar powder", "Zinc oxide cream", "Calamine zinc lotion"):
            self.assertNotIn("metal_containing", self.kinds(t), t)
        self.assertNotIn("metal_containing", self.kinds("Tankan bhasma"))
        self.assertIn("mineral_note", self.kinds("Tankan bhasma"))
        self.assertIn("mineral_note", self.kinds("Kamdudha ras"))
        self.assertNotIn("metal_containing", self.kinds("Kamdudha"))
        self.assertIn("metal_containing", self.kinds("Naga bhasma"))

    def test_4_homeopathic_metal_by_potency(self):  #
        for t in ("Arsenicum album 6C", "Mercurius solubilis Q", "Plumbum metallicum 3X", "Arsenicum album"):
            self.assertTrue(R.homeo_metal_words(t), t)
        for t in ("Arsenicum album 12C", "Arsenicum album 30C", "Mercurius solubilis 200C", "Plumbum 1M"):
            self.assertEqual(R.homeo_metal_words(t), [], t)
        self.assertEqual(R.homeo_metal_words("Mercurialis perennis Q"), [])

    def test_5_sentence_splitter_abbreviations(self):  #
        import importlib.util
        here = os.path.dirname(os.path.abspath(__file__))
        src = None
        for cand in (os.path.join(here, "..", "..", "tools", "mkpack.py"), os.path.join(here, "..", "tools", "mkpack.py")):
            if os.path.exists(cand):
                src = open(cand, encoding="utf-8").read()
        if src is None:
            self.skipTest("tools/mkpack.py not next to the tree")
        a, b = src.index("_ABBREV"), src.index("def cut(quote")
        ns = {"re": re}
        exec(src[a:b], ns)
        s = ns["sentences"]
        self.assertEqual(len(s("Take it with St. John's wort or Dr. Smith's advice, e.g. daily, i.e. at night, vs. none, "
                               "approx. 5 mg. Next sentence.")), 1)
        self.assertEqual(len(s("First sentence. Second sentence.")), 2)

    def test_6_free_text_negation_and_dgl(self):  #
        lay = v5.Layer.__new__(v5.Layer)
        lay._free = [(k, [re.compile(r"(?<![a-z0-9])(?:%s)(?![a-z0-9])" % p) for p in v]) for k, v in {
            "licorice": [r"glycyrrhiza", r"li(?:c|qu)orice", r"mulethi", r"yashtimadhu"],
            "st_johns_wort": [r"hypericum perforatum", r"st\.? john['’ ]?s wort"],
            "berberine": [r"berberine", r"berberis"], "fenugreek": [r"fenugreek", r"methi(?: dana)?"],
            "turmeric": [r"curcum", r"turmeric", r"haldi"], "garlic": [r"\bgarlic\b", r"lahsun"]}.items()]
        k = lambda t: lay._free_keys(t)
        self.assertEqual(k("Licorice free herbal tea"), set())
        self.assertEqual(k("herbal tea with no St John's wort"), set())
        self.assertEqual(k("DGL deglycyrrhizinated licorice chewable"), set())
        self.assertEqual(k("Licorice root extract 500 mg"), {"licorice"})
        self.assertEqual(k("St John's wort 300 mg"), {"st_johns_wort"})
        self.assertEqual(k("Berberine 500 mg"), {"berberine"})
        self.assertEqual(k("Methi dana powder"), {"fenugreek"})
        self.assertEqual(k("Haldi capsule"), {"turmeric"})
        self.assertEqual(k("Lahsun garlic oil capsule"), {"garlic"})

    def test_6_loose_key_rules(self):  #
        lay = v5.Layer.__new__(v5.Layer)
        rec = lambda name: {"products": [{"name": name}]}
        lay.aliases = {}
        lay.products = {"alex plus sugar free syrup 100 ml": rec("Alex Plus Sugar Free Syrup 100 ml"),
                        "cinn 25mg tablet": rec("Cinn 25mg Tablet"), "diclo plus sp tablet": rec("Diclo Plus SP Tablet"),
                        "ibugesic plus tablet": rec("IBUgesic Plus Tablet"), "naprosyn 500 tablet": rec("Naprosyn 500 Tablet")}
        lay.loose = {"alex": "alex plus sugar free syrup 100 ml", "cinn": "cinn 25mg tablet", "diclo sp": "diclo plus sp tablet",
                     "ibugesic": "ibugesic plus tablet", "naprosyn 500": "naprosyn 500 tablet"}
        for t in ("Alex", "Cinn", "Diclo SP", "Ibugesic"):
            self.assertIsNone(lay.find_product([t])[0], t)
        self.assertIsNotNone(lay.find_product(["Naprosyn 500 tablet"])[0])


@unittest.skipUnless(PACK and PIN and TABLE, "table or V5 pack not given")
class Checker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from api.lib import open_checker
        cls.c = open_checker(TABLE, no_pin=True, v5_path=PACK, v5_expect_content_sha256=PIN)
        from ddipack import v5data
        cls.pack = v5data.load(PACK)
        cls.pairs = list(csv.DictReader(open(os.path.join(TABLE, "pairs.csv"), encoding="utf-8")))
        cls.mol = {r["mol_id"]: r["preferred_name"] for r in csv.DictReader(open(os.path.join(TABLE, "molecules.csv"), encoding="utf-8"))}

    @classmethod
    def tearDownClass(cls):
        cls.c.close()

    def ask(self, items, **ctx):
        q = {"items": [{"text": t} for t in items], "options": {"v5": True}}
        if ctx:
            q["context"] = ctx
        st, b = self.c.check_status(q)
        self.assertEqual(st, 200, b)
        return b, b["v5"]

    def pair(self, b, v, x, y):
        out = []
        for a in b["alerts"]:
            if {a["name_a"].lower(), a["name_b"].lower()} == {x, y}:
                out.append(("base", a))
        for k in ("alerts", "information", "table_alerts", "conditional", "under_review"):
            for a in v[k]:
                if a.get("name_a") and a.get("name_b") and {a["name_a"].lower(), a["name_b"].lower()} == {x, y}:
                    out.append((k, a))
        return out

    # ---- 1 KCl
    def test_1_every_kcl_anticholinergic_row_is_solid_only(self):
        names = set(R_ANTICH)
        rows = [r for r in self.pairs if "630" in (r["mol_a"], r["mol_b"])
                and (r["name_b"] if r["mol_a"] == "630" else r["name_a"]).lower() in names]
        self.assertGreaterEqual(len(rows), 50)
        for r in rows:
            self.assertEqual((r["form_condition"], r["form_condition_drug"]), ("solid_oral_only", "630"), (r["name_a"], r["name_b"]))

    def test_1_ors_and_liquids_do_not_fire_with_dicyclomine_in_the_base_answer(self):
        for t in ("Electral Powder | ORS for Replenishing Body Fluids & Electrolytes | Flavour", "Electral Powder",
                  "Electral Rtd Liquid", "Electral Rtd Liquid Orange", "ORS sachet", "Potassium chloride oral solution",
                  "Potassium chloride syrup", "Potassium chloride powder for oral solution"):
            b, v = self.ask([t, "Cyclopam Tablet"])
            self.assertEqual(self.pair(b, v, "dicyclomine", "potassium chloride"), [], t)
        b, v = self.ask(["Potassium chloride 600 mg ER tablet", "Dicyclomine 10 mg tablet"])
        self.assertTrue(self.pair(b, v, "dicyclomine", "potassium chloride"))

    def test_1_ors_potassium_is_not_a_hyperkalaemia_row(self):
        for drug in ("Ibuprofen 400 mg tablet", "Lisinopril 10 mg tablet", "Losartan 50 mg tablet", "Spironolactone 25 mg tablet",
                     "Diclofenac 50 mg tablet", "Enalapril 5 mg tablet"):
            b, v = self.ask(["Electral Powder", drug])
            kcl = [a for a in b["alerts"] if "potassium chloride" in (a["name_a"], a["name_b"])]
            self.assertEqual(kcl, [], drug)
            self.assertEqual([x for x in self.pair(b, v, "potassium chloride", drug.split()[0].lower())
                              if x[0] != "suppressed"], [], drug)
        b, v = self.ask(["Potassium chloride 600 mg ER tablet", "Lisinopril 10 mg tablet"])
        self.assertTrue(self.pair(b, v, "potassium chloride", "lisinopril"))

    # ---- 2 table rows
    def test_2_active_vitamin_d_rows(self):
        def row(x, y):
            ids = {n: m for m, n in self.mol.items()}
            a, b = sorted((ids[x], ids[y]), key=int)
            for r in self.pairs:
                if (r["mol_a"], r["mol_b"]) == (a, b):
                    return r
        for x, y in (("calcitriol", "vitamin D"), ("calcifediol", "cholecalciferol"), ("alfacalcidol", "cholecalciferol"),
                     ("alfacalcidol", "calcium"), ("alfacalcidol", "calcium carbonate"), ("calcitriol", "cholecalciferol"),
                     ("calcitriol", "calcium carbonate")):
            r = row(x, y)
            self.assertIsNotNone(r, (x, y))
            self.assertEqual((r["grade"], r["action"]), ("moderate", "monitor"), (x, y))
            self.assertIn("calcium", r["action_text"].lower())
        self.assertEqual(row("calcitriol", "calcifediol")["grade"], "major")  # stays as the table says

    def test_2_vitamin_b3_is_nicotinamide(self):
        for t in ("Vitamin B3 500mg", "Niacin (as nicotinamide) 500mg", "Vitamin B3"):
            b, v = self.ask([t])
            self.assertEqual([i["name"] for i in b["resolved"][0]["ingredients"]], ["niacinamide"], t)

    def test_2_folic_acid_methotrexate_is_conditional(self):
        # supersedes the wording: no alert with low-dose methotrexate (test_v5_build4 the
        # conditional text stays for a methotrexate line that is not low dose
        b, v = self.ask(["Folic acid 5mg", "Methotrexate 50 mg injection"])
        hit = [a for a in b["alerts"] if {a["name_a"], a["name_b"]} == {"folic acid", "methotrexate"}]
        self.assertEqual(len(hit), 1)
        self.assertFalse(hit[0]["condition_evaluated"])
        self.assertIn("oncology methotrexate", hit[0]["condition_text"])
        self.assertIn("low-dose methotrexate", hit[0]["condition_text"])

    def test_2_pyridoxine_levodopa_only_without_carbidopa_or_benserazide(self):
        for line in ("Syndopa Plus", "Sinemet", "Carbidopa levodopa tablet", "Madopar 125"):
            b, v = self.ask([line, "Pyridoxine 50 mg"])
            self.assertEqual([a for a in b["alerts"] if "pyridoxine" in (a["name_a"], a["name_b"])], [], line)
            self.assertEqual(self.pair(b, v, "levodopa", "pyridoxine"), [], line)
        b, v = self.ask(["Levodopa 100 mg tablet", "Pyridoxine 50 mg"])
        self.assertTrue(self.pair(b, v, "levodopa", "pyridoxine"))

    # ---- 3 B1
    def test_3_the_fourteen_strings_are_never_n_and_a_named_drug_never_u(self):
        for t in B1_STRINGS:
            b, v = self.ask([t])
            ln = v["lines"][0]
            self.assertNotEqual(ln.get("answer"), "N", t)
            self.assertNotEqual(ln["read_status"], "not_a_medicine", t)
            if t != "Tetmosol Soap":  # monosulfiram is not a molecule of the table: "medicine, not read"
                self.assertNotEqual(ln.get("answer"), "U", t)
                self.assertEqual(ln["class"], "medicine", t)
            else:
                self.assertEqual(ln.get("answer"), "M")

    def test_3_enoxaparin_with_warfarin_alerts(self):
        for t in ("Enoxaparin 40mg Prefilled Syringe", "Clexane 40 mg prefilled syringe"):
            b, v = self.ask([t, "Warfarin 5 mg tablet"])
            self.assertTrue(self.pair(b, v, "enoxaparin", "warfarin"), t)

    # ---- 4 rasa and aconite
    def test_4_name_trigger_without_a_quote_is_moderate_review_inferred(self):
        # Chandraprabha vati: metal note, not the rasa wording clinical test_v5_build4
        for t in ("Arogyavardhini vati", "Tribhuvan kirti ras", "Mahayograj guggulu", "Sutshekhar ras",
                  "Vasant kusumakar ras", "Laxmi vilas ras"):
            b, v = self.ask([t])
            w = [x for x in v["warnings"] if x["type"] in ("rasa_name", "metal_containing")]
            self.assertTrue(w, t)
            self.assertEqual((w[0]["grade"], w[0]["action"]), ("moderate", "review"), t)
            self.assertEqual(w[0]["basis"], "INFERRED from name", t)
            self.assertIn("classical rasa preparation; these usually contain processed mercury, lead or arsenic; check the label",
                          w[0]["message"], t)

    def test_4_quote_naming_a_metal_is_major_review(self):
        b, v = self.ask(["Garbhapal Ras", "Hingula"])
        for x in v["warnings"]:
            if x["type"] == "metal_containing":
                self.assertEqual((x["grade"], x["action"]), ("major", "review"))
                self.assertEqual(x["message"], R.METAL_TEXT)
        self.assertTrue([x for x in v["warnings"] if x["type"] == "metal_containing"])

    def test_4_false_triggers_are_gone(self):
        for t, bad in (("Naga Keshar churna", "metal_containing"), ("Tankan", "metal_containing"), ("Kamdudha", "metal_containing"),
                       ("Sanjivani Vati", "metal_containing"), ("Zinc oxide cream", "metal_containing")):
            b, v = self.ask([t])
            self.assertNotIn(bad, [x["type"] for x in v["warnings"]], t)
            self.assertNotIn("rasa_name", [x["type"] for x in v["warnings"]], t)
        b, v = self.ask(["Sanjivani Vati"])
        self.assertIn("aconite", [x["type"] for x in v["warnings"]])
        b, v = self.ask(["Kamdudha"])
        self.assertIn("mineral_note", [x["type"] for x in v["warnings"]])

    def test_4_homeopathic_metals_by_potency(self):
        for t, fires in (("Arsenicum album 30C", False), ("Mercurius solubilis 200C", False), ("Plumbum metallicum 12C", False),
                         ("Arsenicum album 6C", True), ("SBL Arsenicum album Q mother tincture", True),
                         ("SBL Mercurius solubilis 3X", True)):
            b, v = self.ask([t])
            got = "metal_containing" in [x["type"] for x in v["warnings"]]
            self.assertEqual(got, fires, t)

    # ---- 5 quotes
    def test_5_no_shipped_quote_is_cut_mid_sentence(self):
        bad = []
        for f in self.pack["facts"]:
            q = f["evidence"]["quote"].strip()
            if re.search(r"\b(St|Dr|vs|e\.g|i\.e|approx)\.$", q) or not re.search(r"[.!?)\]”\"']$", q) and len(q) > 20:
                bad.append((f["evidence"]["record"], q[-40:]))
        self.assertEqual(bad, [])

    def test_5_licorice_cyp3a4_and_bromelain_partner_fixes(self):
        by = {(f["evidence"]["record"], tuple(f["partners"])): f for f in self.pack["facts"]}
        f = by[("S325", ("midazolam", "omeprazole"))]
        self.assertEqual(f["grade"], "minor")
        self.assertIn("modestly decrease", f["evidence"]["quote"])
        self.assertEqual(by[("S325", ("group:narrow_3a4",))]["grade"], "moderate")
        self.assertNotIn(("S255", ("group:anticoagulant", "group:narrow_2c9")), by)
        self.assertIn("CYP2C9", by[("S255", ("group:narrow_2c9",))]["evidence"]["quote"])
        self.assertNotIn("CYP2C9", by[("S255", ("group:anticoagulant",))]["evidence"]["quote"])

    # ---- 6 product keys and free text
    def test_6_loose_key_never_adds_ingredients(self):
        for t, bad in (("Alex", "PHENYLEPHRINE"), ("Fusid", "Spironolactone"), ("Diclo SP", "Paracetamol"),
                       ("Ibugesic", "Paracetamol")):
            b, v = self.ask([t])
            self.assertNotIn(bad.lower(), [i["name"].lower() for i in v["lines"][0]["ingredients"]], t)
            self.assertNotEqual(v["lines"][0].get("match"), "inferred", t)

    def test_6_one_word_lines_are_never_picked(self):
        for t in ("Dura", "Gaba", "Cinn", "Candid"):
            b, v = self.ask([t])
            ln = v["lines"][0]
            self.assertEqual(ln["ingredients"], [], t)
            self.assertFalse(ln.get("products"), t)

    def test_6_free_text_reads(self):
        for t, key in (("Methi dana powder 5 g", "fenugreek"), ("Haldi capsule", "turmeric"), ("Tulsi extract", "tulsi"),
                       ("Garlic 500 mg capsule", "garlic"), ("Lahsun oil capsule", "garlic"), ("Berberine 500 mg tablet", "berberine")):
            b, v = self.ask([t])
            subs = {s for i in v["lines"][0]["ingredients"] for s in i["substances"]}
            self.assertIn(key, subs, t)
        b, v = self.ask(["Licorice free herbal tea", "Digoxin 0.25 mg tablet"])
        self.assertEqual(self.pair(b, v, "digoxin", "licorice"), [])
        b, v = self.ask(["Zincovit"])
        self.assertTrue(v["lines"][0]["ingredients"])
        self.assertEqual(v["lines"][0]["ambiguous"], "ingredients")

    # ---- 7 homoeopathy
    def test_7_table_resolved_line_with_explicit_potency(self):
        # "Calcium carbonate 30C" names no homoeopathic remedy, maker or word: a medicine test_v5_build4
        for t in ("Hypericum 30C", "Belladonna 30C", "Hypericum 200C"):
            b, v = self.ask([t])
            ln = v["lines"][0]
            self.assertEqual((ln["class"], ln.get("answer")), ("homoeopathic", "A1"), t)
            self.assertNotEqual(ln["read_status"], "read_by_table", t)
        b, v = self.ask(["Hypericum 6C"])
        self.assertNotEqual(v["lines"][0].get("answer"), "A1")
        b, v = self.ask(["Vitamin C 500 mg", "Hypericum 30 x 2"])
        self.assertNotEqual(v["lines"][0].get("answer"), "A1")

    # ---- 8 sentinels
    def test_8_the_fourteen_sentinel_facts_are_in_the_pack(self):
        recs = {f["evidence"]["record"] for f in self.pack["facts"]}
        for n in range(14):
            self.assertIn("N%d" % n, recs)
        q = list(csv.DictReader(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "in", "sentinel",
                                                  "quote_check.csv"), encoding="utf-8"))) if os.path.exists(
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "in", "sentinel", "quote_check.csv")) else None
        if q is not None:
            self.assertEqual(sum(r["found_in_cache"] == "yes" for r in q), 14)

    def test_8_red_yeast_rice_is_case_report_at_most_moderate_monitor(self):
        ryr = [f for f in self.pack["facts"] if "red_yeast_rice" in f["substances"]]
        self.assertEqual(len(ryr), 4)
        for f in ryr:
            self.assertEqual(f["level"], "case_report")
            self.assertIn(f["grade"], ("moderate", "minor"))
            self.assertEqual(f["action"], "monitor")

    def test_8_gelusil_with_dolutegravir_fires(self):
        b, v = self.ask(["Gelusil", "Dolutegravir 50 mg tablet"])
        self.assertTrue(self.pair(b, v, "aluminum hydroxide", "dolutegravir"))
        self.assertTrue(self.pair(b, v, "magnesium hydroxide", "dolutegravir"))

    def test_8_stated_limits_stay_unfired(self):
        for sub in ("Fish oil omega 3 1000 mg capsule", "St John's wort 300 mg capsule"):
            partner = "Warfarin 5 mg tablet" if sub.startswith("Fish") else "Dabigatran 110 mg capsule"
            b, v = self.ask([sub, partner])
            facts = [a for k in ("alerts", "information") for a in v[k]
                     if {a.get("name_a", "").lower(), a.get("name_b", "").lower()} & {"dabigatran etexilate", "dabigatran"}]
            self.assertEqual(facts, [], sub)
        doc = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "V5.md")
        text = open(doc, encoding="utf-8").read()
        self.assertIn("fish oil", text.lower())
        self.assertIn("dabigatran", text.lower())

    # ---- 9 one pair once
    def test_9_a_pair_is_shown_once(self):
        b, v = self.ask(["Vitamin K 10 mg tablet", "Warfarin 5 mg tablet"])
        n = len(self.pair(b, v, "vitamin k", "warfarin"))
        self.assertEqual(n, 1, "vitamin K + warfarin")
        self.assertTrue(v["merged_with_base"])
        m = v["merged_with_base"][0]
        self.assertEqual(m["grade_shown"], "major")
        self.assertEqual(m["v5_grade"], "moderate")
        self.assertGreaterEqual(len(m["sources"]), 2)
        b, v = self.ask(["Levothyroxine 50 mcg tablet", "Ferrous sulfate 200 mg tablet"])
        self.assertEqual(len(self.pair(b, v, "levothyroxine", "ferrous sulfate")), 1)


R_ANTICH = """amitriptyline amoxapine atropine benztropine brompheniramine chlorcyclizine chlorpheniramine chlorpromazine clemastine
clomipramine clozapine cyproheptadine desipramine dicyclomine dimenhydrinate diphenhydramine disopyramide doxepin doxylamine
flavoxate fluphenazine hydroxyzine imipramine meclizine nortriptyline orphenadrine perphenazine prochlorperazine promethazine
propantheline protriptyline pyrilamine scopolamine thioridazine trifluoperazine trihexyphenidyl trimipramine tripelennamine
triprolidine carbinoxamine clidinium cyclobenzaprine homatropine oxybutynin methscopolamine tolterodine darifenacin hyoscyamine
trospium solifenacin butylscopolamine glycopyrronium olanzapine biperiden cyclizine maprotiline procyclidine promazine""".split()


if __name__ == "__main__":
    unittest.main()
