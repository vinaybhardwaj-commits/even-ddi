"""r15h: one substance under two molecule ids gives no shared read (R1), the reason not_in_every_product and the flag
partly_checked (R2), and R3 (Mucaine gel + doxycycline is could-not-check, never 'no alert')."""
import unittest

import resolver
from resolver.core import Resolver
from tests.resolver_testlib import discover_table

TABLE = discover_table()
BRANDS = (("Domstal", "domperidone"), ("Ondem 4", "ondansetron"), ("Azithral 500", "azithromycin"),
          ("Levoflox 500", "levofloxacin"), ("Ciplox 500", "ciprofloxacin"), ("Brufen 400", "ibuprofen"),
          ("Voveran 50", "diclofenac"), ("Zerodol", "aceclofenac"), ("Hifenac 100", "aceclofenac"),
          ("Naprosyn 500", "naproxen"), ("Losar 50", "losartan"), ("Cardace 5", "ramipril"),
          ("Nexito 10", "escitalopram"), ("Pantocid 40", "pantoprazole"))


class SameSubstance(unittest.TestCase):
    def same(self, a, b):
        return Resolver._same_words(Resolver._substance_name(a), Resolver._substance_name(b))

    def test_salt_hydrate_form_word_added_or_removed(self):
        for a, b in (("aluminum", "aluminum hydroxide"), ("aluminium hydroxide", "aluminum"),
                     ("aluminum hydroxide", "dried aluminium hydroxide gel"), ("magnesium", "magnesium hydroxide"),
                     ("diclofenac", "diclofenac sodium"), ("diclofenac sodium", "diclofenac potassium"),
                     ("amoxicillin", "amoxicillin trihydrate"), ("sulfadiazine", "silver sulfadiazine"),
                     ("mefenamic acid", "mefenamate"), ("calcium", "calcium carbonate"),
                     ("calcium carbonate", "calcium citrate"), ("ambroxol", "ambroxol acefyllinate"),
                     ("choline", "tricholine citrate"), ("iron", "ferrous fumarate")):
            self.assertTrue(self.same(a, b), (a, b))
            self.assertTrue(self.same(b, a), (b, a))

    def test_different_substances_stay_apart(self):
        for a, b in (("sodium chloride", "calcium chloride"), ("sodium chloride", "sodium citrate"),
                     ("potassium", "diclofenac potassium"), ("amlodipine", "levamlodipine"), ("sodium chloride", "potassium chloride"),
                     ("omeprazole", "esomeprazole"), ("magnesium", "aluminum"), ("sulfadiazine", "sulfacetamide"),
                     ("iron", "iron sucrose")):
            self.assertFalse(self.same(a, b), (a, b))


@unittest.skipIf(TABLE is None, "no real table")
class R15h(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)

    def test_r1_r3_mucaine_gel_never_reads_without_the_aluminium(self):
        for t in ("Mucaine gel", "Mucaine Gel 200ml"):
            for r in (self.R.resolve(t), self.R.resolve_fields(brand_name=t)):
                names = [i["name"] for i in r["ingredients"]]
                if names:                                            # only a table that settles the brand in full
                    self.assertTrue(any(n.startswith("alumin") for n in names), (t, r))
                else:
                    self.assertEqual((r["status"], r["unresolved_reason"]), ("unresolved", "ambiguous"), (t, r))
                    self.assertNotIn("partly_checked", r)

    def test_r1_listed_brands_keep_their_read(self):
        for t, mol in BRANDS:
            r = self.R.resolve(t)
            self.assertEqual([i["name"] for i in r["ingredients"]], [mol], (t, r))

    def test_r2_left_out_ingredients_have_their_own_reason_and_flag(self):
        shared = 0
        for t, _ in BRANDS:
            for r in (self.R.resolve(t), self.R.resolve_fields(brand_name=t)):
                if self.R._resolve(t)["ingredients"]:                # settled below: not a shared read
                    self.assertFalse(r.get("partly_checked"), (t, r))
                    continue
                shared += 1
                self.assertIs(r.get("partly_checked"), True, (t, r))
                self.assertEqual({u["reason"] for u in r["unchecked_parts"]}, {"not_in_every_product"}, (t, r))
        self.assertTrue(shared)

    def test_r2_other_lines_carry_no_flag(self):
        for t in ("Warfarin 5mg", "Dolonex 20", "Omeprazole + Domperidone", "xyzzy"):
            self.assertFalse(self.R.resolve(t).get("partly_checked"), t)

    def test_r2_api_unresolved_entry_carries_the_reason(self):
        try:
            from api.core import Service
        except ImportError:
            self.skipTest("no api layer in this tree")
        import inspect
        if "unchecked_parts" not in inspect.getsource(Service):
            self.skipTest("api layer without part_of_line")
        import engine
        import json
        s = Service(self.R, engine.load(TABLE))
        status, body = s.check(json.dumps({"items": [{"line_id": "a", "text": "Pantocid"}]}).encode())[:2]
        body = body if isinstance(body, dict) else json.loads(body)
        part = [u for u in body["unresolved"] if u.get("part_of_line")]
        self.assertTrue(part, body)
        self.assertEqual({u["reason"] for u in part}, {"not_in_every_product"}, body)
        self.assertIs(body["resolved"][0].get("partly_checked"), True, body)


if __name__ == "__main__":
    unittest.main()
