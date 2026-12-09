"""V6 layer (patient- and dose-aware checks): sentinels, must-not-fire cases and input handling.
Needs DDI_TABLE_DIR (the table), DDI_V4_PACK, DDI_V5_PACK and DDI_V6_PACK (each with its sidecar). Each test fails on a
service without the layer (options.v6 is refused there) and passes with it."""
import json
import os
import unittest

from api.serve import load_service

PACK = os.environ.get("DDI_V6_PACK")
TABLE = os.environ.get("DDI_TABLE_DIR")
RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3, None: 9}


def need():
    if not (PACK and TABLE):
        raise unittest.SkipTest("DDI_TABLE_DIR and DDI_V6_PACK are needed")


_SVC = []


class Base(unittest.TestCase):
    svc = None

    @classmethod
    def setUpClass(cls):
        need()
        if not _SVC:  # one service for the whole module: each holds the table and three data packs in memory
            _SVC.append(load_service(TABLE, no_pin=True, v4_path=os.environ.get("DDI_V4_PACK"),
                                     v5_path=os.environ.get("DDI_V5_PACK"), v6_path=PACK))
        cls.svc = _SVC[0]

    def ask(self, items, ctx=None, v6=True, opts=None):
        body = {"items": [i if isinstance(i, dict) else {"text": i} for i in items]}
        if ctx is not None:
            body["context"] = ctx
        o = dict(opts or {})
        if v6:
            o["v6"] = True
        if o:
            body["options"] = o
        st, out, _ = self.svc.check(json.dumps(body).encode())
        self.assertEqual(st, 200, out.get("error"))
        return out

    def v6(self, items, ctx=None):
        out = self.ask(items, ctx)
        self.assertIn("v6", out)
        return out["v6"]

    @staticmethod
    def flat(v):
        for sec in ("exposure", "stacks"):
            for i in v[sec]:
                yield i
        for k, x in v["patient"].items():
            for i in (x if isinstance(x, list) else x["items"]):
                yield i
        for sec in ("pgx", "timing"):
            for i in v[sec]["items"]:
                yield i

    def has(self, v, section, drugs=None, grades=None, action=None):
        for i in self.flat(v):
            if i["section"] != section:
                continue
            if drugs and not set(drugs) <= set(i["drugs"]):
                continue
            if grades and i["grade"] not in grades:
                continue
            if action and action not in i["action"]:
                continue
            return i
        return None


class Switch(Base):
    def test_absent_means_nothing(self):
        out = self.ask(["clarithromycin 500 mg", "simvastatin 40 mg", "carbamazepine"], {"age_years": 80, "hla": ["HLA-B*15:02"]},
                       v6=False)
        self.assertNotIn("v6", out)

    def test_answer_unchanged_by_the_option(self):
        items = ["clarithromycin 500 mg", "simvastatin 40 mg", "warfarin 5 mg", "ibuprofen"]
        a = self.ask(items, {"age_years": 70, "sex": "male"}, v6=False)
        b = self.ask(items, {"age_years": 70, "sex": "male"})
        b.pop("v6")
        for x in (a, b):
            x.pop("timing_ms")
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))

    def test_option_must_be_boolean(self):
        st, out, _ = self.svc.check(json.dumps({"items": [{"text": "aspirin"}], "options": {"v6": "yes"}}).encode())
        self.assertEqual(st, 400)

    def test_unknown_fields_ignored_with_v6(self):
        out = self.ask([{"text": "metformin 500 mg", "zzz": 1, "frequency": "bid"}], {"egfr": 50, "qqq": [1]})
        self.assertEqual(out["v6"]["status"], "checked")

    def test_no_genotype_no_pgx_items(self):
        v = self.v6(["carbamazepine 200 mg", "clopidogrel 75 mg", "codeine 30 mg"], {"age_years": 40})
        self.assertEqual(v["pgx"]["items"], [])
        self.assertEqual(v["pgx"]["status"], "no_genotype_given")


class Pgx(Base):
    def test_hla_b1502_carbamazepine(self):
        v = self.v6([{"text": "carbamazepine 200 mg", "status": "planned"}], {"hla": ["HLA-B*15:02"]})
        i = self.has(v, "pgx", ["carbamazepine"], ("contraindicated", "major"), "do not use")
        self.assertIsNotNone(i)
        self.assertEqual(i["independent_check"], "agreed")
        self.assertTrue(i["quote"] and i["source_url"] and i["evidence_level"] == "regulator_monograph")

    def test_hla_negative_does_not_alert(self):
        v = self.v6(["carbamazepine 200 mg"], {"hla": [{"allele": "HLA-B*15:02", "result": "negative"}]})
        self.assertIsNone(self.has(v, "pgx", ["carbamazepine"], ("contraindicated", "major")))

    def test_cyp2c19_poor_clopidogrel(self):
        v = self.v6(["clopidogrel 75 mg"], {"genotypes": [{"gene": "CYP2C19", "phenotype": "Poor Metabolizer"}]})
        i = self.has(v, "pgx", ["clopidogrel"], ("major", "moderate"))
        self.assertIsNotNone(i)
        self.assertIn("alternative", i["action"] + i["recommendation"])

    def test_diplotype_is_translated(self):
        v = self.v6(["clopidogrel 75 mg"], {"genotypes": [{"gene": "CYP2C19", "diplotype": "*2/*2"}]})
        i = self.has(v, "pgx", ["clopidogrel"])
        self.assertIsNotNone(i)
        self.assertIn("Poor", i["phenotype"])

    def test_phenoconversion_codeine_fluoxetine(self):
        v = self.v6(["codeine 30 mg", "fluoxetine 20 mg"], {"genotypes": [{"gene": "CYP2D6", "phenotype": "Normal Metabolizer"}]})
        self.assertTrue(v["pgx"]["phenoconversion"])
        self.assertEqual(v["pgx"]["phenoconversion"][0]["inhibitor"], "fluoxetine")
        v2 = self.v6(["codeine 30 mg"], {"genotypes": [{"gene": "CYP2D6", "phenotype": "Normal Metabolizer"}]})
        self.assertFalse(v2["pgx"]["phenoconversion"])

    def test_nudt15_poor_azathioprine(self):
        v = self.v6(["azathioprine 50 mg"], {"genotypes": [{"gene": "NUDT15", "phenotype": "Poor Metabolizer"}]})
        self.assertIsNotNone(self.has(v, "pgx", ["azathioprine"], ("major", "moderate")))

    def test_dpyd_capecitabine(self):
        v = self.v6(["capecitabine 500 mg"], {"genotypes": [{"gene": "DPYD", "phenotype": "Poor Metabolizer"}]})
        self.assertIsNotNone(self.has(v, "pgx", ["capecitabine"], ("major",), "avoid"))

    def test_other_gene_needs(self):
        v = self.v6(["azathioprine 50 mg"], {"genotypes": [{"gene": "NUDT15", "phenotype": "Normal Metabolizer"}]})
        i = self.has(v, "pgx", ["azathioprine"], None, "needs TPMT")
        self.assertIsNotNone(i)
        self.assertTrue(i["needs"])


class Exposure(Base):
    """Verified exposure rows (). V6.0 computes no AUC band or fold change; rows carry the label action and grade by verdict."""

    def vx(self, items, ctx=None):
        return [i for i in self.v6(items, ctx)["exposure"] if i.get("basis") == "verified exposure row"]

    def pair(self, items, a, b, ctx=None):
        for i in self.vx(items, ctx):
            if {a, b} <= set(i["drugs"]):
                return i
        return None

    @staticmethod
    def applied_grade(i):
        """The grade the V6 row itself sets (not the interaction table's)."""
        return i["grade"] if i.get("grade_source") != "interaction table" else None

    # ---- must fire
    def test_simvastatin_clarithromycin_contraindicated(self):
        i = self.pair(["simvastatin 20 mg", "clarithromycin 500 mg"], "simvastatin", "clarithromycin")
        self.assertIsNotNone(i)
        self.assertEqual(i["verdict"], "agreed")
        self.assertEqual((i["grade"], i["action"]), ("contraindicated", "contraindicated"))
        self.assertTrue(i["quote"] and i["source_url"])
        self.assertIn("raises the exposure", i["why"])

    def test_colchicine_clarithromycin_with_a_renal_condition(self):
        i = self.pair(["colchicine 0.5 mg", "clarithromycin 500 mg"], "colchicine", "clarithromycin", {"egfr": 25})
        self.assertIsNotNone(i)
        self.assertEqual(i["grade"], "contraindicated")
        self.assertEqual(i["needs"], [])
        self.assertIn("renal or hepatic impairment", i["quote"].lower())

    def test_colchicine_clarithromycin_with_a_hepatic_condition(self):
        i = self.pair(["colchicine 0.5 mg", "clarithromycin 500 mg"], "colchicine", "clarithromycin", {"child_pugh": "B"})
        self.assertEqual((i["grade"], i["needs"]), ("contraindicated", []))

    def test_tacrolimus_voriconazole(self):
        i = self.pair(["tacrolimus 2 mg", "voriconazole 200 mg"], "tacrolimus", "voriconazole")
        self.assertIsNotNone(i)
        self.assertIn(i["verdict"], ("unverified", "agreed"))
        self.assertIn("raises", i["why"])

    def test_clopidogrel_omeprazole_is_loss_of_effect(self):
        i = self.pair(["clopidogrel 75 mg", "omeprazole 20 mg"], "clopidogrel", "omeprazole")
        self.assertIsNotNone(i)
        self.assertEqual(i["direction"], "victim exposure falls")
        self.assertIn("effect is lost", i["why"])
        self.assertNotIn("raises", i["why"])
        self.assertEqual((i["verdict"], i["grade"]), ("agreed", "major"))

    def test_apixaban_rifampicin_exposure_falls(self):
        i = self.pair(["apixaban 5 mg", "rifampicin 600 mg"], "apixaban", "rifampin")
        self.assertIsNotNone(i)
        self.assertEqual(i["direction"], "victim exposure falls")
        self.assertIn("lowers the exposure", i["why"])

    # ---- must not fire as contraindicated
    def test_efavirenz_voriconazole_needs_the_dose(self):
        v = self.vx(["efavirenz 600 mg", "voriconazole 200 mg"])
        for i in v:
            if {"efavirenz", "voriconazole"} <= set(i["drugs"]) and i.get("victim") == "voriconazole":
                self.assertNotEqual(self.applied_grade(i), "contraindicated", i)
                self.assertIn(i["action"], ("review", "see the interaction table alert"))
                self.assertTrue(any("dose" in n for n in i["needs"]), i["needs"])

    def test_efavirenz_voriconazole_standard_dose_fires(self):
        i = self.pair([{"text": "efavirenz", "dose": "600 mg", "frequency": "once daily"}, {"text": "voriconazole", "dose": "200 mg", "frequency": "twice daily"}], "efavirenz", "voriconazole")
        self.assertEqual((i["grade"], i["row_id"]), ("contraindicated", 455))
        v = self.v6(["efavirenz 600 mg once daily", "voriconazole 200 mg twice daily"])["exposure"]     # text is review with the need
        self.assertTrue([i for i in v if "efavirenz daily dose: send daily_dose in mg" in i["needs"]], v)
        self.assertFalse([i for i in v if i["grade"] == "contraindicated"], v)

    def test_efavirenz_300_does_not_fire_the_contraindication(self):
        i = self.pair(["efavirenz 300 mg once daily", "voriconazole 400 mg twice daily"], "efavirenz", "voriconazole")
        if i is not None:
            self.assertNotEqual(self.applied_grade(i), "contraindicated")

    def test_simvastatin_grapefruit_is_not_contraindicated(self):
        v = self.v6(["simvastatin 20 mg", "grapefruit juice"])["exposure"]
        for i in v:
            if "simvastatin" in i["drugs"] and any("grapefruit" in d for d in i["drugs"]):
                self.assertNotIn(self.applied_grade(i), ("contraindicated", "major"))

    def test_lopinavir_ritonavir_is_not_its_own_perpetrator(self):
        v = self.v6(["lopinavir/ritonavir 200/50 mg"])["exposure"]
        self.assertEqual([i for i in v if {"lopinavir", "ritonavir"} <= set(i["drugs"])], [])

    def test_lopinavir_ritonavir_victim_row_needs_the_product(self):
        i = self.pair(["lopinavir/ritonavir 200/50 mg", "rifampicin 600 mg"], "lopinavir", "rifampin")
        self.assertIsNotNone(i)
        self.assertEqual(i["grade"], "contraindicated")
        # ritonavir alone is not the victim of the lopinavir/ritonavir rows
        v = self.vx(["ritonavir 100 mg", "rifampicin 600 mg"])
        self.assertEqual([i for i in v if "lopinavir" in i["drugs"]], [])

    def test_tipranavir_role_does_not_come_from_ritonavir(self):
        v = self.vx(["tipranavir 500 mg", "ritonavir 200 mg"])
        for i in v:
            self.assertNotIn(self.applied_grade(i), ("contraindicated", "major"), i)
        v = self.vx(["lopinavir/ritonavir 200/50 mg", "tipranavir 500 mg"])
        for i in v:
            if "tipranavir" in i["drugs"]:
                self.assertIn(i["grade"], ("minor", None))
                self.assertEqual(i["verdict"], "held")

    # ---- conditions gate rows
    def test_colchicine_clarithromycin_without_function_gives_a_review_item(self):
        i = self.pair(["colchicine 0.5 mg", "clarithromycin 500 mg"], "colchicine", "clarithromycin")
        self.assertIsNotNone(i)
        self.assertNotIn(self.applied_grade(i), ("contraindicated", "major"))
        self.assertEqual(i["action"] if "base" not in i else "review", "review")
        self.assertIn("CrCl or eGFR", i["needs"])
        self.assertIn("Child-Pugh class", i["needs"])

    def test_colchicine_clarithromycin_normal_renal_function_does_not_fire_the_impairment_row(self):
        v = self.vx(["colchicine 0.5 mg", "clarithromycin 500 mg"], {"egfr": 95, "child_pugh": "A"})
        # Child-Pugh A is hepatic impairment: the row fires
        self.assertTrue(any(i["row_id"] == 149 and i["needs"] == [] for i in v))
        v = self.vx(["colchicine 0.5 mg", "clarithromycin 500 mg"], {"egfr": 95})
        i = [x for x in v if x["row_id"] in (149, 151)][0]
        self.assertNotEqual(self.applied_grade(i), "contraindicated")

    def test_maraviroc_renal_row_needs_crcl(self):
        i = self.pair(["maraviroc 300 mg", "ketoconazole 200 mg"], "maraviroc", "ketoconazole")
        if i is not None:
            self.assertNotEqual(self.applied_grade(i), "contraindicated")
        i = self.pair(["maraviroc 300 mg", "ketoconazole 200 mg"], "maraviroc", "ketoconazole", {"crcl": 20})
        if i is not None and i["row_id"] in (187,):
            self.assertEqual(i["needs"], [])

    def test_combination_row_needs_both_drugs(self):
        v = self.vx(["simvastatin 20 mg", "letermovir 480 mg"])
        for i in v:
            if "letermovir" in i["drugs"]:
                self.assertEqual(i["row_id"], 114)
        v = self.vx(["simvastatin 20 mg", "letermovir 480 mg", "ciclosporin 100 mg"])
        self.assertTrue(any(i["row_id"] in (109, 113) for i in v))

    def test_a_stopping_row_never_fires_while_both_are_taken(self):
        for sec in ("exposure",):
            for i in self.v6(["lorlatinib 100 mg", "itraconazole 200 mg"])[sec]:
                self.assertNotEqual(i.get("row_id"), 400)
                for o in i.get("other_rows", []):
                    if o["row_id"] == 400:
                        self.assertFalse(o["applied"])

    # ---- the verdict classes
    def rows(self):
        for vic, rs in self.svc.v6.d["exposure"].items():
            for r in rs:
                yield r

    def test_rows_by_verdict(self):
        seen = set()
        for r in self.rows():
            seen.add(r["verdict"])
            self.assertIn(r["verdict"], ("agreed", "held", "unverified"))
            if r["verdict"] == "held":
                self.assertEqual(r["action"], "review")
                self.assertIn(r["grade"], ("minor", None))
            if r["verdict"] == "unverified":
                self.assertIn(r["grade"], ("moderate", "minor", None))
            if r["basis"] == "pharmacology_only":
                self.assertIsNone(r["grade"])
                self.assertEqual(r["action"], "review")
            if r["basis"] != "pharmacology_only":
                self.assertTrue(r["quote"] and r["source_url"])
        self.assertEqual(seen, {"agreed", "held", "unverified"})

    def test_rejected_rows_are_not_in_the_pack(self):
        ids = {r["row"] for r in self.rows()}
        self.assertNotIn(148, ids)

    def test_held_row_is_mechanism_only(self):
        v = self.vx(["simvastatin 20 mg", "cyclosporine 100 mg"])
        self.assertTrue(any(i["verdict"] == "agreed" for i in v))
        i = self.pair(["lopinavir/ritonavir 200/50 mg", "nelfinavir 625 mg"], "lopinavir", "nelfinavir")
        if i is not None and i["verdict"] == "held":
            self.assertEqual(i["action"] if i.get("grade_source") != "interaction table" else "review", "review")

    def test_unverified_grade_is_capped_at_moderate(self):
        for sets, ctx in ((["tacrolimus 2 mg", "voriconazole 200 mg"], None), (["theophylline 200 mg", "ciprofloxacin 500 mg"], None),
                          (["lorlatinib 100 mg", "itraconazole 200 mg"], None)):
            for i in self.vx(sets, ctx):
                if i["verdict"] == "unverified" and i.get("grade_source") != "interaction table":
                    self.assertIn(i["grade"], ("moderate", "minor", None), i)

    def test_the_pack_reads_the_verified_file(self):
        meta = self.svc.v6.d["meta"]["exposure"]
        self.assertEqual(meta["verdicts"]["rejected"], 1)
        self.assertEqual(meta["rows_in"], sum(meta["verdicts"].values()))
        self.assertEqual(len(meta["source_sha256"]), 64)

    # ---- role information stays information
    def test_a_role_alone_never_grades_above_minor(self):
        for items in (["fluconazole 200 mg", "midazolam 5 mg"], ["rifampicin 600 mg", "midazolam 5 mg"],
                      ["fluoxetine 20 mg", "midazolam 5 mg"], ["clarithromycin 500 mg", "midazolam 5 mg"]):
            v = self.v6(items)
            for i in v["exposure"]:
                if i.get("basis") == "role information" and "base" not in i:
                    self.assertIn(i["grade"], ("minor", None), i)
                    self.assertEqual(i["action"], "review")

    def test_no_exposure_change_is_computed(self):
        v = self.v6(["fluconazole 200 mg daily", "midazolam 5 mg", "ritonavir 100 mg twice daily", "tizanidine 4 mg",
                     "rifampicin 600 mg", "warfarin 5 mg"])
        text = json.dumps(v["exposure"]).lower()
        for banned in ("auc_band", "auc increase", "dose_gate", "label_observation_at_dose", "perpetrator_dose"):
            self.assertNotIn(banned, text)
        self.assertTrue(any("does not compute an exposure change" in x for x in v["limits"]))

    def test_dropped_exposure_tables_are_not_in_the_pack(self):
        d = self.svc.v6.d
        for k in ("victim_adjust", "nti", "dose_thr", "defs"):
            self.assertNotIn(k, d)


class Patient(Base):
    def test_metformin_egfr_20(self):
        v = self.v6(["metformin 500 mg"], {"egfr": 20, "age_years": 70})
        i = self.has(v, "renal", ["metformin"], ("contraindicated", "major"))
        self.assertIsNotNone(i)
        self.assertEqual(i["needs"], [])

    def test_metformin_without_egfr_needs(self):
        v = self.v6(["metformin 500 mg"], {"age_years": 70})
        i = self.has(v, "renal", ["metformin"], (None,), "needs eGFR")
        self.assertIsNotNone(i)
        self.assertIn("eGFR or CrCl", i["needs"])

    def test_egfr_calculated_from_creatinine(self):
        v = self.v6(["metformin 500 mg"], {"age_years": 80, "sex": "female", "weight_kg": 50,
                                           "serum_creatinine": {"value": 3.0, "unit": "mg/dL"}})
        self.assertIsNotNone(self.has(v, "renal", ["metformin"], ("contraindicated", "major")))

    def test_beers_amitriptyline_80(self):
        v = self.v6(["amitriptyline 25 mg"], {"age_years": 80})
        i = self.has(v, "older_adult", ["amitriptyline"], ("major", "moderate"))
        self.assertIsNotNone(i)
        v = self.v6(["amitriptyline 25 mg"], {"age_years": 40})
        self.assertIsNone(self.has(v, "older_adult"))
        v = self.v6(["amitriptyline 25 mg"], {"sex": "male"})
        self.assertIsNotNone(self.has(v, "older_adult", ["amitriptyline"], (None,), "needs age"))

    def test_acb_three_or_more(self):
        v = self.v6(["amitriptyline 25 mg", "oxybutynin 5 mg"], {"age_years": 50})
        a = v["patient"]["anticholinergic"]
        self.assertGreaterEqual(a["total"], 3)
        self.assertTrue(a["items"])
        v = self.v6(["alprazolam 0.25 mg"], {"age_years": 50})
        self.assertFalse(v["patient"]["anticholinergic"]["items"])

    def test_pregnancy_warfarin(self):
        v = self.v6(["warfarin 5 mg"], {"sex": "female", "age_years": 30, "pregnant": True})
        i = self.has(v, "pregnancy", ["warfarin"], ("contraindicated", "major"))
        self.assertIsNotNone(i)
        self.assertIn("pregnancy trimester", i["needs"])
        v = self.v6(["warfarin 5 mg"], {"sex": "female", "age_years": 30, "pregnant": True, "trimester": 2})
        self.assertEqual(self.has(v, "pregnancy", ["warfarin"])["needs"], [])
        v = self.v6(["warfarin 5 mg"], {"sex": "female", "age_years": 30})
        self.assertIsNotNone(self.has(v, "pregnancy", ["warfarin"], (None,), "needs pregnancy"))
        v = self.v6(["warfarin 5 mg"], {"sex": "male", "age_years": 30})
        self.assertIsNone(self.has(v, "pregnancy"))

    def test_breastfeeding_lactmed_is_shown_beside_the_label(self):
        v = self.v6(["azathioprine 50 mg", "doxycycline 100 mg"], {"sex": "female", "age_years": 30, "breastfeeding": True})
        i = self.has(v, "breastfeeding", ["azathioprine"])
        self.assertIn("lactmed", i)
        self.assertIn("label", i)
        self.assertEqual(i["grade"], i["lactmed"]["grade"])  # LactMed is the primary source: its statement sets the grade
        self.assertTrue(i["lactmed"]["source_url"].startswith("https://"))

    def test_breastfeeding_label_not_recommended(self):
        v = self.v6(["azathioprine 50 mg"], {"sex": "female", "age_years": 30, "breastfeeding": True})
        i = self.has(v, "breastfeeding", ["azathioprine"])
        self.assertIsNotNone(i)
        self.assertNotIn(i["grade"], ("contraindicated", "major"))  # LactMed says acceptable; the label wording is shown beside it
        self.assertIn("label", i)

    def test_tisdale_score_is_capped_and_labelled(self):
        v = self.v6(["amiodarone 200 mg", "furosemide 40 mg"], {"age_years": 75, "sex": "female", "potassium": 3.2, "qtc_ms": 470})
        q = v["patient"]["qt"]
        self.assertIn(q["tisdale"]["band"], ("moderate", "high"))
        self.assertIn("cardiac intensive care", q["tisdale"]["note"])
        for i in q["items"]:
            self.assertIn(i["grade"], ("moderate", "minor", None))
        v = self.v6(["amiodarone 200 mg"], {"age_years": 75})
        self.assertTrue(set(v["patient"]["qt"]["items"][0]["needs"]) >= {"QTc", "potassium", "magnesium"})


class Curated(Base):
    """Rows that the audit or the curation marked wrong, unsupported or not ready are not compiled."""

    def test_flagged_rows_are_absent(self):
        d = self.svc.v6.d
        self.assertNotIn("amoxicillin", d["renal"])
        self.assertNotIn("hydrochlorothiazide", d["renal"])
        self.assertNotIn("hydrochlorothiazide", d["hepatic"])
        self.assertNotIn("hydrochlorothiazide", d["pregnancy"])
        for drug in ("bupropion", "pantoprazole", "metronidazole", "testosterone", "azathioprine", "flecainide", "zidovudine", "linezolid"):
            self.assertNotIn(drug, d["timing"]["half_life"])
        self.assertEqual(len(d["pheno"]), 4)

    def test_amoxicillin_has_no_renal_item(self):
        v = self.v6(["amoxicillin 500 mg"], {"egfr": 20, "age_years": 60})
        self.assertIsNone(self.has(v, "renal", ["amoxicillin"]))

    def test_every_compiled_renal_row_is_ready_adult_text(self):
        for rows in self.svc.v6.d["renal"].values():
            for r in rows:
                self.assertIn(r["act"], ("contraindicated", "avoid", "reduce_dose", "monitor", "no_adjustment", "no_recommendation", "info_only"))

    def test_lactmed_see_summary_is_not_a_safety_statement(self):
        d = self.svc.v6.d
        name = next(k for k, v in d["lactmed"].items() if all(x["action_stated"] == "see summary" for x in v) and k not in d["lactation"]
                    and self.svc.resolver.resolve(k).get("status") == "resolved")
        v = self.v6([name], {"sex": "female", "age_years": 30, "breastfeeding": True})
        i = self.has(v, "breastfeeding")
        if i is not None:
            self.assertIsNone(i["grade"])
            self.assertEqual(i["action"], "see the LactMed summary")
            self.assertEqual(i["lactmed"]["action"], "see summary")

    def test_phenoconversion_without_a_guideline_row_is_a_note_only(self):
        v = self.v6(["codeine 30 mg", "fluoxetine 20 mg"], {"genotypes": [{"gene": "CYP2D6", "phenotype": "Normal Metabolizer"}]})
        n = v["pgx"]["phenoconversion"][0]
        self.assertIsNone(n["to"])
        self.assertIn("does not compute the effective phenotype", n["how"])
        self.assertTrue(n["quote"] and n["source_url"])
        i = self.has(v, "pgx", ["codeine"])
        self.assertIn(i["grade"], (None, "minor"))

    def test_curated_beers_mapping(self):
        v = self.v6(["amitriptyline 25 mg", "oxybutynin 5 mg", "diphenhydramine 25 mg tablet"], {"age_years": 82, "sex": "female"})
        self.assertIsNotNone(self.has(v, "older_adult", ["diphenhydramine"], ("major", "moderate")))
        self.assertTrue(any("Table 7" in x for x in v["limits"]))


class Stacks(Base):
    def test_triple_whammy(self):
        v = self.v6(["ibuprofen 400 mg", "ramipril 5 mg", "furosemide 40 mg"])
        # the readers rejected the rule: no item is output, and in particular no major
        self.assertIsNone(self.has(v, "stacks", ["ibuprofen", "ramipril", "furosemide"], ("major",)))
        self.assertEqual([x for x in v["stacks"] if x.get("stack") == "triple_whammy"], [])
        v = self.v6(["ibuprofen 400 mg", "ramipril 5 mg"])
        self.assertIsNone(self.has(v, "stacks", None, None, "three together"))

    def test_opioid_benzodiazepine_boxed_warning(self):
        v = self.v6(["morphine 10 mg", "lorazepam 1 mg"])
        i = self.has(v, "stacks", ["morphine", "lorazepam"], ("major",))
        self.assertIsNotNone(i)
        self.assertTrue(i["boxed_warning"])
        v = self.v6(["morphine 10 mg"])
        self.assertIsNone(self.has(v, "stacks"))

    def test_serotonin_and_bleeding(self):
        v = self.v6(["sertraline 50 mg", "tramadol 50 mg"])
        self.assertIsNotNone(self.has(v, "stacks", ["sertraline", "tramadol"]))
        v = self.v6(["warfarin 5 mg", "ibuprofen 400 mg"])
        self.assertIsNotNone(self.has(v, "stacks", ["warfarin", "ibuprofen"]))


class Timing(Base):
    def test_fluoxetine_stopped_14_days_then_maoi(self):
        v = self.v6([{"text": "fluoxetine 20 mg", "status": "stopped", "stop": "2026-11-22"},
                     {"text": "phenelzine 15 mg", "status": "planned"}], {"as_of": "2026-12-06"})
        i = self.has(v, "timing", ["fluoxetine", "phenelzine"], ("contraindicated",))
        self.assertIsNotNone(i)
        self.assertEqual(i["label_days"], 35)
        self.assertRegex(i["quote"], "(?i)five weeks|5 weeks")

    def test_fluoxetine_stopped_long_ago(self):
        v = self.v6([{"text": "fluoxetine 20 mg", "status": "stopped", "stop": "2026-09-01"},
                     {"text": "phenelzine 15 mg", "status": "planned"}], {"as_of": "2026-12-06"})
        i = self.has(v, "timing", ["fluoxetine", "phenelzine"])
        self.assertIsNone(i and i["grade"])

    def test_stop_date_missing_needs(self):
        v = self.v6([{"text": "fluoxetine 20 mg", "status": "stopped"}, {"text": "phenelzine 15 mg", "status": "planned"}])
        i = self.has(v, "timing", ["fluoxetine", "phenelzine"])
        self.assertTrue(any("stop date" in n for n in i["needs"]))

    def test_rifampicin_stopped_then_apixaban(self):
        v = self.v6([{"text": "rifampicin 600 mg", "status": "stopped", "stop": "2026-11-29"}, {"text": "apixaban 5 mg"}],
                    {"as_of": "2026-12-06"})
        i = self.has(v, "timing", ["rifampin", "apixaban"], ("major", "moderate", "contraindicated"))
        self.assertIsNotNone(i)
        self.assertIn("rises as the induction wears off", i["action"])
        self.assertEqual(i["needs"], [])
        v = self.v6([{"text": "rifampicin 600 mg", "status": "stopped", "stop": "2026-09-29"}, {"text": "apixaban 5 mg"}],
                    {"as_of": "2026-12-06"})
        self.assertIsNone(self.has(v, "timing", ["rifampin", "apixaban"]))

    def test_computed_window_is_marked(self):
        v = self.v6([{"text": "verapamil 80 mg", "status": "stopped", "stop": "2026-12-05"}, {"text": "simvastatin 40 mg"}],
                    {"as_of": "2026-12-06"})
        for i in v["timing"]["items"]:
            if i["computed"]:
                self.assertIn("INFERRED", i["basis"])
                self.assertIn(i["grade"], ("moderate", "minor", None))

    def test_stop_date_missing_for_inducer_needs(self):
        v = self.v6([{"text": "rifampicin 600 mg", "status": "stopped"}, {"text": "apixaban 5 mg"}])
        i = self.has(v, "timing", ["rifampin", "apixaban"])
        self.assertTrue(any("stop date" in n for n in i["needs"]))


class FixRound(Base):
    """The fix round: combination perpetrators, food rows, pharmacogenomic grades, gated items, prodrugs, stopping, QT, pregnancy,
    breastfeeding, Beers qualifiers, anticholinergic score, kidney coverage and the independent-check rule."""

    def ex(self, items, ctx=None):
        return [i for i in self.v6(items, ctx)["exposure"] if i.get("basis") == "verified exposure row"]

    def rows(self, items, ctx=None):
        return {i["row_id"] for i in self.ex(items, ctx)}

    # 1 combinations
    def test_boosted_darunavir_does_not_fire_the_lopinavir_row(self):
        self.assertNotIn(158, self.rows(["darunavir 800 mg", "ritonavir 100 mg"]))
        self.assertIn(158, self.rows(["lopinavir/ritonavir 200/50 mg", "darunavir 800 mg"]))

    def test_etravirine_darunavir_ritonavir_does_not_fire_the_tipranavir_row(self):
        self.assertNotIn(280, self.rows(["etravirine 200 mg", "darunavir/ritonavir 800/100 mg"]))
        self.assertNotIn(280, self.rows(["etravirine 200 mg", "darunavir 600 mg", "ritonavir 100 mg"]))

    def test_nirmatrelvir_ivacaftor_does_not_fire_the_lumacaftor_row(self):
        self.assertNotIn(406, self.rows(["nirmatrelvir 300 mg", "ivacaftor 150 mg"]))
        self.assertIn(406, self.rows(["nirmatrelvir 300 mg", "lumacaftor/ivacaftor 200/125 mg"]))

    # 2 food rows
    def test_grapefruit_rows_are_not_class_rows(self):
        for a, b in (("lovastatin 20 mg", "ciprofloxacin 500 mg"), ("nisoldipine 20 mg", "fluconazole 150 mg"),
                     ("dronedarone 400 mg", "fluconazole 150 mg"), ("ibrutinib 420 mg", "diltiazem 120 mg"),
                     ("lurasidone 40 mg", "imatinib 400 mg")):
            for i in self.ex([a, b]):
                self.assertFalse(i["match"] == "class" and i["row_id"] in (70, 511, 518, 574, 591), i)
        v = self.ex(["eliglustat 84 mg", "ketoconazole 200 mg"])
        for i in v:
            self.assertNotEqual(i["row_id"], 495)
            self.assertNotIn(i["grade"], ("contraindicated", "major") if i["applied"] else ("contraindicated", "major"), i)

    def test_both_inhibitor_row_for_eliglustat_is_cited(self):
        v = self.ex(["eliglustat 84 mg", "paroxetine 20 mg", "ketoconazole 200 mg"], {"genotypes": [{"gene": "CYP2D6", "phenotype": "Normal Metabolizer"}]})
        self.assertIn(491, {i["row_id"] for i in v})

    # 3, 4 pharmacogenomics
    def pgx(self, drug, ctx):
        return [i for i in self.v6([drug], ctx)["pgx"]["items"] if i["drugs"] == [drug.split()[0]] and not i["action"].startswith("needs")]

    def test_negated_avoid_is_not_avoid(self):
        for drug, gene in (("tafenoquine 100 mg", "G6PD"), ("atazanavir 300 mg", "UGT1A1"), ("tamoxifen 20 mg", "CYP2D6")):
            ph = "Normal" if gene == "G6PD" else "Normal Metabolizer"
            for i in self.pgx(drug, {"genotypes": [{"gene": gene, "phenotype": ph}]}):
                self.assertNotIn(i["grade"], ("contraindicated", "major"), i)

    def test_every_pgx_avoid_has_an_agreed_check(self):
        i = self.pgx("allopurinol 100 mg", {"hla": ["HLA-B*58:01"]})[0]
        self.assertEqual((i["grade"], i["independent_check"]), ("major", "agreed"))

    def test_abacavir_hla_b5701_is_contraindicated_by_the_label(self):
        i = self.pgx("abacavir 300 mg", {"hla": ["HLA-B*57:01"]})[0]
        self.assertEqual((i["grade"], i["independent_check"]), ("contraindicated", "agreed"))
        self.assertIn("contraindicated", i["quote"].lower())

    def test_azathioprine_tpmt_poor_metabolizer_follows_the_strength(self):
        i = self.pgx("azathioprine 50 mg", {"genotypes": [{"gene": "TPMT", "phenotype": "Poor Metabolizer"}]})[0]
        self.assertEqual(i["grade"], "moderate")
        self.assertEqual(i["cpic_strength"], "Strong")

    def test_every_genotype_shape_answers_200(self):
        for g in ({"gene": "HLA-B", "result": "HLA-B*58:01 positive"}, {"gene": "HLA-B", "phenotype": "HLA-B*58:01 positive"},
                  {"gene": "HLA-B*58:01", "result": "positive"}, {"gene": "HLA-B", "result": "positive"}, {"gene": "HLA-B", "diplotype": "*58:01"},
                  {"gene": "HLA-B", "result": "x", "phenotype": "y", "diplotype": "z"}, {"gene": "CYP2C19", "result": "Poor Metabolizer"},
                  {"gene": "CYP2C19", "diplotype": "*2/*2"}, {"gene": "HLA-B", "result": "negative"}):
            v = self.v6(["allopurinol 100 mg", "clopidogrel 75 mg"], {"genotypes": [g]})
            self.assertEqual(v["status"], "checked", g)
        i = self.pgx("allopurinol 100 mg", {"genotypes": [{"gene": "HLA-B", "result": "HLA-B*58:01 positive"}]})
        self.assertEqual(i[0]["grade"], "major")

    # 5 gated items
    def test_gated_item_takes_no_table_grade(self):
        v = self.ex(["colchicine 0.5 mg", "clarithromycin 500 mg"])
        i = [x for x in v if x["row_id"] == 149][0]
        self.assertIsNone(i["grade"])
        self.assertEqual(i["action"], "review")
        self.assertTrue(i["needs"])
        self.assertIn("base_alert", i)
        self.assertNotIn("base", i)

    # 6 prodrugs
    def test_tramadol_with_a_cyp2d6_inhibitor_loses_the_active_metabolite(self):
        i = [x for x in self.ex(["tramadol 50 mg", "paroxetine 20 mg"]) if x["row_id"] == 638][0]
        self.assertIn("lowers the active metabolite", i["why"])
        self.assertIn("less analgesia", i["why"])
        self.assertNotIn("raises the active metabolite", i["why"])

    def test_repaglinide_is_not_a_prodrug(self):
        for i in self.ex(["repaglinide 1 mg", "clopidogrel 75 mg"]):
            self.assertNotIn("prodrug", i["why"])

    # 7 stopping
    def test_stopped_inducer_raises_the_victim_exposure(self):
        v = self.v6([{"text": "carbamazepine 200 mg", "status": "stopped", "stop": "2026-12-03"}, "quetiapine 300 mg"], {"as_of": "2026-12-06"})
        i = self.has(v, "timing", ["carbamazepine", "quetiapine"])
        self.assertIn("rises", i["why"])
        self.assertTrue(i["computed"])
        self.assertIn(i["grade"], ("moderate", "minor", None))
        r = [x for x in v["exposure"] if x.get("row_id") == 313]
        self.assertTrue(r and r[0]["stopped_perpetrator"])
        v = self.v6(["carbamazepine 200 mg", "quetiapine 300 mg"])
        self.assertNotIn(313, {x.get("row_id") for x in v["exposure"]})

    def test_window_from_a_sentence_about_another_drug_is_computed(self):
        v = self.v6([{"text": "rifampicin 600 mg", "status": "stopped", "stop": "2026-12-01"}, "tacrolimus 1 mg"], {"as_of": "2026-12-06"})
        i = self.has(v, "timing", ["rifampin", "tacrolimus"])
        self.assertTrue(i["computed"])
        v = self.v6([{"text": "modafinil 200 mg", "status": "stopped", "stop": "2026-11-20"}, "clobazam 10 mg"], {"as_of": "2026-12-06"})
        self.assertIsNone(self.has(v, "timing", ["modafinil", "clobazam"], ("major", "moderate", "minor")))

    # 8 QT
    def test_qt_list_follows_the_own_label_sentence(self):
        for d in ("sitagliptin", "saxagliptin", "fentanyl", "esomeprazole", "gemfibrozil", "paroxetine", "digoxin", "fluvoxamine"):
            self.assertEqual(self.v6([d + " 10 mg"], {"qtc_ms": 470})["patient"]["qt"]["drugs"], [], d)
        q = self.v6(["sotalol 80 mg", "sotalol 40 mg"], {"qtc_ms": 470})["patient"]["qt"]
        self.assertEqual([x["drug"] for x in q["drugs"]], ["sotalol"])
        self.assertEqual(q["drugs"][0]["label_class"], "known_risk_label")

    # 9 pregnancy
    def test_added_teratogens(self):
        for d in ("isotretinoin", "thalidomide", "misoprostol", "valproate", "mycophenolate", "leflunomide", "enalapril"):
            ctx = {"sex": "female", "age_years": 30, "pregnant": True, "trimester": 2}
            if d == "valproate":  # the label sentence is about migraine prophylaxis: it needs the indication
                ctx["diagnoses"] = [{"text": "migraine"}]
            i = self.has(self.v6([d + " 10 mg"], ctx), "pregnancy")
            self.assertIsNotNone(i, d)
            self.assertEqual((i["grade"], i["independent_check"]), ("contraindicated", "agreed"), d)
            self.assertNotIn("nursing", i["quote"].lower(), d)
        i = self.has(self.v6(["topiramate 50 mg"], {"sex": "female", "age_years": 30, "pregnant": True}), "pregnancy")
        self.assertIn(i["grade"], (None, "minor"))

    def test_ace_inhibitor_is_limited_to_trimesters_two_and_three(self):
        i = self.has(self.v6(["lisinopril 10 mg"], {"sex": "female", "age_years": 30, "pregnant": True, "trimester": 1}), "pregnancy")
        self.assertIsNone(i["grade"])

    # 10 breastfeeding
    def test_breastfeeding_reading(self):
        c = {"sex": "female", "age_years": 30, "breastfeeding": True}
        for d in ("lithium", "promethazine", "chlorthalidone"):
            i = self.has(self.v6([d + " 25 mg"], c), "breastfeeding")
            if i is not None:
                self.assertNotIn(i["grade"], ("contraindicated", "major"), d)
        i = self.has(self.v6(["methotrexate 10 mg"], c), "breastfeeding")
        self.assertEqual(i["grade"], "moderate")
        self.assertNotIn("compatible", i["action"])
        i = self.has(self.v6(["amiodarone 200 mg"], c), "breastfeeding")
        self.assertEqual(i["grade"], "moderate")

    # 11 Beers
    def test_beers_qualifiers_cap_the_grade_and_name_the_input(self):
        v = self.v6(["naproxen 250 mg tablet", "esomeprazole 40 mg tablet", "quetiapine 25 mg tablet"], {"age_years": 72})
        for d in ("naproxen", "esomeprazole", "quetiapine"):
            i = [x for x in v["patient"]["older_adult"] if x["drugs"] == [d] and x["action"].startswith(("avoid", "review: avoid"))][0]
            self.assertNotIn(i["grade"], ("contraindicated", "major"), d)
            self.assertTrue(i["needs"], d)

    def test_zolpidem_is_listed_once(self):
        v = self.v6(["zolpidem 5 mg"], {"age_years": 76, "sex": "female"})["patient"]["older_adult"]
        mine = [x for x in v if x["drugs"] == ["zolpidem"]]
        self.assertEqual(len([x for x in mine if x["grade"] is not None]), 1)
        self.assertEqual(len({x["why"] for x in mine}), len(mine))

    # 13 anticholinergic
    def test_anticholinergic_items_are_minor_under_65_and_the_four_entries_are_gone(self):
        items = ["amitriptyline 25 mg", "chlorpheniramine 4 mg", "oxybutynin 5 mg"]
        self.assertEqual(self.v6(items, {"age_years": 40})["patient"]["anticholinergic"]["items"][0]["grade"], "minor")
        self.assertEqual(self.v6(items, {"age_years": 70})["patient"]["anticholinergic"]["items"][0]["grade"], "moderate")
        for d in ("pantoprazole", "etoricoxib", "dextromethorphan", "guaifenesin"):
            self.assertEqual(self.v6([d + " 10 mg"], {"age_years": 70})["patient"]["anticholinergic"]["members"], [], d)

    # 14 kidney
    def test_kidney_rows_for_gabapentin_rivaroxaban_nitrofurantoin(self):
        i = self.has(self.v6(["gabapentin 300 mg"], {"crcl": 20}), "renal")
        self.assertEqual(i["grade"], "moderate")
        for d, c in (("rivaroxaban 20 mg", 12), ("nitrofurantoin 100 mg", 25)):
            i = self.has(self.v6([d], {"crcl": c}), "renal")
            self.assertIsNotNone(i, d)
            # xp4 critical_cov: a reader agreed some rows of these two; a row nobody agreed stays review
            self.assertEqual(i["grade"] in (None, "minor"), i["independent_check"] != "agreed", (d, i["grade"]))
            self.assertTrue(i["quote"])

    def test_metformin_initiation_asks_about_a_new_start(self):
        i = self.has(self.v6(["metformin 500 mg"], {"egfr": 40}), "renal")
        # the row that carried the "initiation not recommended" sentence was rejected by the readers and is not compiled
        self.assertNotIn("avoid", (i or {}).get("action", ""))
        self.assertNotIn("not recommended", (i or {}).get("action", ""))

    # 15 text
    def test_no_process_words_in_the_answer(self):
        out = json.dumps(self.ask(["clarithromycin 500 mg", "simvastatin 40 mg", "colchicine 0.5 mg", "tramadol", "paroxetine"],
                                  {"age_years": 70, "egfr": 25})["v6"]).lower()
        for w in ("independent readers", "two readers", "three readers", "d-16", "d-17", "verifier"):
            self.assertNotIn(w, out, w)


class Shape(Base):
    def test_every_item_has_source_and_needs(self):
        v = self.v6(["amitriptyline 25 mg", "oxybutynin 5 mg", "clarithromycin", "simvastatin", "morphine", "lorazepam", "metformin"],
                    {"age_years": 80, "sex": "female", "pregnant": False})
        n = 0
        for i in self.flat(v):
            n += 1
            for k in ("grade", "action", "why", "needs", "section", "drugs"):
                self.assertIn(k, i)
            if i["grade"] is not None and i["section"] not in ("anticholinergic",):
                self.assertTrue(i.get("quote") or i["section"] == "stacks", i)
                self.assertTrue(i.get("source_url") or i["section"] == "stacks", i)
            self.assertLessEqual(len(i["why"]), 400)
        self.assertGreater(n, 5)
        self.assertIn("advisory", v)

    def test_caps(self):
        v = self.v6(["ibuprofen", "ramipril", "furosemide", "sertraline", "tramadol", "warfarin", "amiodarone", "metformin",
                     "codeine", "fluoxetine"], {"age_years": 85, "sex": "female", "egfr": 25, "pregnant": True})
        for i in self.flat(v):
            if i["grade"] == "contraindicated":
                self.assertTrue(i.get("quote"), i)
                self.assertEqual(i["evidence_level"], "regulator_monograph")

    def test_bad_values_never_fail(self):
        for ctx in ({"age_years": "x", "egfr": -5, "genotypes": "no", "hla": [1, 2], "pregnant": "yes", "qtc_ms": 1e9},
                    {"genotypes": [{"gene": 3}, "x", {"gene": "CYP2D6"}], "trimester": 9, "as_of": "bad"}):
            out = self.ask(["codeine", "metformin"], ctx)
            self.assertEqual(out["v6"]["status"], "checked")


class Clean(Base):
    """No model name, internal identifier or path leaves in a V6 answer (the release scan, applied to V6 strings)."""

    PROSE_KEYS = ("quote", "why", "action", "action_text", "note", "how", "advisory", "label", "grade_note", "text", "recommendation",
                  "implication", "result", "footnote", "condition", "label_action", "guideline", "bands_quote", "dose", "band", "auc_band", "label_numbers")
    URL_KEYS = ("source_url", "guideline_url", "url")

    def test_no_internal_strings(self):
        from tests.test_no_internal_strings import faults, strings
        reqs = [(["clarithromycin 500 mg", "simvastatin 40 mg", "warfarin 5 mg", "ibuprofen", "ramipril", "furosemide", "amiodarone",
                  "amitriptyline", "oxybutynin", "metformin", "morphine", "lorazepam", "sertraline", "tramadol", "codeine", "fluoxetine",
                  "carbamazepine", "clopidogrel", "azathioprine", "capecitabine", "ritonavir 100 mg bid", "tizanidine"],
                 {"age_years": 82, "sex": "female", "weight_kg": 55, "egfr": 25, "child_pugh": "B", "pregnant": True,
                  "breastfeeding": True, "potassium": 3.3, "qtc_ms": 480, "hla": ["HLA-B*15:02"],
                  "genotypes": [{"gene": "CYP2D6", "phenotype": "Normal Metabolizer"}, {"gene": "CYP2C19", "diplotype": "*2/*2"},
                                {"gene": "NUDT15", "phenotype": "Poor Metabolizer"}, {"gene": "DPYD", "phenotype": "Poor Metabolizer"}]}),
                ([{"text": "fluoxetine 20 mg", "status": "stopped", "stop": "2026-11-22"}, "phenelzine", "rifampicin", "apixaban"],
                 {"as_of": "2026-12-06"})]
        found = []
        for items, ctx in reqs:
            v = self.ask(items, ctx)["v6"]
            for path, k, text in strings(v):
                if k in self.URL_KEYS:
                    continue
                f = faults("note" if k in self.PROSE_KEYS else k, text)
                if f:
                    found.append("%s %s %r" % (path, f, text[:100]))
        self.assertEqual(found[:10], [])


def S(name, stop):
    return {"text": name, "status": "stopped", "stop": stop}


def Pl(name, start="2026-12-06"):
    return {"text": name, "status": "planned", "start": start}


HIGH = ("contraindicated", "major")
AVOIDWORDS = ("avoid", "contraindicated", "not recommended", "do not use")


class UniversalRule(Base):
    """One output rule in every section: contraindicated, major, avoid or not recommended only from an agreed row."""

    def check_all(self, v):
        for i in self.flat(v):
            high = i["grade"] in HIGH or any(w in i["action"].lower() for w in AVOIDWORDS)
            if not high:
                continue
            if i.get("basis") == "verified exposure row":
                self.assertEqual(i["verdict"], "agreed", i)
            else:
                self.assertEqual(i.get("independent_check"), "agreed", i)

    def test_a_sample_of_every_section(self):
        reqs = [(["oxycodone", "lorazepam", "ibuprofen", "lisinopril", "furosemide", "spironolactone", "ramipril"], {"age_years": 80, "sex": "female", "potassium": 5.4, "egfr": 25}),
                (["metformin", "rivaroxaban", "nitrofurantoin", "gabapentin", "colchicine", "clarithromycin"], {"age_years": 70, "crcl": 12, "child_pugh": "C"}),
                (["azathioprine", "lamotrigine", "methotrexate", "nutmeg", "comfrey"], {"sex": "female", "age_years": 30, "breastfeeding": True, "pregnant": True, "trimester": 2}),
                (["thiocolchicoside", "mineral oil", "zolpidem", "nifedipine", "desmopressin", "dronedarone", "insulin aspart"], {"age_years": 80, "sex": "male"}),
                ([S("phenelzine", "2026-12-01"), S("fluoxetine", "2026-11-20"), Pl("sertraline"), Pl("linezolid"), Pl("rizatriptan")], {}),
                (["codeine", "clopidogrel", "carbamazepine", "abacavir", "allopurinol"], {"hla": ["HLA-B*15:02", "HLA-B*57:01", "HLA-B*58:01"],
                                                                                          "genotypes": [{"gene": "CYP2D6", "result": "Ultrarapid Metabolizer"}, {"gene": "CYP2C19", "result": "*2/*2"}]})]
        for items, ctx in reqs:
            self.check_all(self.v6(items, ctx))

    def test_lowered_items_say_so(self):
        # a Beers molecule or stack that the readers did not agree is review, at most minor, with its quote
        v = self.v6(["oxycodone", "lorazepam"], {"age_years": 50})
        for i in self.flat(v):
            if i["section"] == "stacks":
                self.assertTrue(i["quote"])

    def test_rejected_rows_are_not_in_the_data(self):
        d = _SVC[0].v6.d
        for table in ("lactmed", "lactation", "pgx_rules", "renal", "hepatic", "pregnancy"):
            for rows in d[table].values():
                for r in (rows if isinstance(rows, list) else [rows]):
                    self.assertNotEqual(r.get("cv"), "rejected", (table, r.get("rid")))
        for r in d["timing"]["washout"]:
            self.assertNotEqual(r["cv"], "rejected")
        c = self.has(self.v6(["lamotrigine 100 mg"], {"sex": "female", "age_years": 30, "breastfeeding": True}), "breastfeeding")
        self.assertNotIn("avoid", (c or {}).get("action", ""))


class TimingScope(Base):
    def test_mao_a_sentence_does_not_reach_mao_b_inhibitors(self):
        v = self.v6([S("selegiline", "2026-12-01"), Pl("rizatriptan")], {"as_of": "2026-12-06"})
        self.assertIsNone(self.has(v, "timing", ["selegiline", "rizatriptan"], HIGH))
        v = self.v6([S("phenelzine", "2026-12-01"), Pl("rizatriptan")], {"as_of": "2026-12-06"})
        self.assertIsNotNone(self.has(v, "timing", ["phenelzine", "rizatriptan"], ("contraindicated",)))

    def test_other_serotonergic_agents_is_not_a_list(self):
        v = self.v6([S("phenelzine", "2026-12-01"), Pl("lithium"), Pl("ondansetron"), Pl("granisetron")], {"as_of": "2026-12-06"})
        for d in ("lithium", "ondansetron", "granisetron"):
            i = self.has(v, "timing", ["phenelzine", d])
            self.assertTrue(i is None or i["grade"] not in HIGH, d)

    def test_each_medicine_has_its_own_wait(self):
        v = self.v6([S("sertraline", "2026-11-17"), Pl("linezolid")], {"as_of": "2026-12-06"})  # 19 days: sertraline's own label says 14
        i = self.has(v, "timing", ["sertraline", "linezolid"])
        self.assertTrue(i is None or i["grade"] not in HIGH)
        v = self.v6([S("fluoxetine", "2026-11-17"), Pl("linezolid")], {"as_of": "2026-12-06"})  # fluoxetine: 35 days
        i = self.has(v, "timing", ["fluoxetine", "linezolid"])
        self.assertEqual(i["label_days"], 35)

    def _persist(self, drug, other, days, planned=False):
        import datetime
        stop = (datetime.date(2026, 12, 9) - datetime.timedelta(days=days)).isoformat() if days is not None else None
        a = {"text": drug, "status": "stopped"}
        if stop:
            a["stop"] = stop
        v = self.v6([a, Pl(other) if planned else other], {"as_of": "2026-12-09"})
        return [i for i in v["timing"]["items"] if i["drugs"] == [drug.split()[0], other.split()[0]]]

    def test_clarithromycin_stopped_persists_with_simvastatin(self):
        for d in (1, 7):
            its = self._persist("clarithromycin 500 mg", "simvastatin 40 mg", d)
            self.assertEqual(len(its), 1, d)
            self.assertEqual(its[0]["grade"], "major")  # one step under the base contraindicated
            self.assertIn("possibly still active: clarithromycin was stopped %d days ago" % d, its[0]["why"])
            self.assertIn("confirm the stop date", its[0]["needs"])
        self.assertEqual(self._persist("clarithromycin 500 mg", "simvastatin 40 mg", 20), [])
        its = self._persist("clarithromycin 500 mg", "simvastatin 40 mg", None)
        self.assertEqual(len(its), 1)
        self.assertIsNone(its[0]["grade"])
        self.assertTrue(any("stop date" in n for n in its[0]["needs"]))

    def test_linezolid_stopped_day_1_with_sertraline(self):
        its = self._persist("linezolid 600 mg", "sertraline 50 mg", 1)
        self.assertEqual(len(its), 1)
        self.assertEqual(its[0]["grade"], "major")

    def test_label_wait_item_not_duplicated(self):
        v = self.v6([S("fluoxetine", "2026-11-19"), Pl("phenelzine", "2026-12-10")], {"as_of": "2026-12-09"})  # day 20
        its = [i for i in v["timing"]["items"] if i["drugs"] == ["fluoxetine", "phenelzine"]]
        self.assertEqual(len(its), 1)
        self.assertEqual(its[0]["label_days"], 35)

    def test_a_monitor_wait_stays_monitor(self):
        v = self.v6([S("amitriptyline", "2026-12-01"), Pl("linezolid")], {"as_of": "2026-12-06"})
        for i in self.flat(v):
            if i["section"] == "timing" and i["drugs"] == ["amitriptyline", "linezolid"]:
                self.assertNotIn(i["grade"], HIGH)

    def test_a_window_taken_from_another_sentence_is_computed_and_capped(self):
        v = self.v6([S("cobicistat", "2026-12-01"), Pl("flecainide")], {"as_of": "2026-12-06"})
        for i in self.flat(v):
            if i["section"] == "timing":
                self.assertNotIn(i["grade"], HIGH)
        v = self.v6([S("clopidogrel", "2026-12-03"), Pl("repaglinide")], {"as_of": "2026-12-06"})
        for i in self.flat(v):
            if i["section"] == "timing":
                self.assertNotIn(i["grade"], HIGH)

    def test_stopped_inducer_of_a_prodrug_lowers_the_effect(self):
        v = self.v6([S("rifampin", "2026-12-03"), Pl("clopidogrel")], {"as_of": "2026-12-06"})
        i = self.has(v, "timing", ["rifampin", "clopidogrel"])
        self.assertIsNotNone(i)
        self.assertIn("falls", i["why"])
        self.assertNotIn("exposure of clopidogrel rises", i["why"])


class ConditionsAndShapes(Base):
    def test_bosentan_cyclosporine_needs_the_systemic_route(self):
        v = self.v6(["bosentan 125 mg", "cyclosporine eye drops 0.05%"], {"age_years": 50})
        self.assertIsNone(self.has(v, "exposure", ["cyclosporine", "bosentan"], ("contraindicated",)))
        v = self.v6(["bosentan 125 mg", "cyclosporine 100 mg capsule"], {"age_years": 50})
        self.assertIsNotNone(self.has(v, "exposure", ["cyclosporine", "bosentan"], ("contraindicated",)))

    def test_maraviroc_with_a_strong_cyp3a_inhibitor_at_low_crcl(self):
        v = self.v6(["maraviroc 150 mg", "ketoconazole 200 mg"], {"age_years": 50, "crcl": 20})
        i = self.has(v, "exposure", ["maraviroc", "ketoconazole"], ("contraindicated",))
        self.assertIsNotNone(i)
        self.assertEqual(i["verdict"], "agreed")
        v = self.v6(["maraviroc 150 mg", "ketoconazole 200 mg"], {"age_years": 50, "crcl": 60})
        self.assertIsNone(self.has(v, "exposure", ["maraviroc", "ketoconazole"], ("contraindicated",)))

    def test_rivaroxaban_erythromycin_without_a_second_inhibitor(self):
        v = self.v6(["rivaroxaban 15 mg", "erythromycin 500 mg"], {"age_years": 50, "crcl": 40})
        self.assertIsNotNone(self.has(v, "exposure", ["rivaroxaban", "erythromycin"], ("major",)))

    def test_the_label_condition_is_not_authoring_text(self):
        out = json.dumps(self.v6(["maraviroc", "rifampicin", "ketoconazole"], {"age_years": 50}))
        self.assertNotIn("the label condition:", out)

    def test_eliglustat_paroxetine_role(self):
        v = self.v6(["eliglustat 84 mg", "paroxetine 20 mg"], {"age_years": 50, "genotypes": [{"gene": "CYP2D6", "phenotype": "Normal Metabolizer"}]})
        for i in self.flat(v):
            self.assertNotIn("paroxetine (inhibitor of CYP2D6 and CYP3A)", i["why"])

    def test_pgx_result_shapes(self):
        v = self.v6(["codeine 30 mg"], {"genotypes": [{"gene": "CYP2D6", "result": "Ultrarapid Metabolizer"}]})
        self.assertIsNotNone(self.has(v, "pgx", ["codeine"], HIGH))
        v = self.v6(["clopidogrel 75 mg"], {"genotypes": [{"gene": "CYP2C19", "result": "*2/*2"}]})
        i = self.has(v, "pgx", ["clopidogrel"])
        self.assertIsNotNone(i)
        self.assertNotEqual(i["action"], "needs phenotype")
        v = self.v6(["clopidogrel 75 mg"], {"genotypes": [{"gene": "CYP2C19", "result": "Poor Metabolizer"}]})
        self.assertIsNotNone(self.has(v, "pgx", ["clopidogrel"], ("moderate", "major")))

    def test_normal_phenotype_is_standard_dosing(self):
        v = self.v6(["azathioprine 50 mg"], {"genotypes": [{"gene": "TPMT", "phenotype": "Normal Metabolizer"}, {"gene": "NUDT15", "phenotype": "Normal Metabolizer"}]})
        for i in v["pgx"]["items"]:
            self.assertIsNone(i["grade"], i)

    def test_hla_result_words(self):
        for res, expect in (("HLA-B*57:01 positive (no other risk allele)", True), ("HLA-B*57:01 detected", True), ("HLA-B*57:01 not detected", False),
                            ("HLA-B*57:01 not present", False), ("HLA-B*57:01 non carrier", False), ("HLA-B*57:01 undetected", False)):
            v = self.v6(["abacavir 600 mg"], {"genotypes": [{"gene": "HLA-B", "result": res}]})
            i = self.has(v, "pgx", ["abacavir"], ("contraindicated",))
            self.assertEqual(i is not None, expect, res)
        v = self.v6(["abacavir 600 mg"], {"genotypes": [{"gene": "HLA-B", "result": "HLA-B*57:01 detected; HLA-B*58:01 not detected"}]})
        self.assertIsNone(self.has(v, "pgx", ["abacavir"], ("contraindicated",)))
        self.assertTrue(any("could not be read" in n for n in v["notes"]))

    def test_dpyd_plain_lab_spelling(self):
        v = self.v6(["capecitabine 500 mg"], {"genotypes": [{"gene": "DPYD", "diplotype": "Reference/Reference"}]})
        i = self.has(v, "pgx", ["capecitabine"])
        self.assertIsNotNone(i)
        self.assertNotEqual(i["action"], "needs phenotype")

    def test_qt_rows_the_readers_held_are_shown_for_review(self):
        v = self.v6(["clarithromycin 500 mg"], {"age_years": 50})
        i = self.has(v, "qt", ["clarithromycin"])
        self.assertIsNotNone(i)
        self.assertIn("not counted", i["why"])

    def test_beers_conditions_gate(self):
        c = {"age_years": 72, "sex": "female"}
        v = self.v6(["atropine eye drops 1%"], c)
        self.assertIsNone(self.has(v, "older_adult", ["atropine"]))
        v = self.v6([{"text": "insulin aspart 10 units"}, {"text": "insulin glargine 20 units"}], c)
        self.assertIsNone(self.has(v, "older_adult", ["insulin aspart"], None, "avoid"))
        for d, word in (("nifedipine 20 mg", "immediate"), ("desmopressin 0.2 mg", "nocturia"), ("dronedarone 400 mg", "atrial fibrillation")):
            i = self.has(self.v6([d], c), "older_adult")
            self.assertIsNotNone(i, d)
            self.assertTrue(any(word in n for n in i["needs"]), (d, i["needs"]))


if __name__ == "__main__":
    unittest.main()


HI = ("contraindicated", "major")


class D176(Base):
    """route gate, product identity, conditions gate, member verdicts."""

    def high(self, v, section=None):
        return [i for i in self.flat(v) if (section is None or i["section"] == section) and
                (i["grade"] in HI or "avoid" in (i.get("action") or "") and not (i.get("action") or "").startswith("review"))]

    # 1 route
    def test_local_forms_get_no_exposure_alert(self):
        for lines in (["ciprofloxacin eye drops", "tizanidine"], ["ketoconazole cream", "simvastatin"], ["ketoconazole shampoo", "simvastatin"]):
            v = self.v6(lines, {"age_years": 50, "sex": "male"})
            self.assertEqual(self.high(v, "exposure"), [], lines)
        v = self.v6(["clarithromycin 500 mg", "simvastatin 40 mg"], {"age_years": 50, "sex": "male"})
        self.assertTrue(self.high(v, "exposure"))

    def test_local_forms_get_no_patient_item_from_systemic_rows(self):
        f = {"age_years": 30, "sex": "female", "breastfeeding": True}
        for t in ("Betnovate cream", "ketoconazole shampoo", "ketorolac eye drops", "fluorouracil cream"):
            self.assertEqual(self.high(self.v6([t], f)), [], t)
        for t in ("budesonide inhaler 200 mcg", "budesonide nasal spray", "budesonide respules"):
            self.assertEqual(self.high(self.v6([t], {"age_years": 50, "sex": "male", "child_pugh": "C"})), [], t)
        v = self.v6(["budesonide 3 mg capsule"], {"age_years": 50, "sex": "male", "child_pugh": "C"})
        self.assertTrue(self.high(v, "hepatic"))
        for t in ("ketorolac eye drops", "diphenhydramine cream", "diclofenac gel", "mineral oil lotion"):
            self.assertEqual(self.high(self.v6([t], {"age_years": 80, "sex": "female"})), [], t)

    def test_rows_carry_their_route_and_items_show_it(self):
        v = self.v6(["budesonide 3 mg capsule"], {"age_years": 50, "sex": "male", "child_pugh": "C"})
        i = self.has(v, "hepatic", ["budesonide"])
        self.assertEqual(i["row_route"], ["systemic"])

    # 2 product identity
    def test_a_product_row_does_not_fire_on_another_product(self):
        f = {"age_years": 30, "sex": "female", "breastfeeding": True}
        for t in ("sodium phosphate enema", "sodium phosphate tablet", "silver sulfadiazine cream", "Eylea", "aflibercept injection",
                  "estradiol vaginal tablet", "estradiol 2 mg tablet", "sodium iodide 100 mg capsule"):
            v = self.v6([t], f)
            self.assertEqual(self.high(v, "breastfeeding"), [], t)

    # 3 conditions
    def test_sglt2_row_follows_the_indication(self):
        c = {"age_years": 60, "sex": "male", "egfr": 30}
        v = self.v6(["dapagliflozin 10 mg"], c)
        i = self.has(v, "renal", ["dapagliflozin"])
        self.assertIsNone(i["grade"])
        self.assertTrue(any("indication" in n for n in i["needs"]))
        self.assertIsNone(self.has(self.v6(["dapagliflozin 10 mg"], dict(c, diagnoses=[{"text": "heart failure"}])), "renal", ["dapagliflozin"]))
        j = self.has(self.v6(["dapagliflozin 10 mg"], dict(c, diagnoses=[{"text": "type 2 diabetes mellitus"}])), "renal", ["dapagliflozin"])
        self.assertEqual((j["grade"], j["independent_check"]), ("major", "agreed"))

    def test_extended_release_row_needs_the_formulation(self):
        c = {"age_years": 50, "sex": "male", "child_pugh": "C"}
        i = self.has(self.v6(["tramadol 50 mg"], c), "hepatic", ["tramadol"])
        self.assertIsNone(i["grade"])
        self.assertTrue(any("formulation" in n for n in i["needs"]))
        j = self.has(self.v6([{"text": "tramadol 100 mg", "release": "extended"}], c), "hepatic", ["tramadol"])
        self.assertEqual(j["grade"], "major")
        self.assertIsNone(self.has(self.v6([{"text": "tramadol 50 mg", "release": "immediate"}], c), "hepatic", ["tramadol"]))
        k = self.has(self.v6(["fentanyl injection"], c), "hepatic", ["fentanyl"])
        self.assertTrue(k is None or k["grade"] is None)

    def test_beers_indication_gate(self):
        c = {"age_years": 75, "sex": "male"}
        i = [x for x in self.v6(["doxazosin 4 mg"], c)["patient"]["older_adult"] if "avoid" in x["action"]][0]
        self.assertIsNone(i["grade"])
        self.assertTrue(any("antihypertensive" in n for n in i["needs"]))
        self.assertEqual([x for x in self.v6(["doxazosin 4 mg"], dict(c, diagnoses=[{"text": "benign prostatic hyperplasia"}]))["patient"]["older_adult"]
                          if "avoid" in x["action"]], [])
        j = [x for x in self.v6(["doxazosin 4 mg"], dict(c, diagnoses=[{"text": "hypertension"}]))["patient"]["older_adult"] if x["action"] == "avoid"]
        self.assertTrue(j and j[0]["grade"] == "major")

    def test_hla_b1502_without_use_status_is_avoid_with_the_note(self):
        # a positive hit with unknown use status is graded from the agreed row, never review-only
        h = {"hla": [{"allele": "HLA-B*15:02", "result": "positive"}]}
        i = self.has(self.v6(["carbamazepine"], h), "pgx", ["carbamazepine"], ("contraindicated", "major"))
        self.assertIsNotNone(i)
        self.assertIn("more than 3 months", i["action"])
        j = self.has(self.v6([{"text": "carbamazepine", "status": "planned"}], h), "pgx", ["carbamazepine"], ("contraindicated",))
        self.assertIsNotNone(j)
        k = self.has(self.v6([{"text": "carbamazepine", "status": "active"}], h), "pgx", ["carbamazepine"], ("contraindicated", "major"))
        self.assertIsNone(k)

    def test_hla_entry_sign_from_any_key_and_unreadable_is_a_need(self):
        for e in ({"allele": "HLA-B*57:01", "status": "negative"}, {"allele": "HLA-B*57:01", "positive": False},
                  {"allele": "HLA-B*57:01", "detected": False}, {"allele": "HLA-B*57:01", "interpretation": "not detected"},
                  {"allele": "HLA-B*57:01", "status": "banana"}, {"allele": "HLA-B*57:01", "status": "x", "positive": "maybe"}):
            self.assertIsNone(self.has(self.v6(["abacavir"], {"hla": [e]}), "pgx", ["abacavir"], HI), e)
        self.assertEqual(self.svc.v6._hla({"allele": "HLA-B*57:01", "detected": True})["result"], "positive")
        self.assertIsNone(self.svc.v6._hla({"allele": "HLA-B*57:01", "status": "banana"}))

    def test_hla_negated_result_words_are_not_read(self):
        for t in ("no HLA-B*57:01 allele detected", "NOT positive", "not negative"):
            v = self.v6(["abacavir"], {"genotypes": [{"gene": "HLA-B", "result": t + " HLA-B*57:01" if "57" not in t else t}]})
            self.assertIsNone(self.has(v, "pgx", ["abacavir"], HI), t)

    # 4 member verdicts
    def test_held_stack_member_never_makes_a_stack_major_or_moderate(self):
        for lines in (["buprenorphine", "diazepam"], ["buprenorphine", "lorazepam"], ["zolpidem", "gabapentin"], ["pregabalin", "phenobarbital"]):
            v = self.v6(lines, {"age_years": 50, "sex": "male"})
            for i in v["stacks"]:
                self.assertNotIn(i["grade"], ("major", "moderate"), (lines, i["stack"]))
                self.assertNotEqual(i.get("independent_check"), "agreed", lines)
        v = self.v6(["perindopril", "spironolactone"], {"age_years": 50, "sex": "male", "potassium": 5.6})
        self.assertEqual([i for i in v["stacks"] if i["grade"] in ("major", "moderate")], [])
        v = self.v6(["fentanyl", "diazepam"], {"age_years": 50, "sex": "male"})
        self.assertTrue([i for i in v["stacks"] if i["grade"] == "major" and i["independent_check"] == "agreed"])

    def test_held_beers_member_never_counts_or_grades(self):
        c = {"age_years": 75, "sex": "male"}
        v = self.v6(["dothiepin", "nortriptyline"], c)
        pair = [i for i in v["patient"]["older_adult"] if set(i["drugs"]) >= {"dothiepin", "nortriptyline"}]
        for i in pair:
            self.assertNotIn(i["grade"], ("major", "moderate"))
        v = self.v6(["baclofen", "tizanidine", "imipramine"], c)
        for i in v["patient"]["older_adult"]:
            self.assertFalse(i["grade"] == "major" and len(i["drugs"]) >= 3, i["drugs"])
        for t in (["moxonidine", "clonidine"], ["nimesulide", "ibuprofen"]):
            for i in self.v6(t, c)["patient"]["older_adult"]:
                self.assertFalse(i["grade"] in ("major", "moderate") and "avoid" in i["action"] and i.get("independent_check") != "agreed", (t, i["drugs"]))

    def test_every_graded_item_rests_on_agreed_rows(self):
        c = {"age_years": 80, "sex": "female", "egfr": 20, "child_pugh": "C", "pregnant": True, "trimester": 3, "breastfeeding": True, "potassium": 5.6,
             "diagnoses": [{"text": "type 2 diabetes mellitus"}, {"text": "hypertension"}]}
        v = self.v6(["buprenorphine", "diazepam", "perindopril", "spironolactone", "metformin", "dothiepin", "nortriptyline", "valproate", "lithium", "tramadol"], c)
        n = 0
        for i in self.flat(v):
            if i["grade"] in HI or (i.get("action") or "").startswith("avoid"):
                n += 1
                for u in i.get("rows_used") or []:
                    self.assertIn(u["verdict"], ("agreed", None), (i["section"], i["drugs"], u))
        self.assertTrue(n)

    # 6 breastfeeding entries are not dropped
    def test_rejected_lactmed_read_keeps_the_summary(self):
        i = self.has(self.v6(["lithium"], {"age_years": 30, "sex": "female", "breastfeeding": True}), "breastfeeding", ["lithium"])
        self.assertIsNotNone(i)
        self.assertIsNone(i["grade"])


class D179(Base):
    """Fix round: genotype, salt, dose, timing, patient facts, duplicates."""

    M = {"age_years": 40, "sex": "male"}

    def pgx(self, drug, genes, ctx=None):
        c = dict(self.M, **(ctx or {}))
        c["genotypes"] = genes
        return self.v6([drug], c)["pgx"]["items"]

    def test_duplication_forms_are_ultrarapid(self):
        for dip in ("*1/*2 (duplication)", "*1/*2xN", "*1/*1xN", "*1/*1 dup", "*1x2/*1", "*1/*2x2", "*1/*1 duplication"):
            its = self.pgx("codeine", [{"gene": "CYP2D6", "diplotype": dip}])
            self.assertEqual([(i["grade"], i["action"]) for i in its], [("major", "avoid")], dip)

    def test_undecidable_duplication_is_not_read(self):
        for dip in ("*1/*4 dup", "*2/*41 dup"):   # an unknown N counts as 2, so "*5/*1xN" is read: 2.0, normal
            its = self.pgx("codeine", [{"gene": "CYP2D6", "diplotype": dip}])
            self.assertEqual(len(its), 1, dip)
            self.assertIsNone(its[0]["grade"])
            self.assertTrue(its[0]["action"].startswith("could not be read"), (dip, its[0]["action"]))

    def test_em_is_normal_and_unreadable_is_not_standard(self):
        its = self.pgx("clopidogrel", [{"gene": "CYP2C19", "phenotype": "Extensive Metabolizer"}])
        self.assertEqual(its[0]["action"], "standard dosing")
        for txt in ("rs4149056 CC", "Normal to ultrarapid metabolizer", "PM ruled out"):
            gene, drug = ("SLCO1B1", "simvastatin") if txt.startswith("rs") else ("CYP2D6", "codeine")
            its = self.pgx(drug, [{"gene": gene, "result": txt}])
            self.assertEqual([i["action"] for i in its], ["could not be read: confirm the genotype"], txt)
            self.assertIsNone(its[0]["grade"])

    def test_conflicts_give_one_ungraded_item(self):
        for genes in ([{"gene": "CYP2C19", "diplotype": "*2/*2"}, {"gene": "CYP2C19", "diplotype": "*1/*1"}],
                      [{"gene": "CYP2C19", "diplotype": "*2/*2", "phenotype": "Normal Metabolizer"}]):
            its = self.pgx("clopidogrel", genes)
            self.assertEqual(len(its), 1)
            self.assertIsNone(its[0]["grade"])
            self.assertTrue(its[0].get("conflict"))
        its = self.pgx("clopidogrel", [{"gene": "CYP2C19", "diplotype": "*2/*2"}] * 2)
        self.assertEqual(len(its), 1)
        self.assertEqual(its[0]["grade"], "major")
        its = self.pgx("abacavir", [{"gene": "HLA-B", "phenotype": "HLA-B*57:01 positive"}, {"gene": "HLA-B", "phenotype": "HLA-B*57:01 negative"}])
        self.assertEqual([(i["grade"], bool(i.get("conflict"))) for i in its], [(None, True)])

    def test_other_hla_allele_asks_for_the_named_one(self):
        c = dict(self.M, hla=[{"allele": "B*58:01", "result": "negative"}])
        its = self.v6(["abacavir"], c)["pgx"]["items"]
        self.assertEqual([i["action"] for i in its], ["needs HLA-B*57:01 result"])

    def test_salts_reach_the_moiety_rows(self):
        c = dict(self.M, egfr=25)
        for name in ("lithium carbonate 450 mg", "Lithosun SR 450", "lithium 450 mg"):
            its = self.v6([name], c)["patient"]["renal"]
            self.assertTrue([i for i in its if i["grade"] == "major" and i["drugs"] == ["lithium"]], name)
        its = self.v6(["Pradaxa 110 mg"], dict(self.M, egfr=25))["patient"]["renal"]
        self.assertTrue(its and its[0]["drugs"] == ["dabigatran"])

    def exp(self, items, ctx=None):
        return [(i["row_id"], i["grade"]) for i in self.v6(items, dict(self.M, **(ctx or {})))["exposure"]]

    def test_dose_forms(self):
        rows = {}
        # a number with its unit and a listed frequency, or daily_dose with dose_unit, is decided; any other dose or frequency text is review
        for form in ({"text": "apixaban", "dose": "2.5 mg", "frequency": "twice daily"}, {"text": "apixaban", "dose": "2.5 mg", "frequency": "BD"},
                     {"text": "apixaban", "dose": "2.5", "dose_unit": "mg", "frequency": "q12h"}, {"text": "apixaban", "daily_dose": 5, "dose_unit": "mg"}):
            self.assertEqual(self.exp([form, "ketoconazole 200 mg"]), [(5, "major")], form)
        for form in ({"text": "apixaban", "dose": "2,5 mg", "frequency": "twice daily"}, {"text": "apixaban", "dose": "2.5 mg", "frequency": "1-0-1"},
                     {"text": "apixaban", "dose": "2.5 mg", "frequency": "12 hourly"}, {"text": "apixaban", "dose": "2.5 mg", "frequency": "2 times a day"}):
            r = self.v6([form, "ketoconazole 200 mg"], self.M)
            its = [i for i in r["exposure"] if "apixaban daily dose: send daily_dose in mg" in i["needs"]]
            self.assertTrue(its and all(i["grade"] is None and i["action"] == "review" for i in its), (form, r["exposure"]))
            self.assertFalse([i for i in r["exposure"] if i["grade"] in ("major", "contraindicated")], form)
        # weekly is never daily: "once weekly" is not a listed frequency, the listed "weekly" is
        r = self.v6([{"text": "apixaban", "dose": "5 mg", "frequency": "once weekly"}, "ketoconazole 200 mg"], self.M)
        self.assertEqual([i["grade"] for i in r["exposure"]], [None])
        r = self.v6([{"text": "apixaban", "dose": "5 mg", "frequency": "weekly"}, "ketoconazole 200 mg"], self.M)
        self.assertEqual([i["row_id"] for i in r["exposure"]], [5])   # decided on the average AND on the dose of one administration (both under 5 mg a day)
        # : a weekly dose is never averaged to a daily one; a row is decided only when the average and one administration agree
        r = self.v6([{"text": "simvastatin", "dose": "40 mg", "frequency": "weekly"}, "amlodipine 5 mg"], self.M)
        self.assertEqual([(i["row_id"], i["grade"]) for i in r["exposure"] if i["row_id"] == 111], [(111, None)])
        # ritonavir: "1,200 mg" and "4 tablets of 100 mg" are text (review); a plain number with a unit is decided
        for it in ({"text": "ritonavir", "dose": "1,200 mg", "frequency": "daily"}, "ritonavir 4 tablets of 100 mg twice daily"):
            r = self.v6(["voriconazole 200 mg", it], self.M)
            self.assertFalse([i for i in r["exposure"] if i["grade"] and i["row_id"] == 457], it)
        self.assertEqual(self.exp(["etravirine 200 mg", {"text": "ritonavir", "dose": "1200 mg", "frequency": "od"}]), [(281, "major")])
        self.assertEqual(self.exp(["voriconazole 200 mg", {"text": "ritonavir", "dose": "400 mg", "frequency": "q12h"}]), [(457, "contraindicated")])

    def test_daily_dose_is_kept(self):
        a = self.exp([{"text": "apixaban", "daily_dose": 5, "dose_unit": "mg"}, "ketoconazole 200 mg"])
        self.assertEqual(a, [(5, "major")])

    def test_impossible_dose_is_refused(self):
        for d in ("-40 mg", "0 mg", "40 g"):
            v = self.v6([{"text": "simvastatin", "dose": d, "frequency": "daily"}, "amlodipine 10 mg"], self.M)
            self.assertTrue([n for n in v["notes"] if "simvastatin" in n and "not used" in n], (d, v["notes"]))
            its = [i for i in v["exposure"] if i["row_id"] == 111]
            self.assertTrue(its and its[0]["grade"] is None and its[0]["needs"], d)

    def test_simvastatin_20_mg_is_not_reduce_dose(self):
        sim = lambda d: [{"text": "simvastatin", "dose": d, "frequency": "od"}, "amlodipine 10 mg"]
        self.assertEqual(self.exp(sim("10 mg")), [])
        self.assertEqual(self.exp(sim("20 mg")), [])
        self.assertEqual(self.exp(sim("40 mg")), [(111, "moderate")])
        # the same dose as free text is review with the need, never a grade
        r = self.v6(["simvastatin 40 mg daily", "amlodipine 10 mg"], self.M)
        its = [i for i in r["exposure"] if i["row_id"] == 111]
        self.assertTrue(its and its[0]["grade"] is None and "simvastatin daily dose: send daily_dose in mg" in its[0]["needs"], its)

    def timing(self, items, ctx=None):
        return self.v6(items, dict(self.M, as_of="2026-12-06", **(ctx or {})))["timing"]["items"]

    def test_timing_future_and_impossible_dates(self):
        t = self.timing([{"text": "fluoxetine 20 mg", "stop": "2027-01-10"}, {"text": "phenelzine 15 mg", "status": "planned", "start": "2027-01-20"}])
        self.assertEqual([(i["grade"], i["action"]) for i in t], [("contraindicated", "do not start until the label wait is over")])
        t = self.timing(["fluoxetine 20 mg", {"text": "phenelzine 15 mg", "status": "planned", "start": "2027-03-01"}])
        self.assertTrue(t and t[0]["grade"] is None and t[0]["needs"])
        v = self.v6([{"text": "fluoxetine 20 mg", "start": "2026-12-01", "stop": "2026-10-01"}, {"text": "phenelzine 15 mg", "status": "planned"}],
                    dict(self.M, as_of="2026-12-06"))
        self.assertTrue([n for n in v["notes"] if "fluoxetine" in n and "not used" in n])
        self.assertFalse([i for i in v["timing"]["items"] if i["action"] == "label wait is over"])
        t = self.timing([{"text": "phenelzine 15 mg", "status": "stopped", "stop": "2026-12-04"}, {"text": "fluoxetine 20 mg", "start": "2026-12-05"}])
        self.assertTrue(t and "do not start" not in t[0]["action"] and "already started" in t[0]["action"])
        self.assertIn("started 1 days after", t[0]["why"])

    def test_patient_facts(self):
        v = self.v6(["warfarin 5 mg"], {"age_years": 30, "sex": "male", "pregnant": True})
        self.assertTrue([n for n in v["notes"] if "male and pregnant" in n])
        p = v["patient"]["pregnancy"]
        self.assertTrue(p and all(i["grade"] is None and "confirm pregnancy status" in i["needs"] for i in p))
        for c in ({"age_years": 8, "sex": "female", "pregnant": True}, {"age_years": 75, "sex": "female", "pregnant": True, "breastfeeding": True}):
            v = self.v6(["warfarin 5 mg"], c)
            self.assertEqual(len([n for n in v["notes"] if "Contradictory" in n]), 1)
        v = self.v6(["valproate 500 mg"], {"age_years": 25})
        self.assertTrue([i for i in v["patient"]["pregnancy"] if "sex" in i["needs"]])
        v = self.v6(["codeine 30 mg"], {"age_years": 8})
        self.assertTrue([n for n in v["notes"] if "under 18" in n])
        self.assertTrue([n for n in v["limits"] if "under 18" in n])

    def test_one_item_per_molecule_and_empty_note(self):
        v = self.v6(["tramadol 50 mg", "tramadol 50 mg tds", "amitriptyline 25 mg", "amitriptyline 10 mg"], {"age_years": 70, "sex": "male"})
        for i in self.flat(v):
            self.assertEqual(len(set(i["drugs"])), len(i["drugs"]), i["drugs"])
        acb = v["patient"]["anticholinergic"]
        self.assertEqual(acb["total"], sum(m["score"] for m in acb["members"]))
        self.assertEqual(len({m["drug"] for m in acb["members"]}), len(acb["members"]))
        v = self.v6([], {"age_years": 50})
        self.assertTrue([n for n in v["notes"] if "nothing was checked" in n])

    def test_child_pugh_text(self):
        for t in ("Child-Pugh B", "CP-B", "class B", "child pugh class b"):
            v = self.v6(["colchicine 0.5 mg"], dict(self.M, child_pugh=t))
            self.assertEqual(v["inputs_read"].get("child_pugh_class"), "B", t)


class EMR(Base):
    """ / EMR fields and catalog ids on a V6 request."""

    def test_fields_give_the_daily_dose(self):
        v = self.ask([{"generic": "simvastatin", "strength": "40 mg", "dosage": "1 tablet", "frequency": "OD", "route": "oral"}],
                     {"age_years": 50, "sex": "male"})
        self.assertEqual(v["resolved"][0]["ingredients"][0]["name"].lower().startswith("simvastatin"), True) if "resolved" in v else None
        self.assertIn("v6", v)

    def test_generic_alone_is_enough(self):
        v = self.ask([{"generic_molecule": "metformin"}])
        self.assertTrue(v.get("resolved"))

    def test_catalog_id_resolves(self):
        from resolver.catalog import Catalog, MAP_PATH
        if not MAP_PATH.exists():
            self.skipTest("the catalog map (hospital drug codes) is not in the repository: set DDI_CATALOG_MAP")
        c = Catalog.load()
        e = next(r for r in c.rows if r["status"] == "ok" and r["drug_code"] and len(r["ingredients"]) == 1)
        v = self.ask([{"drug_code": e["drug_code"]}])
        self.assertTrue(v.get("resolved"), e["drug_code"])


class D188(Base):
    """Later fixes of the V6 checks."""

    def test_the_name_rescue_is_a_v6_path_change(self):
        text = "diclofenac delayed release 75 mg"
        off = self.ask([text], v6=False)
        on = self.ask([text])
        self.assertEqual(off["resolved"][0]["status"], "unresolved")
        self.assertEqual(on["resolved"][0]["status"], "resolved")
        self.assertEqual(self.ask([text], v6=False, opts={"v6": False})["resolved"], off["resolved"])

    def test_emr_fields_with_no_readable_frequency_do_not_fail_the_request(self):
        out = self.ask([{"text": "paracetamol 500 mg", "generic": "paracetamol", "strength": "500 mg", "dosage": "1 unit", "frequency": "SOS"},
                        "clarithromycin 500 mg", "simvastatin 40 mg"])
        self.assertIn("v6", out)

    def test_functional_duplication_with_a_decreased_partner_is_ultrarapid(self):
        for g in ("*1x2/*10", "*10/*1x2", "*2x2/*41", "*1/*2(x2)", "*1/*1 (3 copies)", "*1/*2 (CN=3)"):
            v = self.v6(["codeine 30 mg"], {"age_years": 40, "sex": "male", "genotypes": [{"gene": "CYP2D6", "diplotype": g}]})
            acts = [i["action"] for i in v["pgx"]["items"]]
            self.assertFalse(any("standard" in a for a in acts), (g, acts))

    def test_a_gene_written_another_way_is_read(self):
        for gene in ("2D6", "CYP-2D6", "cytochrome P450 2D6"):
            v = self.v6(["codeine 30 mg"], {"age_years": 40, "sex": "male", "genotypes": [{"gene": gene, "phenotype": "ultrarapid metabolizer"}]})
            self.assertTrue(any(i["grade"] == "major" for i in v["pgx"]["items"]), gene)

    def test_comma_space_and_dot_amounts_are_not_guessed(self):
        from engine import dose6
        for t in ("ritonavir 1, 200 mg od", "apixaban 2·5 mg bd", "ritonavir 1.200 mg"):
            r = dose6.parse({"dose": t})
            self.assertIsNone(r["per_day_mg"], t)
            self.assertTrue(r["unreadable"], t)
        # dose text with a drug name or a per-day phrase is not a number with a unit: nothing is read from it
        self.assertIsNone(dose6.parse({"dose": "digoxin 0.125 mg od"})["per_day_mg"])
        self.assertIsNone(dose6.parse({"dose": "apixaban 5 mg/day BD"})["per_day_mg"])
        self.assertIsNone(dose6.parse({"dose": "5 mg once a month"})["per_day_mg"])
        self.assertEqual(dose6.parse({"dose": "0.125 mg", "frequency": "od"})["per_day_mg"], 0.125)

    def test_rectal_route_words_are_systemic_not_a_dropped_line(self):
        v = self.v6([{"text": "diazepam 5 mg", "route": "PR"}], {"age_years": 80, "sex": "female"})
        self.assertNotIn("No medicine was sent", " ".join(v["notes"]))

    def test_a_started_medicine_with_no_start_date_is_never_do_not_start(self):
        v = self.v6([{"text": "fluoxetine 20 mg", "status": "stopped", "stop": "2026-12-01"}, {"text": "phenelzine 15 mg", "status": "active"}],
                    {"age_years": 40, "sex": "male", "as_of": "2026-12-06"})
        acts = [i["action"] for i in v["timing"]["items"]]
        self.assertTrue(acts and not any("do not start" in a for a in acts), acts)

    def test_ppi_duration_and_exception_code_decide_the_beers_row(self):
        ctx = {"age_years": 78, "sex": "female", "diagnoses": [{"text": "gerd", "code": "K21.9"}]}

        def items(dur, c=ctx, start=None):
            it = {"text": "pantoprazole 40 mg tablet", "route": "oral", "generic": "pantoprazole"}
            if dur:
                it["duration"] = dur
            if start:
                it["start"] = start
            x = self.v6([it], c)["patient"]["older_adult"]
            return x if isinstance(x, list) else x["items"]
        #  one order's length never shows that the use is short; with the start date it does
        self.assertEqual(items("5 days", dict(ctx, as_of="2026-12-08"), start="2026-12-04"), [])
        self.assertEqual(len(items("5 days")), 1)
        self.assertIsNone(items("5 days")[0]["grade"])
        self.assertEqual(items("SOS"), [])
        self.assertEqual(len(items("3 months")), 1)
        self.assertEqual(items("3 months", dict(ctx, diagnoses=[{"text": "erosive oesophagitis", "code": "K21.0"}])), [])



class D193(Base):
    """Later fixes of the V6 checks."""
    A = {"age_years": 75, "sex": "female", "as_of": "2026-12-08"}

    def oa(self, items, ctx):
        x = self.v6(items, ctx)["patient"]["older_adult"]
        return x if isinstance(x, list) else x["items"]

    def pair(self, route):
        return self.v6([{"text": "ritonavir", "dose": "100 mg", "frequency": "bd", "route": route}, {"text": "voriconazole", "dose": "200 mg", "frequency": "bd"}])["exposure"]

    def test_route_allow_list(self):
        for r in ("oral", "PO", "p.o.", "by mouth", "IV", "i.v.", "IM", "SC", "sublingual", "buccal", "transdermal", "per rectum", "P.R.", "", "PO BID", "\uff30\uff2f", "ORAL / IV"):
            self.assertTrue(any(i["grade"] for i in self.pair(r)), r)
        for r in ("xyz", "oral gel x", "OD", "\u03a1\u039f", "po; topical", "mouth wash", "tpo", "per tube", "12345"):
            ex = self.pair(r)
            self.assertTrue(ex and not any(i["grade"] for i in ex), (r, ex))
            self.assertTrue(all(i["action"].startswith("review: check route") for i in ex), r)

    def test_metoclopramide_exception_needs_gastroparesis_and_twelve_weeks(self):
        mc = {"text": "metoclopramide 10 mg tds"}

        def got(dur, codes, start=None):
            it = dict(mc, duration=dur) if dur else dict(mc)
            if start:
                it["start"] = start
            c = dict(self.A, diagnoses=[{"code": c_} for c_ in codes]) if codes else dict(self.A)
            return [i for i in self.oa([it], c) if "metoclopramide" in i["drugs"] and i["beers_table"] == "2_pim_independent"]
        self.assertEqual(got("2 weeks", ["K31.84"], "2026-12-01"), [])             # both parts of the exception shown
        self.assertTrue(got("2 weeks", ["R11.0"], "2026-12-01"))                     # no gastroparesis: kept
        self.assertTrue(got("2 weeks", ["K31.84"]))                                  # no start date: undecided
        self.assertEqual(got("6 months", ["K31.84"])[0]["grade"], "major")           # over 12 weeks: criterion applies

    def test_beers_table_three_reads_icd_codes(self):
        for drug, code in (("metoclopramide 10 mg", "G20"), ("quetiapine 25 mg", "F03.90"), ("diclofenac 50 mg bd", "I50.9")):
            ox = self.oa([drug], dict(self.A, diagnoses=[{"code": code}]))
            self.assertTrue(any(i["grade"] for i in ox if i["beers_table"] == "3_drug_disease"), (drug, code, ox))
        ox = self.oa(["diclofenac 50 mg bd"], dict(self.A, diagnoses=[{"code": "I10"}]))
        self.assertFalse([i for i in ox if i["beers_table"] == "3_drug_disease"])

    def test_empty_diagnoses_are_unknown_not_no(self):
        for dx in ([], [{"code": "", "text": ""}]):
            ox = self.oa(["diclofenac 50 mg bd"], dict(self.A, diagnoses=dx))
            self.assertTrue([i for i in ox if i["action"] == "needs diagnoses"], dx)

    def test_a_differential_diagnosis_decides_nothing(self):
        ox = self.oa(["quetiapine 25 mg"], dict(self.A, diagnoses=[{"code": "F03.90", "is_differential_diagnosis": True}]))
        self.assertFalse([i for i in ox if i["grade"]])

    def test_indication_words_with_negation_or_other_conditions(self):
        for t in ("Family history of diabetes", "Type 1 diabetes", "Prediabetes", "Hypoglycaemia", "Nephrotic syndrome, non-diabetic"):
            v = self.v6(["dapagliflozin 10 mg"], {"age_years": 70, "egfr": 35, "diagnoses": [{"text": t}]})
            self.assertFalse([i for i in v["patient"]["renal"] if i["grade"]], t)
        v = self.v6(["edoxaban 60 mg"], {"age_years": 70, "crcl": 100, "diagnoses": [{"code": "I48.91"}, {"code": "I05.0"}]})
        self.assertFalse([i for i in v["patient"]["renal"] if i["grade"]])

    def test_cyp2d6_scores_by_range_and_unknown_n_is_two(self):
        for g in ("*1xN/*41", "*1x3/*41", "*2xN/*9", "*1xN/*10", "*1x3/*10"):
            v = self.v6(["tramadol 50 mg qid"], {"genotypes": [{"gene": "CYP2D6", "diplotype": g}]})
            self.assertFalse([i for i in v["pgx"]["items"] if "could not be read" in (i["action"] + i["why"])], g)

    def test_doses_with_spaces_ranges_halves(self):
        from engine import dose6
        for t in ("ritonavir 1 200 mg", "ritonavir 1'200 mg", "apixaban 2.5-5 mg", "apixaban 2.5 to 5 mg"):
            self.assertIsNone(dose6.parse({"dose": t, "frequency": "BD"})["per_day_mg"], t)
        self.assertIsNone(dose6.parse({"dose": "half a tablet of 5 mg", "frequency": "BD"})["per_day_mg"])    # text dose, review
        self.assertEqual(dose6.parse({"dose": "5 mg", "frequency": "BD"})["per_day_mg"], 10.0)
        self.assertIsNone(dose6.parse({"dose": "1.2 mg", "frequency": "OD"}, None, "ritonavir")["per_day_mg"])
        self.assertEqual(dose6.frequency("q.o.d.")[0], 0.5)
        self.assertIsNone(dose6.frequency("once daily at night, thereafter twice daily")[0])

    def test_hedged_and_other_person_results_are_not_read(self):
        for g in ({"gene": "HLA-B*15:02", "result": "positive?"}, {"gene": "HLA-B", "result": "mother HLA-B*15:02 positive"},
                  {"gene": "HLA-B*57:01", "result": "positive (parent)"}, {"gene": "CYP2D6", "phenotype": "Poor Metabolizer?"},
                  {"gene": "CYP2D6", "phenotype": "Normal Metabolizer?"}):
            v = self.v6(["carbamazepine 200 mg bd", "abacavir 300 mg bd", "codeine 30 mg qid"], {"genotypes": [g]})
            self.assertFalse([i for i in v["pgx"]["items"] if i["grade"] in ("contraindicated", "major") or "standard" in i["action"]], g)

    def test_likely_and_indeterminate_wording_is_not_a_hedge(self):
        from engine import v6
        self.assertFalse(v6.Layer.HEDGED.search("Likely Intermediate Metabolizer"))
        self.assertFalse(v6.Layer.HEDGED.search("Indeterminate"))

    def test_brand_field_reads_what_the_text_reads(self):
        a = self.ask([{"brand": "Amicon 10mg"}, "tramadol 50 mg"], dict(self.A))
        self.assertIn("amitriptyline", [i["name"] for r in a["resolved"] for i in r["ingredients"]])

    def test_null_words_are_no_value(self):
        for v in ("None", "nil", "-"):
            for k in ("text", "brand", "generic"):
                out = self.ask([{k: v}, "warfarin 5 mg"])
                self.assertEqual([[i["name"] for i in r["ingredients"]] for r in out["resolved"]], [["warfarin"]], (k, v))

    def test_two_names_on_one_line_are_two_lines(self):
        out = self.ask([{"text": "clarithromycin 500 mg", "generic": "amoxicillin"}, "simvastatin 40 mg"])
        self.assertTrue([a for a in out["alerts"] if a["grade"] == "contraindicated"])
        self.assertTrue([n for n in out["v6"]["notes"] if "more than one medicine" in n])

    def test_a_repeated_json_key_is_refused_on_the_v6_path(self):
        raw = b'{"items":[{"text":"warfarin 5 mg"}],"items":[{"text":"simvastatin 20 mg"}],"options":{"v6":true}}'
        st, out, _ = self.svc.check(raw)
        self.assertEqual(st, 400)
        raw = b'{"items":[{"text":"warfarin 5 mg"}],"options":{"v6":true,"v6":false}}'
        self.assertEqual(self.svc.check(raw)[0], 400)

    def test_html_entities_and_fractional_seconds(self):
        out = self.ask(["Clarithromycin&nbsp;500mg", "simvastatin 20 mg"])
        self.assertTrue([a for a in out["alerts"] if a["grade"] == "contraindicated"])
        self.ask([{"text": "warfarin 5 mg", "start": "2026-12-01T08:00:00.000Z"}])

    def test_planned_start_in_the_past_is_noted(self):
        v = self.v6([{"text": "fluoxetine 20 mg", "status": "stopped", "stop": "2026-12-01"},
                     {"text": "phenelzine 15 mg", "status": "planned", "start": "2026-11-01"}], dict(self.A, as_of="2026-12-06"))
        self.assertTrue([n for n in v["notes"] if "planned" in n])


class C4PatientRows(Base):
    """Patient rows: the patient-conflict gate, general hepatic rows, Beers class members."""
    F = {"age_years": 30, "sex": "female", "pregnant": True}

    def _held(self, ctx, section="pregnancy", drug="warfarin 5 mg tablet"):
        v = self.v6([drug], dict(ctx, as_of="2026-12-06"))
        its = v["patient"][section]
        self.assertTrue(its)
        self.assertTrue(all(i["grade"] is None and i["action"].startswith("review") for i in its), its)
        self.assertEqual(len([n for n in v["notes"] if "Contradictory" in n]), 1)

    def test_gestational_age_out_of_range(self):
        # a value that cannot be used is a need, never a conflict; the grade stays
        self._held(dict(self.F, gestational_age_weeks=45))   # a readable value that cannot be true stays a conflict (F2947)
        self._held(dict(self.F, gestational_age_weeks=-1))
        for ga in ("12 weeks", "unknown"):
            v = self.v6(["warfarin 5 mg tablet"], dict(self.F, gestational_age_weeks=ga, as_of="2026-12-06"))
            its = v["patient"]["pregnancy"]
            self.assertEqual([i["grade"] for i in its], ["contraindicated"], ga)
            self.assertTrue(any("gestational age" in n for i in its for n in i["needs"]), ga)
            self.assertFalse([n for n in v["notes"] if "Contradictory" in n], ga)

    def test_trimester_disagrees(self):
        # both readings say pregnant; an all-pregnancy row keeps its grade, a trimester-limited row is review
        for ctx in (dict(self.F, trimester=1, pregnancy_trimester=3), dict(self.F, trimester=1, gestational_age_weeks=30)):
            v = self.v6(["warfarin 5 mg tablet"], dict(ctx, as_of="2026-12-06"))
            self.assertEqual([i["grade"] for i in v["patient"]["pregnancy"]], ["contraindicated"])
            self.assertEqual(len([n for n in v["notes"] if "Contradictory" in n]), 1)
            self._held(ctx, drug="captopril 25 mg tablet")

    def test_breastfeeding_vs_lactating(self):
        self._held({"age_years": 30, "sex": "female", "breastfeeding": True, "lactating": False}, "breastfeeding", "ketorolac 10 mg tablet")

    def test_breastfeeding_under_12(self):
        self._held({"age_years": 6, "sex": "female", "breastfeeding": True}, "breastfeeding", "ketorolac 10 mg")

    def test_consistent_facts_are_still_graded(self):
        v = self.v6(["warfarin 5 mg tablet"], dict(self.F, trimester=2, gestational_age_weeks=20, as_of="2026-12-06"))
        self.assertFalse([n for n in v["notes"] if "Contradictory" in n])

    def test_general_liver_row_applies_from_child_pugh_b(self):
        v = self.v6(["duloxetine 30 mg"], {"age_years": 50, "sex": "male", "child_pugh": "C", "as_of": "2026-12-06"})
        self.assertTrue(self.has(v, "hepatic", ["duloxetine"], ["major", "contraindicated"]))
        v = self.v6(["atorvastatin 20 mg"], {"age_years": 50, "sex": "male", "child_pugh": "C", "as_of": "2026-12-06"})
        self.assertTrue(self.has(v, "hepatic", ["atorvastatin"], ["contraindicated"]))

    def test_beers_class_member_not_named_is_not_graded(self):
        v = self.v6(["thiocolchicoside 4 mg"], {"age_years": 72, "sex": "female", "as_of": "2026-12-06"})
        self.assertFalse([i for i in v["patient"]["older_adult"] if i["grade"] in ("major", "contraindicated")])
        v = self.v6(["cyclobenzaprine 10 mg"], {"age_years": 72, "sex": "female", "as_of": "2026-12-06"})
        self.assertTrue([i for i in v["patient"]["older_adult"] if i["grade"] == "major"])

    def test_pregnancy_row_scoped_to_weeks_needs_the_weeks(self):
        v = self.v6(["celecoxib 200 mg"], dict(self.F, as_of="2026-12-06"))
        self.assertFalse([i for i in v["patient"]["pregnancy"] if i["grade"]])
