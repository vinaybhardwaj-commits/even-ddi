"""r12: client route spellings in the enumerated route list (whole-string, case-insensitive, no fuzzy)."""
import unittest

import resolver
from resolver import normalise as N
from tests.resolver_testlib import discover_table

TABLE = discover_table()
try:
    import engine
except Exception:
    engine = None

# spelling -> kind
CLIENT_ROUTES = {
    "Oral": "oral", "Per oral": "oral", "PER OS": "oral", "po": "oral", "By mouth": "oral",
    "IV": "iv", "Intravenous": "iv", "IM": "im", "Intramuscular": "im", "SC": "sc", "Subcutaneous": "sc",
    "Sublingual": "sublingual", "Rectal": "rectal", "Per rectal": "rectal", "Inhaled": "inhaled", "Inhalation": "inhaled",
    "Topical": "topical", "Ophthalmic": "ophthalmic", "Otic": "otic", "nasal": "nasal", "Intranasal": "nasal",
    "Per nasal": "nasal", "Vaginal": "vaginal", "PER VAGINAL": "vaginal",
    "Topical application": "topical",          # known since r14; was in UNKNOWN
}
LOCAL = {"topical", "ophthalmic", "otic", "nasal", "vaginal"}
UNKNOWN = ["for external use", "per oral route", "oral/iv", "nasally", "Per  Vaginally", "oraal", "po.",
           "local infiltration", "eye injection", "intra-articular", "?", "per", "orall"]


class EnumRoutes(unittest.TestCase):
    def test_each_client_value_maps(self):
        for raw, kind in CLIENT_ROUTES.items():
            self.assertEqual(N.enum_route(raw), kind, raw)
            self.assertEqual(N.canonical_route(raw), kind, raw)
            self.assertEqual(N.enum_route("  " + raw.upper() + "  "), kind)

    def test_whitespace_runs_collapse_nothing_else(self):
        self.assertEqual(N.enum_route("per   vaginal"), "vaginal")
        self.assertIsNone(N.enum_route("per-vaginal"))
        self.assertIsNone(N.enum_route("vaginal."))

    def test_unknown_spelling_stays_unknown(self):
        for raw in UNKNOWN:
            self.assertIsNone(N.enum_route(raw), raw)
            self.assertNotIn(N.canonical_route(raw), set(CLIENT_ROUTES.values()) & LOCAL, raw)

    def test_no_substring_no_fuzzy(self):
        for raw in ("topically", "nasal spray", "rectally", "vaginal cream", "oral gel", "ophthalmic drops"):
            self.assertIsNone(N.enum_route(raw), raw)


@unittest.skipIf(TABLE is None or engine is None, "no real table / engine")
class RoutesEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)
        cls.E = engine.load(TABLE)

    def test_resolver_returns_kind(self):
        for raw, kind in CLIENT_ROUTES.items():
            res = self.R.resolve("Paracetamol", route=raw)
            self.assertEqual(res["route"], kind, raw)

    def test_unknown_spelling_is_not_a_local_kind(self):
        for raw in UNKNOWN:
            res = self.R.resolve("Paracetamol", route=raw)
            self.assertNotIn(res["route"], LOCAL, raw)

    def test_unknown_route_pair_alerts_where_known_local_is_suppressed_or_equal(self):
        """An unknown route can never be quieter than a known systemic route: the pair alerts like a systemic line."""
        by = {}
        for i, n in self.R.names.items():
            by.setdefault(n.lower(), []).append(i)
        a, b = by.get("warfarin"), by.get("fluconazole")
        if not a or not b:
            self.skipTest("molecules not in table")

        def alerts(route):
            res = self.R.resolve("Warfarin", route=route)
            ing = [{"mol_id": i["mol_id"], "name": i["name"]} for i in res["ingredients"]]
            x = {"line_id": "A", "ingredients": ing, "form": res["form"], "route": res["route"], "form_source": res["form_source"]}
            y = {"line_id": "B", "ingredients": [{"mol_id": b[0], "name": "fluconazole"}], "form": None, "route": None,
                 "form_source": "none"}
            return len(self.E.check([x, y])["alerts"])

        base = alerts("Oral")
        self.assertGreater(base, 0)
        for raw in UNKNOWN:
            self.assertEqual(alerts(raw), base, raw)
        for raw, kind in CLIENT_ROUTES.items():
            if kind not in LOCAL:
                self.assertEqual(alerts(raw), base, raw)


if __name__ == "__main__":
    unittest.main()
