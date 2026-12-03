import json
import os
import shutil
import tempfile
import unittest

from shadow import core, inputs, replay
from tests.shadow_fakes import FakeEngine, FakeResolver, loaders

HERE = os.path.dirname(os.path.abspath(__file__))
FX = os.path.join(HERE, "fixtures")
TABLE = os.path.join(FX, "shadow_table")
FORM_B = os.path.join(FX, "shadow_form_b.csv")
FORM_A = os.path.join(FX, "shadow_form_a.jsonl")
FORM_C = os.path.join(FX, "shadow_form_c.tsv")


def run(path, **kw):
    return replay.run(TABLE, path, loaders=loaders(), **kw)


class FormDetection(unittest.TestCase):
    def test_detect(self):
        self.assertEqual(inputs.detect_form(FORM_A), "A")
        self.assertEqual(inputs.detect_form(FORM_B), "B")

    def test_header_aliases(self):
        for alias in ("n", "n_prescriptions_12m", "n_prescriptions_30d", "count"):
            with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as f:
                f.write("drug_a,drug_b,%s\nx,y,3\n" % alias)
            self.addCleanup(os.unlink, f.name)
            self.assertEqual(inputs.detect_form(f.name), "B")
            self.assertEqual(inputs.read_form_b(f.name)[0][0]["n"], 3)

    def test_bad_first_line(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("hello,world\n")
        self.addCleanup(os.unlink, f.name)
        with self.assertRaises(inputs.InputError):
            inputs.detect_form(f.name)


class FormB(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.md, cls.r = run(FORM_B)

    def test_denominator_from_sidecar(self):
        self.assertEqual(self.r["denominator"], 1000)
        self.assertIn("sidecar pair_instances", self.r["denominator_source"])

    def test_denominator_without_sidecar(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.csv")
            shutil.copy(FORM_B, p)
            md, r = run(p)
        self.assertEqual(r["denominator"], 535)
        self.assertIn("no sidecar", r["denominator_source"])

    def test_grade_counts(self):
        self.assertEqual(self.r["by_grade"], {"contraindicated": 40, "major": 180, "moderate": 0, "minor": 200})
        self.assertEqual(self.r["n_no_alert"], 85)
        self.assertEqual(self.r["n_unresolved"], 30)

    def test_failsafe_counted_separately(self):
        self.assertEqual(self.r["failsafe_n"], 40)
        self.assertEqual([a["drug_a"] for a in self.r["alerting"] if a["failsafe"]], ["ketoconazole"])
        self.assertIn("fail-safe", self.md)

    def test_ranking_and_fields(self):
        self.assertEqual([a["n"] for a in self.r["alerting"]], [200, 100, 50, 40, 30])
        top = self.r["alerting"][1]
        self.assertEqual((top["grade"], top["grade_basis"]), ("major", "source_stated"))
        self.assertIn("monitor INR", top["action_text"])

    def test_unresolved_ranked(self):
        self.assertEqual(self.r["unresolved_names"][0]["name"], "zzzunknown")
        self.assertEqual(self.r["unresolved_names"][0]["n"], 20)
        self.assertEqual(self.r["unresolved_names"][1]["reasons"], ["non_drug"])

    def test_duplicates(self):
        self.assertEqual(len(self.r["duplicates"]), 1)
        self.assertEqual(self.r["n_duplicate"], 25)

    def test_insufficient_counted_not_alerted(self):
        self.assertEqual(self.r["suppressed"]["insufficient"], 1)

    def test_labels_and_no_per100_without_totals(self):
        self.assertIn("PAIR-LEVEL REPLAY", self.md)
        self.assertNotIn("LOWER BOUND", self.md)
        self.assertIn("NOT A RESULT", run(FORM_B, not_a_result="fixture")[0])

    def test_per100_lower_bound(self):
        md, r = run(FORM_B, rx_total=65019)
        self.assertIn("LOWER BOUND", md)
        self.assertIn("65019", md)

    def test_header_fields(self):
        for k in ("table_id", "refuted", "input file", "input sha256", "form", "row counts", "run time", "harness commit"):
            self.assertIn("| " + k + " |", self.md)
        self.assertEqual(self.r["header"]["sha256"], inputs.sha256_file(FORM_B))

    def test_json_serialisable_and_deterministic(self):
        a = json.dumps(self.r, sort_keys=True, default=str)
        b = json.dumps(run(FORM_B)[1], sort_keys=True, default=str)
        strip = lambda s: json.loads(s)
        x, y = strip(a), strip(b)
        for d in (x, y):
            d["header"].pop("run_time"); d["header"].pop("wall_seconds")
        self.assertEqual(x, y)

    def test_bad_rows_rejected(self):
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as f:
            f.write("drug_a,drug_b,n\nwarfarin,aspirin,abc\n,aspirin,4\nwarfarin,aspirin,7\n")
        self.addCleanup(os.unlink, f.name)
        rows, rejected, _, _ = inputs.read_form_b(f.name)
        self.assertEqual((len(rows), rejected), (1, [2, 3]))


class FormA(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.md, cls.r = run(FORM_A)

    def test_rejections(self):
        self.assertEqual(self.r["rejected"], [(8, "duplicate rx_id"), (9, "invalid json"), (10, "items missing or empty")])
        self.assertEqual(self.r["n_rx"], 7)

    def test_top_grade_once_per_rx(self):
        self.assertEqual(self.r["top_grade"], {"contraindicated": 1, "major": 2, "moderate": 0, "minor": 1})
        self.assertEqual(sum(self.r["top_grade"].values()), 4)

    def test_topical_line_is_local_route_not_form_condition(self):
        self.assertEqual(self.r["suppressed"]["local_route"], 1)
        self.assertEqual(self.r["suppressed"]["form_condition_not_met"], 0)

    def test_pairs_per_rx_once(self):
        top = self.r["pairs"][0]
        self.assertEqual((top["pair"], top["n_rx"]), ("1-2", 2))

    def test_duplications_and_unresolved(self):
        self.assertEqual([(d["name"], d["n_rx"]) for d in self.r["duplications"]], [("aspirin", 1)])
        self.assertEqual([(u["name"], u["n_rx"]) for u in self.r["unresolved"]], [("zzzunknown", 2)])
        self.assertEqual(self.r["rx_single_line"], 1)

    def test_report_text(self):
        self.assertIn("per 100", self.md)
        self.assertIn("14.29", self.md)
        self.assertNotIn("rx_id", self.md)


class FormC(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.md, cls.r = run(FORM_C)
        cls.by = {(x["item_a"], x["item_b"]): x for x in cls.r["rows"]}

    def row(self, a, b):
        return self.by[(a, b)]

    def test_detect_and_total(self):
        self.assertEqual(inputs.detect_form(FORM_C), "C")
        self.assertEqual(self.r["n_total"], 141)

    def test_local_route_silent_with_reason(self):
        x = self.row("Diclofenac+Menthol+Methyl Salicylate", "Etoricoxib")
        self.assertEqual((x["class"], x["silent_reason"]), ("ours_silent", "local_route"))
        self.assertEqual(x["local_route_pairs"], 1)
        self.assertIn("local_route", self.md)

    def test_same_molecule_is_duplicate(self):
        x = self.row("Aceclofenac", "Aceclofenac+Paracetamol")
        self.assertEqual((x["class"], x["silent_reason"], x["duplicate"]), ("ours_silent", "duplicate", ["aceclofenac"]))
        self.assertEqual([d["n"] for d in self.r["duplicate_rows"]], [30])
        self.assertIn("DUPLICATE", self.md)

    def test_qt_grade_comes_from_table(self):
        x = self.row("Domperidone", "Azithromycin")
        self.assertEqual((x["class"], x["ours_grade"], x["grade_basis"], x["signed"]), ("same", "major", "rule_signed", True))
        self.assertEqual(self.row("Ondansetron", "Azithromycin")["class"], "ours_higher")
        self.assertEqual(len(self.r["qt_rows"]), 3)  # incl. the unresolved ondansetron row

    def test_lower_unresolved_insufficient_absent(self):
        self.assertEqual(self.row("Diclofenac", "Etoricoxib")["class"], "ours_lower")
        u = self.row("Ondansetron", "Azithromycin+Zzzdrug")
        self.assertEqual((u["silent_reason"], u["unresolved"]), ("unresolved", ["Zzzdrug"]))
        self.assertEqual(self.row("Metformin", "Simvastatin")["silent_reason"], "insufficient")
        self.assertEqual(self.row("Paracetamol", "Aspirin")["silent_reason"], "absent")

    def test_class_totals_weighted(self):
        c = {k: v["n"] for k, v in self.r["classes"].items()}
        self.assertEqual(c, {"ours_higher": 12, "ours_lower": 8, "ours_silent": 96, "same": 25})
        self.assertEqual(sum(c.values()), 141)
        self.assertEqual({k: v["n"] for k, v in self.r["silent"].items()},
                         {"local_route": 47, "duplicate": 30, "unresolved": 10, "insufficient": 5, "absent": 4})

    def test_baseline_line(self):
        self.assertIn("8,239 of 47,620 notes (17.3%)", self.md)
        self.assertIn("opd-note-audit/0.81.21", self.md)


class MultiInput(unittest.TestCase):
    def test_sections_and_summary(self):
        md, r = replay.run_many(TABLE, [FORM_B, FORM_C, FORM_A], loaders=loaders())
        self.assertEqual(len(r["inputs"]), 3)
        self.assertIn("Combined summary", md)
        for t in ("PAIR-LEVEL REPLAY", "REFERENCE-CHECKER COMPARISON", "PER-PRESCRIPTION REPLAY"):
            self.assertIn(t, md)

    def test_cli_several_inputs(self):
        with tempfile.TemporaryDirectory() as d:
            out, js = os.path.join(d, "r.md"), os.path.join(d, "r.json")
            self.assertEqual(replay.main(["--table", TABLE, "--input", FORM_B, FORM_C, "--out", out, "--json", js], loaders=loaders()), 0)
            with open(js) as f:
                self.assertEqual(len(json.load(f)["inputs"]), 2)

    def test_bad_form_c_grade_rejected(self):
        with tempfile.NamedTemporaryFile("w", suffix=".tsv", delete=False) as f:
            f.write("ref_grade\titem_a\titem_b\tn\nsevere\ta\tb\t3\nmajor\ta\tb\t4\n")
        self.addCleanup(os.unlink, f.name)
        rows, rej = inputs.read_form_c(f.name)
        self.assertEqual((len(rows), rej), (1, [2]))


class Cli(unittest.TestCase):
    @staticmethod
    def _j(p):
        with open(p) as f:
            return json.load(f)

    def test_main_writes_both_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            out, js = os.path.join(d, "r.md"), os.path.join(d, "r.json")
            self.assertEqual(replay.main(["--table", TABLE, "--input", FORM_B, "--out", out, "--json", js], loaders=loaders()), 0)
            with open(out) as f:
                self.assertIn("NOT A RESULT", f.read())
            self.assertEqual(self._j(js)["header"]["table_id"], "fixture-shadow-0.0")

    def test_bad_input_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "b.txt")
            with open(bad, "w") as f:
                f.write("nope\n")
            self.assertEqual(replay.main(["--table", TABLE, "--input", bad, "--out", os.path.join(d, "o.md")], loaders=loaders()), 2)


class RealEngineFakeResolver(unittest.TestCase):
    """Real engine package (engine-v1) on the shadow fixture table, resolver faked."""

    def test_same_numbers_as_fake_engine(self):
        try:
            import engine
        except ImportError:
            self.skipTest("engine package not merged")
        ld = (FakeResolver, engine.load)
        _, b = replay.run(TABLE, FORM_B, loaders=ld)
        self.assertEqual(b["by_grade"], {"contraindicated": 40, "major": 180, "moderate": 0, "minor": 200})
        self.assertEqual((b["failsafe_n"], b["n_no_alert"], b["n_duplicate"]), (40, 85, 25))
        _, a = replay.run(TABLE, FORM_A, loaders=ld)
        self.assertEqual(a["top_grade"], {"contraindicated": 1, "major": 2, "moderate": 0, "minor": 1})
        _, c = replay.run(TABLE, FORM_C, loaders=ld)
        # the topical combination (kind known: line_word, all ingredients locally acting by ATC) is silent as local_route
        self.assertEqual(c["suppressed"]["local_route"], 1)
        self.assertEqual({k: v["n"] for k, v in c["silent"].items()},
                         {"local_route": 47, "duplicate": 30, "unresolved": 10, "insufficient": 5, "absent": 4})


class RealTable(unittest.TestCase):
    def test_real(self):
        t = os.environ.get("DDI_TABLE_DIR")
        root = os.path.join(os.path.dirname(HERE), "data", "tables")
        if not t and os.path.exists(os.path.join(root, "CURRENT")):
            t = os.path.join(root, open(os.path.join(root, "CURRENT")).read().strip())
        if not t and os.path.isdir(root):
            c = sorted(x for x in os.listdir(root) if x.startswith("ddi-table-v0.9-"))
            t = os.path.join(root, c[-1]) if c else None
        try:
            import engine, resolver  # noqa: F401
        except ImportError:
            t = None
            print("\n[shadow real-table test skipped: resolver/engine not merged]")
        if not t or not os.path.isdir(t):
            self.skipTest("no real table published")
        md, r = replay.run(t, FORM_B)
        self.assertIn("PAIR-LEVEL REPLAY", md)


if __name__ == "__main__":
    unittest.main()
