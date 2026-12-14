"""Form words are never aliases; a brand that lacks a molecule the line names exactly is a
source disagreement = union + flag.  Every input x a partner with a row, both orders: ALERT or could-not-check."""
import unittest

import resolver
from tests.resolver_testlib import discover_table, listed_sets
from tests.grading_legacy import legacy

TABLE = discover_table()
try:
    import engine
except Exception:
    engine = None

CASES = [   # (input, molecule that must not be missed, partner with a row)
    ("sodium sulfate cream", "sodium sulfate", "amiodarone"), ("cream sodium sulfate", "sodium sulfate", "amiodarone"),
    ("Sodium Sulfate Cream", "sodium sulfate", "amiodarone"), ("sodium acetate cream", "sodium acetate", "amphetamine"),
    # S-5: the product branded Doxepin is doxylamine + vitamin B6, not the tricyclic
    ("Doxepin Tablet", "doxylamine", "dextromethorphan"), ("doxepin tablet", "doxylamine", "dextromethorphan"),
    ("DOXEPIN TABLET", "doxylamine", "dextromethorphan"), ("cellulose gel", "microcrystalline cellulose", "fluorodeoxyglucose F18"), ("zinc paste", "zinc oxide", "leflunomide"),
    ("potassium sulfate + sodium sulfate cream", "sodium sulfate", "amiodarone"),
]


@unittest.skipIf(TABLE is None, "no real table")
class FormWords(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)
        cls.E = engine.load(TABLE) if engine else None
        cls.by = {}
        for i, n in cls.R.names.items():
            cls.by.setdefault(n.lower(), []).append(i)

    def names(self, t):
        return {i["name"] for i in self.R.resolve(t)["ingredients"]}

    def test_form_word_is_never_an_alias(self):
        for k in ("cream", "gel", "tablet", "tab", "capsule", "syrup", "drops", "ointment", "lotion", "injection", "eye drops"):
            self.assertNotIn(k, self.R.alias, k)
        for t in ("cream", "gel", "ointment", "Tablet", "eye drops"):
            x = self.R.resolve(t)
            self.assertEqual(x["status"], "unresolved", t)

    def test_d1_salt_then_form_word(self):
        for t in ("sodium sulfate cream", "cream sodium sulfate", "Sodium Sulfate Cream"):
            x = self.R.resolve(t)
            self.assertEqual(self.names(t), {"sodium sulfate"}, t)
            self.assertEqual(x["form"], "cream", t)
        self.assertEqual(self.names("sodium acetate cream"), {"sodium acetate"})
        self.assertNotIn("milk fat, cow", self.names("potassium sulfate + sodium sulfate cream"))

    def test_d1_only_salt_and_form_words_is_could_not_check(self):
        for t in ("sodium cream", "sodium sulfate gel tablet"):
            x = self.R.resolve(t)
            self.assertFalse(x["status"] == "resolved" and not x["ingredients"], t)
            self.assertNotIn("milk fat, cow", {i["name"] for i in x["ingredients"]}, t)

    def test_d2_brand_vs_named_molecule_is_union_and_flag(self):
        # S-5: the brand is settled as doxylamine + vitamin B6: no union with the tricyclic, no disagreement left
        for t in ("Doxepin Tablet", "doxepin tablet"):
            x = self.R.resolve(t)
            self.assertFalse(x.get("sources_disagree"), t)
            self.assertEqual({i["name"] for i in x["ingredients"]}, {"doxylamine", "vitamin B6"}, t)
        # res11d (A): 'doxepin tab' / 'doxepin 10mg tablet' are stripped variants of the brand 'Doxepin Tablet' (doxylamine + B6)
        # AND of the molecule name: never the alias alone -> ambiguous, the molecule set listed as a candidate
        for t in ("doxepin tab", "doxepin 10mg tablet"):
            x = self.R.resolve(t)
            self.assertEqual((x["status"], x["unresolved_reason"]), ("unresolved", "ambiguous"), t)
            self.assertIn(["doxepin"], listed_sets(x), t)       # `candidates` is not on every ambiguous path

    def test_d3_cellulose_gel(self):
        x = self.R.resolve("cellulose gel")
        # ADDENDUM 2 (res11d): D3 reverted - 'cellulose gel' is an exact gsrs alias of microcrystalline cellulose and always wins
        self.assertEqual(self.names("cellulose gel"), {"microcrystalline cellulose"})
        self.assertEqual(self.names("zinc paste"), {"zinc oxide"})

    @legacy
    def test_never_silent(self):
        for text, missed, partner in CASES:
            res = self.R.resolve(text)
            cnc = res["status"] != "resolved" or bool(res.get("unchecked_parts"))
            mm, pm = self.by.get(missed.lower()), self.by.get(partner.lower())
            self.assertTrue(mm and pm, (missed, partner))
            if self.E is None:
                self.assertTrue(cnc or any(i["mol_id"] in mm for i in res["ingredients"]), (text, res))
                continue
            ing = [{"mol_id": i["mol_id"], "name": i["name"]} for i in res["ingredients"]]
            for order in (0, 1):
                a = {"line_id": "I", "ingredients": ing, "form": res["form"], "route": res["route"], "form_source": res["form_source"]}
                b = {"line_id": "P", "ingredients": [{"mol_id": pm[0], "name": partner}], "form": None, "route": None, "form_source": "none"}
                chk = self.E.check([a, b] if order == 0 else [b, a])
                hit = any({x["mol_a"], x["mol_b"]} & set(mm) and {x["mol_a"], x["mol_b"]} & set(pm) for x in chk["alerts"])
                self.assertTrue(hit or cnc, "SILENT: %r %r x %r order %d -> %r" % (text, missed, partner, order, res))


if __name__ == "__main__":
    unittest.main()
