"""A stripped short key never silently becomes another molecule / product.
Every A/B/C case of an independent review sweep x its partner, both line orders, with the engine:
ALERT at the row's grade or could-not-check, never silent, never a lower grade.  Lines whose whole text IS a plain molecule
alias or a formulary text are the documented residual (the text means that molecule) and are checked separately."""
import csv
import unittest
from pathlib import Path

import resolver
from resolver import normalise as N
from tests.resolver_testlib import confirmed_fix, discover_table, listed_sets, shared_only

TABLE = discover_table()
try:
    import engine
except Exception:
    engine = None
TSV = Path(__file__).parent / "fixtures" / "stripped_variants_v104.tsv"
RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}


def _rows():
    with open(TSV, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


@unittest.skipIf(TABLE is None or engine is None, "no real table / engine")
class StrippedVariants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)
        cls.E = engine.load(TABLE)
        cls.v104 = "1.0.4" in str(TABLE)

    def line(self, lid, res):
        return {"line_id": lid, "ingredients": [{"mol_id": i["mol_id"], "name": i["name"]} for i in res["ingredients"]],
                "form": res["form"], "route": res["route"], "form_source": res["form_source"]}

    def cnc(self, res):
        return res["status"] != "resolved" or bool(res.get("unchecked_parts"))

    def verdict(self, text, code, partner_text, grade):
        a = self.R.resolve(text, code=code or None)
        p = self.R.resolve(partner_text)
        if self.cnc(a) or self.cnc(p):
            return "CNC"
        got = []
        for order in (0, 1):
            la, lb = self.line("X", a), self.line("P", p)
            chk = self.E.check([la, lb] if order == 0 else [lb, la])
            al = [x for x in chk["alerts"] if {x["line_a"], x["line_b"]} == {"X", "P"}]
            got.append(min([RANK[x["grade"]] for x in al] or [9]))
        worst = max(got)
        if worst == 9:
            return "SILENT"
        return "GRADE_LOWER" if worst > RANK[grade] else "ALERT"

    def whole_text_plain(self, text, code):
        k = N.light(N.fold(text))
        return (bool(self.R.alias.get(k)) and k in self.R._inn) or k in self.R.item_text   # INN name / formulary text stay

    @unittest.skipUnless(True, "")
    def test_every_abc_case_is_alert_or_could_not_check(self):
        if not self.v104:
            self.skipTest("fixture rows are from table v1.0.4")
        bad, n, resid = [], 0, 0
        for r in _rows():
            if self.whole_text_plain(r["text"], r["code"]):
                resid += 1
                continue
            n += 1
            v = self.verdict(r["text"], r["code"], r["partner_text"], r["row_grade"])
            if v in ("SILENT", "GRADE_LOWER"):
                bad.append((r["cat"], r["text"], r["partner_text"], v))
        self.assertGreater(n, 600)
        self.assertEqual(bad, [], bad[:10])

    def test_named_short_keys(self):
        """The examples of that review: each is could-not-check (ambiguous), never the alias alone."""
        for t in ("Tab Rpm 5mg", "Tab AZT 500", "Inj Dex 4mg", "Tab Lispro 5mg", "Tab Dic 100mg", "Inj Dic 75mg",
                  "NAC SR 100", "Tab Rbz 20mg", "Tab Cbd 250mg", "Tab Pio 15mg", "Tab Pyrigesic MR", "Dristan"):
            x = self.R.resolve(t)
            self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "ambiguous"), t)
            self.assertTrue(x.get("candidates"), t)

    def test_142_short_abbreviation_never_alone(self):
        """<= 4-letter abbreviations with a form / strength, or bare with a brand stem of other
        ingredients, are could-not-check with candidates; the molecule's own INN name is not an abbreviation."""
        for t in ("Tab AZT 500", "Tab Dac 50mg", "NAC", "Dac", "Tris", "Taf", "Pdx", "Tab Tris"):
            x = self.R.resolve(t)
            self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "ambiguous"), t)
            self.assertTrue(x.get("candidates"), t)
        for t, want in (("Tab Zinc 50mg", "zinc"), ("Procaine", "procaine"), ("Doxepin", "doxepin")):
            x, a = self.R.resolve(t), self.R.alias.get(want)
            # bare Procaine is read as penicillin G: the table's `procaine,580,line_ruling_dosed` ruling, applied by
            # resolver/core.py `mols, tier = ruled[1], "confirmed_fix"`
            if want == "procaine" and want in self.R._ruled:
                self.assertEqual({i["name"].lower() for i in x["ingredients"]}, {"penicillin g"}, t)
                continue
            if a and a[0] is None:       # the table itself marks this INN ambiguous: could-not-check, the molecule listed
                self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "ambiguous"), t)
                self.assertIn([want], [[n.lower() for n in c] for c in listed_sets(x)], t)
            else:
                self.assertIn(want, {i["name"].lower() for i in x["ingredients"]}, t)

    def test_d3_reverted_exact_gsrs_alias_wins(self):
        """ADDENDUM 2: 'zinc paste' / 'cellulose gel' are exact aliases of zinc oxide / microcrystalline cellulose."""
        for t, want in (("zinc paste", "zinc oxide"), ("cellulose gel", "microcrystalline cellulose")):
            x = self.R.resolve(t)
            self.assertEqual({i["name"].lower() for i in x["ingredients"]}, {want}, t)
        self.assertEqual(self.R.resolve("sodium sulfate cream")["ingredients"][0]["name"].lower(), "sodium sulfate")   # D1 kept

    def test_h1_glued_strength_keeps_the_salt_word(self):
        for t, want in (("Tab Sodium Bicarbonate500mg BD", {"sodium bicarbonate"}), ("Tab. Zinc Sulphate250mg 1-0-1", {"zinc sulfate"}),
                        ("TAB MAGNESIUM OXIDE500MG TDS", {"magnesium oxide"}), ("tab calcium acetate500mg sos", {"calcium acetate"}),
                        ("TAB SODIUM CHLORIDE20 OD", {"sodium chloride"}), ("vitaminb12 250mcg", None)):
            x = self.R.resolve(t)
            if want is not None:
                self.assertEqual({i["name"].lower() for i in x["ingredients"]}, want, t)

    def test_h3_h4_typo_never_drops_or_becomes_another_drug(self):
        for t in ("TAB VITAMIND3 VITAMIPNB12 CALCIUM 250 MG HS", "SYP VITAMIND3 NITAMINB1O CALCIUM 650 BD",
                  "TAB. LIDOACINEU2 ADRENALINE 0 005MG 10MG BD", "tab tsartan 1g bd"):
            x = self.R.resolve(t)
            self.assertTrue(self.cnc(x), (t, x))

    def test_unit_letter_is_part_of_the_brand_name(self):
        """C: 'G' in Copris-G is a variant word, not grams; '5 g' / '20 GM' still are strengths."""
        q = self.R._vtoks(["copris", "g"])
        self.assertEqual(q, ("copris", "g"))
        self.assertEqual(self.R._vtoks(["cream", "5", "g"]), ())
        self.assertEqual(self.R._vtoks(["sucral", "ano", "20", "gm", "cream"]), ("sucral", "ano"))

    def test_larinate_number_picks_the_sibling(self):
        x = self.R._resolve("Larinate 200 Kit")              # the siblings are never picked between ...
        shared_only(self, self.R, "Larinate 200 Kit")        # ... r15g: only what they share is checked
        self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "ambiguous"))
        self.assertTrue(["pyrimethamine", "artesunate", "sulfadoxine"] in x["candidates"])

    def test_formulary_text_and_exact_brand_and_plain_alias_stay(self):
        """Never worse: formulary text / code, an exact brand name, a plain generic name and a '+' list."""
        for t, want in (("Paracetamol", {"acetaminophen"}), ("Dolo 650", {"acetaminophen"}),
                        ("Telma H", {"telmisartan", "hydrochlorothiazide"}), ("Metformin + Glimepiride", {"metformin", "glimepiride"}),
                        ("Amlozaar TAB", {"amlodipine", "losartan"}), ("Tab Metformin 500mg", {"metformin"})):
            x = self.R.resolve(t)
            self.assertEqual(x["status"], "resolved", t)
            self.assertEqual({i["name"] for i in x["ingredients"]}, want, t)
        good = sorted((it for it in self.R.item_code.values()
                       if it.mols and it.text and it.code and self.R._item_bad(it) is None), key=lambda i: i.code)
        for it in good[:5]:
            x = self.R.resolve("", code=it.code)
            self.assertEqual(x["status"], "resolved", it.code)


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(TABLE is None, "no real table")
class FamilyNeverNarrowsToOneSibling(unittest.TestCase):
    """r11d guard: a brand family whose siblings differ in ingredient set is could-not-check, never one sibling."""
    NAMES = ["TENGLYN", "Cap Fole", "Coldex", "Syp Coldex SOS", "tab bactoking 1000mg/500mg", "TAB. RHINOSH ORAL",
             "Inj Zepodox 50Mg", "TAB ARISPOD (650)", "Inj Zocin", "Inj. Raycin"]

    def test_could_not_check(self):
        R = resolver.load(TABLE)
        settled = 0
        for t in self.NAMES:
            x, fix = R.resolve(t), confirmed_fix(R, N.light(t))
            if fix:                      # a confirmed name fix of the table answers: exactly that, never a sibling pick
                settled += 1
                self.assertEqual({(i["mol_id"], i["match"]) for i in x["ingredients"]},
                                 {(m, "confirmed_fix") for m in fix}, t)
            else:
                self.assertNotEqual(x["status"], "resolved", t)
        self.assertLess(settled, 3)
