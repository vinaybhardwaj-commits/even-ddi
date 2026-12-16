"""India-practice regrade (Veda's regrade; shipped without clinician review, approved by Vinay Bhardwaj on 14 Dec 2026).

Part 1 needs no table: the rule data and the atoms. Part 2 runs real prescriptions through the release table when
DDI_TABLE_PACK names a .ddipack with its .sha256 sidecar (DDI_OVERLAY_PACK may name the DR overlay too). No patient identifiers:
every line list here is made up."""
import os
import unittest

from engine import dose_rules as D
from engine import grading as G
from engine import india_practice as IP

ATOMS = {"daily_le", "daily_lt", "per_dose_le", "per_dose_eq", "admin_eq", "weekly_le", "age_lt", "age_ge", "egfr_ge", "local", "local_any",
         "oral", "liquid", "solid", "course_le", "single_dose", "no_other_qt", "no_drug", "no_cns3", "no_dx", "no_dx_lenient", "specialty", "no_words"}


# ---------------------------------------------------------------------------------------------- part 1
class RuleData(unittest.TestCase):
    d = IP.data()

    def test_the_flag_is_on_by_default_and_described(self):
        self.assertTrue(G.DEFAULT_FLAGS["india_practice_regrade"])
        self.assertTrue(G.policy()["flags"]["india_practice_regrade"].strip())

    def test_approval_line(self):
        a = self.d["approval"]
        self.assertEqual((a["approver"], a["date"]), ("Vinay Bhardwaj", "2026-12-14"))
        self.assertIn("Veda", a["note"])

    def test_every_pair_of_385_is_accounted_for(self):
        self.assertEqual(len(self.d["rules"]) + len(self.d["not_implemented"]) + len(self.d["kept"]), 385)
        self.assertEqual(len(self.d["kept"]), 139)
        self.assertEqual(len(self.d["not_implemented"]), 1)                   # fluorouracil + folic acid: the resolver fix
        self.assertEqual({r["new_grade"] for r in self.d["rules"]}, {"none", "minor", "moderate"})

    def test_rules_are_well_formed_and_never_raise(self):
        seen = set()
        for r in self.d["rules"]:
            self.assertNotIn(r["id"], seen)
            seen.add(r["id"])
            self.assertTrue(r["branches"], r["id"])
            for br in r["branches"]:
                self.assertIn(br["grade"], (None, "minor", "moderate"), r["id"])
                for at in br["when"]:
                    self.assertIn(at[0], ATOMS, r["id"])
                if br["grade"] is not None:
                    self.assertGreater(G.RANK[br["grade"]], G.RANK[r["current_grade"]], r["id"])
            for ck in r["citations"]:
                self.assertIn(ck, self.d["citations"])

    def test_public_strings_hold_no_link_or_file_name(self):
        import re
        bad = re.compile(r"https?://|www\.|\.org|\.com|\.md|\.json|\.csv", re.I)
        for r in self.d["rules"]:
            for s in (r.get("note") or "", r.get("advice") or "", r.get("condition") or ""):
                self.assertIsNone(bad.search(s), (r["id"], s))
        for t in self.d["citations"].values():
            self.assertIsNone(bad.search(t), t)


class _Stub:
    """A pair context without a table: lines are dicts, holders() hands the named drug's line."""
    def __init__(self, lines, context, mols):
        self.lines, self.pair_lines, self.context = lines, lines, context
        self._mols = mols
        self.k = tuple(sorted(mols.values()))
        self.lists = {"qt_known_risk": frozenset({7}), "cns_depressant": frozenset({9})}
        self.e = type("E", (), {"mol_names": {v: k for k, v in mols.items()}})()

    def ids(self, ref):
        return frozenset({self._mols[x] for x in ref.split("|") if x in self._mols}) | (self.lists.get(ref[1:], frozenset()) if ref.startswith("@") else frozenset())

    def holders(self, ref):
        ids = self.ids(ref)
        return [(m, ln) for ln in self.lines for m in (int(i["mol_id"]) for i in ln["ingredients"]) if m in ids]

    def active_mols(self, minus=()):
        return {int(i["mol_id"]) for ln in self.lines for i in ln["ingredients"]} - set(minus)


def _line(mol, **rx):
    return {"line_id": "L%d" % mol, "ingredients": [{"mol_id": mol}], "rx": rx, "form": None, "route": None, "form_source": "none", "written": [rx.get("text")]}


class Atoms(unittest.TestCase):
    def ctx(self, ctx=None, **drugs):
        mols = {n: i + 1 for i, n in enumerate(drugs)}
        D.register_names({i: n for n, i in mols.items()})
        return _Stub([_line(mols[n], **rx) for n, rx in drugs.items()], ctx or {}, mols)

    def test_age_and_egfr_unknown_when_absent(self):
        c = self.ctx(a={"text": "A 5mg"}, b={"text": "B 5mg"})
        self.assertIsNone(IP.atom(c, ["age_lt", 65]))
        self.assertIsNone(IP.atom(c, ["egfr_ge", 30]))
        c = self.ctx({"age_years": 64, "egfr": "45"}, a={"text": "A 5mg"}, b={"text": "B 5mg"})
        self.assertIs(IP.atom(c, ["age_lt", 65]), True)
        self.assertIs(IP.atom(c, ["age_ge", 65]), False)
        self.assertIs(IP.atom(c, ["egfr_ge", 30]), True)

    def test_diagnoses_absent_is_unknown_and_present_is_checked_by_code_or_word(self):
        c = self.ctx(a={"text": "A"}, b={"text": "B"})
        self.assertIsNone(IP.atom(c, ["no_dx", "seizure"]))
        self.assertIs(IP.atom(c, ["no_dx_lenient", "breast_cancer"]), True)
        for dx, want in ((["E11"], True), (["G40.9"], False), (["Epilepsy"], False), (["J44.1"], True),
                       ([{"code": "G40.9", "text": "epilepsy"}], False), ([{"text": "CKD", "code": "N18.4"}], True)):
            self.assertIs(IP.atom(self.ctx({"diagnoses": dx}, a={"text": "A"}, b={"text": "B"}), ["no_dx", "seizure"]), want, dx)
        self.assertIs(IP.atom(self.ctx({"diagnoses": ["C50.9"]}, a={"text": "A"}, b={"text": "B"}), ["no_dx_lenient", "breast_cancer"]), False)

    def test_specialty(self):
        c = lambda s: self.ctx({"specialty": s} if s is not None else {}, a={"text": "A"}, b={"text": "B"})  # noqa: E731
        self.assertIsNone(IP.atom(c(None), ["specialty", "fertility"]))
        self.assertIsNone(IP.atom(c("  "), ["specialty", "fertility"]))
        for s in ("Gynaecology", "obstetrics and gynecology", "Reproductive Medicine", "IVF", "Fertility clinic"):
            self.assertIs(IP.atom(c(s), ["specialty", "fertility"]), True, s)
        for s in ("Oncology", "Cardiology"):
            self.assertIs(IP.atom(c(s), ["specialty", "fertility"]), False, s)

    def test_daily_dose_met_unmet_unreadable(self):
        at = ["daily_le", "aspirin", 150]
        self.assertIs(IP.atom(self.ctx(aspirin={"text": "Aspirin 75mg", "frequency": "1-0-0"}, b={"text": "B"}), at), True)
        self.assertIs(IP.atom(self.ctx(aspirin={"text": "Aspirin 325mg", "frequency": "1-0-1"}, b={"text": "B"}), at), False)
        self.assertIsNone(IP.atom(self.ctx(aspirin={"text": "Aspirin"}, b={"text": "B"}), at))                       # no dose
        self.assertIsNone(IP.atom(self.ctx(aspirin={"text": "Aspirin 75mg"}, b={"text": "B"}), at))                  # no frequency

    def test_weekly_dose_needs_a_weekly_frequency(self):
        at = ["weekly_le", "methotrexate", 25]
        self.assertIs(IP.atom(self.ctx(methotrexate={"text": "Methotrexate 7.5mg", "frequency": "once a week"}, b={"text": "B"}), at), True)
        self.assertIs(IP.atom(self.ctx(methotrexate={"text": "Methotrexate 15mg", "frequency": "twice a week"}, b={"text": "B"}), at), False)
        self.assertIsNone(IP.atom(self.ctx(methotrexate={"text": "Methotrexate 7.5mg", "frequency": "1-0-0"}, b={"text": "B"}), at))

    def test_local_needs_positive_evidence(self):
        ln = lambda t, **k: dict(_line(1, text=t), **k)  # noqa: E731
        self.assertTrue(IP.is_local(ln("Clobetasol 0.05% cream")))
        self.assertTrue(IP.is_local(ln("Beclomethasone 200 mcg rotacap")))
        self.assertFalse(IP.is_local(ln("Clobetasol")))
        self.assertFalse(IP.is_local(ln("Lidocaine 2% injection")))
        self.assertFalse(IP.is_local(ln("Fish oil gel caps 1000mg")))

    def test_decide_keeps_when_a_branch_atom_is_unknown_and_never_takes_a_later_branch_past_it(self):
        rule = {"branches": [{"when": [["age_lt", 65]], "grade": "minor"}, {"when": [["age_ge", 65]], "grade": "moderate"}]}
        c = self.ctx(a={"text": "A"}, b={"text": "B"})
        self.assertEqual(IP.decide(c, rule), (None, False))
        c = self.ctx({"age_years": 70}, a={"text": "A"}, b={"text": "B"})
        self.assertEqual(IP.decide(c, rule), ("moderate", True))
        c = self.ctx({"age_years": 40}, a={"text": "A"}, b={"text": "B"})
        self.assertEqual(IP.decide(c, rule), ("minor", True))


class DoseParsing(unittest.TestCase):
    def test_plus_separated_strengths_go_to_the_generics_in_order(self):
        D.register_names({1: "pantoprazole", 2: "domperidone"})
        ln = {"ingredients": [{"mol_id": 1}, {"mol_id": 2}],
              "rx": {"text": "Pan D 40mg/30mg Capsule SR", "strength": "40mg+30mg", "frequency": "1-0-1", "generic": "Pantoprazole + Domperidone"}}
        self.assertEqual((D.strength_mg(ln, 1), D.strength_mg(ln, 2), D.daily_mg(ln, 2)), (40.0, 30.0, 60.0))
        ln["rx"]["generic"] = None                                           # no names to give the amounts to: unread
        self.assertIsNone(D.strength_mg(ln, 2))

    def test_stat_dose_is_one_administration_and_aspirin_strength_is_read(self):
        ln = {"ingredients": [{"mol_id": D.ASPIRIN}], "rx": {"text": "Tab Ecosprin 75 mg stat", "frequency": "stat"}}
        self.assertEqual(D.daily_mg(ln, D.ASPIRIN), 75.0)
        ln = {"ingredients": [{"mol_id": D.ASPIRIN}], "rx": {"text": "Aspirin 75 mg tablet", "frequency": "1-0-0"}}
        self.assertEqual(D.daily_mg(ln, D.ASPIRIN), 75.0)

    def test_diabetes_is_read_from_icd_codes_too(self):
        from engine import class_fallback as CF
        diab = lambda dx: CF.Ctx(None, [], {"diagnoses": dx}).diabetes  # noqa: E731
        self.assertTrue(diab(["E11.9"]))
        self.assertTrue(diab(["I10", "E10"]))
        self.assertTrue(diab(["Type 2 diabetes mellitus"]))
        self.assertTrue(diab([{"code": "E11.9"}]))
        self.assertTrue(diab([{"text": "type 2 diabetes"}]))
        self.assertFalse(diab([{"code": "N18.4", "text": "CKD stage 4"}]))
        self.assertFalse(diab(["I10", "E15", "M17"]))
        self.assertIsNone(diab([]))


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

    def grade(self, lines, x, y, ctx=None, **opts):
        a = self.pair(self.run_(lines, ctx, **opts), x, y)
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
        cov = IP.coverage(self.engine())
        self.assertEqual(cov["unresolved"], [])
        self.assertEqual(cov["conflicts"], [])
        self.assertEqual(cov["owner_decision"], ["IP-003"])           # fenofibrate + rosuvastatin: the owner's own record
        self.assertEqual(cov["pairs"] + len(cov["owner_decision"]), cov["rules"])

    def test_unconditional_rows_and_the_flag(self):
        lines = [{"text": "Dextromethorphan 10mg"}, {"text": "Ondansetron 4mg"}]
        b = self.run_(lines)
        a = self.pair(b, "dextromethorphan", "ondansetron")
        self.assertEqual(a["grade"], "minor")
        self.assertEqual(a["india_practice"]["from"], "major")
        self.assertEqual(a["source_citation"]["basis"], "india_practice")
        self.assertIn("6_india_practice", [t["step"] for t in a["grade_trail"]])
        self.assertEqual(a["stored_grade"], "minor")
        self.assertEqual(self.grade(lines, "dextromethorphan", "ondansetron", grading_flags={"india_practice_regrade": False}), "major")
        self.assertEqual(self.grade(lines, "dextromethorphan", "ondansetron", grading_flags=G.ALL_OFF), "major")

    def test_dose_condition_met_unmet_and_unreadable(self):
        thr = {"text": "Telmisartan 40mg"}
        spiro = lambda t: [{"text": t}, thr]  # noqa: E731
        ctx = {"egfr": 60}
        self.assertEqual(self.grade(spiro("Spironolactone 25mg"), "spironolactone", "telmisartan", ctx), "moderate")
        self.assertEqual(self.grade(spiro("Spironolactone 100mg"), "spironolactone", "telmisartan", ctx), "major")   # above 50 mg
        self.assertEqual(self.grade(spiro("Spironolactone"), "spironolactone", "telmisartan", ctx), "major")         # dose unreadable
        self.assertEqual(self.grade(spiro("Spironolactone 25mg"), "spironolactone", "telmisartan", {"egfr": 20}), "major")
        self.assertEqual(self.grade(spiro("Spironolactone 25mg"), "spironolactone", "telmisartan"), "major")         # eGFR absent
        self.assertEqual(self.grade(spiro("Spironolactone 25mg") + [{"text": "Potassium chloride 500mg"}],
                                    "spironolactone", "telmisartan", ctx), "major")                                   # potassium on the set

    def test_no_alert_goes_to_suppressed_pairs_with_a_reason_code(self):
        b = self.run_([{"text": "Aspirin 75mg"}, {"text": "Clopidogrel 75mg"}])
        self.assertIsNone(self.pair(b, "aspirin", "clopidogrel"))
        d = [x for x in b["suppressed_pairs"] if x["reason"] == "india_practice_no_alert"]
        self.assertEqual(len(d), 1)
        self.assertEqual(b["suppressed"]["india_practice_no_alert"], 1)
        self.assertEqual(self.grade([{"text": "Aspirin"}, {"text": "Clopidogrel 75mg"}], "aspirin", "clopidogrel"), "major")  # dose unreadable
        self.assertEqual(self.grade([{"text": "Aspirin 325mg", "frequency": "1-1-1"}, {"text": "Clopidogrel 75mg"}], "aspirin", "clopidogrel"), "major")

    def test_age_rows(self):
        lines = [{"text": "Pregabalin 75mg", "frequency": "1-0-1"}, {"text": "Tramadol 50mg", "frequency": "1-0-1"}]
        well = {"diagnoses": ["E11"]}
        self.assertEqual(self.grade(lines, "pregabalin", "tramadol", dict(well, age_years=50)), "moderate")
        self.assertEqual(self.grade(lines, "pregabalin", "tramadol", dict(well, age_years=70)), "major")
        self.assertEqual(self.grade(lines, "pregabalin", "tramadol", {"age_years": 50}), "major")                  # history unknown
        self.assertEqual(self.grade(lines + [{"text": "Clonazepam 0.5mg"}], "pregabalin", "tramadol", dict(well, age_years=50)), "major")
        self.assertEqual(self.grade(lines, "pregabalin", "tramadol", dict(well, age_years=50, diagnoses=["J44.1"])), "major")

    def test_letrozole_needs_a_fertility_specialty(self):
        lines = [{"text": "Letrozole 2.5mg"}, {"text": "Estradiol 2mg"}]
        self.assertEqual(self.grade(lines, "letrozole", "estradiol", {"specialty": "Gynaecology"}), "minor")
        self.assertEqual(self.grade(lines, "letrozole", "estradiol", {"specialty": "Reproductive medicine"}), "minor")
        self.assertEqual(self.grade(lines, "letrozole", "estradiol", {"specialty": "Oncology"}), "major")
        self.assertEqual(self.grade(lines, "letrozole", "estradiol"), "major")                                      # no specialty: keep
        self.assertEqual(self.grade(lines, "letrozole", "estradiol", {"specialty": "Gynaecology", "diagnoses": ["C50.9"]}), "major")
        prog = [{"text": "Letrozole 2.5mg"}, {"text": "Dydrogesterone 10mg"}]
        self.assertIsNone(self.grade(prog, "letrozole", "dydrogesterone", {"specialty": "IVF"}))
        self.assertEqual(self.grade(prog, "letrozole", "dydrogesterone"), "major")

    def test_weekly_methotrexate(self):
        self.assertEqual(self.grade([{"text": "Methotrexate 7.5mg", "frequency": "once a week"}, {"text": "Naproxen 250mg", "frequency": "1-0-1"}],
                                    "methotrexate", "naproxen"), "moderate")
        self.assertEqual(self.grade([{"text": "Methotrexate 7.5mg", "frequency": "1-0-0"}, {"text": "Naproxen 250mg", "frequency": "1-0-1"}],
                                    "methotrexate", "naproxen"), "major")

    def test_signed_pairs_are_never_lowered_below_or_removed(self):
        # ketoconazole + tacrolimus is signed major: the layer's no-alert row for a topical ketoconazole must not remove it
        self.assertEqual(self.grade([{"text": "Ketoconazole 200mg"}, {"text": "Tacrolimus 1mg", "frequency": "1-0-1"}], "ketoconazole", "tacrolimus"), "major")
        # ofloxacin + ondansetron is signed major: the layer's moderate (ondansetron at most 16 mg a day) must not lower it
        self.assertEqual(self.grade([{"text": "Ondansetron 8mg", "frequency": "1-0-1"}, {"text": "Ofloxacin 200mg", "frequency": "1-0-1"}],
                                    "ofloxacin", "ondansetron"), "major")

    def test_the_locked_list_wins(self):
        old = G._locked_floor
        try:
            G._locked_floor = lambda e, k: True
            self.assertEqual(self.grade([{"text": "Dextromethorphan 10mg"}, {"text": "Ondansetron 4mg"}], "dextromethorphan", "ondansetron"), "major")
        finally:
            G._locked_floor = old

    def test_fenofibrate_rosuvastatin_still_no_alert_by_the_owner_record(self):
        lines = [{"text": "Fenofibrate 160mg"}, {"text": "Rosuvastatin 40mg", "frequency": "0-0-1"}]
        b = self.run_(lines)
        self.assertIsNone(self.pair(b, "fenofibrate", "rosuvastatin"))
        self.assertEqual({d["reason"] for d in b["suppressed_pairs"]}, {"owner_decision_no_alert"})

    def test_answers_with_the_layer_pass_the_release_gate(self):
        from tests.test_no_internal_strings import faults, strings
        b = self.run_([{"text": "Dextromethorphan 10mg"}, {"text": "Ondansetron 4mg"}, {"text": "Aspirin 75mg"}, {"text": "Clopidogrel 75mg"},
                       {"text": "Spironolactone 25mg"}, {"text": "Telmisartan 40mg"}], {"egfr": 60})
        self.assertTrue(any(a.get("india_practice") for a in b["alerts"] + b.get("information", [])))
        bad = [(p, f, s, w) for p, f, s in strings(b) for w in faults(f, s)]
        self.assertEqual(bad, [])

    def test_a_form_that_is_not_local_keeps_the_alert(self):
        # lidocaine injection (systemic) with tramadol: the topical row does not apply
        self.assertEqual(self.grade([{"text": "Lidocaine 2% injection"}, {"text": "Tramadol 50mg", "frequency": "1-0-1"}], "lidocaine", "tramadol"), "major")


if __name__ == "__main__":
    unittest.main()
