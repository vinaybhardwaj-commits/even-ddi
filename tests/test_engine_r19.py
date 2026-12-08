"""ENGINE: systemic NSAID + set-aside SKIN line with an NSAID -> duplication notice
kind 'same_class_topical', level 'info' (the existing non-interrupting level), no alert. NSAID class from the table only."""
import os
import unittest

import engine
from tests.resolver_testlib import named_table_dir
from engine.core import SAME_CLASS_TOPICAL_TEXT

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TABLES = ("ddi-table-v1.0.4-00ec364c", "ddi-table-v1.0.3-f7886242")
TEXT = ("Two NSAIDs prescribed together, one of them topical. "
        "Absorption from the skin product is low; consider whether both are needed.")


def tables():
    for name in TABLES:
        d = named_table_dir(name)
        if os.path.isfile(os.path.join(d, "RELEASE.json")):
            e = engine.load(d)
            yield name, e, {v.lower(): k for k, v in e.mol_names.items()}


def L(ids, names, lid, form, route, src="request"):
    return {"line_id": lid, "ingredients": [{"mol_id": ids[n]} for n in names], "form": form, "route": route, "form_source": src}


class R19(unittest.TestCase):
    def run_all(self, sysnames, locnames, locform="gel", locroute="Topical", sysform="tablet", sysroute="oral"):
        res = []
        for name, e, ids in tables():
            r = e.check([L(ids, sysnames, "S", sysform, sysroute), L(ids, locnames, "G", locform, locroute)], timing=False)
            res.append((name, e, ids, r))
        if not res:
            self.skipTest("no table")
        return res

    def notices(self, r):
        return [d for d in r["duplications"] if d.get("kind") == "same_class_topical"]

    def test_text_exact(self):
        self.assertEqual(SAME_CLASS_TOPICAL_TEXT, TEXT)

    def test_aceclofenac_paracetamol_x_diclofenac_gel(self):
        for name, e, ids, r in self.run_all(["aceclofenac", "acetaminophen"], ["diclofenac", "linseed oil", "menthol"]):
            n = self.notices(r)
            self.assertEqual(len(n), 1, name)
            self.assertEqual(n[0]["level"], "info")
            self.assertEqual(n[0]["message"], TEXT)
            self.assertEqual(n[0]["line_ids"], ["G", "S"])
            self.assertEqual(n[0]["mol_ids"], sorted([ids["aceclofenac"], ids["diclofenac"]]))
            self.assertFalse(r["alerts"], name)

    def test_methyl_salicylate_in_gel_documented_behaviour(self):
        # v1.0.4: methyl salicylate has pair rows and no skin ATC -> the gel is NOT set aside (r18 note) -> ordinary alert,
        # NO notice. Not special-cased: it follows from the table.
        for name, e, ids, r in self.run_all(["aceclofenac", "acetaminophen"],
                                            ["diclofenac", "linseed oil", "methyl salicylate", "menthol"]):
            ms = ids["methyl salicylate"]
            if ms in e._pair_mols() and not e._is_local_drug(ms, "skin"):
                self.assertFalse(self.notices(r), name)
                self.assertTrue(r["alerts"], name)
            else:
                self.assertTrue(self.notices(r), name)

    def test_ibuprofen_tablet_x_diclofenac_gel(self):
        for name, e, ids, r in self.run_all(["ibuprofen"], ["diclofenac"]):
            self.assertEqual(len(self.notices(r)), 1, name)
            self.assertFalse(r["alerts"], name)

    def test_eye_drop_is_not_skin(self):
        # ruling says 'topical' / 'skin product': applied to the SKIN local kind only
        for name, e, ids, r in self.run_all(["etoricoxib"], ["diclofenac"], locform="eye drops", locroute="Ophthalmic"):
            self.assertFalse(self.notices(r), name)

    def test_two_oral_nsaids_unchanged(self):
        for name, e, ids, r in self.run_all(["etoricoxib"], ["diclofenac"], locform="tablet", locroute="oral"):
            self.assertFalse(self.notices(r), name)

    def test_glucosamine_oral_x_diclofenac_gel_no_notice(self):
        for name, e, ids, r in self.run_all(["glucosamine"], ["diclofenac"]):
            self.assertFalse(e._is_nsaid(ids["glucosamine"]))
            self.assertFalse(self.notices(r), name)

    def test_non_nsaid_systemic_no_notice(self):
        for name, e, ids, r in self.run_all(["acetaminophen"], ["diclofenac"]):
            self.assertFalse(self.notices(r), name)

    def test_same_molecule_only_no_new_notice(self):
        for name, e, ids, r in self.run_all(["diclofenac"], ["diclofenac"]):
            self.assertFalse(self.notices(r), name)
            self.assertTrue(any(d["level"] == "info" for d in r["duplications"]))

    def test_unknown_form_local_keeps_ordinary_alert_no_notice(self):
        for name, e, ids, r in self.run_all(["ibuprofen"], ["diclofenac"], locform=None, locroute=None):
            self.assertFalse(self.notices(r), name)


if __name__ == "__main__":
    unittest.main()
