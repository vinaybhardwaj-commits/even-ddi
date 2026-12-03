"""Line_word only for exactly ONE list phrase and no other
form/route token; the exact matched phrase is the form.  Explicit tables, never 'the last v1.0.4 sorted'."""
import os
import unittest

import resolver

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABLES = ("ddi-table-v1.0.4-00ec364c", "ddi-table-v1.0.3-f7886242")
PHRASES = ("cream", "ointment", "lotion", "shampoo", "eye drops", "ophthalmic", "ear drops", "otic", "nasal spray", "nasal drops",
           "pessary", "vaginal cream", "vaginal tablet", "mouthwash", "gargle", "for external use")
AMBIGUOUS = ["MOXICIP EYE DROPS tab", "Ciprofloxacin eye drops 500 mg tab", "Ketoconazole shampoo 200 mg tab",
             "Ketoconazole 200 mg tablet shampoo", "Ketoconazole tab shampoo", "Ketoconazole shampoo tab",
             "Metronidazole 400 mg tab / vaginal tablet", "Metronidazole vaginal tablet 400 mg oral",
             "Prednisolone eye drops + 20 mg tab", "Dexamethasone eye drops and tablets", "hypromellose ophthalmic ear drops",
             "Ciprofloxacin eye drops syrup", "Ciprofloxacin cream capsule", "Ciprofloxacin eye drops oral", "Ciprofloxacin eye drops po",
             "Ciprofloxacin eye drops inj", "Ciprofloxacin eye drops iv", "Ciprofloxacin eye drops sachet", "Ciprofloxacin eye drops granules",
             "Ciprofloxacin eye drops susp", "Ciprofloxacin cream ointment", "Ciprofloxacin eye drops infusion", "Ciprofloxacin cap eye drops"]


class R7(unittest.TestCase):
    def each(self, fn):
        ran = 0
        for name in TABLES:
            d = os.path.join(ROOT, "data", "tables", name)
            if not os.path.isfile(os.path.join(d, "RELEASE.json")):
                continue
            fn(resolver.load(d), name)
            ran += 1
        if not ran:
            self.skipTest("no named table present")

    def test_ambiguous_lines_give_no_form(self):
        def fn(R, name):
            for t in AMBIGUOUS:
                o = R.resolve(t)
                self.assertEqual((o["form"], o["form_source"]), (None, "none"), (name, t, o["form"], o["form_source"]))
        self.each(fn)

    def test_exact_phrase_is_the_form(self):
        def fn(R, name):
            for ph in PHRASES:
                o = R.resolve("Ciprofloxacin %s" % ph)
                self.assertEqual((o["form"], o["form_source"]), (ph, "line_word"), (name, ph, o["form"], o["form_source"]))
                o = R.resolve("Ciprofloxacin 1 %s 0.3%%" % ph)
                self.assertEqual((o["form"], o["form_source"]), (ph, "line_word"), (name, ph))
        self.each(fn)

    def test_word_order_does_not_matter(self):
        def fn(R, name):
            for a, b in (("Ketoconazole shampoo 200 mg tab", "Ketoconazole 200 mg tab shampoo"),
                         ("Metronidazole vaginal tablet oral", "Metronidazole oral vaginal tablet")):
                oa, ob = R.resolve(a), R.resolve(b)
                self.assertEqual((oa["form"], oa["form_source"]), (ob["form"], ob["form_source"]), (name, a))
        self.each(fn)

    def test_r9_ambiguous_lines_give_no_route(self):
        def fn(R, name):
            for t in AMBIGUOUS:
                o = R.resolve(t)
                self.assertIsNone(o["route"], (name, t, o["route"]))
            # a route word stated alone is unchanged
            self.assertEqual(R.resolve("Ciprofloxacin eye drops")["route"], "ophthalmic")
            self.assertIsNone(R.resolve("Ciprofloxacin 500 mg oral")["route"])      # form_source none -> route None
            # an explicit request route is still honoured
            self.assertEqual(R.resolve("MOXICIP EYE DROPS tab", route="ophthalmic")["route"], "ophthalmic")
        self.each(fn)

    def test_r9_route_word_order(self):
        def fn(R, name):
            for a, b in (("Ketoconazole shampoo 200 mg tab", "Ketoconazole 200 mg tab shampoo"),
                         ("MOXICIP EYE DROPS tab", "MOXICIP tab EYE DROPS"),
                         ("Metronidazole vaginal tablet oral", "Metronidazole oral vaginal tablet")):
                self.assertEqual(R.resolve(a)["route"], R.resolve(b)["route"], (name, a))
                self.assertIsNone(R.resolve(a)["route"], (name, a))
        self.each(fn)

    def test_non_list_lines_unchanged(self):
        def fn(R, name):
            o = R.resolve("Metformin 500 mg tablet")
            self.assertEqual((o["form"], o["form_source"]), ("tablet", "line_word"))
            o = R.resolve("Diclofenac gel")
            self.assertNotIn(o["form"], PHRASES)
        self.each(fn)


if __name__ == "__main__":
    unittest.main()
