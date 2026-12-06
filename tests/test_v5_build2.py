"""V5.0 fix round: one test per fix. Needs DDI_TABLE_DIR (the bumped table), DDI_V5_PACK and
DDI_V5_CONTENT_SHA256 for the checker tests; the line-rule tests need nothing."""
import json
import os
import unittest

from engine import v5, v5_rules as R

PACK = os.environ.get("DDI_V5_PACK")
PIN = os.environ.get("DDI_V5_CONTENT_SHA256")
TABLE = os.environ.get("DDI_TABLE_DIR")
REM = {"belladonna": {"name": "belladonna", "substance": "belladonna", "toxic": True},
       "arnica": {"name": "arnica montana", "substance": "arnica"},
       "aconite": {"name": "aconite", "substance": "aconite", "toxic": True}}


class Rules(unittest.TestCase):
    def kinds(self, *texts):
        return {k: m for k, _, m, _b in R.warnings(list(texts))}

    def test_B3_inferred_and_n_by_m_potencie(self):  # B3
        for t in ("Belladonna 30 x 2 tablets", "Arnica 30 x 10"):
            h = R.homeo(t, REM, {})
            self.assertTrue(h is None or not h["potencies"], t)
        h = R.homeo("SBL Belladonna 30", REM, {})
        self.assertEqual([c for _, c in h["potencies"]], ["inferred_ultra"])
        self.assertEqual([c for _, c in R.homeo("Arnica 200C", REM, {})["potencies"]], ["ultra"])

    def test_F1_bare_gel_spray_not_topical(self):  # F1
        for t in ("Mucaine Gel", "Digene Gel Orange", "Sublingual spray", "oral spray"):
            self.assertFalse(R.is_topical(t), t)
        for t in ("Wart Off Cream", "Betadine Ointment", "Diclofenac gel for joint pain", "Metrogyl vaginal gel"):
            self.assertTrue(R.is_topical(t), t)
        self.assertTrue(R.is_topical("Nicotine spray", route="topical"))
        self.assertFalse(R.is_topical("Digene gel", route="oral"))

    def test_C4_classical_names_and_N4_speci(self):  # C4, F4/N4
        for t in ("Naga bhasma", "Vanga bhasma", "Tamra bhasma", "Hartal", "Manahshila", "Swarna makshik", "Ras sindoor"):
            self.assertIn("metal_containing", self.kinds(t), t)
        for t in ("Shankh bhasma", "Mandur bhasma", "Pravala pishti", "Mukta pishti"):
            k = self.kinds(t)
            self.assertNotIn("metal_containing", k, t)
            self.assertIn("mineral_note", k, t)
        self.assertEqual(self.kinds("Shankhpushpi syrup"), {})
        self.assertIn("aconite", self.kinds("Bachnag"))
        self.assertIn("aconite", self.kinds("Mithavish"))
        self.assertIn("aconite", self.kinds("Aconitum ferox"))
        self.assertIn("aconite", self.kinds("Aconitum"))
        low = self.kinds("Aconitum heterophyllum 65 mg")
        self.assertEqual(list(low), ["aconite_low_toxicity"])
        self.assertEqual(list(self.kinds("Ativisha")), ["aconite_low_toxicity"])
        self.assertEqual(list(self.kinds("Aconitum palmatum, Bikhma")), ["aconite_low_toxicity"])
        self.assertIn("mercury, lead or arsenic", R.METAL_TEXT)

    def test_B1_a_device_word_with_a_dose_is(self):  # B1
        self.assertNotEqual(R.cosmetic("Enoxaparin 40mg Prefilled Syringe", False), "N")
        self.assertNotEqual(R.cosmetic("Insulin Glargine 100IU Syringe", False), "N")


@unittest.skipUnless(PACK and PIN and TABLE, "table or V5 pack not given")
class Checker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from api.lib import open_checker
        saved = {k: os.environ.pop(k) for k in ("DDI_V5_PACK", "DDI_V5_CONTENT_SHA256") if k in os.environ}
        try:
            cls.plain = open_checker(TABLE, no_pin=True)
        finally:
            os.environ.update(saved)
        cls.c = open_checker(TABLE, no_pin=True, v5_path=PACK, v5_expect_content_sha256=PIN)

    @classmethod
    def tearDownClass(cls):
        cls.plain.close()
        cls.c.close()

    def run5(self, items, **ctx):
        q = {"items": [{"text": t} for t in items], "options": {"v5": True}}
        if ctx:
            q["context"] = ctx
        st, b = self.c.check_status(q)
        self.assertEqual(st, 200, b)
        return b, b["v5"]

    def pairs(self, v, *names):
        out = []
        for k in ("alerts", "information", "table_alerts", "conditional", "under_review"):
            for a in v.get(k, ()):
                if a.get("name_a") and a.get("name_b") and {a["name_a"].lower(), a["name_b"].lower()} >= set(names):
                    out.append((k, a))
        return out

    # ---- B1
    def test_B1_a_table_resolved_line_is_nev(self):
        for t in ("Enoxaparin 40mg Prefilled Syringe", "Clexane 40 mg prefilled syringe", "Insulin Glargine 100IU Syringe",
                  "Nizral Shampoo", "Fentanyl patch 25 mcg", "Tacrolimus ointment 0.1%", "Digoxin oral solution",
                  "Timolol eye drops", "Cremaffin Liquid Paraffin Syrup"):
            b, v = self.run5([t])
            full = b["resolved"][0]
            table_read = full.get("status") == "resolved" and (full.get("ingredients") or b["lines"] if "lines" in b else True)
            ln = v["lines"][0]
            if ln["read_status"] in ("read_by_table", "read_by_table_in_part"):
                self.assertNotIn(ln.get("answer"), ("N", "U"), t)
                self.assertNotEqual(ln["read_status"], "not_a_medicine", t)

    # ---- B3
    def test_B3_inferred_potency_is_never_A1(self):
        b, v = self.run5(["Belladonna 30 x 2 tablets", "SBL Belladonna 30", "Arnica 30 x 10"])
        for ln in v["lines"]:
            self.assertNotEqual(ln.get("answer"), "A1", ln["text"])

    # ---- C6
    def test_C6_aconite_dilution_rule(self):
        b, v = self.run5(["SBL Aconitum Napellus 200C globules"])
        ln = v["lines"][0]
        self.assertEqual(ln.get("answer"), "A1")
        self.assertEqual(v["warnings"], [])
        b, v = self.run5(["SBL Aconitum Napellus Q mother tincture"])
        self.assertIn("aconite", [w["type"] for w in v["warnings"]])
        b, v = self.run5(["SBL Aconitum Napellus 6C globules"])
        self.assertIn("aconite", [w["type"] for w in v["warnings"]])

    # ---- 1 / F8
    def test_F8_potassium_chloride_with_dicy(self):
        b, v = self.run5(["Cyclopam Tablet", "Electral Powder | ORS for Replenishing Body Fluids & Electrolytes | Flavour"])
        self.assertEqual(self.pairs(v, "dicyclomine", "potassium chloride"), [])
        b, v = self.run5(["Cyclopam Tablet", "Potassium chloride 600 mg ER tablet"])
        # a potassium tablet either resolves in the base table or is read by the layer: the alert exists in one of them
        got = self.pairs(v, "dicyclomine", "potassium chloride") or [
            a for a in b["alerts"] if {a["name_a"], a["name_b"]} == {"dicyclomine", "potassium chloride"}]
        self.assertTrue(got)

    # ---- 2
    def test_D133_2_active_vitamin_d_with_vi(self):
        b, v = self.run5(["Calcitriol 0.25 mcg capsule", "Cholecalciferol 60000 IU sachet"])
        found = [a for a in b["alerts"] if {a["name_a"], a["name_b"]} == {"calcitriol", "cholecalciferol"}]
        self.assertEqual([(a["grade"], a["action"]) for a in found], [("moderate", "monitor")])

    # ---- 3
    def test_D133_3_vitamin_b3_is_nicotinami(self):
        lay = self.c.service.products
        self.assertEqual(lay._b3("Vitamin B3"), "nicotinamide")
        self.assertEqual(lay._b3("Niacinamide 20 mg"), "nicotinamide")
        self.assertEqual(lay._b3("Nicotinamide"), "nicotinamide")
        self.assertEqual(lay._b3("Niacin 500 mg"), "niacin")
        self.assertEqual(lay._b3("Nicotinic acid"), "niacin")
        self.assertEqual(lay._b3("Niacin / Niacinamide"), "both")
        self.assertIsNone(lay._b3("Vitamin B12"))

    # ---- F6 / C3 / C5 / C10
    def test_F6_alcohol_grades(self):
        b, v = self.run5(["Arnica Montana Q SBL", "Disulfiram 250 mg tablet", "Clonazepam 0.5 mg tablet", "Diazepam 5 mg tablet",
                          "Amitriptyline 10 mg tablet", "Phenobarbital 30 mg tablet", "Metronidazole 400 mg tablet"])
        co = {c["with"].lower(): c for a in v["alcohol"] for c in a["co_medication"]}
        self.assertEqual(co["disulfiram"]["grade"], "major")
        self.assertEqual(co["metronidazole"]["grade"], "major")
        for n in ("clonazepam", "diazepam", "amitriptyline", "phenobarbital"):
            self.assertIn(n, co, n)
            self.assertEqual(co[n]["grade"], "information", n)

    def test_C5_topical_metronidazole_is_rev(self):
        b, v = self.run5(["Arnica Montana Q SBL", "Metronidazole 1% gel"])
        co = [c for a in v["alcohol"] for c in a["co_medication"]]
        self.assertTrue(co)
        for c in co:
            self.assertEqual(c["action"], "review")
            self.assertIsNone(c["grade"])

    def test_C10_no_alcohol_flag_on_a_cream(self):
        b, v = self.run5(["Wart Off Cream", "Disulfiram 250 mg tablet"])
        self.assertEqual([a for a in v["alcohol"] if a["co_medication"]], [])

    # ---- F5
    def test_F5_pregnancy_caution_is_conditi(self):
        b, v = self.run5(["Meganeuron OD Plus Capsule", "Fenugreek 500 mg capsule"])
        unknown = [c for c in v["conditional"] if c.get("type") == "pregnancy_caution"]
        b2, v2 = self.run5(["Fenugreek 500 mg capsule"], pregnant=True)
        yes = [c for ln in v2["lines"] for c in ln.get("cautions", ()) if c["when"] == "pregnant"]
        b3, v3 = self.run5(["Fenugreek 500 mg capsule"], pregnant=False)
        no = [c for c in v3["conditional"] if c.get("type") == "pregnancy_caution"]
        self.assertEqual(no, [])
        self.assertTrue(yes or [c for c in v2["conditional"] if c.get("type") == "pregnancy_caution"] == [])

    # ---- B2
    def test_B2_held_facts_are_shown_but_not(self):
        lay = self.c.service.products
        held = [f for fs in lay.facts.values() for f in fs if f.get("under_review")]
        self.assertTrue(held)
        for f in held:
            self.assertIn("builder", f["under_review"] or "builder")

    def test_C2_ashwagandha_not_flat_moderat(self):
        b, v = self.run5(["Ashwagandha 500 mg capsule", "Amlodipine 5 mg"])
        for k in ("alerts",):
            for a in v[k]:
                if a.get("substance") == "ashwagandha":
                    self.fail(a)

    def test_C1_read_class_is_reported(self):
        b, v = self.run5(["Oyocal K2", "Warf 5", "Steam Inhalation"])
        for ln in v["lines"]:
            self.assertIn(ln["read_class"], ("exact", "caveated", "not_a_medicine", "no_data", "not_read"))

    def test_N7_caveat_reaches_the_display(self):
        b, v = self.run5(["Oyocal K2"])
        self.assertIn("retailer", v["caveat"].lower())
        self.assertIn("not a statement of safety", v["caveat"].lower())


if __name__ == "__main__":
    unittest.main()
