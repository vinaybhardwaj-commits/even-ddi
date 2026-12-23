"""7.0.5 fix 26: a line that names a medicine and then a dose form word the checker did not know ("fentanyl patch", "Enoxaparin 40mg PFS",
"Budesonide respules") is read on its stem, with the form the engine understands, so its interactions are found."""
import os
import unittest
from pathlib import Path

from api import pulse702 as p

PACK = "/home/eta/ddi702-packs/ddi-table-v1.1.9z2-743085b9.ddipack"


class StemParts(unittest.TestCase):
    """No table needed: what the second try takes off and which form it gives."""

    def parts(self, t):
        c = p.stem_candidates(t)
        return (c[0][0], c[0][2]) if c else None

    def test_patch_words(self):
        for w in ("patch", "patches", "plaster", "transdermal", "transdermal patch", "transdermal system", "TTS", "therapeutic system"):
            with self.subTest(w=w):
                self.assertEqual(p.stem_parts("fentanyl 25 mcg " + w)["form"], "patch")

    def test_other_forms(self):
        for w, f in (("suppository", "suppository"), ("supp", "suppository"), ("respules", "inhaler"), ("nebulisation", "inhaler"),
                     ("rotacaps", "inhaler"), ("DPI", "inhaler"), ("PFS", "injection"), ("prefilled pen", "injection"), ("pre-filled syringe", "injection"),
                     ("cartridge", "injection"), ("flexpen", "injection"), ("implant", "injection"), ("depot", "injection"), ("S/L", "sublingual"),
                     ("N/S", "nasal spray")):
            with self.subTest(w=w):
                self.assertEqual(p.stem_parts("Medname 5 mg " + w)["form"], f)

    def test_no_value_is_right_the_word_is_kept_in_dropped(self):
        for w in ("gum", "chewing gum", "film", "oral film", "enema", "pessary"):
            with self.subTest(w=w):
                q = p.stem_parts("Medname 5 mg " + w)
                self.assertIsNone(q["form"])
                self.assertEqual(q["dropped"], [w])

    def test_tds_is_not_a_form_it_is_three_times_a_day(self):
        q = p.stem_parts("Medname 5 mg TDS")
        self.assertIsNone(q["form"])
        self.assertEqual(q["brand"], ["Medname", "5", "mg"])

    def test_instruction_words(self):
        for t in ("Medname 5 MG HS FOR 5 DAYS", "Medname 5 mg BD x 5 days", "Medname 5 mg SOS", "Medname 5 mg once a day", "Medname 5 mg at night",
                  "Medname 5 mg after food", "Medname 5 mg 1-0-1", "Medname 5 mg stat", "Medname 5 mg PRN", "Medname 5 mg QID", "Medname 5 mg OD"):
            with self.subTest(t=t):
                self.assertEqual([w.lower() for w in p.stem_parts(t)["brand"]], ["medname", "5", "mg"])

    def test_a_bare_form_word_is_never_a_medicine(self):
        for t in ("patch", "PFS", "transdermal patch", "respules", "HS", "for 5 days"):
            with self.subTest(t=t):
                self.assertEqual(p.stem_candidates(t), [])

    def test_a_brand_word_od_stays(self):
        self.assertEqual(p.stem_parts("Glycomet OD")["brand"], ["Glycomet", "OD"])


@unittest.skipUnless(Path(PACK).exists() and os.environ.get("DDI_TABLE_DIR"), "needs the real pack and table")
class Reads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from api.lib import open_checker
        cls.c = open_checker(PACK)

    def run_pair(self, a, b, **kw):
        items = [dict(line_id="L0", status="planned", text=a, **kw), dict(line_id="L1", status="planned", text=b)]
        st, body = self.c.check_status({"items": items, "options": {"v4": True, "v5": True, "v6": True}})
        return body["resolved"][0], sorted(x["grade"] for x in body["alerts"])

    def must(self, a, b, mol, grade):
        r, g = self.run_pair(a, b)
        self.assertEqual(r["status"], "resolved", (a, r))
        self.assertIn(mol, [i["name"] for i in r["ingredients"]], a)
        self.assertEqual(g, [grade], (a, b))

    def test_the_table_rows(self):
        for a, b, mol, g in (("fentanyl patch", "diazepam", "fentanyl", "major"), ("BUPRENORPHINE patch", "diazepam", "buprenorphine", "major"),
                             ("nitroglycerin patch", "sildenafil", "nitroglycerin", "contraindicated"),
                             ("Enoxaparin 40mg PFS", "aspirin 75", "enoxaparin", "major"), ("Budesonide respules", "ritonavir 100", "budesonide", "major"),
                             ("Diclofenac suppository", "warfarin 5mg", "diclofenac", "major")):
            with self.subTest(a=a):
                self.must(a, b, mol, g)

    def test_strength_in_every_usual_place(self):
        for a, b, mol, g in (("Fentanyl 25 mcg/hr patch", "diazepam", "fentanyl", "major"), ("Fentanyl patch 25 mcg/hr", "diazepam", "fentanyl", "major"),
                             ("Buprenorphine 5mcg patch", "diazepam", "buprenorphine", "major"), ("Buprenorphine patch 5 mcg/hr", "diazepam", "buprenorphine", "major"),
                             ("Inj Enoxaparin 40mg PFS", "aspirin 75", "enoxaparin", "major"), ("Enoxaparin PFS 40 mg", "aspirin 75", "enoxaparin", "major"),
                             ("nitroglycerin 5 mg transdermal patch", "sildenafil", "nitroglycerin", "contraindicated"),
                             ("nitroglycerin transdermal patch 5 mg", "sildenafil", "nitroglycerin", "contraindicated"),
                             ("fentanyl TTS", "diazepam", "fentanyl", "major"), ("fentanyl transdermal system", "diazepam", "fentanyl", "major"),
                             ("fentanyl plaster", "diazepam", "fentanyl", "major")):
            with self.subTest(a=a):
                self.must(a, b, mol, g)

    def test_other_medicines_and_forms_read(self):
        for a, mol in (("rivastigmine patch", "rivastigmine"), ("estradiol patch", "estradiol"), ("nicotine patch", "nicotine"), ("scopolamine patch", "scopolamine"),
                       ("insulin glargine cartridge", "insulin glargine"), ("insulin glargine pen", "insulin glargine"), ("insulin glargine prefilled pen", "insulin glargine"),
                       ("salbutamol respules", "albuterol"), ("ipratropium respules", "ipratropium"), ("paracetamol suppository", "acetaminophen"),
                       ("bisacodyl suppository", "bisacodyl"), ("diazepam suppository", "diazepam"), ("Basugine Cart", "insulin glargine"),
                       ("Buvalor 5 patch", "buprenorphine"), ("Dulcolax suppository 5 mg", "bisacodyl"), ("Azeflo N/s", "fluticasone")):
            with self.subTest(a=a):
                r, _g = self.run_pair(a, "aspirin")
                self.assertEqual(r["status"], "resolved", a)
                self.assertIn(mol, [i["name"] for i in r["ingredients"]], a)

    def test_the_hs_for_5_days_lines(self):
        for a, mol in (("TAB CALMPOSE 5 MG HS FOR 5 DAYS", "diazepam"), ("Tab Alprax 0.25 HS for 5 days", "alprazolam")):
            with self.subTest(a=a):
                r, g = self.run_pair(a, "tramadol")
                self.assertIn(mol, [i["name"] for i in r["ingredients"]])
                self.assertEqual(g, ["major"])

    def test_a_brand_no_source_knows_stays_unread(self):
        r, g = self.run_pair("Butrans patch", "diazepam")          # no source lists Butrans
        self.assertEqual((r["status"], g), ("unresolved", []))

    def test_a_cosmetic_refill_is_not_a_medicine(self):
        r, _g = self.run_pair("Fiama Hand Wash Happy Refill", "aspirin")      # "refill" was dropped from the word list: it read a hand wash as an injection
        self.assertNotEqual(r["status"], "resolved")

    def test_policy_is_the_form_field_policy(self):
        for m in ("diclofenac", "ketoprofen", "lidocaine", "capsaicin", "methyl salicylate"):
            for partner in ("warfarin 5mg", "aspirin 75", "tramadol"):
                with self.subTest(m=m, partner=partner):
                    _r, a = self.run_pair(m + " patch", partner)
                    _r, b = self.run_pair(m, partner, form="patch")
                    self.assertEqual(a, b)

    def test_a_newly_read_line_gives_no_fewer_alerts_than_the_bare_name(self):
        for m in ("fentanyl", "buprenorphine", "rivastigmine", "nitroglycerin", "estradiol", "nicotine", "scopolamine"):
            for partner in ("diazepam", "sildenafil", "warfarin 5mg", "aspirin 75", "tramadol"):
                with self.subTest(m=m, partner=partner):
                    _r, a = self.run_pair(m + " patch", partner)
                    _r, z = self.run_pair(m, partner)
                    self.assertGreaterEqual(len(a), len(z))


if __name__ == "__main__":
    unittest.main()
