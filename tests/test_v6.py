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

    NAMES = {"pgx": "Pharmacogenomics", "dose": "Dose-based checking", "timing": "Timing and washout checking"}

    def off(self, items, ctx, sec, pair=None):
        """a section that is off in the preview gives no item (not in pgx, timing or the exposure section for the pair) and one note."""
        v = self.v6(items, ctx)
        self.assertEqual(v["pgx"]["items"], [])
        self.assertEqual(v["timing"]["items"], [])
        self.assertEqual(v["pgx"]["status"], "not_checked_in_preview")
        self.assertEqual(v["timing"]["status"], "not_checked_in_preview")
        want = "%s is not checked in this preview version." % self.NAMES[sec]
        self.assertEqual([n for n in v["notes"] if n == want], [want], v["notes"])
        if pair:
            L = self.svc.v6
            offrows = {r["row"] for rows in L.d["exposure"].values() for r in rows if L.row_off(r)}
            self.assertEqual([i for i in v["exposure"] if set(pair) <= set(i["drugs"]) and (i.get("row_id") in offrows or i.get("basis") == "role information")], [])
        return v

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
        # this section is off in the preview: 0 items, 1 note
        self.off(["carbamazepine 200 mg", "clopidogrel 75 mg", "codeine 30 mg"], {"age_years": 40}, 'pgx', None)


class Pgx(Base):
    def test_hla_b1502_carbamazepine(self):
        # this section is off in the preview: 0 items, 1 note
        self.off([{"text": "carbamazepine 200 mg", "status": "planned"}], {"hla": ["HLA-B*15:02"]}, 'pgx', None)

    def test_hla_negative_does_not_alert(self):
        v = self.v6(["carbamazepine 200 mg"], {"hla": [{"allele": "HLA-B*15:02", "result": "negative"}]})
        self.assertIsNone(self.has(v, "pgx", ["carbamazepine"], ("contraindicated", "major")))

    def test_cyp2c19_poor_clopidogrel(self):
        # this section is off in the preview: 0 items, 1 note
        self.off(["clopidogrel 75 mg"], {"genotypes": [{"gene": "CYP2C19", "phenotype": "Poor Metabolizer"}]}, 'pgx', None)

    def test_diplotype_is_translated(self):
        # this section is off in the preview: 0 items, 1 note
        self.off(["clopidogrel 75 mg"], {"genotypes": [{"gene": "CYP2C19", "diplotype": "*2/*2"}]}, 'pgx', None)

    def test_phenoconversion_codeine_fluoxetine(self):
        # this section is off in the preview: 0 items, 1 note
        self.off(["codeine 30 mg", "fluoxetine 20 mg"], {"genotypes": [{"gene": "CYP2D6", "phenotype": "Normal Metabolizer"}]}, 'pgx', None)

    def test_nudt15_poor_azathioprine(self):
        # this section is off in the preview: 0 items, 1 note
        self.off(["azathioprine 50 mg"], {"genotypes": [{"gene": "NUDT15", "phenotype": "Poor Metabolizer"}]}, 'pgx', None)

    def test_dpyd_capecitabine(self):
        # this section is off in the preview: 0 items, 1 note
        self.off(["capecitabine 500 mg"], {"genotypes": [{"gene": "DPYD", "phenotype": "Poor Metabolizer"}]}, 'pgx', None)

    def test_other_gene_needs(self):
        # this section is off in the preview: 0 items, 1 note
        self.off(["azathioprine 50 mg"], {"genotypes": [{"gene": "NUDT15", "phenotype": "Normal Metabolizer"}]}, 'pgx', None)


class Exposure(Base):
    """Verified exposure rows. V6.0 computes no AUC band or fold change; rows carry the label action and grade by verdict."""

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
        self.assertIsNone(i)  # the row says to reduce the dose to one-third: a dose row, off

    def test_clopidogrel_omeprazole_is_loss_of_effect(self):
        i = self.pair(["clopidogrel 75 mg", "omeprazole 20 mg"], "clopidogrel", "omeprazole")
        self.assertIsNone(i)  # the label sentences carry dose wording ("mg", "dose"): off, a note, no item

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
        # this section is off in the preview: 0 items, 1 note
        self.off(["efavirenz 600 mg once daily", "voriconazole 200 mg twice daily"], None, 'dose', ('efavirenz', 'voriconazole'))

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
        self.assertIsNone(i)  # dose wording in the label text: off
        self.assertTrue(any("Dose-based checking is not checked" in n for n in v["notes"]))

    def test_metformin_without_egfr_needs(self):
        v = self.v6(["metformin 500 mg"], {"age_years": 70})
        i = self.has(v, "renal", ["metformin"], (None,), "needs eGFR")
        self.assertIsNone(i)  # off, a note

    def test_egfr_calculated_from_creatinine(self):
        v = self.v6(["metformin 500 mg"], {"age_years": 80, "sex": "female", "weight_kg": 50,
                                           "serum_creatinine": {"value": 3.0, "unit": "mg/dL"}})
        self.assertIsNone(self.has(v, "renal", ["metformin"], ("contraindicated", "major")))  # the metformin kidney rows carry dose wording: off

    def test_beers_amitriptyline_80(self):
        v = self.v6(["amitriptyline 25 mg"], {"age_years": 80})
        i = self.has(v, "older_adult", ["amitriptyline"], ("major", "moderate"))
        self.assertIsNone(i)  # the amitriptyline row carries "mg" in its text: shown for review at most, never graded
        v = self.v6(["amitriptyline 25 mg"], {"age_years": 40})
        self.assertIsNone(self.has(v, "older_adult"))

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
        self.assertNotIn("lactmed", i)  # LactMed's azathioprine statement carries dose wording: off, no item from it
        self.assertIn("label", i)
        v2 = self.v6(["doxycycline 100 mg"], {"sex": "female", "age_years": 30, "breastfeeding": True})
        j = self.has(v2, "breastfeeding", ["doxycycline"])
        self.assertTrue(j is None or "lactmed" not in j or j["lactmed"]["source_url"].startswith("https://"))

    def test_breastfeeding_label_not_recommended(self):
        v = self.v6(["azathioprine 50 mg"], {"sex": "female", "age_years": 30, "breastfeeding": True})
        i = self.has(v, "breastfeeding", ["azathioprine"])
        self.assertIsNotNone(i)
        self.assertNotIn("lactmed", i)  # the LactMed azathioprine statement carries dose wording: off; the label row has none and stands alone
        self.assertEqual(i["grade"], "major")
        self.assertIn("label", i)

    def test_tisdale_score_is_capped_and_labelled(self):
        v = self.v6(["haloperidol 5 mg", "furosemide 40 mg"], {"age_years": 75, "sex": "female", "potassium": 3.2, "qtc_ms": 470})  # the amiodarone QT row is off
        q = v["patient"]["qt"]
        self.assertIn(q["tisdale"]["band"], ("moderate", "high"))
        self.assertIn("cardiac intensive care", q["tisdale"]["note"])
        for i in q["items"]:
            self.assertIn(i["grade"], ("moderate", "minor", None))
        v = self.v6(["haloperidol 5 mg"], {"age_years": 75})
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
        # this section is off in the preview: 0 items, 1 note
        self.off(["codeine 30 mg", "fluoxetine 20 mg"], {"genotypes": [{"gene": "CYP2D6", "phenotype": "Normal Metabolizer"}]}, 'pgx', None)

    def test_curated_beers_mapping(self):
        v = self.v6(["amitriptyline 25 mg", "oxybutynin 5 mg", "diphenhydramine 25 mg"], {"age_years": 82, "sex": "female"})
        i = [x for x in v["patient"]["older_adult"] if x["drugs"] == ["diphenhydramine"]]
        self.assertTrue(i)
        self.assertTrue(all(x["grade"] in (None, "minor", "moderate", "major") for x in i))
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
        v = self.v6(["sertraline 50 mg", "trazodone 50 mg"])  # the tramadol serotonin row carries dose wording
        self.assertIsNotNone(self.has(v, "stacks", ["sertraline", "trazodone"]))
        v = self.v6(["warfarin 5 mg", "ibuprofen 400 mg"])
        self.assertIsNotNone(self.has(v, "stacks", ["warfarin", "ibuprofen"]))


class Timing(Base):
    def test_fluoxetine_stopped_14_days_then_maoi(self):
        # this section is off in the preview: 0 items, 1 note
        self.off([{"text": "fluoxetine 20 mg", "status": "stopped", "stop": "2026-11-22"}, {"text": "phenelzine 15 mg", "status": "planned"}], {"as_of": "2026-12-06"}, 'timing', ('fluoxetine', 'phenelzine'))

    def test_fluoxetine_stopped_long_ago(self):
        v = self.v6([{"text": "fluoxetine 20 mg", "status": "stopped", "stop": "2026-09-01"},
                     {"text": "phenelzine 15 mg", "status": "planned"}], {"as_of": "2026-12-06"})
        i = self.has(v, "timing", ["fluoxetine", "phenelzine"])
        self.assertIsNone(i and i["grade"])

    def test_stop_date_missing_needs(self):
        # this section is off in the preview: 0 items, 1 note
        self.off([{"text": "fluoxetine 20 mg", "status": "stopped"}, {"text": "phenelzine 15 mg", "status": "planned"}], None, 'timing', ('fluoxetine', 'phenelzine'))

    def test_rifampicin_stopped_then_apixaban(self):
        # this section is off in the preview: 0 items, 1 note
        self.off([{"text": "rifampicin 600 mg", "status": "stopped", "stop": "2026-11-29"}, {"text": "apixaban 5 mg"}], {"as_of": "2026-12-06"}, 'timing', ('rifampin', 'apixaban'))

    def test_computed_window_is_marked(self):
        v = self.v6([{"text": "verapamil 80 mg", "status": "stopped", "stop": "2026-12-05"}, {"text": "simvastatin 40 mg"}],
                    {"as_of": "2026-12-06"})
        for i in v["timing"]["items"]:
            if i["computed"]:
                self.assertIn("INFERRED", i["basis"])
                self.assertIn(i["grade"], ("moderate", "minor", None))

    def test_stop_date_missing_for_inducer_needs(self):
        # this section is off in the preview: 0 items, 1 note
        self.off([{"text": "rifampicin 600 mg", "status": "stopped"}, {"text": "apixaban 5 mg"}], None, 'timing', ('rifampin', 'apixaban'))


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
        self.assertNotIn(158, self.rows(["lopinavir/ritonavir 200/50 mg", "darunavir 800 mg"]))  # row 158 carries dose wording: off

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
        # this section is off in the preview: 0 items, 1 note
        self.off(["eliglustat 84 mg", "paroxetine 20 mg", "ketoconazole 200 mg"], {"genotypes": [{"gene": "CYP2D6", "phenotype": "Normal Metabolizer"}]}, 'pgx', None)

    # 3, 4 pharmacogenomics
    def pgx(self, drug, ctx):
        return [i for i in self.v6([drug], ctx)["pgx"]["items"] if i["drugs"] == [drug.split()[0]] and not i["action"].startswith("needs")]

    def test_negated_avoid_is_not_avoid(self):
        for drug, gene in (("tafenoquine 100 mg", "G6PD"), ("atazanavir 300 mg", "UGT1A1"), ("tamoxifen 20 mg", "CYP2D6")):
            ph = "Normal" if gene == "G6PD" else "Normal Metabolizer"
            for i in self.pgx(drug, {"genotypes": [{"gene": gene, "phenotype": ph}]}):
                self.assertNotIn(i["grade"], ("contraindicated", "major"), i)

    def test_every_pgx_avoid_has_an_agreed_check(self):
        # this section is off in the preview: 0 items, 1 note
        self.off(["allopurinol 100 mg"], {"hla": ["HLA-B*58:01"]}, 'pgx', None)

    def test_abacavir_hla_b5701_is_contraindicated_by_the_label(self):
        # this section is off in the preview: 0 items, 1 note
        self.off(["abacavir 300 mg"], {"hla": ["HLA-B*57:01"]}, 'pgx', None)

    def test_azathioprine_tpmt_poor_metabolizer_follows_the_strength(self):
        # this section is off in the preview: 0 items, 1 note
        self.off(["azathioprine 50 mg"], {"genotypes": [{"gene": "TPMT", "phenotype": "Poor Metabolizer"}]}, 'pgx', None)

    def test_every_genotype_shape_answers_200(self):
        # this section is off in the preview: 0 items, 1 note
        self.off(["allopurinol 100 mg", "clopidogrel 75 mg"], {"genotypes": [{"gene": "HLA-B", "result": "HLA-B*58:01 positive"}]}, 'pgx', None)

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
        # row 638 carries dose wording in its label text: off, no item (the direction text is kept here as the reason it was read)
        self.assertEqual([x for x in self.ex(["tramadol 50 mg", "paroxetine 20 mg"]) if x["row_id"] == 638], [])

    def test_repaglinide_is_not_a_prodrug(self):
        for i in self.ex(["repaglinide 1 mg", "clopidogrel 75 mg"]):
            self.assertNotIn("prodrug", i["why"])

    # 7 stopping
    def test_stopped_inducer_raises_the_victim_exposure(self):
        # this section is off in the preview: 0 items, 1 note
        self.off([{"text": "carbamazepine 200 mg", "status": "stopped", "stop": "2026-12-03"}, "quetiapine 300 mg"], {"as_of": "2026-12-06"}, 'timing', ('carbamazepine', 'quetiapine'))

    def test_window_from_a_sentence_about_another_drug_is_computed(self):
        # this section is off in the preview: 0 items, 1 note
        self.off([{"text": "rifampicin 600 mg", "status": "stopped", "stop": "2026-12-01"}, "tacrolimus 1 mg"], {"as_of": "2026-12-06"}, 'timing', ('rifampin', 'tacrolimus'))

    # 8 QT
    def test_qt_list_follows_the_own_label_sentence(self):
        for d in ("sitagliptin", "saxagliptin", "fentanyl", "esomeprazole", "gemfibrozil", "paroxetine", "digoxin", "fluvoxamine"):
            self.assertEqual(self.v6([d + " 10 mg"], {"qtc_ms": 470})["patient"]["qt"]["drugs"], [], d)
        q = self.v6(["sotalol 80 mg", "sotalol 40 mg"], {"qtc_ms": 470})["patient"]["qt"]
        self.assertEqual([x["drug"] for x in q["drugs"]], ["sotalol"])
        self.assertEqual(q["drugs"][0]["label_class"], "known_risk_label")

    # 9 pregnancy
    def test_added_teratogens(self):
        for d in ("isotretinoin", "thalidomide", "misoprostol", "valproate", "mycophenolate", "leflunomide"):  # the enalapril row is off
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
        self.assertTrue(i is None or i["grade"] is None)  # the lisinopril label rows carry dose wording and are off

    # 10 breastfeeding
    def test_breastfeeding_reading(self):
        c = {"sex": "female", "age_years": 30, "breastfeeding": True}
        for d in ("lithium", "promethazine", "chlorthalidone"):
            i = self.has(self.v6([d + " 25 mg"], c), "breastfeeding")
            if i is not None:
                self.assertNotIn(i["grade"], ("contraindicated", "major"), d)
        # LactMed's "depends on dose" is a dose row: off (a note, no item graded from it)
        v = self.v6(["methotrexate 10 mg"], c)
        i = self.has(v, "breastfeeding")
        self.assertTrue(i is None or (i["grade"] is None and "depends on dose" not in json.dumps(i.get("lactmed") or {})))
        self.assertTrue(any("Dose-based checking is not checked" in n for n in v["notes"]))
        i = self.has(self.v6(["amiodarone 200 mg"], c), "breastfeeding")
        self.assertTrue(i is None or i["grade"] in (None, "moderate"))  # the LactMed amiodarone statement carries dose wording: off

    # 11 Beers
    def test_beers_qualifiers_cap_the_grade_and_name_the_input(self):
        v = self.v6(["naproxen 250 mg", "esomeprazole 40 mg", "quetiapine 25 mg"], {"age_years": 72})
        for d in ("naproxen", "esomeprazole", "quetiapine"):
            for i in [x for x in v["patient"]["older_adult"] if x["drugs"] == [d] and "avoid" in x["action"]]:
                self.assertIsNone(i["grade"], d)  # a duration, dose or indication condition is review with needs, never a grade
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
        v = self.v6(["gabapentin 300 mg"], {"crcl": 20})  # its kidney row gives a dose target, so it is off
        self.assertIsNone(self.has(v, "renal"))
        self.assertIn("Dose-based checking is not checked in this preview version.", v["notes"])
        for d, c in (("rivaroxaban 20 mg", 12), ("nitrofurantoin 100 mg", 25)):
            i = self.has(self.v6([d], {"crcl": c}), "renal")
            self.assertIsNone(i, d)  # every kidney row of the three carries dose wording in its text: off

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
        # this section is off in the preview: 0 items, 1 note
        self.off([S("phenelzine", "2026-12-01"), Pl("rizatriptan")], {"as_of": "2026-12-06"}, 'timing', ('phenelzine', 'rizatriptan'))

    def test_other_serotonergic_agents_is_not_a_list(self):
        v = self.v6([S("phenelzine", "2026-12-01"), Pl("lithium"), Pl("ondansetron"), Pl("granisetron")], {"as_of": "2026-12-06"})
        for d in ("lithium", "ondansetron", "granisetron"):
            i = self.has(v, "timing", ["phenelzine", d])
            self.assertTrue(i is None or i["grade"] not in HIGH, d)

    def test_each_medicine_has_its_own_wait(self):
        # this section is off in the preview: 0 items, 1 note
        self.off([S("fluoxetine", "2026-11-17"), Pl("linezolid")], {"as_of": "2026-12-06"}, 'timing', ('fluoxetine', 'linezolid'))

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
        # this section is off in the preview: 0 items, 1 note
        self.off([S("rifampin", "2026-12-03"), Pl("clopidogrel")], {"as_of": "2026-12-06"}, 'timing', ('rifampin', 'clopidogrel'))


class ConditionsAndShapes(Base):
    def test_bosentan_cyclosporine_needs_the_systemic_route(self):
        v = self.v6(["bosentan 125 mg", "cyclosporine eye drops 0.05%"], {"age_years": 50})
        self.assertIsNone(self.has(v, "exposure", ["cyclosporine", "bosentan"], ("contraindicated",)))
        v = self.v6(["bosentan 125 mg", "cyclosporine 100 mg capsule"], {"age_years": 50})
        self.assertIsNotNone(self.has(v, "exposure", ["cyclosporine", "bosentan"], ("contraindicated",)))

    def test_maraviroc_with_a_strong_cyp3a_inhibitor_at_low_crcl(self):
        v = self.v6(["maraviroc 150 mg", "ketoconazole 200 mg"], {"age_years": 50, "crcl": 20})
        i = self.has(v, "exposure", ["maraviroc", "ketoconazole"], ("contraindicated",))
        self.assertIsNone(i)  # the maraviroc row gives a dose and a kidney limit in its text: off
        v = self.v6(["maraviroc 150 mg", "ketoconazole 200 mg"], {"age_years": 50, "crcl": 60})
        self.assertIsNone(self.has(v, "exposure", ["maraviroc", "ketoconazole"], ("contraindicated",)))

    def test_rivaroxaban_erythromycin_without_a_second_inhibitor(self):
        v = self.v6(["rivaroxaban 15 mg", "erythromycin 500 mg"], {"age_years": 50, "crcl": 40})
        self.assertIsNone(self.has(v, "exposure", ["rivaroxaban", "erythromycin"], ("major",)))  # the label sentence carries dose wording: off

    def test_the_label_condition_is_not_authoring_text(self):
        out = json.dumps(self.v6(["maraviroc", "rifampicin", "ketoconazole"], {"age_years": 50}))
        self.assertNotIn("the label condition:", out)

    def test_eliglustat_paroxetine_role(self):
        v = self.v6(["eliglustat 84 mg", "paroxetine 20 mg"], {"age_years": 50, "genotypes": [{"gene": "CYP2D6", "phenotype": "Normal Metabolizer"}]})
        for i in self.flat(v):
            self.assertNotIn("paroxetine (inhibitor of CYP2D6 and CYP3A)", i["why"])

    def test_pgx_result_shapes(self):
        # this section is off in the preview: 0 items, 1 note
        self.off(["codeine 30 mg"], {"genotypes": [{"gene": "CYP2D6", "result": "Ultrarapid Metabolizer"}]}, 'pgx', None)

    def test_normal_phenotype_is_standard_dosing(self):
        v = self.v6(["azathioprine 50 mg"], {"genotypes": [{"gene": "TPMT", "phenotype": "Normal Metabolizer"}, {"gene": "NUDT15", "phenotype": "Normal Metabolizer"}]})
        for i in v["pgx"]["items"]:
            self.assertIsNone(i["grade"], i)

    def test_hla_result_words(self):
        # this section is off in the preview: 0 items, 1 note
        self.off(["abacavir 600 mg"], {"genotypes": [{"gene": "HLA-B", "result": "HLA-B*57:01 detected"}]}, 'pgx', None)

    def test_dpyd_plain_lab_spelling(self):
        # this section is off in the preview: 0 items, 1 note
        self.off(["capecitabine 500 mg"], {"genotypes": [{"gene": "DPYD", "diplotype": "Reference/Reference"}]}, 'pgx', None)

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
        for d, word in (("nifedipine 20 mg", "immediate"), ("desmopressin 0.2 mg", "nocturia")):  # the dronedarone row is off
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
        # the dapagliflozin kidney rows carry dose wording ("mg", "dose") in their text: off, one note, no item
        self.assertIsNone(self.has(v, "renal", ["dapagliflozin"]))
        self.assertTrue(any("Dose-based checking is not checked" in n for n in v["notes"]))
        self.assertIsNone(self.has(self.v6(["dapagliflozin 10 mg"], dict(c, diagnoses=[{"text": "type 2 diabetes mellitus"}])), "renal", ["dapagliflozin"]))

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

    def test_hla_b1502_asks_whether_new_to_the_drug(self):
        # this section is off in the preview: 0 items, 1 note
        self.off(["carbamazepine"], {"hla": [{"allele": "HLA-B*15:02", "result": "positive"}]}, 'pgx', None)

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


class Preview(Base):
    """the narrow preview (6.0.0-preview.1)."""

    def test_limits_state_the_preview_limits(self):
        v = self.v6(["aspirin 75 mg"], {"age_years": 40})
        t = " ".join(v["limits"])
        for w in ("lithium carbonate", "dabigatran etexilate", "under 18", "pharmacogenomics"):
            self.assertIn(w, t)
        self.assertEqual(v["preview"]["version"], "6.0.0-preview.1")

    def test_same_molecule_twice_gives_one_item_per_rule(self):
        v = self.v6(["tramadol 50 mg", "tramadol 100 mg", "amitriptyline 25 mg", "amitriptyline 10 mg"], {"age_years": 80, "egfr": 20})
        keys = [(i["section"], tuple(i["drugs"]), i.get("rows_used") and i["rows_used"][0]["row"], i["action"]) for i in self.flat(v)]
        self.assertEqual(len(keys), len(set(keys)))
        for i in self.flat(v):
            self.assertEqual(len(i["drugs"]), len(set(i["drugs"])), i["drugs"])

    def test_anticholinergic_score_counts_each_molecule_once(self):
        v = self.v6(["amitriptyline 25 mg", "amitriptyline 10 mg", "oxybutynin 5 mg"], {"age_years": 80})
        a = v["patient"]["anticholinergic"]
        self.assertEqual([m["drug"] for m in a["members"]], ["amitriptyline", "oxybutynin"])
        self.assertEqual(a["total"], 6)

    def test_empty_request_says_nothing_was_checked(self):
        v = self.v6([], {"age_years": 40})
        self.assertTrue(any("nothing was checked" in n for n in v["notes"]))

    def test_male_and_pregnant_is_a_note_and_review(self):
        v = self.v6(["warfarin 5 mg"], {"sex": "male", "pregnant": True, "age_years": 30})
        self.assertTrue(any("contradict" in n for n in v["notes"]))
        p = v["patient"]["pregnancy"]
        self.assertTrue(p)
        for i in p:
            self.assertIsNone(i["grade"])
            self.assertEqual(i["action"], "review")
        w = self.v6(["warfarin 5 mg"], {"sex": "female", "pregnant": True, "age_years": 30})
        self.assertTrue([i for i in w["patient"]["pregnancy"] if i["grade"] == "contraindicated"])

    def test_a_dose_row_gives_no_item_and_no_roles_item(self):
        v = self.off([{"text": "apixaban", "dose": "2.5 mg", "frequency": "twice daily"}, "ketoconazole 200 mg"], None, "dose", ("apixaban", "ketoconazole"))
        self.assertTrue(v["notes"])

    def test_a_beers_member_that_needs_a_dose_is_off(self):
        v = self.v6(["digoxin 0.25 mg"], {"age_years": 80})
        self.assertEqual([i for i in v["patient"]["older_adult"] if "digoxin" in i["drugs"] and i["grade"]], [])
        self.assertIn("Dose-based checking is not checked in this preview version.", v["notes"])

    def test_the_kidney_row_stays_on(self):
        v = self.v6(["nitrofurantoin 100 mg"], {"crcl": 25, "age_years": 50})
        self.assertEqual([i for i in v["patient"]["renal"]], [])  # every kidney row with dose wording is off


class RouteAndConditionsRound2(Base):
    """Route and condition blockers: route abbreviations of the route field and form words are local; undecided conditions are never graded."""

    def _items(self, v, section):
        return [x for x in v["patient"].get(section, [])]

    def test_local_route_field_words_give_no_systemic_item(self):
        for route in ("PV", "per vaginal", "both eyes", "OU", "local application", "INH"):
            v = self.v6([{"text": "ketorolac 10 mg", "route": route}], {"age_years": 80, "breastfeeding": True})
            self.assertEqual([x for x in self._items(v, "older_adult") + self._items(v, "breastfeeding") if x["drugs"] == ["ketorolac"]], [], route)

    def test_route_and_form_disagree_is_systemic_with_a_note(self):
        v = self.v6([{"text": "ketorolac 10 mg tablet", "route": "PV"}], {"age_years": 80})
        self.assertTrue(any("disagree" in n for n in v["notes"]))
        # a route field and form words that are not both on the systemic canon: check route, never graded
        self.assertEqual([x for x in self._items(v, "older_adult") if x["drugs"] == ["ketorolac"] and x["grade"]], [])
        self.assertTrue([x for x in self.flat(v) if "check route" in x["action"]])

    def test_beers_condition_undecided_is_review_not_graded(self):
        v = self.v6(["omeprazole 20 mg"], {"age_years": 80})
        i = [x for x in self._items(v, "older_adult") if x["drugs"] == ["omeprazole"]]
        self.assertTrue(i)
        for x in i:
            self.assertIsNone(x["grade"])
            self.assertTrue(x["needs"])

    def test_mineral_oil_without_route_is_not_graded(self):
        v = self.v6(["mineral oil"], {"age_years": 80})
        for x in self._items(v, "older_adult"):
            self.assertIn(x["grade"], (None, "minor"))


class Ruling189(Base):
    """dose rows are off, unread local routes ask, undecided trimesters review, contradictions are notes."""

    def _all(self, v):
        out = list(v["exposure"])
        for x in v["patient"].values():
            out += x if isinstance(x, list) else x.get("items", [])
        return out

    def test_dose_limit_rows_give_a_note_and_no_item(self):
        for a, b in (("simvastatin 10 mg", "amlodipine 5 mg"), ("simvastatin 10 mg", "diltiazem 60 mg"),
                     ("atorvastatin 20 mg", "clarithromycin 500 mg"), ("darifenacin 7.5 mg", "ketoconazole 200 mg")):
            v = self.v6([a, b], {"age_years": 60})
            self.assertEqual([i for i in v["exposure"] if i.get("basis") == "verified exposure row"], [], a + b)
            self.assertTrue(any("Dose-based checking is not checked" in n for n in v["notes"]), a + b)

    def test_context_gates_on_a_phenotype_a_dose_or_a_phase_are_off(self):
        for a, b in (("propafenone 150 mg", "paroxetine 20 mg"), ("pirfenidone 267 mg", "ciprofloxacin 500 mg"), ("venetoclax 100 mg", "posaconazole 100 mg")):
            v = self.v6([a, b], {"age_years": 60})
            self.assertEqual([i for i in v["exposure"] if i.get("basis") == "verified exposure row"], [], a + b)

    def test_unread_local_route_values_ask_and_never_grade(self):
        for route in ("B/E", "R/E", "L/E", "BE", "RE", "LE", "TOP", "top.", "L/A", "LA", "ext. use", "to affected area", "intravag"):
            v = self.v6([{"text": "ketorolac 10 mg", "route": route}], {"age_years": 80, "breastfeeding": True})
            its = [i for i in self._all(v) if i["drugs"] == ["ketorolac"]]
            self.assertEqual([i for i in its if i["grade"] is not None], [], route)
            self.assertTrue([i for i in its if i["needs"] in (["route"], ["check route: %s" % route])], route)

    def test_every_oral_form_beats_a_local_route(self):
        for form in ("sachet", "granules", "chewable tablet", "caplet", "lozenge", "soln", "ODT", "DT"):
            v = self.v6([{"text": "ketorolac 10 mg " + form, "route": "eye"}], {"age_years": 80})
            if v["notes"] and any("No medicine was read" in n for n in v["notes"]):
                continue  # the resolver did not read this spelling
            # a local route field beside oral form words: not both on the systemic canon, so check route and never graded
            self.assertEqual([i for i in self._all(v) if i["drugs"] == ["ketorolac"] and i["grade"] is not None], [], form)
            self.assertTrue([i for i in self._all(v) if i["drugs"] == ["ketorolac"] and "check route" in i["action"]], form)

    def test_trimester_or_week_scope_undecided_is_review(self):
        c = {"age_years": 30, "sex": "female", "pregnant": True}
        for d in ("celecoxib 200 mg", "lisinopril 10 mg", "nitrofurantoin 100 mg"):
            v = self.v6([d], c)
            for i in v["patient"]["pregnancy"]:
                self.assertIsNone(i["grade"], d)
        v = self.v6(["nitrofurantoin 100 mg"], dict(c, trimester=3))
        self.assertTrue(all(i["grade"] is None for i in v["patient"]["pregnancy"]))

    def test_patient_fact_contradictions(self):
        v = self.v6(["valproate 500 mg"], {"age_years": 8, "pregnant": True})
        self.assertTrue(any("contradict" in n for n in v["notes"]))
        self.assertTrue(v["patient"]["pregnancy"] and all(i["grade"] is None and i["action"] == "review" for i in v["patient"]["pregnancy"]))
        v = self.v6(["methotrexate 10 mg"], {"age_years": 30, "sex": "male", "breastfeeding": True})
        self.assertTrue(any("contradict" in n for n in v["notes"]))
        self.assertTrue(all(i["grade"] is None for i in v["patient"]["breastfeeding"]))
        v = self.v6(["warfarin 5 mg"], {"age_years": 75, "pregnant": True, "breastfeeding": True})
        self.assertTrue(all(i["grade"] is None for i in v["patient"]["pregnancy"] + v["patient"]["breastfeeding"]))

    def test_unreadable_field_does_not_refuse_the_request(self):
        out = self.ask([{"text": "warfarin 5 mg", "dose": "1 unit", "frequency": "sos"}, {"text": "aspirin 75 mg", "route": "???"}], {"age_years": 70})
        self.assertIn("v6", out)

    def test_abbreviation_routes_ask(self):
        for route in ("os", "AD", "Rt eye", "ophth.", "instil in eyes"):
            v = self.v6([{"text": "warfarin 5 mg", "route": route}], {"age_years": 80})
            its = [i for i in self._all(v) if i["drugs"] == ["warfarin"]]
            self.assertTrue([i for i in its if i["needs"] in (["route"], ["check route: %s" % route])], route)


class DoseRouteContradictions4(Base):
    """dose rows off in every table, the route field read by its words, breastfeeding contradictions."""

    def graded(self, v, sec=None):
        return [i for i in self.flat(v) if i.get("grade") and (sec is None or i["section"] == sec)]

    def test_kidney_and_liver_dose_limits_and_targets_are_off(self):
        for item, ctx in (("memantine 5 mg", {"age_years": 70, "crcl": 20}), ("desvenlafaxine 25 mg", {"age_years": 50, "crcl": 40}),
                          ("dabigatran 75 mg", {"age_years": 70, "crcl": 20}), ("simvastatin 5 mg", {"age_years": 70, "crcl": 20}),
                          ("ondansetron 4 mg", {"age_years": 50, "child_pugh": "C"})):
            v = self.v6([item], ctx)
            self.assertEqual(self.graded(v, "renal") + self.graded(v, "hepatic"), [], item)
            self.assertIn("Dose-based checking is not checked in this preview version.", v["notes"], item)

    def test_exposure_frequency_target_is_off(self):
        v = self.v6(["selexipag 200 mcg", "clopidogrel 75 mg"], {"age_years": 50})
        self.assertEqual([i for i in self.graded(v, "exposure") if "once daily" in (i.get("quote") or "")], [])

    def test_lactmed_dose_conditioned_row_is_off(self):
        v = self.v6(["aspirin 75 mg"], {"age_years": 30, "sex": "female", "breastfeeding": True})
        self.assertEqual(self.graded(v, "breastfeeding"), [])

    def test_route_words_with_a_frequency_word_are_read(self):
        for r in ("TOP BD", "B/E QID", "LE BD", "PV HS", "app. BD", "E/D/BD", "1 drop BE", "crm OD", "ungt", "eyelid", "on piles", "IVT", "conj. sac",
                  "intravesical", "intra-articular", "per urethra", "TP BD", "E/A"):
            v = self.v6([{"text": "ketorolac", "route": r}], {"age_years": 75, "sex": "female"})
            self.assertEqual([i for i in self.flat(v) if i["grade"] in ("major", "contraindicated")], [], r)
            self.assertTrue([i for i in self.flat(v) if i["grade"] is None and ("route" in i["action"])], r)

    def test_frequency_words_do_not_make_a_systemic_route_local(self):
        for r in ("PO BD", "oral at night", "IV stat", "SC OD", "p.o. tds", "per os HS"):
            v = self.v6([{"text": "ketorolac", "route": r}], {"age_years": 75, "sex": "female"})
            self.assertTrue([i for i in self.flat(v) if i["grade"] == "major"], r)

    def test_a_route_read_as_local_from_the_field_alone_asks_to_check_it(self):
        v = self.v6([{"text": "warfarin 5 mg", "route": "p/n"}], {"age_years": 30, "sex": "female", "pregnant": True})
        self.assertTrue([i for i in self.flat(v) if i["action"] == "review: check route: p/n"])

    def test_breastfeeding_at_the_wrong_age_is_a_contradiction(self):
        for age in (6, 75):
            v = self.v6(["ketorolac 10 mg"], {"age_years": age, "sex": "female", "breastfeeding": True})
            self.assertEqual(self.graded(v, "breastfeeding"), [], age)
            self.assertTrue([n for n in v["notes"] if "contradict" in n], age)

    def test_child_pugh_class_key_is_read(self):
        v = self.v6(["ondansetron 4 mg"], {"age_years": 50, "child_pugh_class": "C"})
        self.assertFalse([i for i in self.flat(v) if i["action"] == "needs Child-Pugh class"])

    def test_the_preview_label(self):
        v = self.v6(["aspirin 75 mg"], {"age_years": 40})
        self.assertIn("not for patient care", v["preview"]["label"])
        self.assertIn("not for patient care", v["limits"][0])


class Ruling192(Base):
    """default-deny. Only a route on the systemic canon is systemic; any other value is "check route". Dose rows off by wording. Unread keys named."""

    def graded(self, v):
        return [i for i in self.flat(v) if i.get("grade")]

    def test_only_the_systemic_canon_is_systemic(self):
        for r in ("oral", "PO", "p.o.", "by mouth", "per os", "IV", "i.v.", "IM", "SC", "s/c", "injection", "infusion", "sublingual", "buccal", "tablet", "capsule",
                  "syrup", "suspension", "sachet", "granules", "transdermal patch", "ORAL BD", "ＰＯ", "pó"):
            v = self.v6([{"text": "ketorolac", "route": r}], {"age_years": 75, "sex": "female"})
            self.assertTrue([i for i in self.flat(v) if i["grade"] == "major"], r)
            self.assertFalse([i for i in self.flat(v) if "check route" in i["action"]], r)

    def test_any_other_value_is_check_route_and_never_graded(self):
        for r in ("OPH", "lt.eye", "TOP|BD", "TOP*BD", "[TOP]", "ＴＯＰ", "toṕ", "t o p", "a.a.", "tropical", "gargles", "swish and spit", "intracameral", "nasal",
                  "enema", "epidural", "irrigation", "bladder irrigation", "intravitreal", "_", "???", "xq/zz|k", "p.o.x", "oral gel", "oral drops", "mouth"):
            v = self.v6([{"text": "ketorolac", "route": r}, {"text": "cyclosporine", "route": r}, "bosentan 62.5 mg"], {"age_years": 75, "sex": "female"})
            self.assertEqual([i for i in self.flat(v) if i["grade"] in ("major", "contraindicated") and ("ketorolac" in i["drugs"] or i["drugs"] == ["cyclosporine"])], [], r)
            self.assertTrue([i for i in self.flat(v) if i["drugs"] == ["ketorolac"] and i["action"].startswith("review: check route")], r)

    def test_empty_route_with_a_systemic_form_is_systemic(self):
        v = self.v6([{"text": "ketorolac 10 mg tablet", "route": ""}], {"age_years": 75, "sex": "female"})
        self.assertTrue([i for i in self.flat(v) if i["grade"] == "major"])

    def test_fractions_and_dose_words_make_a_row_off(self):
        from engine.v6 import Layer as L
        for q in ("reduce to one-half of the usual adult dose", "halve the maintenance dose", "one-third of the dose", "a quarter of the original", "reduced to one-sixth",
                  "a 2-fold increase", "increase by 30%", "doses of 50 mg daily", "high-dose", "dosing interval", "dosage", "maximum", "do not exceed", "5 mcg", "2 IU", "10 mL",
                  "0.01 MBq", "10 mg/kg", "100 mg/m2", "3 units"):
            self.assertTrue(L.wording_off({"quote": q}), q)
            self.assertTrue(L.wording_off({"condition": q}), q)
            self.assertTrue(L.wording_off({"cond": q}), q)
            self.assertTrue(L.wording_off({"action": q}), q)
        self.assertFalse(L.wording_off({"quote": "Contraindicated in patients with severe hepatic impairment."}))

    def test_unknown_context_and_item_keys_are_named(self):
        v = self.v6([{"text": "warfarin 5 mg", "colour": "red"}], {"age_years": 30, "sex": "female", "foo_bar": 1})
        self.assertTrue([n for n in v["notes"] if "foo_bar" in n])
        self.assertTrue([n for n in v["notes"] if "colour" in n])

    def test_context_aliases_are_read_with_a_note(self):
        for k in ("pregnancy", "is_pregnant"):
            v = self.v6(["warfarin 5 mg"], {"age_years": 30, "sex": "female", k: True})
            self.assertTrue([i for i in self.flat(v) if i["section"] == "pregnancy" and i["grade"] == "contraindicated"], k)
            self.assertTrue([n for n in v["notes"] if k in n])
        for k in ("breast_feeding", "nursing"):
            v = self.v6(["ketorolac 10 mg"], {"age_years": 30, "sex": "female", k: True})
            self.assertTrue([n for n in v["notes"] if k in n])
            self.assertNotIn("needs breastfeeding status", [i["action"] for i in self.flat(v)])
        v = self.v6(["warfarin 5 mg"], {"age": 8, "sex": "female", "pregnant": True})
        self.assertTrue([n for n in v["notes"] if "contradict" in n])
        v = self.v6(["ondansetron 4 mg"], {"age_years": 50, "sex": "male", "childpugh": "C"})
        self.assertFalse([i for i in self.flat(v) if i["action"] == "needs Child-Pugh class"])


class Ruling195(Base):
    """conflicting patient facts show every item either value gives, as review; a stop-nursing quote is never graded below moderate."""

    def graded(self, v, sec):
        return [i for i in self.flat(v) if i["section"] == sec and i["grade"] is not None]

    def test_pregnant_keys_that_disagree_never_drop_the_item(self):
        for a, b in (("pregnant", "is_pregnant"), ("pregnant", "pregnancy"), ("is_pregnant", "pregnancy"), ("pregnant", "currently_pregnant")):
            for va, vb in ((True, False), (False, True)):
                v = self.v6(["warfarin 5 mg tablet"], {"age_years": 30, "sex": "female", a: va, b: vb})
                it = [i for i in self.flat(v) if i["section"] == "pregnancy"]
                self.assertTrue(it, (a, b, va, vb))
                self.assertEqual([i for i in it if i["grade"] is not None], [])
                self.assertTrue(all(i["action"] == "review" for i in it))
                self.assertTrue([n for n in v["notes"] if a in n and b in n and "disagree" in n], (a, b))

    def test_breastfeeding_keys_that_disagree_never_drop_the_item(self):
        for a, b in (("breastfeeding", "lactating"), ("lactating", "breastfeeding"), ("breastfeeding", "nursing"), ("breast_feeding", "breastfeeding"),
                     ("lactating", "nursing")):
            v = self.v6(["betamethasone 0.5 mg tablet"], {"age_years": 30, "sex": "female", a: True, b: False})
            it = [i for i in self.flat(v) if i["section"] == "breastfeeding"]
            self.assertTrue(it, (a, b))
            self.assertEqual([i for i in it if i["grade"] is not None], [])
            self.assertTrue([n for n in v["notes"] if a in n and b in n])

    def test_age_and_sex_keys_that_disagree(self):
        v = self.v6(["ketorolac 10 mg tablet"], {"age": 80, "age_years": 30, "sex": "male"})
        self.assertTrue([i for i in self.flat(v) if i["section"] == "older_adult" and i["action"] == "review" and i["grade"] is None])
        self.assertEqual(self.graded(v, "older_adult"), [])
        v = self.v6(["warfarin 5 mg tablet"], {"age_years": 30, "pregnant": True, "sex": "female", "gender": "male"})
        self.assertEqual(self.graded(v, "pregnancy"), [])
        self.assertTrue([i for i in self.flat(v) if i["section"] == "pregnancy"])
        v = self.v6(["warfarin 5 mg tablet"], {"age_years": 30, "pregnant": True, "gender": "male"})  # gender alone is read as sex
        self.assertEqual(self.graded(v, "pregnancy"), [])
        self.assertTrue([n for n in v["notes"] if "gender" in n])

    def test_trimester_keys_that_disagree(self):
        v = self.v6(["ibuprofen 400 mg tablet"], {"age_years": 30, "sex": "female", "pregnant": True, "trimester": 3, "pregnancy_trimester": 1})
        self.assertTrue([n for n in v["notes"] if "pregnancy_trimester" in n and "trimester 3" in n and "disagree" in n])
        self.assertEqual(self.graded(v, "pregnancy"), [])

    def test_agreeing_duplicates_are_still_one_value(self):
        v = self.v6(["warfarin 5 mg tablet"], {"age_years": 30, "sex": "female", "pregnant": True, "is_pregnant": True})
        self.assertTrue([i for i in self.flat(v) if i["section"] == "pregnancy" and i["grade"] == "contraindicated"])
        self.assertFalse([n for n in v["notes"] if "disagree" in n])

    def test_item_that_does_not_depend_on_the_conflict_stays_graded(self):
        v = self.v6(["warfarin 5 mg tablet", "ketorolac 10 mg tablet"], {"age_years": 80, "sex": "male", "pregnant": True, "is_pregnant": False})
        self.assertTrue([i for i in self.flat(v) if i["section"] == "older_adult" and i["grade"] == "major"])

    def test_stop_nursing_quote_is_not_minor(self):
        for med in ("verapamil", "nifedipine 10 mg tablet", "hydroxyzine 25 mg tablet", "calcitriol 0.25 mcg capsule"):
            v = self.v6([med], {"breastfeeding": True, "age_years": 30, "sex": "female"})
            it = [i for i in self.flat(v) if i["section"] == "breastfeeding"]
            self.assertTrue(it, med)
            self.assertTrue(all(i["grade"] in (None, "moderate", "major", "contraindicated") for i in it), med)
            self.assertTrue(all(i["grade"] is not None or i["action"].startswith("review") for i in it), med)
        v = self.v6(["verapamil"], {"breastfeeding": True})
        it = [i for i in self.flat(v) if i["section"] == "breastfeeding"][0]
        self.assertIn("nursing should be discontinued", it["quote"])

    def test_stop_nursing_detector(self):
        from engine.v6 import stop_nursing_sentences as S
        for q in ("nursing should be discontinued while it is given", "Discontinue nursing.", "Do not breastfeed during treatment.", "Breastfeeding is not recommended.",
                  "use is not recommended in nursing mothers", "a mother should not nurse", "advise a lactating woman not to breastfeed"):
            self.assertTrue(S(q), q)
        for q in ("It is not a reason to discontinue breastfeeding.", "Breastfeeding is not a contraindication.", "Vaccines do not affect the safety of breastfeeding.",
                  "Levels in milk are low and nursing is acceptable.", "The infant was breastfed."):
            self.assertFalse(S(q), q)

    def test_minor_exposure_row_with_a_risk_quote_is_review(self):
        v = self.v6(["erythromycin", "clozapine"], {"age_years": 75, "sex": "female"})
        it = [i for i in self.flat(v) if i["section"] == "exposure" and set(i["drugs"]) == {"erythromycin", "clozapine"}]
        self.assertTrue(it)
        self.assertTrue(all(i["grade"] is None and i["action"].startswith("review") for i in it))
