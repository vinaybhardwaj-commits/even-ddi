"""v1.0.1 triage: faults first seen on table v1.1.4b, shown on rows added to the small fixture table (any machine)."""
import shutil
import tempfile
import unittest
from pathlib import Path

import resolver
from tests.resolver_testlib import FIXTURE


def table(case, **rows):
    """A copy of the fixture table with `rows` (file stem -> csv lines) appended."""
    d = Path(tempfile.mkdtemp(prefix="ddi-v101t-")) / "t"
    case.addClassCleanup(shutil.rmtree, str(d.parent), True)
    shutil.copytree(FIXTURE, d)
    for stem, lines in rows.items():
        with open(d / (stem + ".csv"), "a", encoding="utf-8", newline="") as f:
            f.write("".join(x + "\n" for x in lines))
    return resolver.load(d)


def names(r):
    return sorted(i["name"] for i in r["ingredients"])


class AmbiguousInnInABrandLine(unittest.TestCase):
    """The table marks the INN 'doxepin' ambiguous (one source text names two products).  A brand line that holds the
    word and lacks the molecule still disagrees with it: union, flagged, never silently the brand's set alone."""

    @classmethod
    def setUpClass(cls):
        cls.R = table(cls, molecules=["901,doxepin,anchored_rxnorm,,,true,true", "902,doxylamine,anchored_rxnorm,,,true,true"],
                      aliases=["doxepin,901,preferred,", "doxepin,902,source_name,"],
                      brands=["901,Doxepin Tablet,doxepin tablet,tablet,oral"], brand_ingredients=["901,902,"],
                      pairs=["1,901,,,major,source_stated,false,,,,,,monitor,,,,false,",
                             "1,902,,,moderate,source_stated,false,,,,,,monitor,,,,false,"])

    def test_brand_line_keeps_the_named_molecule(self):
        for r in (self.R.resolve("Doxepin Tablet"), self.R.resolve_fields(brand_name="Doxepin Tablet")):
            self.assertEqual((names(r), r.get("sources_disagree")), (["doxepin", "doxylamine"], True), r)

    def test_the_bare_inn_reads_its_own_molecule(self):
        # FDA cross-check E2 (Veda, 15 Dec 2026): the bare INN "doxepin" is the tricyclic (resolver CODE_ALIASES); before, it was
        # could-not-check, so linezolid + doxepin never fired. The brand line "Doxepin Tablet" keeps its own reading (above).
        r = self.R.resolve("doxepin")
        self.assertEqual((r["status"], names(r)), ("resolved", ["doxepin"]))


class InsulinItemAgainstItsBrandPart(unittest.TestCase):
    """A formulary item written "<generic>-<BRAND>" lists regular insulin for a brand whose own rows are another
    insulin (NovoRapid = aspart): both are checked and the line is flagged.  Only insulin-with-insulin; other
    "<generic>-<BRAND>" items are not read by their brand part."""

    @classmethod
    def setUpClass(cls):
        flags = "anchored_rxnorm,,,true,true"
        cls.R = table(cls, molecules=["903,\"insulin, regular, human\"," + flags, "904,\"insulin aspart, human\"," + flags,
                                      "905,sitagliptin," + flags],
                      brands=["902,Novorapid FlexPen,novorapid flexpen,injection,", "904,Novorapid,novorapid,injection,", "903,Oxra,oxra,tablet,oral"],
                      brand_ingredients=["902,904,", "904,904,", "903,905,"],
                      formulary_items=["F901,insulin -NOVORAPID FLEXPEN,insulin novorapid flexpen,injection,,903,,INSULIN,insulin",
                                       "F903,insulin -NOVORAPID PENFIL,insulin novorapid penfil,injection,,903,,INSULIN,insulin",
                                       "F902,paracetamol-OXRA,paracetamol oxra,tablet,oral,1,,PARACETAMOL,paracetamol"],
                      pairs=["1,%d,,,moderate,source_stated,false,,,,,,monitor,,,,false," % m for m in (903, 904, 905)])

    def test_both_insulins_flagged(self):
        t = "insulin -NOVORAPID FLEXPEN"
        for r in (self.R.resolve(t), self.R.resolve("", code="F901"), self.R.resolve(t, code="F901")):
            self.assertEqual((names(r), r.get("sources_disagree")),
                             (["insulin aspart, human", "insulin, regular, human"], True), r)

    def test_device_word_no_brand_row_spells(self):
        r = self.R.resolve("insulin -NOVORAPID PENFIL")
        self.assertEqual((names(r), r.get("sources_disagree")),
                         (["insulin aspart, human", "insulin, regular, human"], True), r)

    def test_other_items_keep_their_own_set(self):
        r = self.R.resolve("", code="F902")
        self.assertEqual((names(r), r.get("sources_disagree")), (["paracetamol"], None), r)


class BareBrandSharingASynonym(unittest.TestCase):
    """A brand listed without ingredients whose first word is a mere synonym of a molecule ('Match 150mg Injection',
    'match' -> lufenuron) is could-not-check; a molecule's own INN in that place is still read."""

    @classmethod
    def setUpClass(cls):
        cls.R = table(cls, molecules=["906,lufenuron,anchored_rxnorm,,,true,true", "907,oxytocin,anchored_rxnorm,,,true,true"],
                      aliases=["lufenuron,906,preferred,", "match,906,gsrs,", "oxytocin,907,preferred,"],
                      brands=["905,Match 150mg Injection,match 150mg injection,injection,",
                              "906,Oxytocin Injection,oxytocin injection,injection,"],
                      pairs=["1,%d,,,moderate,source_stated,false,,,,,,monitor,,,,false," % m for m in (906, 907)])

    def test_synonym_word_is_could_not_check(self):
        for r in (self.R.resolve("Match 150mg Injection"), self.R.resolve_fields(brand_name="Match 150mg Injection")):
            self.assertEqual((r["status"], r["ingredients"]), ("unresolved", []), r)
            self.assertIn(["lufenuron"], [c["names"] for c in r["candidate_sets"]], r)

    def test_written_with_strength_or_short_form_words_is_could_not_check(self):
        for t in ("Match 150mg", "Match 150mg Inj", "Inj Match 150mg", "Inj. Match 150 mg", "Match Inj", "Match 100mg"):
            for r in (self.R.resolve(t), self.R.resolve_fields(brand_name=t)):
                self.assertEqual((r["status"], r["ingredients"]), ("unresolved", []), (t, r))
                self.assertIn(["lufenuron"], [c["names"] for c in r["candidate_sets"]], (t, r))

    def test_own_inn_is_still_read(self):
        for t in ("Oxytocin Injection", "Inj Oxytocin 5IU", "Lufenuron 150mg"):
            self.assertEqual(names(self.R.resolve(t)), ["lufenuron" if t[0] == "L" else "oxytocin"], t)


class ShortFixAgainstABrandOfTheLinesOwnName(unittest.TestCase):
    """A confirmed name fix of 'myo' (inositol) never overrules brand rows that carry exactly the line's name words
    ('Myo MR 150', rows 'Myo-MR 150mg Tablet' = tolperisone)."""

    @classmethod
    def setUpClass(cls):
        cls.R = table(cls, molecules=["908,inositol,anchored_rxnorm,,,true,true", "909,tolperisone,anchored_rxnorm,,,true,true"],
                      aliases=["myo,908,confirmed_fix,x"],
                      brands=["907,Myo-MR 150mg Tablet,myo mr 150mg tablet,tablet,oral",
                              "908,Myo-MR OD 450mg Tablet,myo mr od 450mg tablet,tablet,oral"],
                      brand_ingredients=["907,909,", "908,909,"],
                      pairs=["1,%d,,,moderate,source_stated,false,,,,,,monitor,,,,false," % m for m in (908, 909)])

    def test_never_the_short_fix(self):
        for t in ("Myo MR 150", "Myo MR OD 450", "Myo-MR 150"):
            r = self.R.resolve(t)
            self.assertNotIn("inositol", names(r), r)
            if r["status"] != "resolved":
                self.assertIn(["tolperisone"], [c["names"] for c in r["candidate_sets"]], r)

    def test_the_fix_itself_stays(self):
        for t in ("Myo", "Tab Myo 50mg"):
            self.assertEqual(names(self.R.resolve(t)), ["inositol"], t)


class ABrandLedByADroppedWordIsAnotherName(unittest.TestCase):
    """'daily' is dropped as a frequency word, so the brand 'Daily Iron Tablet' sat in the family of plain 'iron' and made
    'Tab Iron 100mg' could-not-check.  A line without that word does not name that brand."""

    @classmethod
    def setUpClass(cls):
        cls.R = table(cls, molecules=["910,iron,anchored_rxnorm,,,true,true", "911,ferrous ascorbate,anchored_rxnorm,,,true,true"],
                      aliases=["iron,910,preferred,"], brands=["909,Daily Iron Tablet,daily iron tablet,tablet,oral"],
                      brand_ingredients=["909,911,"],
                      pairs=["1,%d,,,moderate,source_stated,false,,,,,,monitor,,,,false," % m for m in (910, 911)])

    def test_plain_name_with_form_is_read(self):
        for t in ("Tab Iron", "Tab Iron 100mg", "Iron Tablet"):
            self.assertEqual(names(self.R.resolve(t)), ["iron"], t)

    def test_the_brand_itself_is_never_bare_iron(self):
        for t in ("Daily Iron", "Tab Daily Iron 1-0-0"):
            self.assertNotEqual(names(self.R.resolve(t)), ["iron"], t)


if __name__ == "__main__":
    unittest.main()
