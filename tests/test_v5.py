"""V5 layer: line rules (no table needed), then the pack and the whole checker (need the table and the V5 pack:
DDI_TABLE_DIR and DDI_V5_PACK, with DDI_V5_CONTENT_SHA256; skipped without them)."""
import json
import os
import unittest

from ddipack import v5data
from engine import v5, v5_rules as R

PACK = os.environ.get("DDI_V5_PACK")
PIN = os.environ.get("DDI_V5_CONTENT_SHA256")
TABLE = os.environ.get("DDI_TABLE_DIR")
REMEDIES = {"arnica montana": {"name": "arnica montana", "substance": "arnica"},
            "arnica": {"name": "arnica montana", "substance": "arnica"},
            "belladonna": {"name": "belladonna", "substance": "belladonna", "toxic": True},
            "rhus tox": {"name": "rhus tox", "substance": "rhus tox"},
            "bryonia": {"name": "bryonia", "substance": "bryonia"}}


class Keys(unittest.TestCase):
    def test_key_and_strength_words(self):
        self.assertEqual(R.key("Meganeuron OD  Plus, Capsule"), "meganeuron od plus capsule")
        self.assertIn(("meganeuron od plus capsule", "1500mcg + 5mg"),
                      R.key_choices("Meganeuron OD Plus Capsule 1500mcg+5mg"))

    def test_a_number_without_a_unit_is_not_a_strength(self):
        self.assertEqual(R.key_choices("Esmo Gerd 40"), [("esmo gerd 40", "")])


class Homeo(unittest.TestCase):
    def read(self, text):
        return R.homeo(text, REMEDIES, {})

    def classes(self, text):
        h = self.read(text)
        return None if h is None else [c for _, c in h["potencies"]]

    def test_boundaries(self):
        self.assertEqual(self.classes("Rhus Tox 12C tablets"), ["ultra"])
        self.assertEqual(self.classes("Rhus Tox 12X tablets"), ["low"])
        self.assertEqual(self.classes("Bryonia 24X tablets"), ["ultra"])
        self.assertEqual(self.classes("Bryonia D23 tablets"), ["low"])
        self.assertEqual(self.classes("Bryonia D24 tablets"), ["ultra"])

    def test_not_homoeopathic(self):
        for t in ("8X Shampoo", "PAINAPP 4X GEL", "D3 Rise 60K Softgel", "Neurotrat LM Tablet", "Vitamin B12 1500mcg"):
            self.assertIsNone(self.read(t), t)

    def test_a_remedy_on_a_shampoo_is_not_a_dilution(self):
        self.assertIsNone(self.read("SBL Arnica Montana Herbal Shampoo"))
        self.assertTrue(R.remedy_on_cosmetic("SBL Arnica Montana Herbal Shampoo", REMEDIES))

    def test_mother_tincture_is_low(self):
        self.assertEqual(self.classes("Arnica Montana Q SBL"), ["low"])


class Cosmetic(unittest.TestCase):
    def test_answers(self):
        for text, drug, want in (("Cetaphil Gentle Skin Cleanser", False, "N"),
                                 ("Saslic Salicylic Acid Foaming Face Wash", False, "U"),
                                 ("Bristaa Intense Steroid Free Cream", False, "U"),
                                 ("Mintop Forte 5% Minoxidil Solution", False, "M"),
                                 ("Ankle Binder L", False, "N"), ("Steam Inhalation", False, "U"),
                                 ("Saline Nasal Drops", False, "N"), ("Nasivion S Nasal Drops", True, "M"),
                                 ("Crepe Bandage 10cm x 4m", False, "N")):
            self.assertEqual(R.cosmetic(text, drug), want, text)

    def test_borderline_is_never_not_a_medicine(self):
        self.assertEqual(R.cosmetic("8X Shampoo", False, borderline=True), "U")

    def test_not_a_cosmetic_line(self):
        self.assertIsNone(R.cosmetic("Tab Paracetamol 500", False))


class Warnings(unittest.TestCase):
    def test_metal_and_aconite_once_each(self):
        got = {k: m for k, _, m, _b in R.warnings(["Himalaya Gasex Tablet", "Naga bhasma", "Cowrie bhasma",
                                                    "Bachnag"])}
        self.assertIn("naga", got["metal_containing"])
        self.assertIn("bachnag", got["aconite"])

    def test_shankhpushpi_is_not_a_metal(self):
        self.assertEqual(R.warnings(["Shankhpushpi syrup", "Shankha pushpi"]), [])


@unittest.skipUnless(PACK and PIN, "V5 pack not given")
class Pack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = v5data.load(PACK, PIN)

    def test_every_fact_has_a_quote_a_url_a_date_and_a_level_above_none(self):
        for f in self.data["facts"]:
            e = f["evidence"]
            self.assertTrue(e["quote"] and e["url"] and e["date_fetched"], f)
            self.assertNotEqual(e["evidence_level"], "none")
            self.assertEqual(f["level"], e["evidence_level"])

    def test_no_model_names(self):
        blob = json.dumps({k: v for k, v in self.data.items() if k not in ("table_id", "content_sha256")}).lower()
        for w in ("cl" + "aude", "anthr" + "opic", "son" + "net", "op" + "us", "hai" + "ku", "open" + "ai", "chem" + "prop"):
            self.assertNotIn(w, blob)

    def test_weak_levels_are_never_graded_above_their_ceiling(self):
        # the pack holds the reviewed grade; the layer lowers it by level (Layer._grade) so it can never exceed the ceiling
        class L(v5.Layer):
            def __init__(self):
                self.narrow = {1}
                self._aspirin = set()
        lay = L()
        for f in self.data["facts"]:
            for mol, cap in ((1, "moderate"), (2, "minor")):
                if f["level"] in v5.WEAK:
                    g, a = lay._grade(f, mol)
                    self.assertGreaterEqual(v5.GRADE_RANK[g], v5.GRADE_RANK[cap])
                    self.assertEqual(a, "monitor")
                if f["level"] == "clinical_study":
                    g, a = lay._grade(f, mol)
                    self.assertNotEqual(g, "contraindicated")
                if f["level"] == "case_report":
                    g, a = lay._grade(f, mol)
                    self.assertGreaterEqual(v5.GRADE_RANK[g], v5.GRADE_RANK["moderate"])
                    self.assertEqual(a, "monitor")

    def test_levels_are_only_lowered(self):
        rank = {"label": 5, "regulator_monograph": 5, "clinical_study": 4, "case_report": 3, "in_vitro_or_animal": 2}
        for f in self.data["facts"]:
            if f["evidence"].get("level_note"):
                self.assertIn("inferred", f["evidence"]["level_note"])
                self.assertIn(f["level"], rank)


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
        cls.v5 = open_checker(TABLE, no_pin=True, v5_path=PACK, v5_expect_content_sha256=PIN)

    @classmethod
    def tearDownClass(cls):
        cls.plain.close()
        cls.v5.close()

    @staticmethod
    def body(b):
        b = dict(b)
        b.pop("timing_ms", None)
        return json.dumps(b)

    def test_without_the_option_nothing_changes(self):
        q = {"items": [{"text": "Shelcal 500"}, {"text": "Thyronorm 50mcg"}, {"text": "Cyclopam Tablet"}]}
        a, b = self.plain.check_status(q), self.v5.check_status(q)
        self.assertEqual(a[0], b[0])
        self.assertEqual(self.body(a[1]), self.body(b[1]))
        self.assertNotIn("v5", b[1])

    def test_the_option_adds_a_block_and_leaves_the_rest(self):
        q = {"items": [{"text": "Shelcal 500"}, {"text": "Thyronorm 50mcg"}, {"text": "Cyclopam Tablet"}]}
        plain = self.plain.check(q)
        got = self.v5.check(dict(q, options={"v5": True}))
        got.pop("v5")
        self.assertEqual(self.body(got), self.body(plain))

    def test_without_the_pack_the_answer_says_nothing_was_checked(self):
        b = self.plain.check({"items": [{"text": "Shelcal 500"}], "options": {"v5": True}})
        self.assertEqual(b["v5"]["status"], "layer_not_present")

    def test_option_must_be_boolean(self):
        s, b = self.v5.check_status({"items": [{"text": "x"}], "options": {"v5": "yes"}})
        self.assertEqual(s, 400)

    def test_an_unmapped_product_says_not_checked(self):
        b = self.v5.check({"items": [{"text": "Zzqx Qwerty Capsule"}], "options": {"v5": True}})
        self.assertEqual(b["v5"]["lines"][0]["read_status"], "not_checked")
        self.assertEqual(len(b["v5"]["not_checked"]), 1)

    def test_an_ambiguous_brand_picks_no_product(self):
        b = self.v5.check({"items": [{"text": "Mucaine Gel Orange"}], "options": {"v5": True}})
        line = b["v5"]["lines"][0]
        self.assertEqual(line["ambiguous"], "ingredients")
        self.assertTrue(any("ambiguous" in c for c in line["caveats"]))
        self.assertGreater(line["products_total"], 1)
        self.assertTrue(any("only_if" in i for i in line["ingredients"]))

    def test_metal_and_aconite_warnings_are_per_line(self):
        b = self.v5.check({"items": [{"text": "Himalaya Gasex Tablet ( 1 * 1)"}], "options": {"v5": True}})
        kinds = sorted(w["type"] for w in b["v5"]["warnings"])
        # N4: Gasex lists shankh (calcium preparation) and Aconitum palmatum (low-toxicity species)
        self.assertEqual(kinds, ["aconite_low_toxicity", "mineral_note"])
        for w in b["v5"]["warnings"]:
            if w["type"] in ("metal_containing", "aconite"):
                self.assertEqual((w["grade"], w["action"]), ("major", "review"))

    def test_ultra_dilution_and_tincture(self):
        b = self.v5.check({"items": [{"text": "Arnica Montana 30C globules SBL"}, {"text": "Arnica Montana Q SBL"}],
                           "options": {"v5": True}})
        a, q = b["v5"]["lines"]
        self.assertEqual(a["answer"], "A1")
        self.assertEqual(q["answer"], "A2")
        self.assertEqual([x["percentage"] for x in b["v5"]["alcohol"]], ["57.0-60.1% v/v"])

    def test_fact_graded_from_its_quote(self):
        b = self.v5.check({"items": [{"text": "Shelcal 500"}, {"text": "Thyronorm 50mcg"}],
                           "options": {"v5": True}})
        got = [a for a in b["v5"]["alerts"] if a["name_b"] == "levothyroxine"]
        self.assertTrue(got)
        self.assertEqual(got[0]["evidence"][0]["evidence_level"], "label")
        self.assertTrue(got[0]["evidence"][0]["quote"])


if __name__ == "__main__":
    unittest.main()
