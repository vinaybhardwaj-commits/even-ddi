"""RELEASE GATE: a typo never resolves to a different drug.  Every one-character deletion and every swap of two
neighbouring characters of EVERY molecule name of the table, one word or many, generated from the table at test time in
a fixed order, written bare and as a prescriber writes it (Tab, Cap, Inj, Syp, strengths, a trailing "tablet", and
every number a held product of that very spelling carries), must resolve to that molecule, to the drugs a combination
name lists, or to nothing.  Anything else must be listed, with its reason, in fixtures/damage_allowed.csv.
Spelling suggestions are switched off here for speed: they are display only and never part of a read."""
import csv
import multiprocessing
import os
import unittest
from pathlib import Path

import resolver
from resolver import normalise as N
from tests.resolver_testlib import discover_table

TABLE = discover_table()

# (damaged string, what it reads) -> why that is allowed
with open(Path(__file__).parent / "fixtures" / "damage_allowed.csv", newline="", encoding="utf-8") as _f:
    ALLOWED = {(r["damaged"], r["read"]): r["reason"] for r in csv.DictReader(_f)}

_R = None


def damaged(name):
    """Every one-character deletion and every neighbour swap of name, sorted."""
    out = {name[:i] + name[i + 1:] for i in range(len(name))}
    out |= {name[:i] + name[i + 1] + name[i] + name[i + 2:] for i in range(len(name) - 1)}
    return sorted(out - {name, ""})


def all_names(R):
    return sorted({(N.light(n), m) for m, n in R.names.items() if N.light(n)})


WRITTEN = ("{}", "Tab {}", "Cap {}", "Inj {}", "Syp {}", "{} 20mg", "{} 500mg", "Tab {} 20mg", "Cap {} 500mg",
           "Inj {} 500mg", "Syp {} 5mg", "Tab. {} 10 mg", "{} tablet")


def written(R, q):
    """The ways a prescriber writes the string q, sorted."""
    R._ensure_vindex()
    nums = set()
    for j in R._vidx.get((q,), ()):
        nums.update(R._NUM.findall(R._bkey[j]))
    return sorted({w.format(q) for w in WRITTEN} | {"%s%s %smg" % (p, q, n) for n in nums for p in ("", "Tab ", "Inj ")})


def _words(name):
    return {w[:-1] if w.endswith("s") else w for w in _R._substance_name(name)}


def _wrong(job):
    """-> (cases run, [(name, damaged string, line as written, what it read)]) of one molecule name."""
    name, mol = job
    held = _R.alias.get(name)
    right = {mol} | set((held and held[0]) or ())
    n, out = 0, []
    for q in damaged(name):
        for line in written(_R, q):
            n += 1
            r = _R.resolve(line)
            extra = {i["mol_id"] for i in r["ingredients"]} - right
            if extra and " and " in name:                  # the drugs a combination name lists are not another drug
                extra = {m for m in extra if not _words(_R.names[m]) <= _words(name)}
            if extra:
                out.append((name, q, line, "+".join(i["name"] for i in r["ingredients"])))
    return n, out


@unittest.skipIf(TABLE is None, "no real table")
class DamageGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global _R
        _R = cls.R = resolver.load(TABLE, warm=True)
        cls.R._ensure_vindex()
        cls.R._suggest = lambda vs: []
        cls.R._part_suggestions = lambda folded: []
        for build in (cls.R._held_sorted, cls.R._item_stripped, cls.R._item_good, cls.R._damage_index, cls.R._tailed):
            build()                                        # built once here, shared by the forked workers
        jobs = all_names(cls.R)
        cls.n_names, cls.n_strings = len(jobs), sum(len(damaged(n)) for n, _ in jobs)
        if "fork" in multiprocessing.get_all_start_methods():
            with multiprocessing.get_context("fork").Pool(os.cpu_count() or 1) as p:
                found = p.map(_wrong, jobs, chunksize=10)
        else:
            found = [_wrong(j) for j in jobs]
        cls.n_cases = sum(n for n, _ in found)
        cls.wrong = [x for _, f in found for x in f]
        print("damage gate: %d names, %d damaged strings, %d written lines, %d read as another molecule, %d outside "
              "the listed exceptions" % (cls.n_names, cls.n_strings, cls.n_cases, len(cls.wrong),
                                         sum((x[1], x[3]) not in ALLOWED for x in cls.wrong)))

    def test_the_gate_generated_cases(self):
        self.assertGreater(self.n_names, 0)
        self.assertGreater(self.n_cases, self.n_strings)

    def test_no_damaged_name_reads_as_a_different_molecule(self):
        bad = [x for x in self.wrong if (x[1], x[3]) not in ALLOWED]
        self.assertEqual(bad, [], "%d of %d written lines read as another molecule" % (len(bad), self.n_cases))

    def test_every_exact_brand_exception_shows_the_near_generic(self):
        lines = [x for x in self.wrong if ALLOWED.get((x[1], x[3]), "").endswith("shown beside it")]
        self.assertGreater(len(lines), 0)
        self.assertEqual([x for x in lines if "also_close_to" not in self.R.resolve(x[2])], [])

    def test_every_exception_given_as_a_held_name_is_one(self):
        for (q, read), why in ALLOWED.items():
            if why.startswith(("held brand name", "the damaged string is itself")):
                lq = N.light(q)
                mols = [m for m, n in self.R.names.items() if n in read.split("+")]
                self.assertTrue(self.R._held_drugs(lq) or lq in self.R.brand_idx or self.R._brand_named(lq, mols), q)


@unittest.skipIf(TABLE is None, "no real table")
class WrittenLines(unittest.TestCase):
    """The reported lines and the one-edit ruling."""
    @classmethod
    def setUpClass(cls):
        cls.R = resolver.load(TABLE)
        if "metformin" not in cls.R.alias:
            raise unittest.SkipTest("not a table with these names")

    def test_a_strength_or_form_word_never_reaches_another_drug(self):
        for line in ("Inj dextra 40", "dextra 70"):
            r = self.R.resolve(line)
            self.assertEqual((r["status"], r["ingredients"]), ("unresolved", []), line)

    def test_an_exact_brand_name_reads_the_brand_and_shows_the_near_generic(self):
        for line, name, near in (("aclofen", "aceclofenac", "baclofen"), ("someprazole 20mg", "omeprazole", "esomeprazole"),
                                 ("Eloxicam 20mg", "piroxicam", "meloxicam"), ("Tab Mentol 20mg", "fluoxetine", "menthol"),
                                 ("Inj Danzol", "ketoconazole", "danazol")):
            r = self.R.resolve(line)
            self.assertEqual([i["name"] for i in r["ingredients"]], [name], line)
            self.assertIn(near, r["also_close_to"]["names"], line)
            self.assertTrue(r["also_close_to"]["note"].startswith("also close to "), line)
        self.assertNotIn("also_close_to", self.R.resolve("danazol"))

    def test_a_real_brand_with_any_strength_or_form_is_read(self):
        for line, name in (("Inj Nitrocin", "nitroglycerin"), ("Tab Eptoin 100", "phenytoin"),
                           ("Tab Azee", "azithromycin"), ("Tab Crocin 500mg", "acetaminophen"),
                           ("Tab Terol", "tolterodine"), ("Inj Biotrax 1g", "ceftriaxone"),
                           ("Inj Campto", "irinotecan"), ("Tab Qutipine 50mg", "quetiapine"),
                           ("Tab Regestrone", "norethindrone"), ("Tab Sitapride", "sitagliptin"),
                           ("Sitapride 100", "sitagliptin"), ("Inj Setrol", "sodium tetradecyl sulfate")):
            r = self.R.resolve(line)
            self.assertEqual([i["name"] for i in r["ingredients"]], [name], line)

    def test_a_skin_brand_is_a_local_line(self):
        for line in ("Doil-MR Liniment", "Rolosol Liniment", "Fasiclo 4X Nano Gel"):
            r = self.R.resolve(line)
            if r["status"] == "resolved":                  # these brands came with the later table
                self.assertEqual((r["route"], r["form_source"]), ("topical", "line_word"), line)

    def test_one_edit_one_drug_is_read_and_says_so(self):
        for line, name in (("metfromin", "metformin"), ("metformn 500mg", "metformin"),
                           ("clopidogrl+aspirin", "clopidogrel")):
            r = self.R.resolve(line)
            self.assertEqual(r["status"], "resolved", line)
            self.assertIn(name, [i["name"] for i in r["ingredients"]], line)
            self.assertEqual([a["read_as"] for a in r["spelling_assumed"]], [name], line)
            self.assertIn("Spelling assumed", r["spelling_assumed"][0]["note"])

    def test_two_edits_and_a_rival_are_only_suggested(self):
        for line in ("metfrmn", "coumari"):
            r = self.R.resolve(line)
            self.assertEqual(r["status"], "unresolved", line)
            self.assertNotIn("spelling_assumed", r)
        self.assertEqual(self.R.resolve("coumari")["suggestions"], ["coumarin", "coumadin"])

    def test_an_exact_name_carries_no_assumption(self):
        for line in ("Tab Clopidogrel 75mg", "Coumadin"):
            r = self.R.resolve(line)
            self.assertEqual(r["status"], "resolved", line)
            self.assertNotIn("spelling_assumed", r)


if __name__ == "__main__":
    unittest.main()
