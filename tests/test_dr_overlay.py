"""Data Requisite overlay (engine/dr_overlay.py, ddipack/droverlay.py, api.serve.open_dr_overlay).
Fixtures are built here (a six-row table and small overlays); the last class needs the real table and overlay and is
skipped without DDI_TABLE_DIR + DDI_DR_OVERLAY."""
import copy
import csv
import json
import os
import shutil
import tempfile
import unittest

import engine
from api.serve import NoPin, open_dr_overlay
from ddipack import PackError, VerifyError, droverlay
from engine import dr_overlay

TABLE_SHA = "ab" * 32
PAIR_COLS = ("mol_a,mol_b,name_a,name_b,grade,grade_basis,signed,rule_ids,policy_id,source_level,regulator_level,"
             "mechanism,action,action_text,form_condition,form_condition_drug,review_v,evidence,source,severity_basis,text_basis")
NAMES = {1: "alpha", 2: "bravo", 3: "charlie", 4: "delta", 5: "echo", 6: "foxtrot", 7: "golf", 8: "hotel"}
# (a, b, grade, signed)
TABLE_ROWS = [(1, 2, "moderate", "false"), (1, 3, "minor", "false"), (1, 4, "moderate", "true"),
              (1, 5, "moderate", "false"), (1, 6, "major", "false"), (1, 7, "contraindicated", "false"),
              (2, 3, "moderate", "false"), (3, 5, "insufficient", "false"), (6, 7, "major", "false")]
SIGNED_SET = [(1, 5)]
RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}


def make_table(root):
    d = os.path.join(root, "tbl")
    os.mkdir(d)
    with open(os.path.join(d, "RELEASE.json"), "w") as f:
        json.dump({"table_id": "ddi-table-fixture-dr", "refuted": False}, f)
    with open(os.path.join(d, "molecules.csv"), "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["mol_id", "preferred_name", "on_formulary", "class_tags"])
        for m, n in NAMES.items():
            w.writerow([m, n, "true", ""])
    with open(os.path.join(d, "pairs.csv"), "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        cols = PAIR_COLS.split(",")
        w.writerow(cols)
        for a, b, g, s in TABLE_ROWS:
            r = dict.fromkeys(cols, "")
            r.update(mol_a=a, mol_b=b, name_a=NAMES[a], name_b=NAMES[b], grade=g, grade_basis="source_stated", signed=s,
                     action="monitor", action_text="table text %d-%d" % (a, b), review_v="false", source="ddinter")
            w.writerow([r[c] for c in cols])
    with open(os.path.join(d, "signed_set.csv"), "w", newline="") as f:
        f.write("mol_a,mol_b,name_a,name_b,signed_grade,signed_by,signed_on,sheet\n")
        for a, b in SIGNED_SET:
            f.write("%d,%d,%s,%s,moderate,physician,,s\n" % (a, b, NAMES[a], NAMES[b]))
    return d


def row(a, b, kind, table_grade, sev, grade, advice="DR advice text", inconsistent="0", counts=None):
    return {"mol_a": a, "mol_b": b, "name_a": NAMES[a], "name_b": NAMES[b], "grade": grade, "kind": kind,
            "table_grade": table_grade, "dr_severity": sev, "dr_advice": advice, "dr_entries": 5,
            "dr_severity_counts": json.dumps(counts or {sev: 5}), "inconsistent": inconsistent}


ROWS = [
    row(1, 2, "raise", "moderate", "Severe", "major"),
    row(1, 3, "raise", "minor", "Life-threatening", "major", inconsistent="1", counts={"Life-threatening": 4, "Moderate": 1}),
    row(1, 4, "raise", "moderate", "Severe", "major"),           # signed row in the table: untouched
    row(1, 5, "raise", "moderate", "Severe", "major"),           # in signed_set: untouched
    row(1, 6, "info", "major", "Moderate", "major"),
    row(1, 7, "info", "contraindicated", "Life-threatening", "contraindicated"),
    row(2, 4, "new", "", "Life-threatening", "major"),
    row(2, 5, "new", "", "Mild", "minor"),
    row(2, 6, "new", "", "Moderate", "moderate"),
    row(3, 4, "new", "", "Severe", "major"),
    row(3, 5, "raise", "moderate", "Severe", "major"),           # table row is insufficient, not moderate: skipped
]


def lines(*mols):
    return [{"line_id": "L%d" % i, "ingredients": [{"mol_id": m, "name": NAMES[m]}], "form": None, "route": None}
            for i, m in enumerate(mols)]


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.tbl = make_table(cls.tmp)
        cls.meta = {"table_content_sha256": TABLE_SHA, "counts": {}}

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def pack(self, rows, name="ov", meta=None):
        out = os.path.join(self.tmp, name)
        os.makedirs(out, exist_ok=True)
        r = droverlay.write(rows, out, "202610", meta or self.meta)
        return r["out"], r

    def applied(self, rows=ROWS):
        path, _ = self.pack(rows)
        eng = engine.load(self.tbl)
        counts = dr_overlay.apply(eng, droverlay.load(path), TABLE_SHA)
        return eng, counts

    def alerts(self, eng, *mols):
        return {(a["mol_a"], a["mol_b"]): a for a in eng.check(lines(*mols), timing=False)["alerts"]}


class TestRules(Base):
    def test_raise_to_major_with_both_levels(self):
        eng, _ = self.applied()
        a = self.alerts(eng, 1, 2)[(1, 2)]
        self.assertEqual(a["grade"], "major")
        self.assertEqual(a["dr_overlay"]["table_grade"], "moderate")
        self.assertEqual(a["dr_overlay"]["dr_severity"], "Severe")
        self.assertIn("sources disagree", a["dr_overlay"]["note"])
        self.assertIn("Sources disagree: table moderate, Data Requisite Severe", a["action_text"])
        self.assertTrue(a["action_text"].startswith("table text 1-2"))
        self.assertNotEqual(a["action"], "none")

    def test_raise_never_above_major(self):
        eng, _ = self.applied()
        for k in ((1, 2), (1, 3)):
            self.assertEqual(self.alerts(eng, *k)[k]["grade"], "major")

    def test_inconsistent_flag_and_counts_carried(self):
        eng, _ = self.applied()
        d = self.alerts(eng, 1, 3)[(1, 3)]["dr_overlay"]
        self.assertTrue(d["dr_inconsistent"])
        self.assertIn("Moderate", d["dr_severity_counts"])

    def test_signed_never_changes(self):
        eng, c = self.applied()
        self.assertEqual(c["skipped_signed"], 2)
        for k in ((1, 4), (1, 5)):
            a = self.alerts(eng, *k)[k]
            self.assertEqual(a["grade"], "moderate")
            self.assertNotIn("dr_overlay", a)

    def test_dr_lower_changes_nothing_but_is_attached(self):
        eng, _ = self.applied()
        a = self.alerts(eng, 1, 6)[(1, 6)]
        self.assertEqual((a["grade"], a["dr_overlay"]["kind"], a["dr_overlay"]["dr_severity"]), ("major", "info", "Moderate"))
        self.assertEqual(a["action_text"], "table text 1-6")
        c = self.alerts(eng, 1, 7)[(1, 7)]
        self.assertEqual(c["grade"], "contraindicated")  # DR never creates, never lowers, contraindicated

    def test_new_pairs_grades_and_source(self):
        eng, _ = self.applied()
        want = {(2, 4): "major", (2, 5): "minor", (2, 6): "moderate", (3, 4): "major"}
        for k, g in want.items():
            a = self.alerts(eng, *k)[k]
            self.assertEqual(a["grade"], g, k)
            self.assertEqual(a["source"], "Data Requisite Oct 2026 (single source)")
            self.assertEqual(a["grade_basis"], "dr_single_source")
            self.assertFalse(a["signed"])
            self.assertEqual(a["dr_overlay"]["kind"], "new")
            self.assertEqual(a["action_text"], "DR advice text")

    def test_no_contraindicated_from_dr(self):
        eng, _ = self.applied()
        grades = {r["grade"] for r in eng._pairs.values() if isinstance(r, dict) and r.get("grade_basis") in ("dr_single_source", "dr_raised")}
        self.assertTrue(grades <= {"major", "moderate", "minor"})

    def test_insufficient_row_untouched(self):
        eng, c = self.applied()
        self.assertEqual(c["skipped_other"], 1)
        out = eng.check(lines(3, 5), timing=False)
        self.assertEqual(out["alerts"], [])

    def test_table_row_wins_over_new(self):
        rows = ROWS + [row(2, 3, "new", "", "Life-threatening", "major")]
        path, _ = self.pack(rows, "ov_b")
        eng = engine.load(self.tbl)
        c = dr_overlay.apply(eng, droverlay.load(path), TABLE_SHA)
        self.assertEqual(self.alerts(eng, 2, 3)[(2, 3)]["grade"], "moderate")
        self.assertEqual(c["new"], 4)

    def test_advice_truncated_to_300(self):
        path, _ = self.pack([row(2, 4, "new", "", "Severe", "major", advice="x" * 500)], "ov_c")
        eng = engine.load(self.tbl)
        dr_overlay.apply(eng, droverlay.load(path), TABLE_SHA)
        a = self.alerts(eng, 2, 4)[(2, 4)]
        self.assertEqual(len(a["action_text"]), 300)
        self.assertEqual(len(a["dr_overlay"]["dr_advice"]), 300)

    def test_counts(self):
        _, c = self.applied()
        self.assertEqual((c["raise"], c["new"], c["info"]), (2, 4, 2))

    def test_overlay_never_lowers_or_loses_an_alert(self):
        base = engine.load(self.tbl)
        eng, _ = self.applied()
        for a, b, g, s in TABLE_ROWS:
            if g == "insufficient":
                continue
            x = self.alerts(base, a, b)[(a, b)]["grade"]
            y = self.alerts(eng, a, b)[(a, b)]["grade"]
            self.assertLessEqual(RANK[y], RANK[x], (a, b))


class TestRefusals(Base):
    def apply_rows(self, rows):
        path, _ = self.pack(rows, "ov_bad")
        dr_overlay.apply(engine.load(self.tbl), droverlay.load(path), TABLE_SHA)

    def test_refuses_contraindicated_new(self):
        with self.assertRaises(dr_overlay.OverlayError):
            self.apply_rows([row(2, 4, "new", "", "Life-threatening", "contraindicated")])

    def test_refuses_a_raise_to_contraindicated(self):
        with self.assertRaises(dr_overlay.OverlayError):
            self.apply_rows([row(1, 2, "raise", "moderate", "Severe", "contraindicated")])

    def test_refuses_a_raise_from_moderate_dr(self):
        with self.assertRaises(dr_overlay.OverlayError):
            self.apply_rows([row(1, 2, "raise", "moderate", "Moderate", "major")])

    def test_refuses_a_lowering_row(self):
        with self.assertRaises(dr_overlay.OverlayError):
            self.apply_rows([row(1, 6, "raise", "major", "Severe", "major")])

    def test_refuses_wrong_new_grade(self):
        with self.assertRaises(dr_overlay.OverlayError):
            self.apply_rows([row(2, 4, "new", "", "Mild", "major")])

    def test_refuses_other_table(self):
        path, _ = self.pack(ROWS, "ov_d")
        with self.assertRaises(dr_overlay.OverlayError):
            dr_overlay.apply(engine.load(self.tbl), droverlay.load(path), "cd" * 32)

    def test_unordered_row_refused(self):
        with self.assertRaises(dr_overlay.OverlayError):
            self.apply_rows([row(4, 2, "new", "", "Severe", "major")])


class TestPack(Base):
    def test_deterministic_and_sorted(self):
        p1, r1 = self.pack(ROWS, "d1")
        p2, r2 = self.pack(list(reversed(ROWS)), "d2")
        self.assertEqual(r1["content_sha256"], r2["content_sha256"])
        self.assertEqual(open(p1, "rb").read(), open(p2, "rb").read())
        self.assertTrue(os.path.basename(p1).startswith("ddi-droverlay-202610-"))
        self.assertTrue(os.path.exists(p1 + ".sha256"))

    def test_roundtrip(self):
        p, r = self.pack(ROWS, "d3")
        d = droverlay.load(p, r["content_sha256"])
        self.assertEqual(len(d["rows"]), len(ROWS))
        self.assertEqual(d["table_content_sha256"], TABLE_SHA)
        self.assertEqual(list(d["rows"][0]), list(droverlay.COLUMNS))

    def test_pin_required_and_checked(self):
        p, r = self.pack(ROWS, "d4")
        with self.assertRaises(NoPin):
            open_dr_overlay(p)
        with self.assertRaises(VerifyError):
            open_dr_overlay(p, "0" * 64)
        self.assertEqual(open_dr_overlay(p, r["content_sha256"])["content_sha256"], r["content_sha256"])
        self.assertIsNotNone(open_dr_overlay(p, no_pin=True))

    def test_no_path_means_no_overlay(self):
        old = os.environ.pop("DDI_DR_OVERLAY", None)
        try:
            self.assertIsNone(open_dr_overlay())
            with self.assertRaises(ValueError):
                open_dr_overlay(None, "ab" * 32)
        finally:
            if old is not None:
                os.environ["DDI_DR_OVERLAY"] = old

    def test_tampered_file_refused(self):
        p, r = self.pack(ROWS, "d5")
        b = bytearray(open(p, "rb").read())
        b[-100] ^= 0xFF
        bad = p + ".x.ddipack"
        open(bad, "wb").write(bytes(b))
        shutil.copy(p + ".sha256", bad + ".sha256")
        with self.assertRaises(Exception):
            open_dr_overlay(bad, r["content_sha256"])

    def test_other_kind_refused(self):
        v6 = os.environ.get("DDI_V6_PACK")
        if not v6:
            self.skipTest("DDI_V6_PACK not set")
        with self.assertRaises(PackError):
            droverlay.load(v6)


class TestWithoutOverlayIsUnchanged(Base):
    def test_no_dr_keys_without_overlay(self):
        eng = engine.load(self.tbl)
        a = eng.check(lines(1, 2), timing=False)["alerts"][0]
        self.assertNotIn("dr_overlay", a)
        self.assertEqual(a["grade"], "moderate")
        self.assertFalse(hasattr(eng, "dr_overlay_counts"))

    def test_untouched_pairs_identical_with_overlay(self):
        base = engine.load(self.tbl).check(lines(2, 3, 6, 7), timing=False)
        eng, _ = self.applied()
        got = eng.check(lines(2, 3, 6, 7), timing=False)
        self.assertEqual(base["alerts"], [a for a in got["alerts"] if (a["mol_a"], a["mol_b"]) in {(2, 3), (6, 7)}])


@unittest.skipUnless(os.environ.get("DDI_TABLE_DIR") and os.environ.get("DDI_DR_OVERLAY"),
                     "DDI_TABLE_DIR and DDI_DR_OVERLAY needed")
class TestReal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ov = droverlay.load(os.environ["DDI_DR_OVERLAY"])
        cls.base = engine.load(os.environ["DDI_TABLE_DIR"])
        cls.eng = engine.load(os.environ["DDI_TABLE_DIR"])
        cls.counts = dr_overlay.apply(cls.eng, cls.ov, None)

    def test_counts_match_rows(self):
        kinds = [r["kind"] for r in self.ov["rows"]]
        # fix1: the overlay is applied AFTER the acenocoumarol inheritance (fix4, D-220): a row on a pair that fix4 already grades is skipped
        # (the table decides), so those rows are the only ones not counted under their kind
        vka = set(getattr(self.eng, "vka_inherited", {}) or {})
        on_vka = sum(1 for r in self.ov["rows"] if (int(r["mol_a"]), int(r["mol_b"])) in vka)
        self.assertEqual(self.counts["skipped_other"], on_vka)
        for k in ("raise", "new", "info"):
            self.assertLessEqual(self.counts[k], kinds.count(k), k)
        self.assertEqual(sum(self.counts[k] for k in ("raise", "new", "info")) + on_vka, len(kinds))
        self.assertEqual(self.counts["skipped_signed"], 0)

    def test_no_pair_lowered_none_lost_signed_untouched(self):
        signed = {(s["mol_a"], s["mol_b"]) for s in self.base.signed_set}
        for k, r in self.base._pairs.items():
            g0 = r["grade"]
            g1 = self.eng._pairs[k]["grade"]
            if g0 in RANK:
                self.assertIn(g1, RANK, k)
                self.assertLessEqual(RANK[g1], RANK[g0], k)
            else:
                self.assertEqual(g1, g0, k)
            if k in signed:
                self.assertEqual(g1, g0, k)
        for k in self.base._pairs:
            self.assertIn(k, self.eng._pairs)

    def test_new_pairs_never_contraindicated(self):
        for r in self.ov["rows"]:
            if r["kind"] != "info":
                self.assertIn(r["grade"], ("major", "moderate", "minor"))


if __name__ == "__main__":
    unittest.main()
