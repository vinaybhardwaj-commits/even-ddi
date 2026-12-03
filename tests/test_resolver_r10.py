""".  Resolver + engine end to end on named tables.
The engine (r16) is taken from DDI_ENGINE_DIR when set; otherwise the end-to-end tests skip."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_ENG = os.environ.get("DDI_ENGINE_DIR") or os.path.join(ROOT, "engine-src")
if os.path.isfile(os.path.join(_ENG, "engine", "core.py")):
    sys.path.insert(0, _ENG)
import resolver  # noqa: E402

try:
    import engine
    _HAS_R16 = hasattr(engine.core, "STRUCTURED_LOCAL")
except Exception:
    engine, _HAS_R16 = None, False

TABLES = ("ddi-table-v1.0.4-00ec364c", "ddi-table-v1.0.3-f7886242")


def _each(fn):
    ran = 0
    for name in TABLES:
        d = os.path.join(ROOT, "data", "tables", name)
        if os.path.isfile(os.path.join(d, "RELEASE.json")):
            fn(resolver.load(d), engine.load(d) if _HAS_R16 else None, name)
            ran += 1
    if not ran:
        raise unittest.SkipTest("no named table present")


def _line(R, i, text, form=None, route=None):
    o = R.resolve(text, form=form, route=route)
    return {"line_id": "L%d" % i, "ingredients": o["ingredients"], "form": o["form"], "route": o["route"],
            "form_source": o["form_source"], "dose": None}, o


def _alerts(R, E, a, b):
    """a, b = (text, form, route); both line orders; returns the two alert lists."""
    out = []
    for x, y in ((a, b), (b, a)):
        l1, _ = _line(R, 0, *x)
        l2, _ = _line(R, 1, *y)
        out.append(E.check([l1, l2])["alerts"])
    return out


E1_STRUCT = [("triamcinolone", None, r) for r in ("local infiltration", "local injection", "intralesional local",
                                                  "eye injection", "?")] + \
            [("triamcinolone", f, None) for f in ("ointment tablet", "lotion oral", "eye ointment oral")]


@unittest.skipUnless(_HAS_R16, "engine r16 not on path")
class E1(unittest.TestCase):
    def test_structured_values_alert(self):
        def fn(R, E, name):
            for t, f, r in E1_STRUCT:
                for other in ("ritonavir",):
                    for al in _alerts(R, E, (t, f, r), (other, None, None)):
                        self.assertTrue(al, (name, t, f, r))
            for al in _alerts(R, E, ("lidocaine", None, "local injection"), ("amiodarone", None, None)):
                self.assertTrue(al, name)
        _each(fn)

    def test_whole_local_values_still_local(self):
        def fn(R, E, name):
            for f, r in (("cream", None), (None, "topical"), ("eye ointment", None), (None, "ophthalmic")):
                for al in _alerts(R, E, ("triamcinolone", f, r), ("ritonavir", None, None)):
                    self.assertFalse(al, (name, f, r))
        _each(fn)


class E1Unit(unittest.TestCase):
    def test_pass_through(self):
        from resolver import normalise as N
        for v in ("local infiltration", "local injection", "intralesional local", "eye injection"):
            self.assertEqual(N.canonical_route(v), v)
        for v in ("ointment tablet", "lotion oral", "eye ointment oral"):
            self.assertEqual(N.canonical_form(v), v)
        self.assertEqual(N.canonical_route("Topical"), "topical")
        self.assertEqual(N.canonical_route("  EYE "), "ophthalmic")
        self.assertEqual(N.canonical_form("Eye  Ointment"), "eye ointment")
        self.assertEqual(N.canonical_route("oral route"), "oral")


class E2(unittest.TestCase):
    def test_combination_text_split(self):
        def fn(R, E, name):
            for t in ("Domperidone + Rabeprazole", "Domperidone+Rabeprazole", "Domperidone 10 mg + Rabeprazole 20 mg",
                      "Rabeprazole + Domperidone", "Domperidone and Rabeprazole", "Domperidone, Rabeprazole"):
                o = R.resolve(t)
                self.assertEqual(o["status"], "resolved", (name, t))
                self.assertEqual({i["name"].lower() for i in o["ingredients"]}, {"domperidone", "rabeprazole"}, (name, t))
                self.assertTrue(all(i["mol_status"] != "name_only" or i["has_pairs"] for i in o["ingredients"]))
                if _HAS_R16:
                    for al in _alerts(R, E, (t, None, None), ("ketoconazole", None, None)):
                        self.assertTrue(al, (name, t))
        _each(fn)


class E3(unittest.TestCase):
    def test_brand_vs_item_disagreement(self):
        def fn(R, E, name):
            for t in ("TRIBET", "GLUCONORM PG", "ROZUCOR GOLD"):
                o = R.resolve(t)
                # brand rows vs the formulary item disagree -> the union of both is checked and flagged
                self.assertEqual(o["status"], "resolved", (name, t))
                self.assertTrue(o.get("sources_disagree"), (name, t))
                self.assertGreaterEqual(len(o["ingredients"]), 3, (name, t))
            o = R.resolve("TRIBET 2 MG TAB")
            self.assertEqual(o["status"], "resolved", name)
            self.assertEqual(len(o["ingredients"]), 3, (name, o["ingredients"]))
        _each(fn)


if __name__ == "__main__":
    unittest.main()


class R10b(unittest.TestCase):
    """Addendum: E2 full (labels), E3 (formulation / salt / supplement words), E4 (route None without form)."""

    def test_e2_labels_never_resolved(self):
        def fn(R, E, name):
            for t in ("Rivaroxiban", "Tadalfil", "Human Soluble Insulin 40 Iu/Ml", "Human Biphasic Insulin 30/70 40Iu/Ml"):
                o = R.resolve(t)
                self.assertEqual((o["status"], o["ingredients"]), ("unresolved", []), (name, t))
                self.assertIn(o["unresolved_reason"], ("name_only_no_pairs", "ambiguous"), (name, t))
            o = R.resolve("Tadalfil+Dapoxetine")
            self.assertEqual((o["status"], [i["name"] for i in o["ingredients"]]), ("resolved", ["dapoxetine"]), name)
            self.assertEqual(o["unchecked_parts"], [{"text": "Tadalfil", "reason": "name_only_no_pairs"}], name)
        _each(fn)

    def test_e3_formulation_words_dropped(self):
        def fn(R, E, name):
            want = {"ABHOPE 50 MG INJ": "amphotericin", "AMPHOCEL 50 MG INJ": "amphotericin", "DOTAMIN 5ML INJ": "dobutamine"}
            for t, w in want.items():
                o = R.resolve(t)
                self.assertEqual(o["status"], "resolved", (name, t))
                self.assertTrue(any(w in i["name"].lower() for i in o["ingredients"]), (name, t))
                self.assertTrue(o.get("unchecked_parts"), (name, t))
            o = R.resolve("GLIMESTAR M1 TAB")
            self.assertEqual(o["status"], "resolved", name)
            self.assertEqual({i["name"] for i in o["ingredients"]}, {"glimepiride", "metformin"}, name)
            o = R.resolve("ASCORIL D PLUS")
            self.assertEqual(o["status"], "resolved", name)
            self.assertIn("dextromethorphan", {i["name"] for i in o["ingredients"]}, name)
            for t in ("TONOFERON PAED", "AUTRIN CAP", "BECOSULES Z CAP", "ZEVIT CAP"):
                o = R.resolve(t)
                self.assertEqual(o["status"], "resolved", (name, t))
        _each(fn)

    def test_e3_typos_never_a_strict_subset(self):
        def fn(R, E, name):
            full = {"AMLONG H TAB": {"amlodipine", "hydrochlorothiazide"}, "AMLOZAAR TAB": {"amlodipine", "losartan"},
                    "MAGNEX 1GM INJ": {"cefoperazone", "sulbactam"}}
            for t, w in full.items():
                o = R.resolve(t)
                if o["status"] == "resolved":
                    self.assertEqual({i["name"] for i in o["ingredients"]}, w, (name, t))
                else:
                    self.assertEqual(o["unresolved_reason"], "ambiguous", (name, t))
            self.assertEqual(R.resolve("FERRONEMIA PLUS")["status"], "unresolved", name)      # 'Lactoferin' typo stays visible
        _each(fn)

    def test_e4_route_none_without_form(self):
        def fn(R, E, name):
            for t in ("Moxifloxacin eye", "Ketoconazole topical", "Metronidazole pv", "Ciprofloxacin ear 500 mg",
                      "Clotrimazole local", "Ciprofloxacin vaginal", "Ciprofloxacin nasal", "Ciprofloxacin 500 mg oral"):
                o = R.resolve(t)
                self.assertEqual((o["form_source"], o["route"]), ("none", None), (name, t))
        _each(fn)

    def test_e4_e2e_alerts(self):
        def fn(R, E, name):
            for a, b in (("Moxifloxacin eye", "amiodarone"), ("Ketoconazole topical", "atorvastatin"),
                         ("Metronidazole pv", "warfarin"), ("Ciprofloxacin ear 500 mg", "tizanidine"),
                         ("Clotrimazole local", "tacrolimus")):
                for al in _alerts(R, E, (a, None, None), (b, None, None)):
                    self.assertTrue(al, (name, a))
                # api mode: no form_source on the line
                l1, o1 = _line(R, 0, a)
                l2, _ = _line(R, 1, b)
                l1.pop("form_source")
                l2.pop("form_source")
                self.assertTrue(E.check([l1, l2])["alerts"], (name, a, "api"))
        if _HAS_R16:
            _each(fn)
