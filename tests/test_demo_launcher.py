"""The one-command demo: table discovery, download (mocked, no network), checksum refusal, ports, the key, start and
stop. Tests that need the released table are skipped when it is not on this machine."""
import io
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest import mock

from ddi_checker.demo import launcher, table
from ddipack import build as pack_build

REPO = Path(__file__).resolve().parents[1]
FIXTURE = REPO / "tests" / "fixtures" / "pack_table"


def released_pack():
    """Only a table the run was given (DDI_TABLE_DIR naming the .ddipack, or DDI_TABLE), so that the counts of a
    run without a table are the same on every computer."""
    for p in (os.environ.get("DDI_TABLE_PACK"), os.environ.get("DDI_TABLE")):
        if p and Path(p).is_file() and Path(p).name == table.PACK_NAME:
            return Path(p)
    return None


PACK = released_pack()
NEEDS_PACK = unittest.skipIf(PACK is None, "needs the released table: set DDI_TABLE_DIR to the .ddipack file")


def fixture_pack(folder):
    """A small, valid pack that is NOT the released table."""
    out = Path(folder) / table.PACK_NAME
    pack_build.build(str(FIXTURE), str(out), commit="testcommit")
    return out


def fetch(url, body=None):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                 headers={} if body is None else {"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def items(*texts):
    return [{"line_id": "L%d" % n, "text": t} for n, t in enumerate(texts)]


class Tmp(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)


class TestDiscovery(Tmp):
    def put(self, *parts):
        p = self.tmp.joinpath(*parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
        return p

    def test_order(self):
        flag, env = self.put("flag.ddipack"), self.put("env.ddipack")
        cached, data = self.put("cache", table.PACK_NAME), self.put("root", "data", table.PACK_NAME)
        kw = {"cache_dir": self.tmp / "cache", "root": self.tmp / "root"}
        self.assertEqual(table.find_table(str(flag), {"DDI_TABLE": str(env)}, **kw), (flag, "--table"))
        self.assertEqual(table.find_table(None, {"DDI_TABLE": str(env)}, **kw), (env, "DDI_TABLE"))
        self.assertEqual(table.find_table(None, {}, **kw), (cached, "cache folder"))
        cached.unlink()
        self.assertEqual(table.find_table(None, {}, **kw), (data, "data folder"))
        data.unlink()
        self.assertEqual(table.find_table(None, {}, **kw), (None, None))

    def test_named_table_that_is_missing_is_not_replaced(self):
        self.put("cache", table.PACK_NAME)
        for args in ((str(self.tmp / "no"), {}), (None, {"DDI_TABLE": str(self.tmp / "no")})):
            with self.assertRaises(table.Refused):
                table.find_table(*args, cache_dir=self.tmp / "cache", root=self.tmp)

    def test_cache_dir_per_system(self):
        h = self.tmp
        self.assertEqual(table.default_cache_dir({}, "linux", h), h / ".cache" / "ddi-checker")
        self.assertEqual(table.default_cache_dir({}, "darwin", h), h / "Library" / "Caches" / "ddi-checker")
        self.assertEqual(table.default_cache_dir({"LOCALAPPDATA": str(h / "L")}, "win32", h), h / "L" / "ddi-checker")
        self.assertEqual(table.default_cache_dir({"DDI_CACHE_DIR": str(h / "c")}, "linux", h), h / "c")


class TestChecksum(Tmp):
    def test_other_table_is_refused_in_one_sentence(self):
        p = fixture_pack(self.tmp)
        with self.assertRaises(table.Refused) as c:
            table.verify(p)
        self.assertIn("does not match the released checksum", str(c.exception))
        self.assertNotIn("\n", str(c.exception))

    def test_launcher_refuses_it_and_a_damaged_file(self):
        p = fixture_pack(self.tmp)
        for damage in (False, True):
            if damage:
                with open(p, "r+b") as f:
                    f.seek(200)
                    f.write(b"damage")
            r = subprocess.run([sys.executable, "-m", "ddi_checker.demo", "--table", str(p), "--port", "0"],
                               cwd=str(REPO), capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertIn("does not match the released checksum", r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertNotIn("Demo page:", r.stdout)

    def test_missing_checksum_file(self):
        p = fixture_pack(self.tmp)
        Path(str(p) + ".sha256").unlink()
        with self.assertRaises(table.Refused) as c:
            table.verify(p)
        self.assertIn("is missing", str(c.exception))


class FakeResponse(io.BytesIO):
    def __init__(self, data, length=None):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data) if length is None else length)}


class TestDownload(Tmp):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {table.BASE_URL_ENV: ""})
        env.start()
        self.addCleanup(env.stop)
        src = self.tmp / "release"
        src.mkdir()
        self.pack = fixture_pack(src)
        self.asked = []
        self.cache = self.tmp / "cache"

    def opener(self, short=False):
        def open_(req, timeout=None):
            self.asked.append(req.full_url)
            data = (self.pack.parent / req.full_url.rsplit("/", 1)[1]).read_bytes()
            return FakeResponse(data, len(data) + 10 if short else None)
        return open_

    def content(self):
        side = Path(str(self.pack) + ".sha256").read_text()
        return re.search(r"content_sha256 ([0-9a-f]{64})", side).group(1)

    def test_download_address_is_exactly_the_table_release(self):
        want = ("https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/"
                "table-ddi-table-v1.1.4b-2933a696/")
        self.assertEqual(table.BASE_URL, want)
        self.assertEqual(table.base_url({}), want)
        with mock.patch.dict(os.environ, {table.BASE_URL_ENV: ""}):
            with self.assertRaises(table.Refused):
                table.download(self.cache, out=lambda s: None, opener=self.opener())
        self.assertEqual(self.asked[0], want + "ddi-table-v1.1.4b-2933a696.ddipack.sha256")
        self.assertEqual(self.asked[1], want + "ddi-table-v1.1.4b-2933a696.ddipack")

    def test_download_address_can_be_overridden(self):
        other = "http://127.0.0.1:9/mirror"
        with mock.patch.dict(os.environ, {table.BASE_URL_ENV: other}):
            with self.assertRaises(table.Refused):
                table.download(self.cache, out=lambda s: None, opener=self.opener())
        self.assertEqual([u.rsplit("/", 1)[0] for u in self.asked], [other, other])

    def test_good_download_is_kept_and_announced(self):
        said = []
        with mock.patch.object(table, "CONTENT_SHA256", self.content()):
            got = table.download(self.cache, out=said.append, opener=self.opener())
        self.assertEqual(got, self.cache / table.PACK_NAME)
        self.assertEqual(sorted(x.name for x in self.cache.iterdir()), [table.PACK_NAME, table.PACK_NAME + ".sha256"])
        self.assertEqual(sorted(self.asked), [table.BASE_URL + table.PACK_NAME, table.BASE_URL + table.PACK_NAME + ".sha256"])
        self.assertTrue(any(str(got) in s for s in said))
        self.assertTrue(any(table.BASE_URL in s for s in said))

    def test_wrong_content_keeps_nothing(self):
        with self.assertRaises(table.Refused) as c:
            table.download(self.cache, out=lambda s: None, opener=self.opener())
        self.assertIn("nothing was kept", str(c.exception))
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_cut_connection_and_no_internet(self):
        def offline(req, timeout=None):
            raise urllib.error.URLError("network is unreachable")
        for opener in (self.opener(short=True), offline):
            with self.assertRaises(table.Refused) as c:
                table.download(self.cache, out=lambda s: None, opener=opener)
            self.assertIn("The download failed", str(c.exception))
            self.assertEqual(list(self.cache.iterdir()), [])

    def test_a_found_table_is_never_downloaded(self):
        a = launcher.parse_args(["--cache-dir", str(self.cache), "--table", str(self.pack), "--port", "0"])
        with mock.patch.object(table, "download", side_effect=AssertionError("downloaded")):
            with mock.patch("builtins.print"), self.assertRaises(table.Refused):
                launcher.run(a, threading.Event())

    def test_no_download_flag(self):
        a = launcher.parse_args(["--cache-dir", str(self.cache), "--no-download"])
        with mock.patch.object(table, "repo_root", return_value=self.tmp), mock.patch.dict(os.environ, {"DDI_TABLE": ""}):
            with self.assertRaises(table.Refused) as c:
                launcher.run(a, threading.Event())
        self.assertIn("--no-download", str(c.exception))


class TestPortAndKey(unittest.TestCase):
    def test_next_free_port(self):
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen(1)
            taken = busy.getsockname()[1]
            srv = launcher.bind_page("127.0.0.1", taken, BaseHTTPRequestHandler)
            try:
                self.assertGreater(srv.server_address[1], taken)
                self.assertEqual(srv.server_address[0], "127.0.0.1")
            finally:
                srv.server_close()

    def test_keys_are_random_and_checked(self):
        a, b = launcher.MemoryKeys(), launcher.MemoryKeys()
        self.assertNotEqual(a.key, b.key)
        self.assertEqual(a.authenticate(a.key), "demo")
        for bad in (b.key, "", None, a.key + "x"):
            self.assertIsNone(a.authenticate(bad))

    def test_all_interfaces_refused_outside_container(self):
        with mock.patch.dict(os.environ, {"DDI_IN_CONTAINER": ""}):
            with self.assertRaises(table.Refused):
                launcher.run(launcher.parse_args(["--host", "0.0.0.0"]), threading.Event())


class TestRuleStatus(unittest.TestCase):
    def test_signed_rules_fire_and_the_old_word_is_refused(self):
        from ddi_checker.demo import v2
        from ddi_checker.demo.v2rules import engine, schema
        rules = v2.load_rules()
        rule = next(r for r in rules["rules"] if r["rule_id"] == "R-DIG-01")
        signed = schema.sign_rule(rule, "reviewer", "2026-12-03")
        self.assertEqual(signed["status"], "SIGNED")
        self.assertEqual(schema.rule_errors(signed), [])
        answer = {"resolved": [{"line_id": "L%d" % n, "status": "resolved", "ingredients": [{"mol_id": m}]}
                               for n, m in enumerate((254, 47))],
                  "alerts": [{"mol_a": 47, "mol_b": 254, "grade": "major"}]}
        for status, fires in (("SIGNED", 1), ("V_SIGNED", 0), ("DRAFT", 0)):
            one = dict(rules, rules=[dict(signed, status=status)])
            got = engine.evaluate(one, {"items": []}, answer)["advisories"]
            self.assertEqual(len(got), fires, status)
        self.assertNotIn("v14", rules["tag_source"])


@NEEDS_PACK
class TestRunningDemo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.demo = launcher.Demo(PACK, port=0).start()
        cls.url = "http://127.0.0.1:%d" % cls.demo.port

    @classmethod
    def tearDownClass(cls):
        cls.demo.stop()
        cls.demo.stop()

    def check(self, *texts):
        status, body = fetch(self.url + "/api/check", {"items": items(*texts), "options": {"include_minor": True}})
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def advise(self, texts, patient=None):
        answer = self.check(*texts)
        status, body = fetch(self.url + "/api/v2/advise", {"items": items(*texts), "v1_answer": answer,
                                                           "options": {"include_minor": True}, "patient": patient})
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def test_loopback_only(self):
        self.assertEqual(self.demo.page.server_address[0], "127.0.0.1")
        self.assertEqual(self.demo.checker.server_address[0], "127.0.0.1")

    def test_page_footer_data_and_key_never_sent(self):
        seen = b""
        for path in ("/", "/app.js", "/style.css", "/examples.json", "/v2examples.json", "/v1/version", "/v1/health", "/api/formulary"):
            status, body = fetch(self.url + path)
            self.assertEqual(status, 200, path)
            seen += body
        self.assertIn(b'id="f-table"', seen)
        self.assertEqual(json.loads(fetch(self.url + "/v1/version")[1])["table_version"], table.TABLE_ID)
        self.assertNotIn(self.demo.keys.key.encode(), seen)

    def test_only_listed_files(self):
        for path in ("/server.py", "/../launcher.py", "/static/../table.py", "/v2rules/rules_draft.json", "/v1/resolve"):
            self.assertEqual(fetch(self.url + path)[0], 404, path)

    def test_checker_needs_the_key(self):
        url = "http://127.0.0.1:%d/v1/check" % self.demo.checker.server_address[1]
        self.assertEqual(fetch(url, {"items": items("warfarin")})[0], 401)

    def test_formulary_is_the_release_table(self):
        rows = json.loads(fetch(self.url + "/api/formulary")[1])
        self.assertEqual(rows, table.formulary(PACK))
        self.assertGreater(len(rows), 1000)

    def test_all_page_examples_give_the_recorded_alerts(self):
        doc = json.loads(fetch(self.url + "/examples.json")[1])
        for e in doc["examples"]:
            runs = [(e["new"], e["active"], e["expected_whole_list"])] if e["tab"] == "ip" else \
                [(None, v["items"], v["expected"]) for v in e["variants"]]
            for new, rows, want in runs:
                rows = ([new] if new else []) + rows
                body = {"items": [dict(r, line_id="L%d" % n) for n, r in enumerate(rows)],
                        "options": {"include_minor": True}}
                got = json.loads(fetch(self.url + "/api/check", body)[1])
                pairs = lambda alerts: sorted((a["grade"], tuple(sorted(a.get("pair") or [a["name_a"], a["name_b"]])))
                                              for a in alerts)
                self.assertEqual(pairs(got["alerts"]), pairs(want["alerts"]), "example %s" % e["id"])

    def test_v2_combination_note(self):
        out = self.advise(["Tab Ramipril 5mg", "Tab Furosemide 40mg", "Tab Ibuprofen 400mg"])
        self.assertIn(("combination", "major"), [(a["kind"], a["level"]) for a in out["advice"]])
        self.assertTrue(any("label-reading model is not available" in n for n in out["notes"]))

    def test_v2_draft_rule_note_uses_patient_details(self):
        texts = ["Tab Warfarin 5mg", "Tab Clarithromycin 500mg"]
        self.assertEqual([a for a in self.advise(texts)["advice"] if a["kind"] == "draft_rule"], [])
        got = [a for a in self.advise(texts, {"age": 80})["advice"] if a["kind"] == "draft_rule"]
        self.assertEqual([a["evidence"][0]["where"] for a in got], ["R-WAR-01"])

    def test_v2_no_entry_note(self):
        out = self.advise(["Tab Paracetamol 500", "Tab Cetirizine 10"])
        self.assertEqual([a["kind"] for a in out["advice"]], ["no_table_entry"])

    def kinds(self, texts, patient=None):
        return [(a["kind"], a["level"], sorted(a["molecules"])) for a in self.advise(texts, patient)["advice"]]

    def test_v2_preview_pairs_without_data(self):
        self.assertEqual(self.kinds(["salbutamol", "warfarin"]),
                         [("no_table_entry", "note", ["albuterol", "warfarin"])])
        self.assertEqual(self.kinds(["thyroxine", "ferrous ascorbate 100 mg+folic acid 1.5 mg"]),
                         [("no_table_entry", "note", ["ferrous ascorbate", "levothyroxine"]),
                          ("not_enough_data", "note", ["folic acid", "levothyroxine"])])

    def test_v2_preview_patient_rules(self):
        for texts, patient, rule in ((["azithromycin", "formoterol"], {"age": 67, "potassium": 3.2, "qtc_ms": 480},
                                      "R-QT-01"),
                                     (["etoricoxib 60 mg", "telmisartan"], {"age": 74, "egfr": 25}, "R-TW-02")):
            got = self.advise(texts, patient)["advice"]
            self.assertEqual([(a["level"], a["evidence"][0]["where"]) for a in got], [("major", rule)])

    def test_v2_preview_combinations(self):
        for texts, tag, words in ((["tramadol", "clonazepam", "pregabalin"], "cns_depressant", "3 CNS-depressant drugs"),
                                  (["rivaroxaban", "clopidogrel", "diclofenac"], "bleeding", "raise bleeding risk")):
            got = self.advise(texts)["advice"]
            self.assertEqual([(a["kind"], a["level"], a["evidence"][0]["where"]) for a in got],
                             [("combination", "major", tag)])
            self.assertIn(words, got[0]["text"])

    def test_v2_no_combination_warning_for_a_set_aside_pair(self):
        rows = [{"line_id": "L0", "text": "rivaroxaban"}, {"line_id": "L1", "text": "clopidogrel"},
                {"line_id": "L2", "text": "diclofenac topical gel", "route": "topical"}]
        body = {"items": rows, "options": {"include_minor": True}}
        answer = json.loads(fetch(self.url + "/api/check", body)[1])
        out = json.loads(fetch(self.url + "/api/v2/advise", dict(body, v1_answer=answer))[1])
        self.assertEqual([a for a in out["advice"] if a["kind"] == "combination"], [])

    def test_class_tag_molecules_are_in_this_table(self):
        import ddipack
        from ddi_checker.demo import v2
        src = ddipack.source(str(PACK), verify=False)
        try:
            ids = {int(r["mol_id"]) for r in src.rows("molecules.csv")}
        finally:
            src.close()
        for name, cls in v2.load_tags()["classes"].items():
            self.assertEqual([m for m in cls["mol_ids"] if int(m) not in ids], [], name)

    def test_v2_qt_warning_names_no_outside_list(self):
        out = self.advise(["amiodarone", "azithromycin", "ondansetron"])
        qt = [a for a in out["advice"] if a["kind"] == "combination" and "QT-prolonging" in a["text"]]
        self.assertEqual(len(qt), 1, out["advice"])
        self.assertIn("known risk of torsades (QT tags carried in the table)", qt[0]["text"])
        self.assertNotIn("credible" "meds", json.dumps(out).lower())

    def test_v2_one_medicine_adds_nothing(self):
        out = self.advise(["Etoricoxib 90"], {"age": 45, "egfr": 65, "potassium": 4.1, "qtc_ms": 110})
        self.assertEqual(out["advice"], [])
        self.assertTrue(any("label-reading model is not available" in n for n in out["notes"]))
        self.assertNotIn("safe", " ".join(out["notes"]).lower())

    def test_every_page_v2_button_gets_a_note(self):
        doc = json.loads(fetch(self.url + "/v2examples.json")[1])
        self.assertEqual(len(doc["examples"]), 6)
        field = {"age_years": "age", "egfr_ml_min": "egfr", "k_mmol_l": "potassium", "qtc_ms": "qtc_ms"}
        for e in doc["examples"]:
            patient = {field[k]: v for k, v in e["context"].items() if k in field}
            self.assertTrue(self.advise(e["items"], patient or None)["advice"], e["id"])

    def test_v2_bad_request(self):
        for body in ({}, {"items": [], "v1_answer": {}, "patient": {"age": "old"}}, []):
            self.assertEqual(fetch(self.url + "/api/v2/advise", body)[0], 400)

    def test_rule_molecules_are_in_this_table(self):
        import ddipack
        from ddi_checker.demo import v2
        src = ddipack.source(str(PACK), verify=False)
        try:
            names = {int(r["mol_id"]): r["preferred_name"] for r in src.rows("molecules.csv")}
        finally:
            src.close()
        rules = v2.load_rules()
        self.assertEqual([m for m in rules["mol_tags"] if int(m) not in names], [])
        for mol, name in ((47, "amiodarone"), (254, "digoxin"), (259, "diltiazem"), (496, "methotrexate"),
                          (810, "warfarin"), (1100, "ketorolac"), (1114, "simvastatin")):
            self.assertEqual(names[mol], name)


@NEEDS_PACK
class TestStartStop(Tmp):
    def test_command_starts_prints_no_key_and_stops(self):
        env = dict(os.environ, TMPDIR=str(self.tmp), TEMP=str(self.tmp), TMP=str(self.tmp), PYTHONUNBUFFERED="1")
        flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}
        stops = [signal.CTRL_BREAK_EVENT] if os.name == "nt" else [signal.SIGINT, signal.SIGTERM]
        for sig in stops:
            p = subprocess.Popen([sys.executable, "-m", "ddi_checker.demo", "--table", str(PACK), "--port", "0"],
                                 cwd=str(REPO), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **flags)
            killer = threading.Timer(180, p.kill)
            killer.start()
            try:
                out = ""
                while "Press Ctrl+C" not in out:
                    line = p.stdout.readline()
                    self.assertTrue(line, out)
                    out += line
                url = re.search(r"Demo page: (http://localhost:(\d+))", out)
                self.assertEqual(fetch("http://127.0.0.1:%s/v1/health" % url.group(2))[0], 200)
                p.send_signal(sig)
                rest, err = p.communicate(timeout=30)
            finally:
                killer.cancel()
                if p.poll() is None:
                    p.kill()
                    p.communicate()
            self.assertEqual(p.returncode, 0, err)
            self.assertIn("Stopped.", rest)
            self.assertEqual(err, "")
            # the key is 43 URL-safe characters; nothing like it may be printed
            self.assertIsNone(re.search(r"(?<![\w-])(?=[\w-]*[A-Z])(?=[\w-]*[a-z])[A-Za-z0-9_-]{43}(?![\w-])", out + rest))
            self.assertEqual(list(self.tmp.glob("ddi-pack-*")), [], "temporary table copy left behind")
            with self.assertRaises(OSError):
                socket.create_connection(("127.0.0.1", int(url.group(2))), timeout=1)


class PageWording(unittest.TestCase):
    def test_a_disagreeing_line_that_was_not_checked_is_not_called_a_union(self):
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ddi_checker", "demo",
                               "static", "app.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn('sources_disagree: "the item code and the name point to different drugs"', js)
        union = [line for line in js.splitlines() if "union of both was checked" in line]
        self.assertEqual(len(union), 1)
        self.assertIn('r.status !== "unresolved"', union[0])


if __name__ == "__main__":
    unittest.main()
