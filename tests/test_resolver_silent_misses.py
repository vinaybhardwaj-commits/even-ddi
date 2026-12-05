"""The 15 silent-miss inputs (24 input x molecule cases, 112 runs in the review sweep) are permanent tests.
Each asserts the line either ALERTs against its partner or is could-not-check (unresolved, or unchecked_parts): never silent."""
import csv
import unittest
from pathlib import Path

import resolver
from tests.resolver_testlib import discover_table

TABLE = discover_table()
try:
    import engine
except Exception:
    engine = None
TSV = Path(__file__).parent / "fixtures" / "silent_misses_v104.tsv"


# Rows of the list that are not interactions.  Niacinamide with nicorandil "contraindicated" rests only on the
# hypersensitivity line of the nicorandil product information (section 4.3: hypersensitivity to nicorandil,
# nicotinamide or nicotinic acid; label:3d02232db1d837d9).  That is a cross-allergy, and an earlier regrade of false
# contraindications removed the pair on purpose.  No alert is expected; the line must still read niacinamide.
ALLERGY_NOT_INTERACTION = frozenset({("renerve plus", "niacinamide", "nicorandil")})


def _rows():
    with open(TSV, encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter="\t"))


@unittest.skipIf(TABLE is None, "no real table")
@unittest.skipIf(not TSV.exists(), "the silent-miss list holds formulary item codes and is not part of this repository")
class SilentMisses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)
        cls.E = engine.load(TABLE) if engine else None
        cls.by = {}
        for i, n in cls.R.names.items():
            cls.by.setdefault(n.lower(), []).append(i)

    def not_silent(self, text, missed, partner, code=None):
        """-> 'ALERT' | 'CNC' (fails when silent).  Both line orders, with the engine when present."""
        res = self.R.resolve(text, code=code)
        row = next((k for k in ALLERGY_NOT_INTERACTION if k[1:] == (missed.lower(), partner.lower())
                    and text.lower() in (k[0], "")), None)
        if row:
            self.assertTrue(res["status"] != "resolved" or missed.lower() in
                            {i["name"].lower() for i in res["ingredients"]}, (text, missed, res))
            return "ALLERGY"
        cnc = res["status"] != "resolved" or bool(res.get("unchecked_parts"))
        mm, pm = self.by.get(missed.lower()), self.by.get(partner.lower())
        if mm is None or pm is None or self.E is None:     # molecule not in this table / no engine: the set itself must hold it
            ok = cnc or any(i["mol_id"] in (mm or []) for i in res["ingredients"])
            self.assertTrue(ok, (text, missed, res))
            return "CNC" if cnc else "ALERT"
        ing = [{"mol_id": i["mol_id"], "name": i["name"]} for i in res["ingredients"]]
        state = None
        for order in (0, 1):
            a = {"line_id": "I", "ingredients": ing, "form": res["form"], "route": res["route"], "form_source": res["form_source"]}
            b = {"line_id": "P", "ingredients": [{"mol_id": pm[0], "name": partner}], "form": None, "route": None, "form_source": "none"}
            chk = self.E.check([a, b] if order == 0 else [b, a])
            hit = any({x["mol_a"], x["mol_b"]} & set(mm) and {x["mol_a"], x["mol_b"]} & set(pm) for x in chk["alerts"])
            self.assertTrue(hit or cnc, "SILENT: %r %r x %r order %d -> %r" % (text, missed, partner, order, res))
            state = "ALERT" if hit else "CNC"
        return state

    def case(self, text, code=None):
        got = 0
        for r in _rows():
            if r["input"].lower() == text.lower():
                self.not_silent(r["input"], r["missed_molecule"], r["partner"])
                if code or r["item_code"]:
                    self.not_silent("", r["missed_molecule"], r["partner"], code=r["item_code"])
                got += 1
        self.assertTrue(got, text)

    def test_calcium_vitamin_d3_keeps_calcium(self): self.case("Calcium+Vitamin D3")
    def test_cholecalciferol_magnesium_keeps_magnesium(self): self.case("Cholecalciferol+Magnesium")
    def test_magnesium_potassium_citrate_pyridoxine_keeps_all_three(self): self.case("Magnesium Citrate+Potassium Citrate+Pyridoxine")
    def test_calcium_gluconate_lactobionate_keeps_calcium_gluconate(self): self.case("Calcium Gluconate+Calcium Lactobionate")
    def test_vitamin_b_complex_with_niacinamide_reports_unused_parts(self): self.case("Vitaminb1+Vitaminb6+Vitaminb12+Niacinamide")
    def test_vitamin_d3_b12_calcium_reports_unused_parts(self): self.case("Vitamind3+Vitaminb12+Calcium")
    def test_duolin_inhaler_keeps_brand_ipratropium_levalbuterol(self): self.case("Duolin Inhaler")
    def test_lidonair_spray_keeps_prilocaine(self): self.case("Lidonair Spray")
    def test_gemcal_nasal_spray_keeps_salmon_calcitonin(self): self.case("Gemcal Nasal Spray")
    def test_renerve_plus_checks_item_and_brand_sets(self): self.case("RENERVE PLUS")
    def test_carni_q_checks_item_and_brand_sets(self): self.case("CARNI Q")
    def test_rejunex_plus_cap_checks_item_and_brand_sets(self): self.case("REJUNEX PLUS CAP")
    def test_sucral_ano_cream_checks_sucralfate(self): self.case("SUCRAL ANO 20 GM CREAM")
    def test_ringer_lactate_infusion_not_hidden_by_label(self): self.case("Ringer Lactate Infusion")
    def test_ringer_lactate_infusion_caps_not_hidden_by_label(self): self.case("RINGER LACTATE INFUSION")

    def test_probes_from_review_keep_every_component(self):
        for t, want in (("Calcium+Zinc", {"calcium", "zinc"}), ("Magnesium+Cholecalciferol", {"magnesium", "cholecalciferol"}),
                        ("Vitamin D3+Calcium", {"calcium", "cholecalciferol"}), ("Calcium + Vitamin D3", {"calcium", "cholecalciferol"})):
            got = {i["name"] for i in self.R.resolve(t)["ingredients"]}
            self.assertEqual(got, want, t)

    def test_item_vs_brand_disagreement_is_flagged_union(self):
        o = self.R.resolve("Duolin Inhaler")
        self.assertTrue(o.get("sources_disagree"))
        self.assertTrue({"albuterol", "ipratropium", "levalbuterol"} <= {i["name"] for i in o["ingredients"]})

    def test_ingredient_words_are_not_salt_words(self):
        sw = self.R._salt_words()
        for w in ("calcium", "magnesium", "potassium"):
            self.assertNotIn(w, sw)
        self.assertIn("hydrochloride", sw)

    def test_all_112_sweep_runs_are_not_silent(self):
        n = 0
        for r in _rows():
            self.not_silent(r["input"], r["missed_molecule"], r["partner"])
            n += 1
        self.assertEqual(n, 24)


if __name__ == "__main__":
    unittest.main()
