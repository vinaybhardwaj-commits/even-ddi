"""Pass-through of the engine's per-line form_known/local_kind, alert_id, item status/start/stop,
line_id 1-128, byte-identical answers for old requests, stale ddi-pack-* cleanup after kill -9."""
import copy
import glob
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from api import core
from api import serve
from api.serve import load_service
from engine.emit import PROVENANCE_FIELDS
from engine.public import publish
from tests.test_api_r5 import ServeProcess, _free_port
from tests.test_api_support import FIXTURE, ROOT, FakeEngine, FakeResolver, real_table
from tests.grading_legacy import legacy

INFO = {"engine_version": "abc123", "resolver_version": "def456"}
FIX = os.path.join(ROOT, "tests", "fixtures")
ADDED_RESOLVED = ("item_status", "start", "stop", "form_known", "local_kind")


def post(svc, body):
    st, o, _ = svc.check(json.dumps(body).encode())
    return st, o


class ByteIdentical(unittest.TestCase):
    """30 requests without any new field: the answer equals the older answer (golden, made with 7afe5a4)
    once the added response fields are removed."""

    @classmethod
    def setUpClass(cls):
        cls.svc = load_service(FIXTURE, no_pin=True)

    @legacy

    def test_30_requests(self):
        reqs = json.load(open(os.path.join(FIX, "api_r6_requests.json")))
        gold = json.load(open(os.path.join(FIX, "api_r6_golden.json")))
        self.assertEqual(len(reqs), 30)
        n_alerts = 0
        for i, (b, (gst, gbody)) in enumerate(zip(reqs, gold)):
            st, o = post(self.svc, b)
            o.pop("timing_ms", None)
            o.pop("grading", None)  # added field: the grading-upgrade summary (flags, excluded lines, not assessed)
            o.pop("engine_version", None)  # the golden was made from an archive without .git
            gbody.pop("engine_version", None)
            if st == 200:
                self.assertIsInstance(o.pop("ungraded_pairs"), list)  # added field: the three-state output
                self.assertEqual(len(o.pop("minor_withheld_pairs")), o["minor_withheld"])  # added field: names them
                self.assertIsInstance(o.pop("dose_advice"), list)     # added field: patient-parameter dose advice
                o.pop("dose_advice_context", None)                    # added field: only where context was sent
            for a in gbody.get("alerts", []) + gbody.get("information", []) + gbody.get("suppressed_pairs", []):
                public = publish(a)                      # the golden holds the stored spelling of provenance
                a.update({k: public[k] for k in a})
            for u in o.get("unresolved", []):
                self.assertIsInstance(u.pop("did_you_mean"), list)
            for r in o.get("resolved", []):
                for k in ADDED_RESOLVED:
                    r.pop(k)
                if r["status"] == "unresolved":         # v1.0.1: the one field added to an unresolved line
                    self.assertIsInstance(r.pop("candidate_sets"), list)
            for a in o.get("alerts", []) + o.get("information", []) + o.get("suppressed_pairs", []):
                if "grade_basis" in a:
                    a.pop("grade_basis_ref")         # added field: beside the public grade_basis
                for k in PROVENANCE_FIELDS:             # added fields: on every interaction record, null when absent
                    if k != "text_basis" or "alert_id" not in a:  # alerts had text_basis before
                        a.pop(k)
                self.assertIsInstance(a.pop("table_fields"), dict)
                a.pop("merged_rows", None)
            for a in o.get("alerts", []) + o.get("information", []):
                self.assertRegex(a.pop("alert_id"), r"^a2-[0-9a-f]{16}$")
                n_alerts += 1
            self.assertEqual(st, gst, i)
            self.assertEqual(json.dumps(o, sort_keys=True), json.dumps(gbody, sort_keys=True), "request %d" % i)
        self.assertGreater(n_alerts, 5)


class AlertId(unittest.TestCase):
    def setUp(self):
        self.svc = load_service(FIXTURE, no_pin=True)

    def alerts(self, items, **kw):
        st, o = post(self.svc, dict(items=items, **kw))
        self.assertEqual(st, 200)
        return o

    def test_same_across_line_ids_order_and_present_in_information(self):
        a = self.alerts([{"text": "warfarin", "line_id": "a"}, {"text": "aspirin", "line_id": "b"}],
                        options={"include_minor": True})
        b = self.alerts([{"text": "aspirin", "line_id": "zz"}, {"text": "warfarin", "line_id": "q"}],
                        options={"include_minor": True})
        self.assertTrue(a["alerts"])
        self.assertEqual([x["alert_id"] for x in a["alerts"]], [x["alert_id"] for x in b["alerts"]])
        self.assertEqual([x["id"] for x in a["alerts"]], [x["id"] for x in b["alerts"]])
        for x in a["alerts"] + a["information"]:
            self.assertRegex(x["alert_id"], r"^a2-[0-9a-f]{16}$")
        # minor pairs carry it too (fake table with a minor row)
        svc = core.Service(FakeResolver(), MinorEngine(), FIXTURE, INFO)
        st, o = post(svc, {"items": [{"text": "warfarin"}, {"text": "aspirin"}], "options": {"include_minor": True}})
        self.assertTrue(o["information"])
        self.assertRegex(o["information"][0]["alert_id"], r"^a2-[0-9a-f]{16}$")

    def test_recipe(self):
        o = self.alerts([{"text": "warfarin"}, {"text": "aspirin"}])
        a = o["alerts"][0]
        fk = {r["line_id"]: r for r in o["resolved"]}
        tail = [fk[l][k] for l in (a["line_a"], a["line_b"]) for k in ("form_known", "local_kind")]
        import hashlib
        payload = json.dumps([2, a["mol_a"], a["mol_b"], a["grade"], a["action"], a["action_text"], a["form_condition"],
                              *tail],
                             ensure_ascii=False, separators=(",", ":"))
        self.assertEqual(a["alert_id"], "a2-" + hashlib.sha256(payload.encode()).hexdigest()[:16])

    def test_changes_with_content_not_with_provenance(self):
        base = {"mol_a": 1, "mol_b": 2, "grade": "major", "action": "avoid", "action_text": "t", "form_condition": ""}
        i0 = core.alert_id(base)
        for k, v in (("grade", "contraindicated"), ("action", "monitor"), ("action_text", "u"),
                     ("form_condition", "oral_only"), ("mol_b", 3), ("action", None)):
            self.assertNotEqual(core.alert_id(dict(base, **{k: v})), i0, k)
        same = dict(base, id="1-2", line_a="x", line_b="y", form_note="n", form_known=False, evidence=["e"],
                    mechanism="m", signed=True, grade_basis="g", rule_ids=["r"], policy_id="p", review_v=True)
        self.assertEqual(core.alert_id(same), i0)

    def test_form_known_and_local_kind_of_both_lines_change_it(self):
        base = {"mol_a": 1, "mol_b": 2, "grade": "major", "action": "avoid", "action_text": "t",
                "form_condition": "", "line_a": "x", "line_b": "y"}
        i0 = core.alert_id(base, {"x": {"form_known": True}, "y": {"form_known": True}})
        for lines in ({"x": {"form_known": False}, "y": {"form_known": True}},
                      {"x": {"form_known": True}, "y": {"form_known": False}},
                      {"x": {"form_known": True, "local_kind": "skin"}, "y": {"form_known": True}},
                      {"x": {"form_known": True}, "y": {"form_known": True, "local_kind": "eye"}}):
            self.assertNotEqual(core.alert_id(base, lines), i0, lines)
        # a line_id rename with the same per-line values keeps the id
        self.assertEqual(core.alert_id(dict(base, line_a="p", line_b="q"),
                                       {"p": {"form_known": True}, "q": {"form_known": True}}), i0)


class MinorEngine(FakeEngine):
    def check(self, lines, context=None):
        out = super().check(lines, context)
        for a in out["alerts"]:
            a["grade"] = "minor"
        return out


class ItemFields(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.svc = load_service(FIXTURE, no_pin=True)

    @legacy

    def test_echo_and_no_effect(self):
        items = [{"text": "warfarin"}, {"text": "aspirin"}]
        _, plain = post(self.svc, {"items": items})
        its = [dict(items[0], status="stopped", start="2026-01-02", stop="2026-01-09T10:30:00+05:30"),
               dict(items[1], status="prn", start="2026-01-02T08:00Z")]
        st, o = post(self.svc, {"items": its})
        self.assertEqual(st, 200)
        self.assertEqual([(r["item_status"], r["start"], r["stop"]) for r in o["resolved"]],
                         [("stopped", "2026-01-02", "2026-01-09T10:30:00+05:30"), ("prn", "2026-01-02T08:00Z", None)])
        self.assertTrue(all(r["status"] == "resolved" for r in o["resolved"]))  # resolver status untouched
        for k in ("alerts", "duplications", "unresolved", "suppressed_pairs", "pairs_checked"):
            self.assertEqual(o[k], plain[k], k)
        for s in ("active", "prn", "stopped", "planned", "held"):
            self.assertEqual(post(self.svc, {"items": [{"text": "warfarin", "status": s}]})[0], 200)

    def test_refused(self):
        for it in ({"status": "Active"}, {"status": "done"}, {"status": 1}, {"start": "02/01/2026"},
                   {"start": "2026-13-01"}, {"stop": "2026-02-30"}, {"start": 20260102}, {"stop": "2026-01-02 10:00"},
                   {"start": "2026-01-02T25:00"}, {"start": "2026-01-01\n"},
                   {"start": "2026-01-01T10:00+05:30\n"}, {"stop": "2026-01-01\n"},
                   {"start": "\uff12\uff10\uff12\uff16-01-01"}, {"stop": "2026-01-01T\uff11\uff10:00"}):
            st, o = post(self.svc, {"items": [dict(text="warfarin", **it)]})
            self.assertEqual(st, 400, it)
            self.assertIn("items[0].", o["error"])
        st, o = post(self.svc, {"items": [{"text": "w", "status": "x"}]})
        self.assertEqual(o["error"], "items[0].status must be one of active, prn, stopped, planned, held")
        st, o = post(self.svc, {"items": [{"text": "w", "stop": "x"}]})
        self.assertEqual(o["error"], "items[0].stop must be an ISO 8601 date or date-time")
        self.assertEqual(post(self.svc, {"items": [{"text": "w", "status": None, "start": None, "stop": None}]})[0], 200)

    def test_dates_not_in_request_log(self):
        from api.reqlog import RequestLog
        from tests.test_api_support import Keys, LiveServer
        keys = Keys()
        self.addCleanup(keys.cleanup)
        log = os.path.join(tempfile.mkdtemp(prefix="ddi-r6-"), "r.log")
        srv = LiveServer(self.svc, log=log, keys=keys)
        self.addCleanup(srv.stop)
        st, _ = srv.request("POST", "/v1/check", {"items": [{"text": "warfarin", "status": "prn",
                                                          "start": "2031-04-05", "stop": "2031-04-09T10:00Z"}]})
        self.assertEqual(st, 200)
        text = open(log).read()
        self.assertTrue(text.strip())
        self.assertNotIn("2031", text)


class LineId(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.svc = load_service(FIXTURE, no_pin=True)

    def test_bounds(self):
        for lid in ("a", "x" * 128, "ö/🙂 row"):
            self.assertEqual(post(self.svc, {"items": [{"text": "warfarin", "line_id": lid}]})[0], 200, lid)
        for lid in ("", "x" * 129, "x" * 5000):
            st, o = post(self.svc, {"items": [{"text": "warfarin", "line_id": lid}]})
            self.assertEqual(st, 400)
            self.assertEqual(o["error"], "items[0].line_id must be 1-128 characters")
        st, o = post(self.svc, {"items": [{"text": "warfarin", "line_id": 5}]})
        self.assertEqual((st, o["error"]), (400, "items[0].line_id must be a non-empty string"))


class FormKnownVsEngine(unittest.TestCase):
    table = FIXTURE

    @classmethod
    def setUpClass(cls):
        cls.svc = load_service(cls.table, no_pin=True)

    def test_per_line_equals_engine_check(self):
        items = [{"text": "warfarin"}, {"text": "aspirin"}, {"text": "timolol"}, {"text": "timolol eye drops"},
                 {"text": "tramadol", "form": "tablet"}, {"text": "sertraline", "route": "oral"}, {"text": "zzqxv"},
                 {"text": "amiodarone", "form": "injection"}, {"text": "digoxin"}]
        st, o = post(self.svc, {"items": items})
        self.assertEqual(st, 200)
        its = {"L%d" % i: x for i, x in enumerate(items)}  # r8: lines are built as the API builds them (form_source)
        lines = []
        for r in o["resolved"]:
            if r["status"] == "resolved":
                f, rt, fs = core.Service.line_form_fields(r, its[r["line_id"]])
                lines.append({"line_id": r["line_id"], "ingredients": r["ingredients"], "form": f, "route": rt,
                              "dose": None, "form_source": fs})
        eng = {d["line_id"]: d for d in self.svc.engine.check(lines)["lines"]}
        seen = set()
        for r in o["resolved"]:
            if r["status"] == "resolved":
                self.assertIs(r["form_known"], eng[r["line_id"]]["form_known"])
                self.assertEqual(r["local_kind"], eng[r["line_id"]]["local_kind"])
                seen.add(r["form_known"])
            else:
                self.assertIsNone(r["form_known"])
                self.assertIsNone(r["local_kind"])
        self.assertTrue(seen)

    def test_fake_engine_lines_by_line_id(self):
        class E(FakeEngine):
            def check(self, lines, context=None):
                out = super().check(lines, context)
                out["lines"] = [{"line_id": l["line_id"], "form_known": l["line_id"] == "b", "local_kind": "eye" if l["line_id"] == "b" else None}
                                for l in lines]
                return out
        svc = core.Service(FakeResolver(), E(), FIXTURE, INFO)
        st, o = post(svc, {"items": [{"text": "warfarin", "line_id": "a"}, {"text": "aspirin", "line_id": "b"}]})
        self.assertEqual([(r["line_id"], r["form_known"], r["local_kind"]) for r in o["resolved"]],
                         [("a", False, None), ("b", True, "eye")])


_REAL, _WHY = real_table()


@unittest.skipUnless(_REAL, _WHY)
class FormKnownVsEngineReal(FormKnownVsEngine):
    table = _REAL


@unittest.skipUnless(_REAL, _WHY)
class AlertIdGelVsTablet(unittest.TestCase):
    """review finding (a): a topical (fail-safe) alert and a systemic alert of the same pair must not share an id."""

    def test_gel_vs_tablet(self):
        svc = load_service(_REAL, no_pin=True)
        st, o = post(svc, {"items": [{"text": "diclofenac gel", "line_id": "r1"},
                                     {"text": "warfarin 5 mg tab", "line_id": "r2"},
                                     {"text": "diclofenac 50 mg tab", "line_id": "r3"}]})
        self.assertEqual(st, 200)
        by = {frozenset((a["line_a"], a["line_b"])): a for a in o["alerts"]}
        gel, tab = by.get(frozenset(("r1", "r2"))), by.get(frozenset(("r2", "r3")))
        if gel is None or tab is None:
            self.skipTest("this table has no diclofenac-warfarin alert for both lines")
        self.assertEqual((gel["mol_a"], gel["mol_b"]), (tab["mol_a"], tab["mol_b"]))
        self.assertNotEqual(gel["form_known"], tab["form_known"])
        self.assertNotEqual(gel["alert_id"], tab["alert_id"])


class StaleTempFolders(ServeProcess):
    def test_kill9_then_restart_leaves_one_folder(self):
        pack = self.build_pack()
        pat = os.path.join(self.tmpdir, "ddi-pack-*")
        port = _free_port()
        p = self.start(port, pack)
        self.wait_listening(port, p)
        self.assertEqual(len(glob.glob(pat)), 1)
        p.kill()
        p.wait()
        self.assertEqual(len(glob.glob(pat)), 1)  # kill -9 leaves it
        port2 = _free_port()
        q = self.start(port2, pack)
        self.wait_listening(port2, q)
        folders = glob.glob(pat)
        self.assertEqual(len(folders), 1)  # the dead one was reaped, only the live one stays
        self.assertTrue(os.path.exists(os.path.join(folders[0], serve.PID_FILE)))
        # a third server starting while the second is alive never touches the live folder
        live = folders[0]
        port3 = _free_port()
        r = self.start(port3, pack)
        self.wait_listening(port3, r)
        self.assertTrue(os.path.isdir(live))
        self.assertEqual(len(glob.glob(pat)), 2)
        for x in (q, r):
            x.send_signal(signal.SIGTERM)
            self.assertEqual(x.wait(timeout=15), 0)
        self.assertEqual(glob.glob(pat), [])

    def test_live_server_without_owner_pid_keeps_its_folder(self):
        pack = self.build_pack()
        pat = os.path.join(self.tmpdir, "ddi-pack-*")
        port = _free_port()
        p = self.start(port, pack)
        self.wait_listening(port, p)
        (live,) = glob.glob(pat)
        os.remove(os.path.join(live, serve.PID_FILE))  # what a older server's folder looks like
        old = time.time() - 11 * 60
        os.utime(live, (old, old))
        port2 = _free_port()
        q = self.start(port2, pack)
        self.wait_listening(port2, q)
        self.assertTrue(os.path.isdir(live))
        self.assertEqual(len(glob.glob(pat)), 2)
        for x in (p, q):
            x.send_signal(signal.SIGTERM)
            x.wait(timeout=15)


class ReapUnit(unittest.TestCase):
    def test_reap(self):
        tmp = tempfile.mkdtemp(prefix="ddi-r6-reap-")
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        def mk(name, owner):
            d = os.path.join(tmp, name)
            os.mkdir(d)
            if owner is not None:
                open(os.path.join(d, serve.PID_FILE), "w").write(owner)
            return d
        d_dead = mk("ddi-pack-dead", "%d -\n" % dead.pid)
        d_live = mk("ddi-pack-live", "%d %s\n" % (os.getpid(), serve._proc_start(os.getpid()) or "-"))
        d_reused = mk("ddi-pack-reused", "%d 1\n" % os.getpid())  # same pid, different start time: a reused pid
        d_new_nopid = mk("ddi-pack-fresh", None)
        d_old_nopid = mk("ddi-pack-old", None)  # older than any grace: still kept (no readable owner.pid)
        d_bad = mk("ddi-pack-bad", "garbage\n")
        old = time.time() - 3600
        os.utime(d_old_nopid, (old, old))
        d_other = mk("other-folder", "%d -\n" % dead.pid)
        removed = serve.reap_stale_temp_dirs(tmp)
        self.assertEqual(sorted(os.path.basename(x) for x in removed),
                         sorted(["ddi-pack-dead"] + (["ddi-pack-reused"] if serve._proc_start(os.getpid()) else [])))
        for d in (d_live, d_new_nopid, d_old_nopid, d_bad, d_other):
            self.assertTrue(os.path.isdir(d), d)


if __name__ == "__main__":
    unittest.main()
