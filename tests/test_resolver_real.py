"""Real-table resolver tests; skipped (with a printed reason) when no published table exists."""
import csv
import json
import time
import unittest
from pathlib import Path

import resolver
from resolver import normalise as N
from tests.resolver_testlib import codes_of, confirmed_fix, discover_table

TABLE = discover_table()
if TABLE is None:
    print("test_resolver_real: SKIPPED, no real table (DDI_TABLE_DIR, data/tables/CURRENT, "
          "data/tables/ddi-table-v0.9-*) found")


@unittest.skipIf(TABLE is None, "no real DDI table published yet")
class RealTable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t0 = time.perf_counter()
        cls.r = resolver.load(TABLE)
        cls.load_s = time.perf_counter() - t0

    def test_cold_load_budget(self):
        import subprocess, sys
        code = ("import time,resolver;c=time.process_time();resolver.load(%r);print(time.process_time()-c)" % str(TABLE))
        cpu = float(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                                   cwd=str(Path(__file__).resolve().parent.parent)).stdout)
        self.assertLess(cpu, 1.0)          # CPU seconds, fresh interpreter: immune to host load

    def test_table_id_matches_release(self):
        self.assertEqual(self.r.table_id, json.loads((TABLE / "RELEASE.json").read_text())["table_id"])

    def test_formulary_items_deterministic_and_fast(self):
        with open(TABLE / "formulary_items.csv", newline="", encoding="utf-8-sig") as fh:
            items = [r["item_text"] for r in csv.DictReader(fh)]
        self.r.warm()
        times, a, b = [], [], []
        for t in items:
            t0 = time.perf_counter()
            a.append(self.r.resolve(t))
            times.append(time.perf_counter() - t0)
        b = [self.r.resolve(t) for t in items]
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        times.sort()
        if times:
            self.assertLess(times[int(len(times) * 0.99) - 1 if len(times) > 1 else 0], 0.010)

    def test_v_answers_as_the_table_holds_them(self):
        """R2: the reviewed answers are data.  Assert exactly what the table encodes; report what it does not."""
        nd = {l.strip() for l in (TABLE / "non_drug_terms.csv").read_text(encoding="utf-8").splitlines()[1:]}
        for term in sorted(nd):
            x = self.r.resolve(term)
            self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "non_drug"), term)
        n = self.r.resolve("neomycin")
        self.assertEqual(n["status"], "resolved")
        self.assertEqual([i["name"].lower() for i in n["ingredients"]], ["neomycin"])
        f = self.r.resolve("framycetin")
        self.assertEqual([i["name"].lower() for i in f["ingredients"]], ["framycetin"])

    def test_vitamins_unresolved(self):
        v = self.r.resolve("Vitamins")
        if v["status"] == "resolved":
            self.skipTest("DATA issue for the knowledge track: this table maps 'Vitamins' to mol %s (alias) and has "
                          "no non_drug_terms row; the reviewed answer is 'unresolved'" % [i["mol_id"] for i in v["ingredients"]])
        self.assertEqual(v["status"], "unresolved")      # a label with no pair rows -> name_only_no_pairs
        self.assertIn(v["unresolved_reason"], ("non_drug", "name_only_no_pairs"))

    def test_interaction_links_are_used(self):
        links = (TABLE / "interaction_links.csv").read_text(encoding="utf-8").splitlines()[1:]
        if not links:
            print("test_resolver_real: NOTE interaction_links.csv is empty in this table "
                  "(estrone sulfate -> estrone is not encoded)")
        for l in links:
            name, mol = l.split(",")[:2]
            x = self.r.resolve(name)
            self.assertIn(int(mol), [i["mol_id"] for i in x["ingredients"]], name)

    def test_paracetamol_dolo_crocin_one_molecule(self):
        base = {i["mol_id"] for i in self.r.resolve("paracetamol")["ingredients"]}
        self.assertEqual(len(base), 1)
        for t in ("Dolo 650", "Dolo 650 tablet", "Calpol", "Paracip 500 tablet"):   # res11d: bare 'Crocin' / 'Paracip' are families, ambiguous
            x = self.r.resolve(t)
            self.assertEqual({i["mol_id"] for i in x["ingredients"]}, base, t)

    def test_fdc_brands_and_suffixes(self):
        telma_h = {i["name"] for i in self.r.resolve("Telma H")["ingredients"]}
        self.assertEqual(telma_h, {"telmisartan", "hydrochlorothiazide"})
        x = self.r.resolve("Telmisartan H")
        self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "ambiguous"))
        self.assertEqual(len(self.r.resolve("Ecosprin AV")["ingredients"]), 2)

    def test_combination_split_on_real_names(self):
        x = self.r.resolve("amoxicillin + clavulanic acid")
        self.assertEqual(len(x["ingredients"]), 2)
        self.assertEqual(self.r.resolve("telmisartan/hydrochlorothiazide")["status"], "resolved")

    def test_fuzzy_brand_and_generic_typos(self):
        for t, name in (("paracetmol", "acetaminophen"), ("telmisartn", "telmisartan")):
            x = self.r.resolve(t)                                 # one edit, one drug: read, and the answer says so
            self.assertEqual([i["name"] for i in x["ingredients"]], [name], t)
            self.assertEqual(len(x["spelling_assumed"]), 1, t)
        for t in ("parcetmol", "telmsartn"):
            x = self.r.resolve(t)                                 # two edits: never a molecule
            self.assertEqual((x["status"], x["ingredients"]), ("unresolved", []), t)
        self.assertEqual(self.r.resolve("zz5qx")["status"], "unresolved")


    # ---- the reviewers' lists, on the real table
    def _one(self, text):
        x = self.r.resolve(text)
        self.assertEqual(x["status"], "resolved", text)
        return x

    def test_f1_salts_with_pairs_stay_put(self):
        for t in ("Potassium chloride", "Sodium chloride", "Sodium bicarbonate", "Calcium carbonate", "Magnesium carbonate",
                  "Calcium chloride", "Magnesium chloride", "Potassium bicarbonate", "Manganese sulfate",
                  "Copper gluconate", "Gallium nitrate", "Tocopherol acetate"):
            x = self.r.resolve(t)
            if x["status"] != "resolved":
                continue
            a = self.r.alias.get(N.light(t))
            for i in x["ingredients"]:
                if a and a[0] and any(self.r.has_pairs(m) for m in a[0]):
                    self.assertIn(i["mol_id"], a[0], t)      # full name has pairs: kept, not stripped
                    self.assertFalse(i.get("salt_stripped"), t)
        self.assertEqual(self._one("Potassium chloride")["ingredients"][0]["name"], "potassium chloride")
        i = self._one("cefoperazone sodium")["ingredients"][0]
        self.assertEqual(i["name"], "cefoperazone")
        self.assertTrue(i["has_pairs"])

    def test_f2_anchored_no_pairs_returned_as_is(self):
        for t in ("Bimekizumab", "Ramiprilat", "Lactase", "Nemorexant", "Sacubitrilat", "Formic acid", "factor ii"):
            x = self.r.resolve(t)
            if x["status"] == "resolved":
                for i in x["ingredients"]:
                    if self.r.status.get(i["mol_id"]) != "name_only" and not self.r.has_pairs(i["mol_id"]):
                        self.assertNotIn("fuzzy_from_no_data_mol", i, t)
        i = self._one("Bimekizumab")["ingredients"][0]
        self.assertEqual((i["name"].lower(), i["has_pairs"]), ("bimekizumab", False))
        for t in ("Rivaroxiban", "Propranlol", "Ondanestron", "Tadalfil"):       # no fuzzy molecule
            for i in self.r.resolve(t)["ingredients"]:
                self.assertNotEqual(i["match"], "fuzzy", t)

    def test_f3_oral_syrups_with_menthol(self):
        x = self.r.resolve("Dextromethorphan + Chlorpheniramine + Menthol syrup")
        self.assertEqual((x["form"], x["route"]), ("syrup", "oral"))
        for t in ("Chlorpheniramine+Menthol+Paracetamol+Phenylephrine+Sodium Citrate",
                  "Bromhexine+Guaifensin+Menthol+Terbutaline", "Dextromethorphan + Chlorpheniramine + Menthol syrup"):
            x = self.r.resolve(t)
            self.assertNotEqual(x["route"], "topical", t)       # no skin rule on a mostly-systemic combination
            self.assertNotEqual(x["form"], "topical", t)

    def test_f4_astymin_not_betamethasone(self):
        x = self.r.resolve("ASTYMIN FORTE CAP")
        self.assertNotIn("betamethasone", [i["name"].lower() for i in x["ingredients"]])

    def test_f5_named_probes(self):
        base = {i["mol_id"] for i in self._one("Paracetamol")["ingredients"]}
        for t in ("Dolo 650",):       # res11d (C): bare 'Crocin' is ambiguous (family siblings differ)
            self.assertEqual({i["mol_id"] for i in self._one(t)["ingredients"]}, base, t)
        g = self.r.resolve("Ginko")
        self.assertIn(g["status"], ("resolved", "unresolved"))
        if g["status"] == "resolved":
            self.assertIn("gink", g["ingredients"][0]["name"].lower())
        x = self.r.resolve("Pytomenadione")      # never upgraded by fuzzy; a label is could-not-check
        fix = confirmed_fix(self.r, "pytomenadione")
        if fix:                                  # ... unless the table holds a confirmed fix of that spelling
            self.assertEqual([(i["mol_id"], i["name"], i["match"]) for i in x["ingredients"]],
                             [(fix[0], "vitamin K1", "confirmed_fix")])
            r = self.r                           # the label rule, on a label this table does hold
            label = next(k for k in sorted(r._inn) if r.alias[k][0] and len(r.alias[k][0]) == 1 and k.isalpha()
                         and r.status.get(r.alias[k][0][0]) == "name_only" and not r.has_pairs(r.alias[k][0][0])
                         and k not in r.item_text and k not in r.brand_idx and k not in r.nondrug)
            y = r.resolve(label)
            self.assertEqual((y["ingredients"], y["unresolved_reason"]), ([], "name_only_no_pairs"), (label, y))
        else:
            self.assertEqual(x["ingredients"], [])
            self.assertEqual(x["unresolved_reason"], "name_only_no_pairs")

    def test_nits(self):
        x = self.r.resolve("Miconazole oral gel")
        self.assertEqual((x["form"], x["route"]), ("oral gel", "oral"))
        self.assertIsNone(self.r.resolve("Dexamethasone 0.1 %")["form"])
        for t in ("Cream", "Amp", "Tab"):
            self.assertEqual(self.r.resolve(t)["status"], "unresolved", t)


    # ---- 
    def test_g1_free_text_generics_have_no_invented_form(self):
        for t in ("Tacrolimus 1mg BD", "Fusidic acid 500 mg", "Moxifloxacin 400 mg OD", "Omeprazole + Domperidone",
                  "Miconazole", "Tobramycin", "Chloramphenicol", "Clindamycin phosphate", "Aciclovir", "Estriol",
                  "Dinoprostone", "Gabapentin+Lidocaine+Baclofen", "Phenylephrine+Tropicamide", "Conjugated estrogen"):
            x = self.r.resolve(t)
            if x["status"] == "resolved":
                self.assertEqual((x["form"], x["route"], x["form_source"]), (None, None, "none"), t)

    def test_g2_injection_strings(self):
        for t in ("Lidocaine solution for injection", "Calcium gluconate solution for injection"):
            x = self.r.resolve(t)
            self.assertEqual((x["form"], x["route"]), ("injection", "parenteral"), t)
        self.assertIsNone(self.r.resolve("Lidocaine 2% solution")["route"])

    def test_g3_no_brand_fuzzy_anywhere(self):
        """Every 40th brand name + every formulary text: a fuzzy hit may only come from a generic alias."""
        import csv as _csv
        names = []
        with open(self.r._dir / "brands.csv", newline="", encoding="utf-8") as fh:
            names = [r["brand_name"] for r in _csv.DictReader(fh)][::40]
        for n in names:
            x = self.r.resolve(n)
            for i in x["ingredients"]:
                if i["match"] == "fuzzy":
                    key = N.light(n)
                    self.assertNotIn(key, self.r.brand_idx, n)       # an exact brand row never goes fuzzy
        self.assertEqual(self.r.resolve("ASTYMIN FORTE CAP")["status"], "unresolved")

    def test_g3_brand_without_ingredients_reason(self):
        orphans = [k for k in list(self.r.brand_idx)[:20000] if self.r._brand_rec(k) is None]
        if not orphans:
            self.skipTest("no brand row without ingredients in this table")
        x = self.r.resolve(orphans[0])
        self.assertEqual(x["unresolved_reason"], "brand_without_ingredients", orphans[0])

    def test_nit_mouthwash(self):
        x = self.r.resolve("Chlorhexidine mouthwash")
        self.assertNotIn("mouthwash", [i["name"].lower() for i in x["ingredients"]])


    def test_item6_insulin_and_calcium_carbonate(self):
        x = self.r.resolve("Insulin Soluble(Human Insulin, Regular Insulin) 300000% %+Isophane Insulin(Nph) 70 %")
        self.assertEqual(x["status"], "resolved")
        self.assertTrue(all(i["has_pairs"] for i in x["ingredients"]))
        self.assertEqual(len(x["ingredients"]), 2)
        i = self._one("calcium carbonate")["ingredients"][0]
        self.assertEqual((i["mol_id"], i["name"]), (121, "calcium carbonate"))
        x = self.r.resolve("Fluticasone", form="nasal spray", route="nasal")
        self.assertEqual((x["form"], x["route"]), ("nasal spray", "nasal"))


    # ---- 
    def test_h1_stripped_matches_never_supply_local_form(self):
        x = self.r.resolve("Predmet 16 mg tab")               # the held "Predmet 16 Tablet": brand, form and strength
        self.assertEqual({i["name"] for i in x["ingredients"]}, {"methylprednisolone"})
        self.assertEqual((x["form"], x["form_source"]), ("tablet", "line_word"))
        for t in ("Inj Magnesium Sulphate 4 g IV", "Magnesium sulphate 50% inj"):
            x = self.r.resolve(t)
            self.assertEqual((x["form"], x["form_source"]), ("injection", "line_word"), t)
            self.assertNotIn(x["route"], ("topical",), t)
        x = self.r.resolve("Premarin 0.625 mg tab")
        self.assertEqual((x["form"], x["route"]), ("tablet", "oral"))
        codes = codes_of(self.r, "PREDMET 8MG TAB")
        if not codes:                             # any tablet item whose whole text names one item only
            codes = sorted(i.code for k, v in self.r.item_text.items() if len(v) == 1 for i in v
                           if i.code and i.mols and (i.form, i.route) == ("tablet", "oral") and self.r._item_bad(i) is None)
        self.assertTrue(codes)
        text = self.r.item_code[codes[0].casefold()].text          # the item's whole text, however this table writes it
        x = self.r.resolve(text)
        self.assertEqual((x["form"], x["route"], x["form_source"]), ("tablet", "oral", "formulary_exact"))
        if text.lower() != "predmet 8mg tab":                      # a shorter text is no exact item text
            self.assertNotEqual(self.r.resolve("PREDMET 8MG TAB")["form_source"], "formulary_exact")

    def test_h1_sweep_no_oral_or_injection_word_turns_local(self):
        import csv as _csv
        local = {"topical", "ophthalmic", "otic", "nasal", "vaginal"}
        seen, bad = set(), []
        with open(self.r._dir / "formulary_items.csv", newline="", encoding="utf-8") as fh:
            rows = list(_csv.DictReader(fh))[::4]
        for row in rows:
            k = N.stripped(N.fold(row["item_text"]))
            if not k or k in seen:
                continue
            seen.add(k)
            for suf in (" 500 mg tab", " inj", " 10 ml syrup", " cap", " iv"):
                o = self.r.resolve(k + suf)
                if o["route"] in local or o["form"] in local:
                    bad.append((k + suf, o["form"], o["route"]))
        self.assertEqual(bad, [])

    def test_h2_gels(self):
        for t in ("Aluminium Hydroxide Gel", "Magaldrate gel", "Oxetacaine + Aluminium hydroxide + Magnesium hydroxide gel", "Mucaine gel"):
            x = self.r.resolve(t)
            if x["status"] == "resolved":
                self.assertEqual(x["route"], "oral", t)
        x = self.r.resolve("Diclofenac gel")
        self.assertEqual((x["form"], x["route"]), ("gel", None))

    def test_h3_cough_products_not_topical(self):
        for t in ("Dextromethorphan + Menthol", "Dextromethorphan Hydrobromide + Menthol 10 ml TDS",
                  "Diphenhydramine + Menthol", "Chlorpheniramine Maleate + Menthol", "Cholecalciferol + Flaxseed Oil"):
            x = self.r.resolve(t)
            self.assertEqual((x["form"], x["route"], x["form_source"]), (None, None, "none"), t)


if __name__ == "__main__":
    unittest.main()
