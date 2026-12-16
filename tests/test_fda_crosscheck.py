"""FDA contraindicated-pair cross-check (Veda, 15 Dec 2026; built on Vinay Bhardwaj's approval, no clinician sign-off) and the
engine fixes found with it (E1 label floor without a table row, E2 doxepin / lymecycline, E3 policy names, E6 signed parsing).

Part 1 needs no table: the rule data, the strict boolean parse and the unit-dose reader. Part 2 runs made-up prescriptions through
the release table when DDI_TABLE_PACK names a .ddipack with its .sha256 sidecar (DDI_OVERLAY_PACK may name the DR overlay too).
No patient identifiers: every line list here is made up."""
import os
import re
import unittest

from engine import fda_crosscheck as FX
from engine import grading as G
from engine.core import _b


# ---------------------------------------------------------------------------------------------- part 1
class RuleData(unittest.TestCase):
    d = FX.data()

    def test_the_flag_is_on_by_default_and_described(self):
        self.assertTrue(G.DEFAULT_FLAGS["fda_crosscheck"])
        self.assertIn("Veda", G.policy()["flags"]["fda_crosscheck"])
        self.assertEqual(self.d["flag"], "fda_crosscheck")

    def test_approval_line(self):
        a = self.d["approval"]
        self.assertEqual((a["approver"], a["date"]), ("Vinay Bhardwaj", "2026-12-15"))
        self.assertIn("Veda", a["note"])

    def test_every_recommendation_is_accounted_for(self):
        rcs = {r["rc"] for r in self.d["rules"]} | {self.d["vr_b2"]["rc"], self.d["label_floor_rows"]["rc"]}
        self.assertEqual(rcs, {"RC-%02d" % i for i in range(1, 17)})

    def test_rules_are_well_formed(self):
        seen = set()
        for r in self.d["rules"]:
            self.assertNotIn(r["id"], seen)
            seen.add(r["id"])
            self.assertIn(r["action"], ("raise", "lower"))
            self.assertIn(r["to"], G.RANK)
            if r["action"] == "raise":
                self.assertEqual(r["to"], "contraindicated", r["id"])
            else:
                self.assertFalse(r.get("add_row") or r.get("keep_when"), r["id"])
            for ck in r["citations"]:
                self.assertIn(ck, self.d["citations"])

    def test_the_lowered_pairs_and_their_grades(self):
        low = {(tuple(r["a"]), tuple(r["b"])): r["to"] for r in self.d["rules"] if r["action"] == "lower"}
        self.assertEqual(low, {(("formoterol",), ("salmeterol",)): "major", (("quinidine",), ("dabigatran", "dabigatran etexilate")): "moderate",
                               (("dextran 40",), ("abciximab",)): "major", (("potassium citrate",), ("butylscopolamine",)): "major"})

    def test_held_pairs_get_no_rule(self):
        named = {frozenset((a, b)) for r in self.d["rules"] for a in r["a"] for b in r["b"]}
        for h in self.d["held"]:
            for p in h["pairs"]:
                self.assertNotIn(frozenset(p), named, p)
        self.assertNotIn(frozenset(("fenofibrate", "rosuvastatin")), named)

    def test_public_strings_hold_no_link_or_file_name(self):
        bad = re.compile(r"https?://|www\.|\.org\b|\.com\b|\.md\b|\.json\b|\.csv\b", re.I)
        for r in self.d["rules"]:
            for s in (r.get("advice") or "", r.get("condition") or ""):
                self.assertIsNone(bad.search(s), (r["id"], s))
        for t in self.d["citations"].values():
            self.assertIsNone(bad.search(t), t)


class SignedParse(unittest.TestCase):
    """E6: the pack's 'signed' holds "true" / "false" strings and booleans; only true is true."""

    def test_strings_and_booleans(self):
        for v, want in ((True, True), ("true", True), (" TRUE ", True), (False, False), ("false", False), ("False", False),
                        ("", False), (None, False), ("yes", False), ("0", False), ("1", False)):
            self.assertIs(_b(v), want, repr(v))
            self.assertIs(G.is_true(v), want, repr(v))

    def test_vr_b2_reads_the_string_false_as_unsigned(self):
        class E:
            signed_set, mol_names, mol_atc, table_dir = [], {}, {}, None
        a = {"mol_a": 1, "mol_b": 2, "grade": "contraindicated", "grade_basis": G.policy()["regulator_only"]["basis"], "signed": "false"}
        with G.use_flags({"label_floor": False}):
            G.floor_and_regulator(E(), a, None)
        self.assertEqual(a["grade"], "major")       # "false" is not signed: VR-B2 applies
        b = dict(a, grade="contraindicated", signed="true")
        b.pop("review", None)
        with G.use_flags({"label_floor": False}):
            G.floor_and_regulator(E(), b, None)
        self.assertEqual(b["grade"], "contraindicated")


class UnitDoses(unittest.TestCase):
    def test_units_per_dose(self):
        self.assertEqual(FX.units_per_dose({"rx": {"text": "Heparin 5000 IU injection"}}), 5000)
        self.assertEqual(FX.units_per_dose({"rx": {"strength": "5,000 units"}}), 5000)
        self.assertEqual(FX.units_per_dose({"rx": {"text": "Dalteparin 2500 iu"}}), 2500)
        self.assertIsNone(FX.units_per_dose({"rx": {"text": "Heparin injection"}}))
        self.assertIsNone(FX.units_per_dose({"rx": {"text": "Heparin 5000 IU / 25000 IU vial"}}))


# ---------------------------------------------------------------------------------------------- part 2
PACK = os.environ.get("DDI_TABLE_PACK")
OVERLAY = os.environ.get("DDI_OVERLAY_PACK")


def _pin(p):
    with open(p + ".sha256") as f:
        return [l.split()[1] for l in f if l.startswith("content_sha256")][0]


@unittest.skipUnless(PACK and os.path.isfile(PACK), "set DDI_TABLE_PACK to the release .ddipack to run the real cases")
class RealCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from api.lib import open_checker
        kw = {}
        if OVERLAY and os.path.isfile(OVERLAY):
            kw = {"overlay_path": OVERLAY, "overlay_expect_content_sha256": _pin(OVERLAY)}
        cls.c = open_checker(PACK, _pin(PACK), **kw)

    def run_(self, lines, ctx=None, **opts):
        items = [dict({"line_id": "L%d" % i, "frequency": "1-0-0"}, **x) for i, x in enumerate(lines, 1)]
        req = {"items": items, "options": dict({"include_minor": True, "v6": True}, **opts)}
        if ctx:
            req["context"] = ctx
        st, b = self.c.check_status(req)
        self.assertEqual(st, 200, b)
        return b

    @staticmethod
    def pair(b, x, y):
        key = frozenset((x, y))
        for a in b["alerts"] + b.get("information", []):
            if frozenset((a["name_a"], a["name_b"])) == key:
                return a
        return None

    def grade(self, texts, x, y, off=False):
        lines = [t if isinstance(t, dict) else {"text": t} for t in texts]
        b = self.run_(lines, grading_flags={"fda_crosscheck": False}) if off else self.run_(lines)
        a = self.pair(b, x, y)
        return a["grade"] if a else None

    def engine(self):
        for v in vars(self.c).values():
            if hasattr(v, "mol_names"):
                return v
            for w in (vars(v).values() if hasattr(v, "__dict__") else ()):
                if hasattr(w, "mol_names"):
                    return w
        raise AssertionError("no engine")

    def test_every_rule_name_resolves_and_no_pair_has_two_rules(self):
        cov = FX.coverage(self.engine())
        self.assertEqual(cov["unresolved"], [])
        self.assertEqual(cov["conflicts"], [])

    def test_e3_every_policy_name_resolves(self):
        self.assertEqual(G.unresolved_policy_names(self.engine()), [])
        nm = G.names(self.engine())
        self.assertEqual(nm.ids("mefenamic acid"), nm.ids("mefenamate"))
        self.assertEqual(nm.ids("isosorbide mononitrate"), nm.ids("isosorbide"))
        self.assertEqual(nm.ids("lymecycline"), nm.ids("tetracycline"))

    def assertRaised(self, texts, x, y, before="major"):
        self.assertEqual(self.grade(texts, x, y, off=True), before, (x, y))
        self.assertEqual(self.grade(texts, x, y), "contraindicated", (x, y))

    def test_rc01_tranexamic_acid_with_ethinyl_estradiol(self):
        t = ["Tranexamic acid 500mg tablet", "Ethinyl estradiol 0.03mg + levonorgestrel 0.15mg tablet"]
        self.assertRaised(t, "tranexamic acid", "ethinyl estradiol")
        self.assertEqual(self.grade(t, "tranexamic acid", "levonorgestrel"), "major")     # progestin: India regrade grades stay

    def test_rc02_mifepristone_with_anticoagulants(self):
        for t, y in (("Warfarin 5mg tablet", "warfarin"), ("Rivaroxaban 20mg tablet", "rivaroxaban"), ("Apixaban 5mg tablet", "apixaban")):
            self.assertRaised(["Mifepristone 200mg tablet", t], "mifepristone", y)
        mife = "Mifepristone 200mg tablet"
        self.assertRaised([mife, {"text": "Enoxaparin 60mg injection", "frequency": "1-0-1"}], "mifepristone", "enoxaparin")
        self.assertRaised([mife, "Enoxaparin injection"], "mifepristone", "enoxaparin")             # dose unread: treatment dose
        self.assertEqual(self.grade([mife, "Enoxaparin 40mg injection"], "mifepristone", "enoxaparin"), "major")   # prophylactic
        self.assertEqual(self.grade([mife, {"text": "Heparin 5000 IU injection", "frequency": "1-0-1"}], "mifepristone", "heparin"), "major")
        self.assertEqual(self.grade([mife, {"text": "Heparin 5000 IU injection", "frequency": "1-1-1-1"}], "mifepristone", "heparin"),
                         "contraindicated")                                                       # 20000 units a day

    def test_rc03_rc05_rc08_rc09_regulator_rows_stay_contraindicated(self):
        for t, x, y in ((["Ranolazine 500mg tablet", "Clarithromycin 500mg tablet"], "clarithromycin", "ranolazine"),
                        (["Ranolazine 500mg tablet", "Itraconazole 100mg capsule"], "itraconazole", "ranolazine"),
                        (["Eplerenone 25mg tablet", "Ketoconazole 200mg tablet"], "ketoconazole", "eplerenone"),
                        (["Sacubitril 24mg + valsartan 26mg tablet", "Ramipril 5mg tablet"], "ramipril", "sacubitril"),
                        (["Sacubitril 24mg + valsartan 26mg tablet", "Lisinopril 5mg tablet"], "lisinopril", "sacubitril"),
                        (["Sumatriptan 50mg tablet", "Ergotamine 1mg tablet"], "ergotamine", "sumatriptan")):
            self.assertRaised(t, x, y)
            a = self.pair(self.run_([{"text": s} for s in t]), x, y)
            self.assertTrue(a["fda_crosscheck"]["vr_b2_exempt"])
            self.assertNotIn("contraindicated_basis", a)

    def test_rc15_unvetted_regulator_rows_keep_vr_b2(self):
        self.assertEqual(self.grade(["Itraconazole 100mg capsule", "Solifenacin 5mg tablet"], "itraconazole", "solifenacin"), "major")
        self.assertEqual(self.grade(["Rifampicin 450mg capsule", "Nifedipine 20mg tablet"], "nifedipine", "rifampin"), "major")   # held

    def test_rc04_finerenone_rows_are_added(self):
        for t, y in (("Itraconazole 100mg capsule", "itraconazole"), ("Ritonavir 100mg tablet", "ritonavir"),
                     ("Clarithromycin 500mg tablet", "clarithromycin")):
            self.assertRaised(["Finerenone 10mg tablet", t], "finerenone", y, before=None)
        b = self.run_([{"text": "Finerenone 10mg tablet"}, {"text": "Itraconazole 100mg capsule"}])
        a = self.pair(b, "finerenone", "itraconazole")
        self.assertEqual((a["fda_crosscheck"]["rule_id"], a["source_citation"]["basis"]), ("FX-05", "fda_crosscheck"))
        self.assertEqual(self.grade(["Finerenone 10mg tablet", "Ketoconazole 2% cream"], "finerenone", "ketoconazole"), None)   # local

    def test_rc05_eplerenone_with_spironolactone(self):
        self.assertRaised(["Eplerenone 25mg tablet", "Spironolactone 25mg tablet"], "eplerenone", "spironolactone")

    def test_rc06_rc07_signed_majors_raised(self):
        self.assertRaised(["Tizanidine 2mg tablet", "Ciprofloxacin 500mg tablet"], "tizanidine", "ciprofloxacin")
        self.assertRaised(["Tizanidine 2mg tablet", "Fluvoxamine 50mg tablet"], "tizanidine", "fluvoxamine")
        self.assertRaised(["Erythromycin 500mg tablet", "Fluconazole 150mg tablet"], "erythromycin", "fluconazole")

    def test_rc09_triptans_with_ergots(self):
        self.assertRaised(["Zolmitriptan 2.5mg tablet", "Ergotamine 1mg tablet"], "zolmitriptan", "ergotamine")
        self.assertEqual(self.grade(["Sumatriptan 50mg tablet", "Zolmitriptan 2.5mg tablet"], "sumatriptan", "zolmitriptan"), "major")  # held

    def test_rc10_rc11_linezolid_serotonergic(self):
        for t, y in (("Buspirone 5mg tablet", "buspirone"), ("Trazodone 50mg tablet", "trazodone"), ("Mirtazapine 15mg tablet", "mirtazapine"),
                     ("Atomoxetine 10mg capsule", "atomoxetine"), ("Cyclobenzaprine 5mg tablet", "cyclobenzaprine"),
                     ("Codeine 15mg tablet", "codeine")):
            self.assertRaised(["Linezolid 600mg tablet", t], "linezolid", y)

    def test_ctx04_low_dose_tricyclic_allowance_withdrawn(self):
        t = ["Linezolid 600mg tablet", "Imipramine 10mg tablet"]
        b = self.run_([{"text": s} for s in t], grading_flags={"fda_crosscheck": False})
        self.assertIn("CTX-04", [s["rule_id"] for s in self.pair(b, "linezolid", "imipramine")["grade_trail"]])
        b = self.run_([{"text": s} for s in t])
        a = self.pair(b, "linezolid", "imipramine")
        self.assertNotIn("CTX-04", [s["rule_id"] for s in a["grade_trail"]])
        self.assertEqual(a["grade"], "contraindicated")
        self.assertEqual(self.grade(["Linezolid 600mg tablet", "Amitriptyline 10mg tablet"], "linezolid", "amitriptyline"), "contraindicated")
        self.assertEqual(self.grade(["Linezolid 600mg tablet", "Nortriptyline 10mg tablet"], "linezolid", "nortriptyline"), "contraindicated")

    def test_rc12_to_rc14_lowered(self):
        for t, x, y, before, after in ((["Formoterol 12mcg capsule", "Salmeterol 50mcg tablet"], "formoterol", "salmeterol", "contraindicated", "major"),
                                       (["Quinidine 200mg tablet", "Dabigatran 150mg capsule"], "quinidine", "dabigatran", "contraindicated", "moderate"),
                                       (["Potassium citrate 1080mg tablet", "Butylscopolamine 10mg tablet"], "potassium citrate", "butylscopolamine",
                                        "contraindicated", "major")):
            self.assertEqual(self.grade(t, x, y, off=True), before, (x, y))
            self.assertEqual(self.grade(t, x, y), after, (x, y))

    def test_locked_and_owner_decisions_stand(self):
        self.assertEqual(self.grade(["Methotrexate 7.5mg tablet", "Trimethoprim 100mg tablet"], "methotrexate", "trimethoprim"), "contraindicated")
        self.assertEqual(self.grade(["Ketorolac 10mg tablet", "Warfarin 5mg tablet"], "ketorolac", "warfarin"), "contraindicated")
        for r in ("Rosuvastatin 40mg tablet", "Rosuvastatin 10mg tablet"):
            self.assertIsNone(self.grade(["Fenofibrate 160mg tablet", r], "fenofibrate", "rosuvastatin"))

    def test_e1_label_floor_alerts_without_a_table_row(self):
        t = ["Lopinavir 200mg tablet", "Domperidone 10mg tablet"]
        self.assertIsNone(self.grade(t, "lopinavir", "domperidone", off=True))
        b = self.run_([{"text": s} for s in t])
        a = self.pair(b, "lopinavir", "domperidone")
        self.assertEqual((a["grade"], a["label_clause"]["rule_id"]), ("contraindicated", "LF-DOMP"))
        self.assertEqual([s["step"] for s in a["grade_trail"]], ["3_lookup", "5_label_floor"])

    def test_e2_doxepin_and_lymecycline_resolve(self):
        for t in ("Doxepin", "doxepin", "Doxepin 10mg Capsule", "Doxepin 25mg Capsule"):
            r = self.run_([{"text": t}, {"text": "Linezolid 600mg tablet"}])["resolved"][0]
            self.assertEqual([i["name"] for i in r["ingredients"]], ["doxepin"], t)
        self.assertEqual(self.grade(["Doxepin", "Linezolid 600mg tablet"], "doxepin", "linezolid"), "contraindicated")
        r = self.run_([{"text": "Doxepin Tablet"}])["resolved"][0]                      # S-5: the brand is doxylamine + vitamin B6
        self.assertEqual({"pyridoxine" if i["name"] == "vitamin B6" else i["name"] for i in r["ingredients"]}, {"doxylamine", "pyridoxine"})   # FIX18 / O8: vitamin B6 is read as pyridoxine (7.0.3 fix 14); same substance, either name
        r = self.run_([{"text": "Lymecycline 408mg Capsule"}])["resolved"][0]
        self.assertEqual([i["name"] for i in r["ingredients"]], ["tetracycline"])
        self.assertEqual(self.grade(["Isotretinoin 20mg capsule", "Lymecycline 408mg capsule"], "isotretinoin", "tetracycline"), "contraindicated")

    def test_flag_off_is_the_eed943f_behaviour(self):
        self.assertIsNone(self.grade(["Finerenone 10mg tablet", "Itraconazole 100mg capsule"], "finerenone", "itraconazole", off=True))
        self.assertEqual(self.grade(["Ranolazine 500mg tablet", "Clarithromycin 500mg tablet"], "clarithromycin", "ranolazine", off=True), "major")


if __name__ == "__main__":
    unittest.main()
