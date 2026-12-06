"""V5.0 fix round: one test per item, each written to FAIL on the previous candidate
(table v1.1.9y, pack 624b2fc9) and PASS on this one. Needs DDI_TABLE_DIR (the table folder), DDI_V5_PACK and
DDI_V5_CONTENT_SHA256; skipped without them."""
import csv
import json
import os
import unittest

from engine import core

PACK = os.environ.get("DDI_V5_PACK")
PIN = os.environ.get("DDI_V5_CONTENT_SHA256")
TABLE = os.environ.get("DDI_TABLE_DIR")
csv.field_size_limit(10**9)

# the final gate's realistic lines: a medicine the table reads, a number, then "x" (times) or "C"
B4_STRINGS = ["Metformin 500 x BD", "Tab Metformin 500 x BD", "Metformin 500 X", "Pantoprazole 40 x OD",
              "Atorvastatin 40 x HS", "Paracetamol 650 x SOS", "Levothyroxine 100 x OD", "Aspirin 75 x OD",
              "Clopidogrel 75 x", "Telmisartan 40 x", "Warfarin 5 x OD", "Digoxin 0.25 x OD", "Prednisolone 40 x",
              "Amoxicillin 500 x TDS", "Azithromycin 500 x 3", "Azithromycin 500 x 3 days", "Enoxaparin 40 x BD",
              "Insulin 30 C", "Losartan 50 x", "Ciprofloxacin 500 X BD", "Tab. Ecosprin 75 X", "Metoprolol 25 x",
              "Amlodipine 5 x", "Furosemide 40 x", "Carbamazepine 200 x BD", "Phenytoin 100 x TDS", "Lithium 300 x BD",
              "Methotrexate 25 x weekly", "Calcium 500 C", "Vitamin D 60 K x 8", "Dolo 650 30X", "Ecosprin 75 30C"]


@unittest.skipUnless(PACK and PIN and TABLE, "needs DDI_TABLE_DIR, DDI_V5_PACK and DDI_V5_CONTENT_SHA256")
class Round(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from api.lib import open_checker
        cls.c = open_checker(TABLE, no_pin=True, v5_path=PACK, v5_expect_content_sha256=PIN)

    @classmethod
    def tearDownClass(cls):
        cls.c.close()

    def ask(self, items, v5=True):
        q = {"items": [{"text": t} for t in items]}
        if v5:
            q["options"] = {"v5": True}
        st, b = self.c.check_status(q)
        self.assertEqual(st, 200, b)
        return b, b.get("v5")

    @staticmethod
    def records(b, v, x, y=None):
        """every non-minor alert record (base alerts, v5 alerts and table alerts) naming x (and y)."""
        out = []
        for src, lst in (("base", b["alerts"]), ("alerts", v["alerts"]), ("table_alerts", v["table_alerts"])):
            for a in lst:
                n = " ".join(str(a.get(k) or "") for k in ("name_a", "name_b", "substance")).lower()
                if x in n and (y is None or y in n) and a.get("grade") in ("contraindicated", "major", "moderate"):
                    out.append((src, a))
        return out

    # ---- fenugreek
    def test_r1_fenugreek_is_never_read_inside_another_word(self):
        for lines in (["Digene tablet", "Warfarin 5mg tablet"], ["Gelusil MPS tablet", "Sertraline 50mg tablet"],
                      ["Simethicone 40mg drops", "Escitalopram 10mg tablet"], ["Colicaid drops", "Warfarin 5mg tablet"],
                      ["Methimazole 5mg tablet", "Warfarin 5mg tablet"], ["Methicillin injection", "Warfarin 5mg tablet"],
                      ["Dimethicone cream", "Warfarin 5 mg tablet"], ["Zincovit", "Cyclophosphamide 50mg tablet"],
                      ["Methionine 500mg capsule", "Glimepiride 2mg"], ["L-Methionine powder", "Theophylline 300mg tablet"]):
            b, v = self.ask(lines)
            self.assertNotIn("fenugreek", json.dumps(v).lower(), lines)
        b, v = self.ask(["Methi dana powder", "Warfarin 5 mg tablet"])
        self.assertTrue(self.records(b, v, "methi", "warfarin"))

    # ---- negation
    def test_r2_negation_only_next_to_the_herb_on_both_paths(self):
        for t in ("Alcohol free St John's Wort tincture", "Alcohol-free St. John's wort drops 30ml",
                  "Sugar free St John's wort syrup", "Alcohol free St John's Wort drops", "Gluten free St John's wort capsules"):
            b, v = self.ask([t, "Ciclosporin 100mg capsule"])
            self.assertTrue(self.records(b, v, "john", "cyclosporine"), t)
            self.assertFalse(any(x.get("alcohol") for ln in v["lines"] for x in ln["ingredients"]), t)
        for t in ("Licorice free herbal cough syrup", "Licorice free herbal cough drops", "DGL licorice chewable tablets",
                  "Deglycyrrhizinated licorice tablets", "Licorice free herbal drops"):
            b, v = self.ask([t, "Digoxin 0.25mg tablet"])
            self.assertFalse(self.records(b, v, "licorice", "digoxin") + self.records(b, v, "glycyrrh", "digoxin"), t)
        for t, k in (("Non-GMO Garlic softgels", "garlic"), ("Non-GMO garlic", "garlic"), ("Alcohol free ginkgo drops", "ginkgo"),
                     ("Non drowsy ginger capsules", "ginger")):
            b, v = self.ask([t])
            subs = {s for x in v["lines"][0]["ingredients"] for s in x["substances"]}
            self.assertIn(k, subs, t)
        b, v = self.ask(["Herbal tea with no St John's wort", "Ciclosporin 100mg capsule"])
        self.assertFalse(self.records(b, v, "john", "cyclosporine"))

    # ---- rasa names
    def test_r3_rasa_name_triggers(self):
        def kinds(t):
            b, v = self.ask([t])
            return {w["type"]: w for w in v["warnings"]}
        for t in ("Kumar Kalyan Ghrita", "Vishtinduk Vati", "Kumarkalyan ghrita"):
            self.assertFalse({"rasa_name", "metal_containing"} & set(kinds(t)), t)
        for t in ("Kumar Kalyan Ras", "Kumar Kalyan Rasa", "Smriti Sagar Ras", "Smriti Sagar Rasa", "Smritisagar ras",
                  "Ekangveer Ras", "Hridayarnava Ras", "Shwas Kuthar Ras"):
            self.assertIn("rasa_name", kinds(t), t)
        for t in ("Chandraprabha Vati", "Chandra Prabha Vati"):
            k = kinds(t)
            self.assertNotIn("rasa_name", k, t)
            self.assertNotIn("metal_containing", k, t)
            w = k["metal_note"]
            self.assertEqual((w["grade"], w["action"]), ("moderate", "review"))
            self.assertEqual(w["message"], "may contain processed iron or other metals; check the label")
        self.assertFalse({"rasa_name", "metal_containing"} & set(kinds("Himalaya Diaper Rash Cream")))

    # ---- the base difference list stays exact: no form_known change outside the potassium chloride rows
    def test_r4_powder_and_sachet_words_change_no_other_row(self):
        for w in ("powder", "sachet", "granules", "ors", "rtd"):
            self.assertNotIn(w, core._NONSOLID)
        b, v = self.ask(["Neosporin Dusting Powder", "Torsemide 10mg"], v5=False)
        a = [x for x in b["alerts"] if {x["name_a"], x["name_b"]} == {"neomycin", "torsemide"}]
        self.assertTrue(a)
        self.assertIn("Ignore for skin", a[0]["form_note"] or "")
        self.assertFalse(a[0]["form_known"])

    # ---- folic acid + low-dose methotrexate
    def test_r5a_folic_acid_with_low_dose_methotrexate_never_alerts(self):
        for mtx in ("Methotrexate 7.5 mg tablet", "Methotrexate 2.5 mg", "Methotrexate 15 mg tablet",
                    "Methotrexate 25 mg weekly", "Methotrexate 10 mg once a week", "Methotrexate 2.5mg tablet"):
            for fa in ("Folic acid 5 mg tablet", "Folvite 5mg"):
                b, v = self.ask([fa, mtx])
                hit = [a for a in b["alerts"] + v["alerts"] + v["conditional"] + v["table_alerts"]
                       if "methotrexate" in (str(a.get("name_a")) + str(a.get("name_b"))).lower()
                       and "fol" in (str(a.get("name_a")) + str(a.get("name_b")) + str(a.get("substance"))).lower()]
                self.assertEqual(hit, [], (fa, mtx))
        b, v = self.ask(["Folic acid 1 mg", "Methotrexate 500 mg injection"])
        a = [x for x in b["alerts"] if "methotrexate" in (x["name_a"] + x["name_b"]).lower()]
        self.assertTrue(a)
        self.assertIn("high-dose/oncology methotrexate only", a[0].get("condition_text") or "")

    # ---- branded multi-ingredient products named alone
    def test_r5b_brand_rows_are_exact_and_one_word_rule_holds_elsewhere(self):
        for t in ("Gasex", "Gasex tablet", "Septilin", "Himalaya Gasex"):
            b, v = self.ask([t])
            ln = v["lines"][0]
            self.assertTrue(ln["ingredients"], t)
            self.assertEqual(ln.get("match"), "exact", t)
        for t in ("Dura", "Gaba", "Cinn", "Candid"):
            b, v = self.ask([t])
            self.assertEqual(v["lines"][0]["ingredients"], [], t)

    # ---- "x" is "times": no homoeopathy path for a medicine the table reads
    def test_r6_number_x_is_never_a_potency_on_a_table_read_medicine(self):
        for t in B4_STRINGS:
            b, v = self.ask([t, "Shelcal 500"])
            ln = v["lines"][0]
            self.assertNotEqual(ln.get("answer"), "A1", t)
            self.assertNotEqual(ln["class"], "homoeopathic", t)
        for t in ("Hypericum 30C", "Belladonna 30C", "Belladonna D30", "Arnica 1M SBL", "Nux Vomica 200CH"):
            b, v = self.ask([t])
            self.assertEqual(v["lines"][0].get("answer"), "A1", t)
        b, v = self.ask(["Levothyroxine 100 x OD", "Calcimax 500 Tablet"])
        self.assertTrue(any("levothyroxine" in (a["name_a"] + a["name_b"]).lower() for a in v["alerts"]))

    # ---- acenocoumarol
    def test_r7_acenocoumarol_is_a_partner_wherever_warfarin_is(self):
        for t in ("St John's wort 300 mg capsule", "Garlic 500 mg capsule"):
            for p in ("Acitrom 2mg", "Acenocoumarol 2 mg tablet"):
                b, v = self.ask([t, p])
                self.assertTrue(self.records(b, v, "acenocoumarol"), (t, p))
        b, v = self.ask(["Fish oil omega 3 1000 mg capsule", "Acitrom 2mg"])
        self.assertFalse(self.records(b, v, "acenocoumarol"))  # ruled limit: no quoted source

    # ---- mineral brand reads
    def test_r8_livogen_is_read_as_iron(self):
        for t in ("Livogen Tablet", "Livogen", "Livogen Captab"):
            b, v = self.ask([t, "Doxy 1 LDR Forte"])
            self.assertTrue(self.records(b, v, "iron", "doxycycline") or
                            any("iron" in json.dumps(m).lower() and "doxycycline" in json.dumps(m).lower()
                                for m in v["merged_with_base"]), t)

    # ---- bare ORS names
    def test_r9_bare_ors_and_liquid_potassium_names_are_non_solid(self):
        for t in ("ORS", "Electral", "Oral rehydration salts", "Potklor Liquid", "Electral Liquid", "ORS liquid"):
            for p in ("Dicyclomine 20 mg", "Amitriptyline 10 mg"):
                b, v = self.ask([t, p], v5=False)
                self.assertFalse([a for a in b["alerts"] if "potassium chloride" in (a["name_a"] + a["name_b"])], (t, p))
        b, v = self.ask(["Potassium Chloride 600mg ER tablet", "Dicyclomine 10mg tablet"], v5=False)
        self.assertTrue([a for a in b["alerts"] if "potassium chloride" in (a["name_a"] + a["name_b"])])
        b, v = self.ask(["Potassium chloride", "Dicyclomine 10mg tablet"], v5=False)
        a = [x for x in b["alerts"] if "potassium chloride" in (x["name_a"] + x["name_b"])]
        self.assertTrue(a)
        self.assertNotIn("powders and sachets are not decided", a[0]["form_note"] or "")

    # ---- local-product cap in the V5 layer
    def test_r10_v5_table_alerts_honour_the_local_product_cap(self):
        b, v = self.ask(["Volitra Aps Sol", "Zerodol P Tab"])
        hit = [a for a in v["table_alerts"] if {a["name_a"], a["name_b"]} == {"aceclofenac", "diclofenac"}]
        self.assertTrue(hit)
        self.assertTrue(all(a["grade"] == "minor" and a.get("cap") for a in hit))
        b, v = self.ask(["Anobliss Cream 1.5%+0.3%", "Cremaffin Plus Syrup"])
        self.assertFalse([a for a in v["table_alerts"] + v["alerts"] if "lidocaine" in (a["name_a"] + a["name_b"]).lower()
                          and a["grade"] != "minor"])
        b, v = self.ask(["Lidocaine 5% cream", "Senna 8.6 mg tablet"])
        self.assertFalse([a for a in v["alerts"] if a.get("substance") == "senna"])


if __name__ == "__main__":
    unittest.main()
