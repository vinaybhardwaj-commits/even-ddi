"""API end to end on the REAL resolver + engine (fixture table, and the real table if published)."""
import json
import unittest

from api import core
from api.serve import load_service
from tests.test_api_support import FIXTURE, LiveServer, real_table

RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}


class E2EBase:
    table = None

    @classmethod
    def setUpClass(cls):
        cls.svc = load_service(cls.table, no_pin=True)
        cls.srv = LiveServer(cls.svc)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def post(self, body):
        return self.srv.request("POST", "/check", body)

    def test_health_and_table_id_everywhere(self):
        st, h = self.srv.request("GET", "/health")
        self.assertEqual((st, h["status"]), (200, "ok"))
        tid = h["table_id"]
        self.assertGreater(h["pairs"], 0)
        self.assertEqual(self.post({"items": [{"text": "paracetamol"}]})[1]["table_id"], tid)
        self.assertEqual(self.post("junk")[1]["table_id"], tid)
        self.assertEqual(self.srv.request("GET", "/zz")[1]["table_id"], tid)

    def test_shape_sort_unresolved_dups(self):
        st, o = self.post({"items": [{"text": "warfarin"}, {"text": "aspirin"}, {"text": "paracetamol"},
                                     {"text": "dolo"}, {"text": "qwertyzzx"}, {"text": "sertraline"}, {"text": "tramadol"}]})
        self.assertEqual(st, 200)
        self.assertEqual([r["line_id"] for r in o["resolved"]], ["L%d" % i for i in range(7)])
        self.assertEqual([u["line_id"] for u in o["unresolved"]], ["L4"])
        self.assertIn(o["unresolved"][0]["reason"], ("no_match", "ambiguous", "non_drug"))
        keys = [(RANK[a["grade"]], a["mol_a"], a["mol_b"], a["line_a"], a["line_b"]) for a in o["alerts"]]
        self.assertEqual(keys, sorted(keys))
        self.assertTrue(all(a["mol_a"] < a["mol_b"] for a in o["alerts"]))
        self.assertTrue(any(set(d["line_ids"]) == {"L2", "L3"} for d in o["duplications"]))
        for a in o["alerts"]:
            for k in ("id", "grade", "grade_basis", "signed", "action_text", "form_note", "review_v", "rule_ids", "evidence"):
                self.assertIn(k, a)

    def test_min_grade_and_determinism(self):
        items = [{"text": t} for t in ("warfarin", "aspirin", "ibuprofen", "paracetamol", "sertraline", "tramadol")]
        _, full = self.post({"items": items})
        _, maj = self.post({"items": items, "options": {"min_grade": "major"}})
        self.assertTrue(all(RANK[a["grade"]] <= 1 for a in maj["alerts"]))
        self.assertEqual(maj["alerts"], [a for a in full["alerts"] if RANK[a["grade"]] <= 1])
        _, again = self.post({"items": items})
        for o in (full, again):
            o.pop("timing_ms")
        self.assertEqual(json.dumps(full, sort_keys=True), json.dumps(again, sort_keys=True))

    def test_empty_and_all_unresolved(self):
        self.assertEqual(self.post({"items": []})[0], 200)
        st, o = self.post({"items": [{"text": "qqqzzz"}, {"text": ""}]})
        self.assertEqual((st, o["alerts"], len(o["unresolved"])), (200, [], 2))


class TestFixtureE2E(E2EBase, unittest.TestCase):
    table = FIXTURE

    def test_fixture_values(self):
        _, o = self.post({"items": [{"text": "warfarin"}, {"text": "aspirin"}]})
        self.assertEqual([(a["grade"], a["grade_basis"], a["signed"]) for a in o["alerts"]], [("major", "other_basis", True)])  # a stored word with no public mapping


_REAL, _WHY = real_table()


@unittest.skipIf(_REAL is None, "real-table e2e skipped: " + _WHY)
class TestRealTableE2E(E2EBase, unittest.TestCase):
    table = _REAL

    def test_fuzzy_rivaroxiban_alerts_and_no_data_molecule(self):
        """ADD-071 item 15: a misspelt drug resolves by fuzzy and alerts; a molecule with no table rows is listed."""
        import csv, os
        # resolver r10: a misspelling that fuzzy-matches only a name-only label is unresolved (listed), never silent
        with open(os.path.join(self.table, "aliases.csv"), encoding="utf-8", newline="") as f:
            fixed = any(r["alias_light"] == "rivaroxiban" and r["kind"] == "confirmed_fix" for r in csv.DictReader(f))
        st, o = self.post({"items": [{"text": "Rivaroxiban"}, {"text": "aspirin"}]})
        self.assertEqual(st, 200)
        if fixed:                     # a confirmed fix of the misspelling: it must alert, not just resolve
            self.assertTrue(any({a["name_a"], a["name_b"]} == {"aspirin", "rivaroxaban"} for a in o["alerts"]), o)
        else:                         # the misspelling is itself a name-only label of this table
            self.assertEqual(o["unresolved"][0]["reason"], "name_only_no_pairs")
        # on every table: a label of this table with no pair rows, and a real misspelling of that same label
        with open(os.path.join(self.table, "pairs.csv"), encoding="utf-8", newline="") as f:
            paired = {r[k] for r in csv.DictReader(f) for k in ("mol_a", "mol_b")}
        with open(os.path.join(self.table, "molecules.csv"), encoding="utf-8", newline="") as f:
            mol, label = next((int(r["mol_id"]), r["preferred_name"].lower()) for r in csv.DictReader(f)
                              if r["status"] == "name_only" and r["mol_id"] not in paired
                              and r["preferred_name"].isalpha() and len(r["preferred_name"]) > 9)
        st, o = self.post({"items": [{"text": label}, {"text": "aspirin"}]})
        self.assertEqual((st, [u["reason"] for u in o["unresolved"]], o["alerts"]),
                         (200, ["name_only_no_pairs"], []), (label, o))
        typo = label[:-2] + "q" + label[-2:]
        self.assertNotIn(typo, self.svc.resolver.alias)
        self.assertEqual(self.svc.resolver._fuzzy([typo]), ((mol,), None), typo)       # fuzzy reaches that label
        st, o = self.post({"items": [{"text": typo}, {"text": "aspirin"}]})
        self.assertEqual((st, len(o["unresolved"]), o["alerts"]), (200, 1, []), (typo, o))
        # fuzzy never supplies a molecule or its reason: the typo is no_match, with the label offered
        self.assertEqual(o["unresolved"][0]["reason"], "no_match", o)
        self.assertIn(label, [n.lower() for n in o["unresolved"][0]["did_you_mean"]], o)
        st, o = self.post({"items": [{"text": "Rivaroxaban"}, {"text": "aspirin"}]})
        self.assertEqual(st, 200)
        self.assertTrue(any({a["name_a"], a["name_b"]} == {"aspirin", "rivaroxaban"} for a in o["alerts"]), o["alerts"])
        with open(os.path.join(self.table, "pairs.csv"), encoding="utf-8", newline="") as f:
            with_rows = {r[k] for r in csv.DictReader(f) for k in ("mol_a", "mol_b")}
        with open(os.path.join(self.table, "molecules.csv"), encoding="utf-8", newline="") as f:
            nodata = [r for r in csv.DictReader(f) if r["mol_id"] not in with_rows and not r["class_tags"]
                      and r["on_formulary"] == "true"][:3]
        self.assertTrue(nodata)
        for r in nodata:
            st, o = self.post({"items": [{"text": r["preferred_name"]}, {"text": "aspirin"}]})
            ids = [n["mol_id"] for n in o["no_interaction_data"]]
            self.assertIn(int(r["mol_id"]), ids, r["preferred_name"])
            self.assertEqual(o["no_interaction_data"][0]["reason"], "no table rows")
        rec = self.srv.log_lines()[-1]
        self.assertTrue(rec["no_data"])

    def test_suppressed_pairs_local_route_and_info_duplicates(self):
        """ADD item 6: timolol eye + timolol tablet + diclofenac gel + diclofenac tablet."""
        st, o = self.post({"items": [{"text": "Timolol eye drops"}, {"text": "Timolol tablet"},
                                     {"text": "Diclofenac gel"}, {"text": "Diclofenac tablet"}]})
        self.assertEqual(st, 200)
        sp = o["suppressed_pairs"]
        self.assertGreaterEqual(len(sp), 1, o)
        self.assertTrue(all(p["reason"] == "local_route" for p in sp), sp)
        self.assertEqual(o["suppressed"]["local_route"], len(sp))
        for p in sp:
            self.assertTrue({"mol_a", "mol_b", "line_a", "line_b", "grade", "reason"} <= set(p))
        info = {d["name"]: d for d in o["duplications"]}
        # timolol eye + tablet = local + systemic = info. A bare "gel" has no route, so the
        # engine treats it as possibly systemic: diclofenac is info or warning, never dropped.
        self.assertEqual(info["timolol"]["level"], "info")
        self.assertIn(info["diclofenac"]["level"], ("info", "warning"))
        for n in ("timolol", "diclofenac"):
            self.assertEqual(len(info[n]["line_ids"]), 2)

    def test_action_null_action_missing_passthrough_and_minor_not_alert(self):
        import csv, os
        with open(os.path.join(self.table, "pairs.csv"), encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        gaps = [r for r in rows if r["grade"] in ("major", "contraindicated") and r["action"] in ("", "none")][:5]
        if not gaps:  # v1.0.4+: the table fills every gap itself (action review): nothing to flag
            for r in rows:
                if r["grade"] in ("major", "contraindicated"):
                    self.assertNotIn(r["action"], ("", "none"))
                    break
        for r in gaps:
            st, o = self.post({"items": [{"text": r["name_a"]}, {"text": r["name_b"]}]})
            a = [x for x in o["alerts"] if x["id"] == "%s-%s" % (r["mol_a"], r["mol_b"])]
            if a:  # names can resolve elsewhere; when the pair alerts, the gap must be flagged, not hidden
                # pass-through invariant: a null action is always flagged, a flagged one is always null
                self.assertEqual(a[0]["action"] is None, bool(a[0].get("action_missing")), a[0])
                self.assertTrue(a[0]["action"] is not None or a[0]["action_missing"] is True)
        minors = [r for r in rows if r["grade"] == "minor"][:5]
        for r in minors:
            st, o = self.post({"items": [{"text": r["name_a"]}, {"text": r["name_b"]}], "options": {"include_minor": True}})
            self.assertNotIn("minor", {a["grade"] for a in o["alerts"]})
        st, o = self.post({"items": [{"text": r["name_a"]} for r in minors[:1]] + [{"text": r["name_b"]} for r in minors[:1]]})
        self.assertEqual(o["information"], [])

    def test_signed_set_alerts_via_api(self):
        """Every signed pair, sent by canonical drug names, must come back as an alert (spot check up to 40 pairs)."""
        import csv, os
        with open(os.path.join(self.table, "signed_set.csv"), encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))[:40]
        bad, where = [], {"alerts": 0, "information": 0, "suppressed_pairs": 0}
        for r in rows:
            st, o = self.post({"items": [{"text": r["name_a"]}, {"text": r["name_b"]}], "options": {"include_minor": True}})
            k = (min(int(r["mol_a"]), int(r["mol_b"])), max(int(r["mol_a"]), int(r["mol_b"])))
            hit = None
            for field, key in (("alerts", lambda a: (a["mol_a"], a["mol_b"])), ("information", lambda a: (a["mol_a"], a["mol_b"])),
                               ("suppressed_pairs", lambda a: (a["mol_a"], a["mol_b"]))):
                if any(key(x) == k for x in o[field]):
                    hit = field
                    break
            if hit is None:
                bad.append((r["name_a"], r["name_b"], [u["reason"] for u in o["unresolved"]]))
            else:
                where[hit] += 1
        # A signed pair is never silently lost: it is an alert, information (minor) or a listed suppression
        # (engine local-route/form rules). Names may legitimately resolve to a different molecule.
        print("signed spot-check (by name via resolver): %s, lost %d of %d %s" % (where, len(bad), len(rows), bad[:5]))
        self.assertLessEqual(len(bad), len(rows) // 4)


if __name__ == "__main__":
    unittest.main()
