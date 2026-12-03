import json
import os
import tempfile
import unittest

from shadow import diff, guard, inputs, replay
from tests.shadow_fakes import loaders

# number/mail-like test values are built from pieces so that no such literal sits in the repo
DIG = "98765" + "43210"
PHONE_SP = "+" + "91 " + "98765 " + "43210"
MAIL = "a.b" + "@" + "mail" + ".example"
MAIL2 = "zz" + "@" + "example" + ".org"
HERE = os.path.dirname(os.path.abspath(__file__))
FX = os.path.join(HERE, "fixtures")
TABLE = os.path.join(FX, "shadow_table")


def tmp(test, name, text):
    d = tempfile.mkdtemp()
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    return p


class Guard(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(guard.clean("Ramesh Kumar " + DIG), "Ramesh Kumar")
        self.assertEqual(guard.clean("call " + PHONE_SP), "call")
        self.assertEqual(guard.clean("x " + MAIL + " y"), "x y")
        self.assertEqual(guard.clean("uh" + "id 1234567x"), "uh" + "id [digits]x")
        self.assertEqual(guard.clean("Paracetamol 650 mg 12.5"), "Paracetamol 650 mg 12.5")
        self.assertEqual(len(guard.clean("z" * 100, cut=True)), 60)
        self.assertEqual(len(guard.clean("z" * 100)), 100)

    def test_form_b_reproducer(self):
        p = tmp(self, "b.csv", "drug_a,drug_b,n\nRamesh Kumar " + DIG + ",azithromycin,3\n" + MAIL2 + " lorem,warfarin,2\n" + "q" * 90 + ",aspirin,1\n")
        md, r = replay.run(TABLE, p, loaders=loaders())
        blob = md + json.dumps(r, default=str)
        for bad in (DIG, "example.org", "q" * 61):
            self.assertNotIn(bad, blob)
        self.assertIn("Ramesh Kumar", md)
        self.assertIn("PHI guard", md)
        self.assertIn("on:", md)

    def test_form_a_and_c(self):
        a = tmp(self, "a.jsonl", json.dumps({"rx_id": "r1", "date": "2026-01-01", "items": [{"text": "warfarin"}, {"text": "Name " + DIG + " tab"}]}) + "\n")
        md, r = replay.run(TABLE, a, loaders=loaders())
        self.assertNotIn(DIG, md + json.dumps(r, default=str))
        c = tmp(self, "c.tsv", "ref_grade\titem_a\titem_b\tn\nmajor\tPerson " + DIG + " Q\twarfarin\t4\n")
        md, r = replay.run(TABLE, c, loaders=loaders())
        self.assertNotIn(DIG, md + json.dumps(r, default=str))


class Pointer(unittest.TestCase):
    def test_pointer_file(self):
        root = tempfile.mkdtemp()
        os.symlink(TABLE, os.path.join(root, "fixture-shadow-0.0"))
        ptr = os.path.join(root, "CURRENT")
        with open(ptr, "w") as f:
            f.write("fixture-shadow-0.0\n")
        self.assertEqual(replay.resolve_table(ptr), os.path.join(root, "fixture-shadow-0.0"))
        md, r = replay.run(ptr, os.path.join(FX, "shadow_form_b.csv"), loaders=loaders())
        self.assertEqual(r["header"]["table_id"], "fixture-shadow-0.0")

    def test_dir_unchanged(self):
        self.assertEqual(replay.resolve_table(TABLE), TABLE)


class Labels(unittest.TestCase):
    def test_form_a_failsafe_label(self):
        md, r = replay.run(TABLE, os.path.join(FX, "shadow_form_a.jsonl"), loaders=loaders())
        self.assertIn("at least one alert (not necessarily the top one)", md)

    def test_duplicate_level_shown(self):
        md, r = replay.run(TABLE, os.path.join(FX, "shadow_form_c.tsv"), loaders=loaders())
        self.assertIn("| level |", md)
        self.assertEqual({x["duplicate_level"] for x in r["duplicate_rows"]}, {"warning"})
        md, r = replay.run(TABLE, os.path.join(FX, "shadow_form_b.csv"), loaders=loaders())
        self.assertEqual(r["duplicates"][0]["level"], "warning")

    def test_real_engine_info_level(self):
        """Same ingredient in a local and a systemic product = duplicate at level 'info' (never a warning)."""
        import engine
        from tests.shadow_fakes import FakeResolver
        p = tmp(self, "c.tsv", "ref_grade\titem_a\titem_b\tn\nmoderate\tDiclofenac+Menthol+Methyl Salicylate\tDiclofenac\t5\n"
                              "moderate\tDiclofenac\tEtoricoxib\t3\nmoderate\tWarfarin\tWarfarin\t2\n")
        md, r = replay.run(TABLE, p, loaders=(FakeResolver, engine.load))
        by = {(x["item_a"], x["item_b"]): x for x in r["rows"]}
        loc = by[("Diclofenac+Menthol+Methyl Salicylate", "Diclofenac")]
        self.assertEqual((loc["duplicate"], loc["duplicate_level"]), (["diclofenac"], "info"))
        self.assertEqual(by[("Warfarin", "Warfarin")]["duplicate_level"], "warning")
        self.assertEqual(by[("Diclofenac", "Etoricoxib")]["ours_grade"], "moderate")

    def test_real_engine_unknown_form_is_not_local(self):
        """A line is silenced as local only when its kind is KNOWN. Same item with form unknown alerts."""
        import engine
        from tests.shadow_fakes import FakeResolver

        class NoForm(FakeResolver):
            def resolve(self, text, code=None, form=None, route=None):
                out = super().resolve(text, code, form, route)
                out.update(form=None, route=None, form_source="none")
                return out

        p = tmp(self, "c.tsv", "ref_grade\titem_a\titem_b\tn\nmoderate\tDiclofenac+Menthol+Methyl Salicylate\tEtoricoxib\t47\n")
        known = replay.run(TABLE, p, loaders=(FakeResolver, engine.load))[1]["rows"][0]
        unknown = replay.run(TABLE, p, loaders=(NoForm, engine.load))[1]["rows"][0]
        self.assertEqual((known["ours_grade"], known["silent_reason"]), (None, "local_route"))
        self.assertEqual(unknown["ours_grade"], "moderate")
        self.assertIsNone(unknown["silent_reason"])


class Diff(unittest.TestCase):
    def test_diff_b(self):
        p = os.path.join(FX, "shadow_form_b.csv")
        _, cur = replay.run(TABLE, p, loaders=loaders())
        prev = json.loads(json.dumps(cur, default=str))
        prev["header"]["run_time"] = "earlier"
        prev["table_ids"] = ["old-table"]
        for a in prev["alerting"]:
            if a["drug_a"] == "warfarin":
                a["grade"] = "moderate"
                a["grade_basis"] = "imputed_class"
        prev["alerting"] = [a for a in prev["alerting"] if a["drug_a"] != "fluoxetine"]
        prev["silent_rows"].append({"drug_a": "fluoxetine", "drug_b": "tramadol", "n": 30, "reason": "absent"})
        d = diff.compare(prev, cur, "B")
        keys = {c["key"]: c for c in d["changes"]}
        self.assertEqual(set(keys), {"warfarin x aspirin", "fluoxetine x tramadol"})
        self.assertIn("old-table -> fixture-shadow-0.0", keys["warfarin x aspirin"]["why"])
        self.assertIn("grade_basis imputed_class -> source_stated", keys["warfarin x aspirin"]["why"])
        self.assertIn("was silent (absent), now alerts", keys["fluoxetine x tramadol"]["why"])
        self.assertEqual(d["changed_n"], 130)

    def test_cli_compare(self):
        p = os.path.join(FX, "shadow_form_c.tsv")
        d = tempfile.mkdtemp()
        j1, j2, o = (os.path.join(d, x) for x in ("1.json", "2.json", "o.md"))
        self.assertEqual(replay.main(["--table", TABLE, "--input", p, "--out", o, "--json", j1], loaders=loaders()), 0)
        self.assertEqual(replay.main(["--table", TABLE, "--input", p, "--out", o, "--json", j2, "--compare", j1], loaders=loaders()), 0)
        with open(o) as f:
            md = f.read()
        self.assertIn("## Diff vs the previous run", md)
        self.assertIn("0 rows changed", md)


if __name__ == "__main__":
    unittest.main()


class RefGrade(unittest.TestCase):
    OLD = "cd" + "mss"  # built from pieces: the word must not appear in the repo

    def test_header_is_ref_grade_only(self):
        p = tmp(self, "c.tsv", "ref_grade\titem_a\titem_b\tn\nmajor\twarfarin\taspirin\t4\n")
        self.assertEqual(inputs.detect_form(p), "C")
        md, r = replay.run(TABLE, p, loaders=loaders())
        self.assertEqual(r["rows"][0]["ref_grade"], "major")
        old = tmp(self, "o.tsv", self.OLD + "_grade\titem_a\titem_b\tn\nmajor\twarfarin\taspirin\t4\n")
        with self.assertRaises(inputs.InputError):
            inputs.detect_form(old)

    def test_no_old_wording_in_code_or_tests(self):
        root = os.path.dirname(HERE)
        hits = []
        for d in ("shadow", "tests"):
            for dp, _, fs in os.walk(os.path.join(root, d)):
                for f in fs:
                    rel = os.path.relpath(dp, root)
                    if f.endswith((".py", ".csv", ".tsv", ".jsonl", ".json")) and (d == "shadow" or f.startswith(("test_shadow", "shadow_")) or "shadow_table" in rel):
                        with open(os.path.join(dp, f), encoding="utf-8") as fh:
                            if self.OLD in fh.read().lower():
                                hits.append(os.path.join(dp, f))
        self.assertEqual(hits, [])

    def test_no_phone_or_email_literals(self):
        import re
        root = os.path.dirname(HERE)
        pat = re.compile(r"[\w.]+@[\w]+\.[a-z]{2,}|\+\d{2}[ -]?\d{5}|\b\d{10}\b")
        for f in ("test_shadow_round3.py", "test_shadow_replay.py", "shadow_fakes.py"):
            with open(os.path.join(root, "tests", f), encoding="utf-8") as fh:
                self.assertEqual(pat.findall(fh.read()), [], f)
        for dp, _, fs in os.walk(os.path.join(root, "tests", "fixtures")):
            for f in fs:
                if f.startswith("shadow_") or "shadow_table" in os.path.relpath(dp, root):
                    with open(os.path.join(dp, f), encoding="utf-8") as fh:
                        self.assertEqual(pat.findall(fh.read()), [], f)


class MinorInformation(unittest.TestCase):
    def test_form_b(self):
        md, r = replay.run(TABLE, os.path.join(FX, "shadow_form_b.csv"), loaders=loaders())
        self.assertIn("minor (information)", md)
        self.assertIn("Alert rate (contraindicated + major + moderate, minor excluded): 220 of 1000", md)
        self.assertIn("any alert (excl. minor)", md)
        self.assertNotIn("**any alert**", md)
        self.assertIn("The 25 most frequent pairs at contraindicated or major", md)
        self.assertEqual([(a["n"], a["grade"]) for a in r["top25_ci_major"]], [(100, "major"), (50, "major"), (40, "contraindicated"), (30, "major")])
        from shadow import report
        self.assertEqual((report.noact(""), report.noact("x")), ("(no action text)", "x"))
        self.assertIn("domperidone class-contraindication rows are under audit".lower(), md.lower())
        self.assertIn("unchanged until V answers", md)

    def test_form_a_and_c(self):
        md, r = replay.run(TABLE, os.path.join(FX, "shadow_form_a.jsonl"), loaders=loaders())
        self.assertIn("Alert rate (minor excluded): 3 of 7", md)
        md, r = replay.run(TABLE, os.path.join(FX, "shadow_form_c.tsv"), loaders=loaders())
        self.assertIn("1b. The 25 most frequent rows at contraindicated or major", md)
        self.assertIn("Our alert rate on these reference-checker findings (minor excluded)", md)
        self.assertEqual([x["n"] for x in r["top25_ci_major"]], [25, 12])
