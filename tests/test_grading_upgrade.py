"""The grading upgrade (Veda's review, approved by Vinay Bhardwaj on 14 Dec 2026): engine/grading.py and friends.

Part 1 needs no table.  Part 2 runs real prescriptions through the release table; it runs only when
DDI_TABLE_PACK names a .ddipack with its .sha256 sidecar (DDI_OVERLAY_PACK may name the DR overlay too),
and is skipped otherwise.  No patient identifiers: every case is a made-up line list."""
import datetime
import os
import unittest

from engine import grading as G

D = datetime.date


class FakeEngine:
    mol_names = {}
    table_dir = None


# ---------------------------------------------------------------------------------------------- part 1
class Flags(unittest.TestCase):
    def test_every_flag_defaults_on_and_has_a_description(self):
        pol = G.policy()
        self.assertTrue(pol["flags"])
        for k, v in pol["flags"].items():
            self.assertTrue(G.DEFAULT_FLAGS[k], k)
            self.assertTrue(isinstance(v, str) and v.strip(), k)  # the description

    def test_env_all_off_then_one_on(self):
        old = os.environ.get("DDI_GRADING_FLAGS")
        try:
            os.environ["DDI_GRADING_FLAGS"] = "all=0,label_floor=1"
            f = G.flags()
            self.assertTrue(f["label_floor"])
            self.assertFalse(any(v for k, v in f.items() if k != "label_floor"))
        finally:
            if old is None:
                os.environ.pop("DDI_GRADING_FLAGS", None)
            else:
                os.environ["DDI_GRADING_FLAGS"] = old

    def test_use_flags_nests_and_restores(self):
        with G.use_flags(G.ALL_OFF):
            self.assertFalse(G.on("class_fallback"))
            with G.use_flags({"class_fallback": True}):
                self.assertTrue(G.on("class_fallback"))
                self.assertFalse(G.on("label_floor"))
            self.assertFalse(G.on("class_fallback"))
        self.assertTrue(G.on("class_fallback"))

    def test_validate_overrides(self):
        self.assertIsNone(G.validate_flag_overrides({"label_floor": False}))
        self.assertIn("unknown", G.validate_flag_overrides({"nope": False}))
        self.assertIn("true or false", G.validate_flag_overrides({"label_floor": 0}))
        self.assertIsNotNone(G.validate_flag_overrides([]))


class RuleData(unittest.TestCase):
    def test_all_rules_are_approved_by_vinay(self):
        for name in ("class_rules.json", "upgrade_data.json"):
            d = G.data(name)
            self.assertEqual(d["approval"]["approved_by"], "Vinay Bhardwaj", name)
            self.assertEqual(d["approval"]["date"], "2026-12-14", name)
            self.assertNotIn("pending_signoff", repr(d), name)

    def test_class_rules_count(self):
        self.assertEqual(len(G.data("class_rules.json")["rules"]), 38)


class LineStatus(unittest.TestCase):
    """Rules (i)-(iii): stopped lines, carried-forward lines (SOS never; stated course; else 30 days)."""
    E = FakeEngine()
    AS_OF = D(2026, 12, 10)

    def ex(self, **ln):
        ln.setdefault("ingredients", [{"mol_id": 999999}])
        return G.line_exclusion(self.E, ln, self.AS_OF)[0]

    def test_duration_text(self):
        for t, n in (("5 days", 5), ("1 week", 7), ("2 weeks", 14), ("3 months", 90), ("10 d", 10)):
            self.assertEqual(G.duration_days(t), n, t)
        self.assertIsNone(G.duration_days(""))
        self.assertIsNone(G.duration_days(None))

    def test_sos_carried_forward_never_takes_part_at_any_age(self):
        for start in ("2026-07-10", "2026-12-09", "2026-12-10"):   # 153 days, 1 day, same day
            for fr in ("SOS", "sos", "PRN", "as needed"):
                self.assertEqual(self.ex(line_id="C1", origin="carried", start=start, rx={"frequency": fr}), "carried_forward_prn",
                                 (start, fr))

    def test_sos_on_the_new_prescription_is_checked(self):
        self.assertIsNone(self.ex(line_id="L1", start="2026-12-10", rx={"frequency": "SOS"}))

    def test_stated_course_is_honoured(self):
        self.assertEqual(self.ex(line_id="C1", origin="carried", start="2026-11-01", duration="5 days"),
                         "carried_forward_course_ended")
        self.assertIsNone(self.ex(line_id="C1", origin="carried", start="2026-08-01", duration="6 months"))

    def test_no_course_falls_back_to_30_days(self):
        self.assertIsNone(self.ex(line_id="C1", origin="carried", start="2026-11-15"))
        self.assertEqual(self.ex(line_id="C1", origin="carried", start="2026-10-01"), "carried_forward_older_than_30_days")

    def test_line_id_prefix_marks_carried(self):
        self.assertEqual(G.origin_of({"line_id": "C3"}), "carried")
        self.assertNotEqual(G.origin_of({"line_id": "L3"}), "carried")

    def test_stopped(self):
        self.assertEqual(self.ex(line_id="L1", item_status="stopped"), "stopped")

    def test_flags_off_keep_everything(self):
        with G.use_flags(G.ALL_OFF):
            self.assertIsNone(self.ex(line_id="C1", origin="carried", start="2026-07-10", rx={"frequency": "SOS"}))
            self.assertIsNone(self.ex(line_id="L1", item_status="stopped"))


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

    def run_(self, items, ctx=None, **opts):
        req = {"items": items, "options": dict({"include_minor": True, "v6": True}, **opts)}
        if ctx:
            req["context"] = ctx
        st, b = self.c.check_status(req)
        self.assertEqual(st, 200, b)
        return b

    @staticmethod
    def pairs(b, key="alerts"):
        return {frozenset((a["name_a"], a["name_b"])): a for a in b.get(key, []) + (b.get("information", []) if key == "alerts" else [])}

    def test_timolol_eye_drops_with_paroxetine_kept(self):
        items = [{"line_id": "L1", "text": "Timolol 0.5% eye drops", "frequency": "1-0-1"},
                 {"line_id": "L2", "text": "Paroxetine 20mg", "frequency": "1-0-0"}]
        a = self.pairs(self.run_(items)).get(frozenset(("timolol", "paroxetine")))
        self.assertIsNotNone(a)
        self.assertNotEqual(a["grade"], "minor")
        self.assertNotIn(frozenset(("timolol", "paroxetine")), self.pairs(self.run_(items, grading_flags=G.ALL_OFF)))

    def test_stale_sos_domperidone_with_new_clarithromycin_no_alert(self):
        b = self.run_([{"line_id": "C1", "text": "Domperidone 10mg", "frequency": "SOS", "status": "active", "start": "2026-07-10"},
                       {"line_id": "L1", "text": "Clarithromycin 500mg", "frequency": "1-0-1", "status": "planned"}],
                      {"as_of": "2026-12-10"})
        self.assertEqual(b["alerts"], [])
        self.assertEqual([(x["line_id"], x["reason"]) for x in b["grading"]["excluded_lines"]], [("C1", "carried_forward_prn")])

    def test_carried_forward_course_and_30_days(self):
        def run(**c1):
            return self.run_([dict({"line_id": "C1", "text": "Warfarin 5mg", "frequency": "1-0-0", "status": "active"}, **c1),
                              {"line_id": "L1", "text": "Fluconazole 150mg", "frequency": "1-0-0", "status": "planned"}],
                             {"as_of": "2026-12-10"})["alerts"]
        self.assertEqual(run(start="2026-11-01", duration="5 days"), [])
        self.assertTrue(run(start="2026-11-01", duration="3 months"))
        self.assertEqual(run(start="2026-10-01"), [])
        self.assertTrue(run(start="2026-11-20"))

    def test_two_carried_lines_alone_do_not_alert(self):
        b = self.run_([{"line_id": "C1", "text": "Warfarin 5mg", "frequency": "1-0-0", "status": "active", "start": "2026-12-01"},
                       {"line_id": "C2", "text": "Fluconazole 150mg", "frequency": "1-0-0", "status": "active", "start": "2026-12-01"}],
                      {"as_of": "2026-12-10"})
        self.assertEqual(b["alerts"], [])
        self.assertIn("carried_forward_only", {d["reason"] for d in b["suppressed_pairs"]})

    def test_stopped_line_is_dropped(self):
        b = self.run_([{"line_id": "L2", "text": "Warfarin 5mg", "frequency": "1-0-0", "status": "stopped"},
                       {"line_id": "L1", "text": "Fluconazole 150mg", "frequency": "1-0-0", "status": "planned"}])
        self.assertEqual(b["alerts"], [])
        self.assertEqual(b["grading"]["excluded_lines"][0]["reason"], "stopped")

    def test_levothyroxine_with_iron_and_calcium_not_hidden(self):
        b = self.run_([{"line_id": "L1", "text": "Levothyroxine 50mcg", "frequency": "1-0-0"},
                       {"line_id": "L2", "text": "Ferrous sulfate 200mg", "frequency": "0-1-0"},
                       {"line_id": "L3", "text": "Calcium carbonate 500mg", "frequency": "0-0-1"}])
        lev = [a for a in b["alerts"] if "levothyroxine" in (a["name_a"], a["name_b"])]
        self.assertTrue(lev)
        for a in lev:
            self.assertNotEqual(a["grade"], "minor", a)

    def test_absorption_interval_per_pair(self):
        b = self.run_([{"line_id": "L1", "text": "Phenytoin 100mg", "frequency": "1-0-1"},
                       {"line_id": "L2", "text": "Aluminium hydroxide gel", "frequency": "1-1-1"}])
        a = self.pairs(b).get(frozenset(("aluminum hydroxide", "phenytoin")))
        self.assertIsNotNone(a)
        self.assertEqual(a["cap"]["rule"], "absorption_interval")
        self.assertIn("2 h", a["action_text"])
        b = self.run_([{"line_id": "L1", "text": "Ketoconazole 200mg", "frequency": "1-0-0"},
                       {"line_id": "L2", "text": "Famotidine 20mg", "frequency": "1-0-1"}])
        a = self.pairs(b).get(frozenset(("famotidine", "ketoconazole")))
        self.assertIsNotNone(a)
        self.assertNotEqual(a["grade"], "minor")  # separating the doses does not help: no cap
        self.assertIn("does not fix", a["action_text"])

    def test_antacid_gel_is_still_swallowed(self):
        b = self.run_([{"line_id": "L1", "text": "Aluminium Hydroxide Gel", "frequency": "1-1-1"}])
        self.assertEqual((b["resolved"][0]["form"], b["resolved"][0]["route"]), ("oral gel", "oral"))

    def test_clopilet_a_is_one_combination_line(self):
        b = self.run_([{"line_id": "L1", "text": "Clopilet A 75", "frequency": "0-1-0"}])
        self.assertEqual(sorted(i["name"] for i in b["resolved"][0]["ingredients"]), ["aspirin", "clopidogrel"])
        self.assertEqual(b["alerts"], [])  # two ingredients of one product are not a pair

    def test_gabagesic_gel_silenced_volitra_methyl_salicylate_kept(self):
        b = self.run_([{"line_id": "L1", "text": "Gabagesic Gel", "frequency": "1-0-1"},
                       {"line_id": "L2", "text": "Tramadol 50mg", "frequency": "1-0-1"}])
        self.assertEqual(b["alerts"], [])
        b = self.run_([{"line_id": "L1", "text": "Volitra Plus Gel", "frequency": "1-0-1"},
                       {"line_id": "L2", "text": "Warfarin 5mg", "frequency": "1-0-0"}])
        a = self.pairs(b).get(frozenset(("methyl salicylate", "warfarin")))
        self.assertIsNotNone(a)
        self.assertEqual(a["grade"], "moderate")

    def test_doxycycline_with_moisturex_no_alert(self):
        b = self.run_([{"line_id": "L1", "text": "Doxycycline 100mg", "frequency": "1-0-1"},
                       {"line_id": "L2", "text": "Moisturex Cream", "frequency": "1-0-1"}])
        self.assertEqual(b["alerts"], [])

    def test_kit_fluconazole_with_domperidone_context_rule(self):
        b = self.run_([{"line_id": "L1", "text": "Fas 3 Kit", "frequency": "stat"},
                       {"line_id": "L2", "text": "Pan D", "frequency": "1-0-0"}], {"age_years": 28})
        a = self.pairs(b).get(frozenset(("domperidone", "fluconazole")))
        self.assertIsNotNone(a)
        self.assertEqual(a["grade"], "major")
        self.assertIn("CTX-01", repr(a.get("grade_trail")))

    def test_three_drug_triple_whammy(self):
        b = self.run_([{"line_id": "L1", "text": "Ibuprofen 400mg", "frequency": "1-0-1"},
                       {"line_id": "L2", "text": "Telmisartan 40mg", "frequency": "1-0-0"},
                       {"line_id": "L3", "text": "Hydrochlorothiazide 12.5mg", "frequency": "1-0-0"}])
        self.assertIn("CR-RENAL-02", repr([a.get("rule_ids") for a in b["alerts"]]) + repr([a.get("id") for a in b["alerts"]]))

    def test_strength_from_product_name(self):
        b = self.run_([{"line_id": "L1", "text": "Rivaflo 2.5mg", "frequency": "1-0-1"},
                       {"line_id": "L2", "text": "Ecosprin 75", "frequency": "0-1-0"}])
        a = self.pairs(b).get(frozenset(("aspirin", "rivaroxaban")))
        self.assertIsNotNone(a)
        self.assertNotIn(a["grade"], ("contraindicated", "major"))

    def test_fenofibrate_rosuvastatin_never_alerts(self):
        """Vinay Bhardwaj, 14 Dec 2026: standard practice in India; no alert at any dose, written or not, nor in a combination."""
        def run(*lines):
            return self.run_([dict({"line_id": "L%d" % i}, **x) for i, x in enumerate(lines, 1)])
        key = frozenset(("fenofibrate", "rosuvastatin"))
        for ros in ({"text": "Rosuvastatin 40mg", "frequency": "0-0-1"}, {"text": "Rosuvastatin 10mg", "frequency": "0-0-1"},
                    {"text": "Rosuvastatin 40mg"}, {"text": "Rosuvastatin"}):
            b = run({"text": "Fenofibrate 160mg", "frequency": "1-0-0"}, ros)
            self.assertNotIn(key, self.pairs(b), ros)
            self.assertIn("owner_decision_no_alert", {d["reason"] for d in b["suppressed_pairs"]}, ros)
        for combo in ("Rosuvastatin 20 mg + Fenofibrate 160 mg", "Rosuvastatin 40 mg + Fenofibrate 160 mg"):
            self.assertNotIn(key, self.pairs(run({"text": combo, "frequency": "0-0-1"})), combo)
            self.assertNotIn(key, self.pairs(run({"text": combo, "frequency": "0-0-1"}, {"text": "Fenofibrate 160mg"})), combo)
        # flag off: the pair alerts again; gemfibrozil + rosuvastatin is untouched
        b = self.run_([{"line_id": "L1", "text": "Fenofibrate 160mg", "frequency": "1-0-0"},
                       {"line_id": "L2", "text": "Rosuvastatin 40mg", "frequency": "0-0-1"}],
                      grading_flags={"fenofibrate_rosuvastatin_no_alert": False})
        self.assertIn(key, self.pairs(b))
        b = run({"text": "Gemfibrozil 600mg", "frequency": "1-0-1"}, {"text": "Rosuvastatin 10mg", "frequency": "0-0-1"})
        self.assertIn(frozenset(("gemfibrozil", "rosuvastatin")), self.pairs(b))

    def test_signed_and_locked_floors_hold(self):
        b = self.run_([{"line_id": "L1", "text": "Clarithromycin 500mg", "frequency": "1-0-1"},
                       {"line_id": "L2", "text": "Colchicine 0.5mg", "frequency": "1-0-1"}])
        self.assertEqual(self.pairs(b)[frozenset(("clarithromycin", "colchicine"))]["grade"], "contraindicated")

    def test_every_alert_has_a_grade_trail(self):
        b = self.run_([{"line_id": "L1", "text": "Fluconazole 150mg", "frequency": "1-0-0"},
                       {"line_id": "L2", "text": "Warfarin 5mg", "frequency": "1-0-0"}])
        for a in b["alerts"]:
            self.assertTrue(a.get("grade_trail"), a["id"])

    def test_fluoxetine_lines_never_resolve_to_fluorouracil(self):
        def names(text, **extra):
            b = self.run_([dict({"line_id": "L1", "text": text, "frequency": "1-0-0"}, **extra)])
            return [i.get("name") for l in b.get("resolved", []) for i in l.get("ingredients", [])]
        self.assertEqual(names("Fluoxetine 20 mg"), ["fluoxetine"])
        self.assertEqual(names("Fluox 20 mg tab"), ["fluoxetine"])
        # "Fluo" is only a fluorouracil CREAM brand: a tablet or capsule line is no reading of it
        self.assertNotIn("fluorouracil", names("Fluo 20mg Tablet"))
        self.assertNotIn("fluorouracil", names("Fluo 20mg Capsule"))
        self.assertEqual(names("Fluo 20mg Tablet", generic="Fluoxetine"), ["fluoxetine"])
        self.assertEqual(names("Fluo cream"), ["fluorouracil"])
        self.assertEqual(names("Flu 20mg"), ["fluconazole"])


if __name__ == "__main__":
    unittest.main()
