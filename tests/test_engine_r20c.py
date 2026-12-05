"""ENGINE rounds 20c/20d: the 'Applies ...' soft note matches the pair row's form_condition and names its drug, only when
that drug's line is the unknown one; nothing else differs from r20b."""
import csv
import hashlib
import json
import os
import random
import shutil
import tempfile
import unittest

import engine
from engine import core

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures", "engine_merged_table")
DEFAULT = "Applies if the medicine is taken by mouth or injection. Ignore for skin, eye or ear products."
NOTES = {
    "": DEFAULT,
    "systemic_only": DEFAULT,
    "oral_only": "Applies if {drug} is taken by mouth. Ignore if it is an injection or a skin, eye or ear product.",
    "solid_oral_only": "Applies if {drug} is taken by mouth as a tablet, capsule or lozenge. Ignore liquids and "
                       "injections of it; powders and sachets are not decided and the alert stays.",
    "iv_only": "Applies if {drug} is given intravenously.",
}
# Recorded by running corpus_digests() on r20b (5c44241), table v1.0.5 (pin 4388c608...3ac2).
R20B_OUTPUT = "d4340d8445411cbfcc635d59f587b43366bf11a0955ba33824cb74aedb895377"
R20B_IDS = "9b76b28d4c28d1d6717a820e4ae79b133acf6c557b54959859b6340244014905"


def alert_id(res, a):
    """Copy of api.core.alert_id, recipe 2 (api is not on this branch)."""
    info = {d["line_id"]: d for d in res["lines"]}
    p = [2] + [a[k] for k in ("mol_a", "mol_b", "grade", "action", "action_text", "form_condition")]
    p += [info[a[s]][k] for s in ("line_a", "line_b") for k in ("form_known", "local_kind")]
    return hashlib.sha256(json.dumps(p, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]


SIDE_FORMS = ("tablet", "injection", "iv infusion", "syrup", "lozenge", "powder", None)


def expected_note(res, a):
    """-> the soft note r20d must put on this unknown-form alert (v1.0.5: every conditional-note row names a drug)."""
    cond, drug = a["form_condition"], a["form_condition_drug"]
    if NOTES[cond] == DEFAULT:
        return DEFAULT
    known = {d["line_id"]: d["form_known"] for d in res["lines"]}
    side = {a["mol_a"]: "a", a["mol_b"]: "b"}[drug]
    return DEFAULT if known[a["line_" + side]] else NOTES[cond].format(drug=a["name_" + side])


def corpus(table):
    """Seed 20261203: 500 random two-line requests (the r20b forward/reversed generator, at engine level), the
    rnd5 case, and every conditional row with several forms; each request forward and reversed."""
    with open(os.path.join(table, "molecules.csv"), encoding="utf-8") as fh:
        names = {int(r["mol_id"]): r["preferred_name"] for r in csv.DictReader(fh)}
    with open(os.path.join(table, "pairs.csv"), encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    pairs = [(int(r["mol_a"]), int(r["mol_b"])) for r in rows if r["grade"] in ("contraindicated", "major", "moderate")]
    rnd = random.Random(20261203)
    forms = (None, None, "eye drops", "tablet", "cream", "injection")

    def line(mols):
        f = rnd.choice(forms)
        ln = {"ingredients": [{"mol_id": m, "name": names[m]} for m in mols], "form": f, "route": None,
              "form_source": "line_word" if f else "none"}
        if f:
            ln["form_word"] = f
        return ln

    reqs = []
    for n in range(500):
        a, b = rnd.choice(pairs)
        if n % 4 == 0:
            reqs.append([line([a, b]), line([b, a])])
        else:
            c, d = rnd.choice(pairs)
            reqs.append([line(rnd.choice([[a], [a, c]])), line(rnd.choice([[b], [b, d]]))])
    reqs.append([combo([4203, 1287], "eye drops"), combo([1287, 4203])])
    for r in rows:
        if r["form_condition"]:
            for f in ("tablet", "injection", "lozenge", "syrup", None):
                reqs.append([combo([int(r["mol_a"])], f), combo([int(r["mol_b"])])])
    for r in rows:
        if r["form_condition"]:
            for fa in SIDE_FORMS:
                for fb in SIDE_FORMS:
                    reqs.append([combo([int(r["mol_a"])], fa), combo([int(r["mol_b"])], fb)])
    for q in reqs:
        for order in (q, q[::-1]):
            yield [dict(ln, line_id="L%d" % i) for i, ln in enumerate(order)]


def combo(mols, form=None):
    ln = {"ingredients": [{"mol_id": m, "name": ""} for m in mols], "form": form, "route": None,
          "form_source": "request" if form else "none"}
    return ln


def corpus_digests(e, table):
    """-> (digest of the whole outputs with the new notes mapped back to the r20b note, digest of alert_ids, notes seen
    as (form_condition, is the condition's own note))."""
    with open(os.path.join(table, "pairs.csv"), encoding="utf-8") as fh:
        drugs = {"%s-%s" % (r["mol_a"], r["mol_b"]): int(r["form_condition_drug"])
                 for r in csv.DictReader(fh) if r["form_condition_drug"]}
    out, ids, seen = hashlib.sha256(), hashlib.sha256(), set()
    for lines in corpus(table):
        res = e.check(lines, timing=False)
        ids.update(json.dumps([alert_id(res, a) for a in res["alerts"]]).encode("utf-8"))
        for a in res["alerts"]:
            if not a["form_known"]:
                want = expected_note(res, dict(a, form_condition_drug=drugs.get(a["id"])))
                if not a["form_note"].endswith(want) or a["form_note"].count("Applies ") != 1:
                    raise AssertionError((a["id"], a["form_condition"], a["form_note"], want))
                seen.add((a["form_condition"], want != DEFAULT))
                a["form_note"] = a["form_note"][:-len(want)] + DEFAULT
        out.update(json.dumps(res, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    return out.hexdigest(), ids.hexdigest(), seen


def real_engine(case):
    d = os.environ.get("DDI_TABLE_DIR") or os.path.expanduser("~/ddi-tables/ddi-table-v1.0.5-be889b9e")
    if not os.path.isfile(os.path.join(d, "RELEASE.json")):
        case.skipTest("no table")
    e = engine.load(d)
    if e.table_id != "ddi-table-v1.0.5-be889b9e":
        case.skipTest("not the v1.0.5 table")
    return e, d


class R20c(unittest.TestCase):
    def note(self, cond, fa=None, fb="tablet", drug="3"):
        """Fixture pair 3 (metoprolol) - 4 (doxepin) with the given condition on `drug` ('' = either drug)."""
        t = os.path.join(tempfile.mkdtemp(), "t")
        shutil.copytree(FIX, t)
        p = os.path.join(t, "pairs.csv")
        with open(p, newline="", encoding="utf-8") as fh:
            rd = csv.DictReader(fh)
            rows, cols = list(rd), rd.fieldnames
        for r in rows:
            if (r["mol_a"], r["mol_b"]) == ("3", "4"):
                r["form_condition"], r["form_condition_drug"] = cond, drug if cond else ""
        with open(p, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        res = engine.load(t).check([dict(combo([3], fa), line_id="a"), dict(combo([4], fb), line_id="b")], timing=False)
        a, = res["alerts"]
        self.assertEqual((a["form_condition"], a["form_known"]), (cond, False))
        self.assertEqual(a["form_note"].count("Applies "), 1, a["form_note"])
        return a["form_note"]

    def check_cond(self, cond):
        want = NOTES[cond].format(drug="metoprolol")
        for partner in ("tablet", "injection", None):  # condition drug unknown
            note = self.note(cond, None, partner)
            self.assertTrue(note.endswith(want), note)
        if NOTES[cond] != DEFAULT:
            want = NOTES[cond].format(drug="doxepin")
            self.assertTrue(self.note(cond, "tablet", None, "4").endswith(want))
            met = "iv infusion" if cond == "iv_only" else "tablet"
            note = self.note(cond, met, None)  # condition drug known, partner unknown
            self.assertTrue(note.endswith(DEFAULT), note)

    def test_no_condition(self):
        self.check_cond("")

    def test_systemic_only(self):
        self.check_cond("systemic_only")

    def test_oral_only(self):
        self.check_cond("oral_only")

    def test_solid_oral_only(self):
        self.check_cond("solid_oral_only")

    def test_iv_only(self):
        self.check_cond("iv_only")

    def test_either_drug_condition(self):
        want = NOTES["oral_only"]
        # the known line does not meet the condition: the alert hangs on the unknown line, which is named
        self.assertTrue(self.note("oral_only", None, "injection", "").endswith(want.format(drug="metoprolol")))
        self.assertTrue(self.note("oral_only", "injection", None, "").endswith(want.format(drug="doxepin")))
        # the known line meets it, or both lines are unknown: r20b note
        self.assertTrue(self.note("oral_only", None, "tablet", "").endswith(DEFAULT))
        self.assertTrue(self.note("oral_only", None, None, "").endswith(DEFAULT))

    def f1(self, a, fa, b, cond, name):
        """Review F1 on the real table: partner unknown -> r20b note; condition drug unknown -> its named note."""
        e, _ = real_engine(self)

        def one(x, y):
            res = e.check([dict(combo([a], x), line_id="a"), dict(combo([b], y), line_id="b")], timing=False)
            al, = res["alerts"]
            self.assertEqual((al["form_condition"], al["form_known"]), (cond, False))
            return al["form_note"]

        self.assertTrue(one(fa, None).endswith(DEFAULT), one(fa, None))
        for partner in (fa, "injection", None):
            note = one(None, partner)
            self.assertTrue(note.endswith(NOTES[cond].format(drug=name)), note)

    def test_f1_ciprofloxacin_morphine(self):
        self.f1(183, "tablet", 522, "oral_only", "ciprofloxacin")

    def test_f1_potassium_chloride_butylscopolamine(self):
        self.f1(630, "tablet", 2286, "solid_oral_only", "potassium chloride")

    def test_f1_calcium_ceftriaxone(self):
        self.f1(120, "iv infusion", 154, "iv_only", "calcium")

    def test_every_condition_has_a_note(self):
        self.assertEqual({c: core.APPLIES_NOTE_BY_COND.get(c, core.APPLIES_NOTE) for c in core.COND_VOCAB}, NOTES)

    def test_only_note_text_differs_from_r20b(self):
        e, d = real_engine(self)
        out, ids, seen = corpus_digests(e, d)
        self.assertEqual(seen, {(c, False) for c in NOTES} | {(c, True) for c in NOTES if NOTES[c] != DEFAULT})
        self.assertEqual((ids, out), (R20B_IDS, R20B_OUTPUT))


if __name__ == "__main__":
    unittest.main()
