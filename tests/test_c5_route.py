import unittest
from engine import v6


class C5Route(unittest.TestCase):
    def test_slash_letters_not_joined(self):
        self.assertEqual(v6.route_field_kind("a/a"), ("local", "skin"))
        self.assertEqual(v6.route_field_kind("A/A BD"), ("local", "skin"))
        self.assertEqual(v6.route_field_kind("p/o"), ("systemic", None))   # 

    def test_form_words(self):
        self.assertEqual(v6.route_kind([None, "drops", "cyclosporine drops"], None, ["cyclosporine"]), "unknown")
        self.assertEqual(v6.route_kind([None, "OPH SOLN", "x"], None, []), "unknown")
        self.assertEqual(v6.route_kind([None, "tablet", "bosentan 62.5 mg tablet"], "oral", []), None)

    def test_conflict_is_review(self):
        self.assertEqual(v6.route_kind(["Eye drops Ciprofloxacin 0.3%"], "oral", []), "unknown")

    def test_percent_only_lowers(self):
        self.assertEqual(v6.route_kind(["ciprofloxacin 0.3%"], None, []), "unknown")
        self.assertEqual(v6.route_kind(["diclofenac 1% gel"], None, []), "skin")
        self.assertIsNone(v6.route_kind(["tizanidine 2 mg"], None, []))


if __name__ == "__main__":
    unittest.main()
