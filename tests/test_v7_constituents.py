"""V7 integ: DR product -> constituents. Run only this module (never `unittest discover`):
    python3 -B -m unittest tests.test_v7_constituents
The unit tests use a small fixture constituents file built here. The integration class needs the real packs (env.sh of fix2) and
is skipped when they are not present."""
import glob
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))

from api import drconst  # noqa: E402

SCHEMA = """
create table meta(key text primary key, value text);
create table product(pid text primary key, kind text, name text, name_norm text, product_form text, n_constituents integer);
create table pkey(key text, pid text);
create table constituent(pid text, pos integer, kind text, target_id text, name text, amount_value real, amount_unit text,
  potency_value real, potency_scale text, match_method text, confidence text, raw text, note text);
"""


def cons(kind, tid, name, av=None, au=None, pv=None, ps=None, mm="exact", conf="high", raw=None, note=None):
    return (kind, tid, name, av, au, pv, ps, mm, conf, raw or name, note)


FIX = {
    # pid: (kind, name, form, [constituents])
    "DRS1": ("drug", "Dolo 650 Tablet", "Tablet", [cons("molecule", "11", "acetaminophen", 650, "mg")]),
    "DRS2": ("drug", "Dolo 650 Tablet", "Tablet", [cons("molecule", "11", "acetaminophen", 650, "mg")]),     # same name, same makeup
    "DRS3": ("drug", "Zed Tablet", "Tablet", [cons("molecule", "11", "acetaminophen", 500, "mg")]),
    "DRS4": ("drug", "Zed Syrup", "Syrup", [cons("molecule", "12", "ibuprofen", 100, "mg")]),
    "DR1": ("otc", "Liv Herbal", "Tablet", [cons("unknown", "", "capparis spinosa", mm="synonym", conf="medium"),
                                           cons("v5_substance", "milk_thistle", "milk_thistle")]),
    "DR2": ("otc", "Arnica 30C", "Dilution", [cons("homeopathic", "remedy:arnica montana", "arnica montana", pv=30, ps="C", mm="homeo")]),
    "DR3": ("otc", "Arnica Q", "Drops", [cons("homeopathic", "remedy:arnica montana", "arnica montana", pv=0, ps="Q", mm="homeo")]),
    "DR4": ("otc", "Soap Bar", "Bar", [cons("fragrance", "", "fragrance"), cons("excipient", "", "glycerine")]),
    "DR5": ("otc", "Arnica 2X", "Dilution", [cons("homeopathic", "mol:1628", "arnica montana", pv=2, ps="X", mm="homeo")]),
    "DR6": ("otc", "Unknown Pot", "Dilution", [cons("homeopathic", "", "cina", mm="homeo")]),
    # 7.0.1: the active the product name states
    "DRN1": ("otc", "Acme Zinc 25mg Tablet", "Tablet", [cons("excipient", "", "magnesium stearate")]),
    "DRN2": ("otc", "Acme Zinc Plus Tablet", "Tablet", [cons("molecule", "12", "ibuprofen", 100, "mg")]),                  # DR contradicts the name
    "DRN3": ("otc", "Acme Zinc Vitamin B12 Tablet", "Tablet", [cons("molecule", "804", "vitamin B12"), cons("molecule", "11", "acetaminophen")]),
    "DRN4": ("otc", "Mystery Tonic", "Tablet", [cons("molecule", "811", "water"), cons("excipient", "", "sugar")]),         # only fillers, no active in the name
    "DRN5": ("otc", "Acme Bromelain Capsule", "Capsule", [cons("excipient", "", "cellulose")]),
    "DRN6": ("otc", "Acme Hydroxyzine Syrup", "Syrup", [cons("excipient", "", "sugar")]),                                  # hydroxyzine is not zinc
    "DRN7": ("otc", "Arnica Montana Dilution 30C", "Liquid", [cons("excipient", "", "sugar")]),
    "DRN8": ("otc", "Acme Linseed Oil", "Oil", [cons("v5_substance", "saw_palmetto", "saw_palmetto")]),                    # DR reads saw palmetto
}


def keys_of(norm):
    from build_constituents import name_keys
    return name_keys(norm)


def build_fixture(path):
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    for pid, (kind, name, form, cs) in sorted(FIX.items()):
        norm = drconst.light(name)
        db.execute("insert into product values (?,?,?,?,?,?)", (pid, kind, name, norm, form, len(cs)))
        for k in keys_of(norm):
            db.execute("insert into pkey values (?,?)", (k, pid))
        for i, c in enumerate(cs, 1):
            db.execute("insert into constituent values (?,?,?,?,?,?,?,?,?,?,?,?,?)", (pid, i) + c)
    db.execute("insert into meta values ('content_sha256','abc')")
    db.commit()
    db.close()


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = os.path.join(cls.tmp.name, "c.sqlite")
        build_fixture(cls.path)
        cls.dr = drconst.DRConst.open(cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()


class TestPotency(unittest.TestCase):
    def test_rule(self):
        P = drconst.pharmacological
        self.assertTrue(P(0, "Q"))
        self.assertTrue(P(3, "X"))
        self.assertFalse(P(4, "X"))
        self.assertTrue(P(1, "C"))
        self.assertFalse(P(2, "C"))
        self.assertFalse(P(30, "C"))
        self.assertFalse(P(10, "M"))
        self.assertFalse(P(2, "LM"))
        self.assertIsNone(P(None, ""))
        self.assertIsNone(P(None, "X"))

    def test_builder_rule_is_the_same(self):
        import build_constituents as B
        for v, s in [(0, "Q"), (3, "X"), (4, "X"), (1, "C"), (2, "C"), (30, "C"), (1, "M"), (5, "LM")]:
            self.assertEqual(B.pharmacological(v, s), drconst.pharmacological(v, s), (v, s))


class TestBuilderText(unittest.TestCase):
    def test_tokens_and_amounts(self):
        import build_constituents as B
        self.assertEqual(B.segs("Vitamin C 500mg, Zinc (10 mg)"), ["vitamin c", "zinc"])
        ps = B.pieces("Vitamin C (500mg), Zinc; Amla + Giloy")
        self.assertEqual(ps, ["Vitamin C (500mg)", "Zinc", "Amla", "Giloy"])
        m = B.AMT.search("Vitamin C (500mg)")
        self.assertEqual((m.group(1), m.group(2)), ("500", "mg"))

    def test_name_keys_strip_form_words_only(self):
        import build_constituents as B
        self.assertEqual(B.name_keys("dolo 650 tablet"), ["dolo 650 tablet", "dolo 650"])
        self.assertEqual(B.name_keys("liv 52 ds"), ["liv 52 ds"])      # ds is part of the brand name
        self.assertEqual(B.name_keys("zed"), ["zed"])

    def test_otc_constituents_with_stub_mapper(self):
        import build_constituents as B

        class M:
            def token(self, t, raw):
                if t == "vitamin c":
                    return [dict(kind="molecule", target_id="5", name="ascorbic acid", match_method="exact", confidence="high", raw=raw)]
                if t == "glycerine":
                    return [dict(kind="excipient", target_id="", name="glycerine", match_method="synonym", confidence="medium", raw=raw)]
                return [dict(kind="unknown", target_id="", name=t, match_method="", confidence="", raw=raw)]
        out = B.otc_constituents(M(), "Vitamin C 500 mg, Glycerine, Zorbaflux")
        self.assertEqual([c["kind"] for c in out], ["molecule", "excipient", "unknown"])
        self.assertEqual((out[0]["amount_value"], out[0]["amount_unit"]), (500.0, "mg"))
        self.assertNotIn("amount_value", out[2])


class TestMatch(Fixture):
    def test_exact_name_and_form_word(self):
        rec, why = self.dr.match("Dolo 650 Tablet")
        self.assertIsNone(why)
        self.assertEqual(rec["constituents"][0]["name"], "acetaminophen")
        self.assertEqual(rec["variants"], 2)
        rec2, _ = self.dr.match("dolo 650")
        self.assertEqual(rec2["pid"], rec["pid"])
        rec3, _ = self.dr.match("DOLO-650 tab")
        self.assertEqual(rec3["pid"], rec["pid"])

    def test_no_prefix_or_fuzzy_match(self):
        self.assertEqual(self.dr.match("Dolo 65")[1], "none")
        self.assertEqual(self.dr.match("Dolo 650 Plus")[1], "none")
        self.assertEqual(self.dr.match("x")[1], "none")
        self.assertEqual(self.dr.match("650")[1], "none")

    def test_two_makeups_under_one_name_is_ambiguous_never_a_guess(self):
        rec, why = self.dr.match("Zed")
        self.assertIsNone(rec)
        self.assertEqual(why, "ambiguous")
        rec, why = self.dr.match("Zed", form="syrup")      # the form picks the variant
        self.assertIsNone(why)
        self.assertEqual(rec["pid"], "DRS4")

    def test_split(self):
        got = self.dr.split("Dolo 650 + warfarin")
        self.assertEqual([p["text"] for p in got], ["Dolo 650", "warfarin"])
        self.assertEqual([p["dr"] for p in got], [True, False])
        self.assertIsNone(self.dr.split("warfarin + aspirin"))
        self.assertIsNone(self.dr.split("Dolo 650"))

    def test_pin_refused(self):
        with self.assertRaises(ValueError):
            drconst.DRConst.open(self.path, "deadbeef")
        self.assertIsNone(drconst.DRConst.open(None))


class Res:
    """the part of the resolver that drconst.apply uses"""
    names = {11: "acetaminophen", 12: "ibuprofen", 1628: "Arnica montana extract", 816: "zinc", 804: "vitamin B12", 811: "water", 396: "hydroxyzine",
             449: "linseed oil"}
    status = {}
    alias = {"zinc": ((816,), "exact_alias"), "vitamin b12": ((804,), "exact_alias"), "hydroxyzine": ((396,), "exact_alias"),
             "linseed oil": ((449,), "exact_alias")}

    @staticmethod
    def has_pairs(m):
        return m in (11, 12, 816, 804, 396, 449)


class Prod:
    import re as _re
    facts = {"milk_thistle": [1], "arnica montana": [1], "bromelain": [1], "saw_palmetto": [1]}
    substances = [("bromelain", [_re.compile("bromelain")]), ("saw_palmetto", [_re.compile("saw palmetto")])]
    remedies = {}

    @staticmethod
    def substance_keys(*n):
        return {x.lower() for x in n if x.lower() in Prod.facts}   # fix1: a herb counts as checked only when the layer holds facts for it


class Svc:
    resolver = Res()
    products = Prod()


def item(lid="L0", text="x"):
    return {"line_id": lid, "text": text, "code": None, "form": None, "route": None, "dose": None, "daily_dose": None, "dose_unit": None,
            "status": None, "start": None, "stop": None}


class TestApply(Fixture):
    def run_apply(self, text, base=None, form=None):
        rec, why = self.dr.match(text, form)
        self.assertIsNotNone(rec, (text, why))
        r = base or {"input": text, "status": "unresolved", "ingredients": [], "candidate_sets": [{"mol_ids": [1]}]}
        it = item(text=text)
        items = [it]
        r2, virt, plan = drconst.apply(Svc(), it, r, rec, items, {"used": {"L0"}})
        self.shadow = [v for v in virt if ".t" in v["line_id"]]
        return r2, [v for v in virt if ".c" in v["line_id"]], plan

    def test_drug_goes_to_the_table_line(self):
        r2, virt, plan = self.run_apply("Dolo 650")
        self.assertEqual(r2["status"], "resolved")
        self.assertEqual([i["mol_id"] for i in r2["ingredients"]], [11])
        self.assertEqual(virt, [])
        self.assertEqual(r2["dr"]["source"], "Data Requisite Oct 2026")
        self.assertEqual(r2["dr"]["product_id"], "DRS1")
        self.assertNotIn("candidate_sets", r2)
        self.assertEqual(plan[0]["amount"], "650mg")

    def test_unresolved_base_line_keeps_its_own_words_as_a_shadow_line(self):
        self.run_apply("Dolo 650")
        self.assertEqual([v["text"] for v in self.shadow], ["Dolo 650"])
        self.assertEqual(self.shadow[0]["dr_virtual"], "L0")
        base = {"input": "Dolo 650", "status": "resolved", "ingredients": [{"mol_id": 11, "name": "acetaminophen", "match": "brand", "has_pairs": True}]}
        self.run_apply("Dolo 650", base=base)
        self.assertEqual(self.shadow, [])

    def test_herb_product_gives_virtual_line_and_a_gap(self):
        r2, virt, plan = self.run_apply("Liv Herbal")
        self.assertTrue(r2.get("dr_nomol"))
        self.assertEqual(len(virt), 1)
        self.assertEqual(virt[0]["text"], "milk thistle")
        self.assertEqual(virt[0]["dr_virtual"], "L0")
        self.assertEqual(virt[0]["line_id"], "L0.c1")
        kinds = {p["name"]: p["checked"] for p in plan}
        self.assertEqual(kinds["capparis spinosa"], "not_assessed")
        self.assertIn("ingredient not assessed for interactions: capparis spinosa", [p["note"] for p in plan if p["checked"] == "not_assessed"])

    def test_high_potency_is_never_pair_checked(self):
        r2, virt, plan = self.run_apply("Arnica 30C")
        self.assertEqual(virt, [])
        self.assertEqual(r2["ingredients"], [])
        self.assertEqual(plan[0]["checked"], "no_pharmacological_interaction_expected")
        self.assertEqual(plan[0]["note"], "homeopathic potency: no pharmacological interaction expected")

    def test_mother_tincture_is_read_as_the_source(self):
        r2, virt, plan = self.run_apply("Arnica Q")
        self.assertEqual(len(virt), 1)
        self.assertEqual(virt[0]["text"], "arnica montana mother tincture")
        self.assertEqual(plan[0]["checked"], "v5_pending")

    def test_low_potency_with_a_table_source_goes_to_the_line(self):
        r2, virt, plan = self.run_apply("Arnica 2X")
        self.assertEqual([i["mol_id"] for i in r2["ingredients"]], [1628])
        self.assertEqual(virt, [])

    def test_unstated_potency_is_a_gap_not_silence(self):
        r2, virt, plan = self.run_apply("Unknown Pot")
        self.assertEqual(plan[0]["checked"], "not_assessed")

    def test_excipients_and_fragrance_are_recorded_never_checked(self):
        r2, virt, plan = self.run_apply("Soap Bar")
        self.assertEqual([p["checked"] for p in plan], ["recorded_not_checked"] * 2)
        self.assertEqual(virt, [])
        self.assertEqual(r2["ingredients"], [])

    def test_brand_read_is_kept_and_unioned(self):
        base = {"input": "Dolo 650", "status": "resolved", "ingredients": [{"mol_id": 12, "name": "ibuprofen", "match": "brand", "has_pairs": True}]}
        r2, virt, plan = self.run_apply("Dolo 650", base=base)
        self.assertEqual(sorted(i["mol_id"] for i in r2["ingredients"]), [11, 12])

    def test_fill_settles_v5_pending_from_what_v5_did(self):
        r2, virt, plan = self.run_apply("Liv Herbal")
        v5 = {"status": "checked", "lines": [{"line_id": "L0.c1", "ingredients": [{"coverage": "checked_facts_only"}]}]}
        drconst.fill(plan, v5, True, Svc())
        self.assertEqual([p["checked"] for p in plan], ["not_assessed", "v5_substance"])
        r2, virt, plan = self.run_apply("Liv Herbal")
        drconst.fill(plan, {"status": "checked", "lines": [{"line_id": "L0.c1", "ingredients": [{"coverage": "no_interaction_data"}]}]}, True, Svc())
        self.assertEqual(plan[1]["checked"], "not_assessed")
        r2, virt, plan = self.run_apply("Liv Herbal")
        drconst.fill(plan, None, False, Svc())            # v5 not asked: said so, not silent
        self.assertIn("send options.v5", plan[1]["note"])


def sources(plan):
    return {p["name"]: p.get("source") for p in plan}


class TestNameActive(Fixture):
    """7.0.1: OTC products read the active from the product NAME"""
    run_apply = TestApply.run_apply

    def test_named_active_the_dr_list_lacks_is_added_with_its_source(self):
        r2, virt, plan = self.run_apply("Acme Zinc 25mg Tablet")
        self.assertEqual([i["mol_id"] for i in r2["ingredients"]], [816])
        self.assertEqual(sources(plan)["zinc"], "product_name")
        self.assertTrue(r2["dr_checkable"])
        self.assertEqual(r2["dr"]["name_read"], ["zinc"])

    def test_dr_list_that_differs_from_the_name_is_kept_and_the_name_is_added(self):
        # fix round 1 (gate B2): union, never replace
        r2, virt, plan = self.run_apply("Acme Zinc Plus Tablet")
        self.assertEqual(sorted(i["mol_id"] for i in r2["ingredients"]), [12, 816])
        self.assertIn("ibuprofen", [p["name"] for p in plan])
        self.assertNotIn("name_contradiction", r2["dr"])

    def test_agreeing_name_and_list_give_the_union_and_extra_dr_actives_stay(self):
        r2, virt, plan = self.run_apply("Acme Zinc Vitamin B12 Tablet")
        self.assertEqual(sorted(i["mol_id"] for i in r2["ingredients"]), [11, 804, 816])
        self.assertEqual(sources(plan)["vitamin B12"], None)                   # DR's own entry is kept as DR's
        self.assertEqual(sources(plan)["zinc"], "product_name")
        self.assertNotIn("name_contradiction", r2["dr"])

    def test_fillers_only_and_no_named_active_is_not_checkable(self):
        r2, virt, plan = self.run_apply("Mystery Tonic")
        self.assertFalse(r2["dr_checkable"])                                   # the caller keeps the base reading (unresolved)
        self.assertEqual([p["checked"] for p in plan], ["recorded_not_checked"] * 2)

    def test_named_supplement_goes_to_the_supplement_layer(self):
        r2, virt, plan = self.run_apply("Acme Bromelain Capsule")
        self.assertEqual([v["text"] for v in virt], ["bromelain"])
        self.assertTrue(r2["dr_checkable"])

    def test_whole_words_only_hydroxyzine_is_not_zinc(self):
        r2, virt, plan = self.run_apply("Acme Hydroxyzine Syrup")
        self.assertEqual([i["mol_id"] for i in r2["ingredients"]], [396])
        self.assertNotIn(816, [i["mol_id"] for i in r2["ingredients"]])

    def test_reader_never_matches_inside_a_word(self):
        rd = drconst.drname.NameReader(Svc())
        self.assertEqual(rd.read("Hydroxyzine 10mg Tablet")[0]["target_id"], "396")
        self.assertEqual([c for c in rd.read("Zincovit Tablet") if c["target_id"] == "816"], [])
        self.assertEqual([c["name"] for c in rd.read("Sugar Free Tablet")], [])

    def test_dr_supplement_is_kept_and_the_name_is_added(self):
        r2, virt, plan = self.run_apply("Acme Linseed Oil")
        self.assertEqual([i["mol_id"] for i in r2["ingredients"]], [449])
        self.assertEqual([v["text"] for v in virt], ["saw palmetto"])           # union: DR's saw palmetto stays
        self.assertNotIn("name_contradiction", r2["dr"])

    def test_homeopathic_name_with_potency_is_read_as_the_remedy(self):
        rd = drconst.drname.NameReader(Svc())
        rd.remedy["arnica montana"] = {"remedy": "arnica montana", "v5": "remedy:arnica montana", "mol": None, "substance": "arnica montana"}
        rd._cache.clear()
        c = rd.read("Arnica Montana Dilution 30C")
        self.assertEqual([(x["kind"], x["potency_value"], x["potency_scale"]) for x in c], [("homeopathic", 30.0, "C")])
        self.assertEqual(drconst.drname.parse_potency("Arnica 200 CH"), (200.0, "C"))
        self.assertEqual(drconst.drname.parse_potency("Arnica 3D"), (3.0, "X"))
        self.assertEqual(drconst.drname.parse_potency("Arnica Mother Tincture"), (0.0, "Q"))

    def test_dilution_above_6x_gives_no_ethanol_warning(self):
        P = lambda pot: [{"kind": "homeopathic", "potency": pot, "checked": "no_pharmacological_interaction_expected"}]
        self.assertTrue(drconst._dilution_above_6x(P("30C")))
        self.assertTrue(drconst._dilution_above_6x(P("10M")))
        self.assertTrue(drconst._dilution_above_6x(P("7X")))
        self.assertFalse(drconst._dilution_above_6x(P("6X")))
        self.assertFalse(drconst._dilution_above_6x(P("3C")))
        self.assertFalse(drconst._dilution_above_6x(P("Q")))
        self.assertFalse(drconst._dilution_above_6x([{"kind": "molecule", "checked": "table_molecule"}] + P("30C")))


class TestFormGuard(unittest.TestCase):
    """7.0.1: a DR local form (Gel) is copied only when the name has no oral or systemic word"""
    class S:
        @staticmethod
        def _classify(f, route, x):
            return {"local": f.lower() in ("gel", "cream")}

    def run_form(self, name, form="Gel"):
        rec = {"name": name, "product_form": form, "full_name": True, "all_forms": [form], "kind": "drug"}
        r2 = {}
        drconst._dr_form(self.S(), r2, rec)
        return r2

    def test_a_real_gel_still_takes_the_form(self):
        self.assertEqual(self.run_form("Soothe Gel").get("form"), "gel")

    def test_oral_words_block_the_copy(self):
        for n in ("Pedaflu-PDS Gelly Strawberry", "Culicold-DP 250 Gelly", "Allugel MPS Liquid Mint", "Gelumon MPS Liquid Mint Sugar Free", "Acme Jelly",
                  "Acme Suspension", "Acme Syrup", "Acme Tablet", "Acme Tab", "Acme Capsule", "Acme Cap", "Acme Oral Gel", "Acme Sachet", "Acme Granules",
                  "Acme Chewable", "Acme Lozenge"):
            self.assertEqual(self.run_form(n), {}, n)

    def test_partial_name_is_still_not_copied(self):
        rec = {"name": "Soothe Gel", "product_form": "Gel", "full_name": False, "all_forms": ["Gel"], "kind": "drug"}
        r2 = {}
        drconst._dr_form(self.S(), r2, rec)
        self.assertEqual(r2, {})


class TestWithin(unittest.TestCase):
    def test_pairs_inside_one_product_are_moved_out(self):
        out = {"alerts": [{"line_a": "L0", "line_b": "L0.c1", "grade": "major"}, {"line_a": "L0", "line_b": "L1", "grade": "major"}],
               "v5": {"table_alerts": [{"line_a": "L0.c1", "line_b": "L0.c2"}]}}
        moved = drconst.within(out, {"L0": "L0", "L0.c1": "L0", "L0.c2": "L0"})
        self.assertEqual(len(moved), 2)
        self.assertEqual([a["line_b"] for a in out["alerts"]], ["L1"])
        self.assertEqual(out["v5"]["table_alerts"], [])


# ---------------------------------------------------------------- integration (real packs)
ASSETS = os.path.expanduser("~/v6/v601/merge/out/assets")
CONS = os.environ.get("DDI_DR_CONSTITUENTS") or os.path.expanduser("~/v7/integ/data/dr_constituents.sqlite")


@unittest.skipUnless(glob.glob(ASSETS + "/ddi-v6data*.ddipack") and os.path.exists(CONS), "real packs not present")
class TestLive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["DDI_DR_CONSTITUENTS"] = CONS
        from api.lib import open_checker
        g = lambda k: glob.glob(ASSETS + "/ddi-%s*.ddipack" % k)[0]
        pin = lambda p: [x.split()[1] for x in open(p + ".sha256") if x.startswith("content_sha256")][0]
        T, V4, V5, V6 = g("table"), g("v4data"), g("v5data"), g("v6data")
        cls.C = open_checker(T, pin(T), v4_path=V4, v4_expect_content_sha256=pin(V4), v5_path=V5, v5_expect_content_sha256=pin(V5),
                             v6_path=V6, v6_expect_content_sha256=pin(V6))

    def chk(self, *texts, **opt):
        return self.C.check({"items": [{"text": t} for t in texts], "options": dict({"v4": True, "v5": True, "v6": True}, **opt)})

    def test_a_dr_drug_resolves_and_reports_its_source(self):
        r = self.chk("Dolo 650 Tablet", "warfarin")
        d = [x for x in r["dr_lines"]]
        self.assertTrue(d)
        self.assertEqual(d[0]["source"], "Data Requisite Oct 2026")
        self.assertTrue(d[0]["product_id"].startswith("DRS"))
        self.assertTrue(r["alerts"])

    def test_generic_typed_line_is_unchanged(self):
        r = self.chk("paracetamol", "warfarin")
        self.assertNotIn("dr_lines", r)

    def test_high_potency_homeopathic_has_no_pair_check_and_says_so(self):
        r = self.chk("Arnica Montana 30C", "warfarin")
        self.assertEqual([a for a in r["alerts"] if "arnica" in json.dumps(a).lower()], [])


if __name__ == "__main__":
    unittest.main()
