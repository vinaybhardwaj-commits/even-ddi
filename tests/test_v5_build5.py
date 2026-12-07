"""V5.0.1 fix round (items 1-6): one test per item, each written to FAIL on build4 (table v1.1.9z, pack 7eea4871)
and PASS on this build. Needs DDI_TABLE_DIR (the table folder), DDI_V5_PACK and DDI_V5_CONTENT_SHA256; skipped without them."""
import os
import unittest

from engine import core

PACK = os.environ.get("DDI_V5_PACK")
PIN = os.environ.get("DDI_V5_CONTENT_SHA256")
TABLE = os.environ.get("DDI_TABLE_DIR")

# the 17 strings of the open homoeopathy finding (F1) (a remedy-list name, a number, "x", a frequency word)
F1_STRINGS = ['Passiflora 500 x HS', 'Belladonna 30 x TDS', 'Passiflora 500 x HS', 'Passiflora 250 x BD', 'Crataegus 250 x BD', 'Berberis 500 x BD', 'Kalmegh 500 x BD', 'Cinchona 300 x TDS', 'Ruta 250 x BD', 'Sepia 30 x OD', 'Ignatia 30 x HS', 'Passiflora 500x HS', 'Crataegus 250 x BD || Digoxin 0.25 mg', 'Passiflora 500 x HS || Alprazolam 0.5 mg', 'Cinchona 300 x TDS || Digoxin 0.25 mg', 'Kalmegh 500 x BD || Warfarin 5 mg', 'Berberis 500 x BD || Ciclosporin 100 mg']


@unittest.skipUnless(PACK and PIN and TABLE, "needs DDI_TABLE_DIR, DDI_V5_PACK and DDI_V5_CONTENT_SHA256")
class Round(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from api.lib import open_checker
        cls.c = open_checker(TABLE, no_pin=True, v5_path=PACK, v5_expect_content_sha256=PIN)

    @classmethod
    def tearDownClass(cls):
        cls.c.close()

    def ask(self, items):
        st, b = self.c.check_status({"items": [{"text": t} for t in items], "options": {"v5": True}})
        self.assertEqual(st, 200, b)
        return b, b["v5"]

    def alerts(self, b, v, x, y):
        out = []
        for lst in (b["alerts"], v["alerts"], v["table_alerts"]):
            for a in lst:
                n = " ".join(str(a.get(k) or "") for k in ("name_a", "name_b", "substance")).lower()
                if x in n and y in n:
                    out.append(a)
        return out

    # ---- item 1 (C1/F1)
    def test_i1_a_dilution_needs_its_scale_attached_and_no_frequency_or_dose_word(self):
        for s in F1_STRINGS:
            b, v = self.ask([x.strip() for x in s.split("||")])
            self.assertNotEqual(v["lines"][0].get("answer"), "A1", s)
            self.assertNotEqual(v["lines"][0].get("class"), "homoeopathic", s)
        for s in ("Hypericum 30C", "Arnica 1M", "Belladonna 30X", "Sulphur 30 CH Schwabe"):
            b, v = self.ask([s])
            self.assertEqual(v["lines"][0].get("answer"), "A1", s)

    # ---- item 2 (C2/F2)
    def test_i2_word_path_topical_lines_get_the_local_cap(self):
        for first in ("Dynapar QPS (topical) solution", "Dynapar QPS topical solution", "Dynapar QPS solution",
                      "Dynapar QPS Gel"):
            b, v = self.ask([first, "Zerodol SP"])
            hit = self.alerts(b, v, "diclofenac", "aceclofenac")
            self.assertTrue(hit, first)
            self.assertTrue(all(a["grade"] == "minor" and a.get("cap") for a in hit), first)
        b, v = self.ask(["Diclofenac 50 mg tablet", "Zerodol SP"])
        self.assertTrue([a for a in b["alerts"] if a["grade"] in ("major", "moderate")])

    # ---- item 3 (C3)
    def test_i3_methotrexate_with_folic_acid(self):
        low = core.methotrexate_low_dose
        for t in ("Folitrax 7.5", "Folitrax 12.5", "Imutrex 10", "Mexate 7.5", "Tab Folitrax 10 Tab"):
            self.assertTrue(low(t), t)
            b, v = self.ask([t, "Folic acid 5 mg"])
            self.assertFalse(self.alerts(b, v, "folic", "methotrexate") and [a for a in b["alerts"]
                             if "methotrexate" in (a["name_a"] + a["name_b"])], t)
        for t in ("Methotrexate", "Methotrexate 50", "Methotrexate injection", "Methotrexate 15 mg injection",
                  "Methotrexate 7.5 inj"):
            self.assertFalse(low(t), t)
            b, v = self.ask([t, "Folic acid 5 mg"])
            hit = [a for a in b["alerts"] if "methotrexate" in (a["name_a"] + a["name_b"])]
            self.assertTrue(hit, t)
            self.assertIn("high-dose", hit[0].get("condition_text") or "", t)

    # ---- item 4 (F6)
    def test_i4_acenocoumarol_summary_names_acenocoumarol(self):
        b, v = self.ask(["Acitrom 2 mg", "St John's wort capsule"])
        hit = self.alerts(b, v, "acenocoumarol", "john")
        self.assertTrue(hit)
        self.assertTrue(all("acenocoumarol" in a["summary"] and "warfarin" not in a["summary"] for a in hit))
        b, v = self.ask(["Warfarin 5 mg", "Garlic capsule"])
        for a in self.alerts(b, v, "warfarin", "garlic"):
            self.assertIn("warfarin", a["summary"])

    # ---- item 5
    def test_i5_liquid_potassium_chloride_brands(self):
        for kcl in ("Potklor", "Kesol", "Potklor 15 ml"):
            for partner in ("Amitriptyline 10 mg", "Dicyclomine 10 mg"):
                b, v = self.ask([kcl, partner])
                self.assertFalse([a for a in b["alerts"] if "potassium" in (a["name_a"] + a["name_b"])], (kcl, partner))
        b, v = self.ask(["Potklor tablet", "Amitriptyline 10 mg"])
        self.assertTrue([a for a in b["alerts"] if "potassium" in (a["name_a"] + a["name_b"])])

    def test_i5_whole_brand_exact_match_drops_the_inferred_caveat(self):
        for t in ("Septilin", "Liv 52", "Himalaya Septilin Tablet"):
            b, v = self.ask([t])
            ln = v["lines"][0]
            self.assertEqual(ln["match"], "exact", t)
            self.assertNotIn("product match inferred, not exact", ln.get("caveats") or [], t)
        b, v = self.ask(["Liv 52 DS tablets"])
        self.assertIn("product match inferred, not exact", v["lines"][0].get("caveats") or [])

    def test_i5_iron_brands_are_read_with_their_iron(self):
        for t in ("Dexorange Syrup", "Dexorange capsule", "Haem Up", "Livogen Z captab", "Ferium XT", "Ferium XT tablet"):
            b, v = self.ask([t, "Doxycycline 100 mg"])
            names = [i["name"] for i in v["lines"][0].get("ingredients") or []]
            self.assertIn("Iron", names, t)
            self.assertTrue(self.alerts(b, v, "doxycycline", "iron"), t)
            for i in v["lines"][0]["ingredients"]:
                if i["name"] == "Iron":
                    self.assertTrue(i["source"]["quote"] and i["source"]["url"], t)


if __name__ == "__main__":
    unittest.main()
