"""Engine: the signed local-form exceptions read the form AND the structured route."""
import os
import unittest

import engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABLES = ("ddi-table-v1.0.4-00ec364c", "ddi-table-v1.0.3-f7886242")
PARTNERS = ("tacrolimus", "cyclosporine", "sirolimus")  # cyclosporine has no clotrimazole row in v1.0.3/v1.0.4: skipped by has_row()
CO = ((), ("menthol",), ("linseed oil",), ("hypromellose",))
# (local drug(s), kind form/route value that is local, partner, forms/routes) per exception rule
OTHER = [("timolol", "eye drops", "ophthalmic", "verapamil"), ("brimonidine", "eye drops", "ophthalmic", "phenelzine"),
         ("phenylephrine", "eye drops", "ophthalmic", "phenelzine"), ("miconazole", "oral gel", "oromucosal", "warfarin"),
         ("miconazole", "vaginal cream", "vaginal", "warfarin")]


def ln(i, mols, form, route, src="request"):
    return {"line_id": i, "ingredients": [{"mol_id": m} for m in mols], "form": form, "route": route, "form_source": src}


class R17b(unittest.TestCase):
    def engines(self):
        ran = False
        for name in TABLES:
            d = os.path.join(ROOT, "data", "tables", name)
            if os.path.isfile(os.path.join(d, "RELEASE.json")):
                e = engine.load(d)
                ran = True
                yield e, {v.lower(): k for k, v in e.mol_names.items()}
        if not ran:
            self.skipTest("no named table present")

    def has_row(self, e, ids, a, b):
        x, y = ids[a], ids[b]
        p = e._pairs.get((x, y) if x < y else (y, x))
        return bool(p) and p["grade"] in ("major", "contraindicated")

    def alerted(self, e, a, b, order):
        res = e.check([a, b] if order == 0 else [b, a], timing=False)
        return res["alerts"]

    def test_rule6_form_and_route_slots(self):
        for e, ids in self.engines():
            for co in CO:
                mols = [ids["clotrimazole"]] + [ids[c] for c in co if c in ids]
                for p in PARTNERS:
                    if not self.has_row(e, ids, "clotrimazole", p):
                        continue
                    for f, r in (("Lozenge", ""), ("Troche", ""), ("Lozenges", ""), ("", "Lozenge"), ("", "Troche"), ("", "Lozenges"),
                                 ("Lozenge", "Lozenge"), ("Troche", "oromucosal")):
                        for order in (0, 1):
                            with self.subTest(table=e.table_id, co=co, p=p, form=f, route=r, order=order):
                                al = self.alerted(e, ln("A", mols, f, r), ln("B", [ids[p]], "tablet", "oral"), order)
                                self.assertTrue(al)
                                self.assertIn("major", [a["grade"] for a in al])

    def test_rule6_other_mouth_routes_with_coingredient_alert(self):
        # REFUTATION list: routes Oromucosal / Mouth wash with menthol/linseed/hypromellose alert (as on r17).
        # Clotrimazole ALONE on those routes is NOT a troche/lozenge: it stays silent, unchanged by r17b.
        for e, ids in self.engines():
            for r in ("Oromucosal", "Mouth wash"):
                for p in ("tacrolimus", "sirolimus"):
                    for order in (0, 1):
                        for co in ("menthol", "linseed oil", "hypromellose"):
                            with self.subTest(table=e.table_id, route=r, p=p, co=co, order=order):
                                # r19 merge: with form_source 'request' the structured-route rule ignores co-ingredients with no pair rows
                                # (menthol, linseed oil, hypromellose), so the line is local and, being no troche/lozenge, silent.
                                # Without a structured source (none) the alert is kept as on r17.
                                self.assertTrue(self.alerted(e, ln("A", [ids["clotrimazole"], ids[co]], "", r, "none"), ln("B", [ids[p]], "tablet", "oral"), order))
                        with self.subTest(table=e.table_id, route=r, p=p, alone=True, order=order):
                            self.assertFalse(self.alerted(e, ln("A", [ids["clotrimazole"]], "", r), ln("B", [ids[p]], "tablet", "oral"), order))

    def test_other_rules_form_and_route_slots(self):
        for e, ids in self.engines():
            for a, f, r, b in OTHER:
                for ff, rr in ((f, ""), ("", r), (f, r)):
                    for order in (0, 1):
                        with self.subTest(table=e.table_id, case=a, form=ff, route=rr, order=order):
                            self.assertTrue(self.alerted(e, ln("A", [ids[a]], ff, rr), ln("B", [ids[b]], "tablet", "oral"), order), (a, b))

    def test_non_exception_local_still_silent(self):
        for e, ids in self.engines():
            for order in (0, 1):
                with self.subTest(table=e.table_id, order=order):
                    self.assertFalse(self.alerted(e, ln("A", [ids["moxifloxacin"]], "", "ophthalmic"), ln("B", [ids["amiodarone"]], "tablet", "oral"), order))


if __name__ == "__main__":
    unittest.main()
