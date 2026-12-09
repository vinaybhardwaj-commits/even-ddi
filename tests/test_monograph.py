"""GET /v1/monograph and GET /v1/search, on small fixture packs built here (no real DR pack, no real table).

Run only this module:  python3 -m unittest tests.test_monograph
"""
import hashlib
import os
import shutil
import sqlite3
import tempfile
import unittest

from api.core import Service
from api.monograph import Monograph, norm
from ddipack import drdata
from ddipack.pack import PackError, VerifyError
from tests.test_api_support import FakeEngine, FakeResolver

SCHEMA = """
CREATE TABLE images (product_id TEXT PRIMARY KEY, kind TEXT NOT NULL, n_urls INTEGER NOT NULL, urls TEXT NOT NULL);
CREATE TABLE otc_ingredients (product_id TEXT NOT NULL, position INTEGER NOT NULL, raw TEXT NOT NULL, normalised TEXT NOT NULL, PRIMARY KEY (product_id, position));
CREATE TABLE otc_products (id TEXT PRIMARY KEY, source_file TEXT NOT NULL, name TEXT NOT NULL, name_norm TEXT NOT NULL, category_raw TEXT NOT NULL, cat_l1 TEXT NOT NULL, cat_l2 TEXT NOT NULL, cat_l3 TEXT NOT NULL, marketer TEXT NOT NULL, product_type TEXT NOT NULL, packaging TEXT NOT NULL, package TEXT NOT NULL, qty TEXT NOT NULL, product_form TEXT NOT NULL, price_text TEXT NOT NULL, price REAL, key_ingredients_raw TEXT NOT NULL, directions_for_use TEXT NOT NULL, safety_information TEXT NOT NULL, country_of_origin TEXT NOT NULL);
CREATE TABLE product_classes (product_id TEXT NOT NULL, position INTEGER NOT NULL, class_type TEXT NOT NULL, class_name TEXT NOT NULL, PRIMARY KEY (product_id, position));
CREATE TABLE product_ingredients (product_id TEXT NOT NULL, position INTEGER NOT NULL, raw TEXT NOT NULL, molecule_id INTEGER, resolve_method TEXT NOT NULL, strength_raw TEXT NOT NULL, strength_value REAL, strength_unit TEXT NOT NULL, PRIMARY KEY (product_id, position));
CREATE TABLE product_interactions (product_id TEXT NOT NULL, entry_ix INTEGER NOT NULL, partner_raw TEXT NOT NULL, partner_molecule_id INTEGER, partner_method TEXT NOT NULL, route TEXT NOT NULL, severity TEXT NOT NULL, advice TEXT NOT NULL, entry_format TEXT NOT NULL, pair_raw TEXT NOT NULL, PRIMARY KEY (product_id, entry_ix));
CREATE TABLE product_safety (product_id TEXT NOT NULL, position INTEGER NOT NULL, domain TEXT NOT NULL, category TEXT NOT NULL, text TEXT NOT NULL, PRIMARY KEY (product_id, position));
CREATE TABLE products (product_id TEXT PRIMARY KEY, source_file TEXT NOT NULL, name TEXT NOT NULL, name_norm TEXT NOT NULL, marketer TEXT NOT NULL, composition TEXT NOT NULL, medicine_type TEXT NOT NULL, product_form TEXT NOT NULL, packaging_detail TEXT NOT NULL, package TEXT NOT NULL, qty TEXT NOT NULL, mrp_text TEXT NOT NULL, mrp REAL, prescription_required TEXT NOT NULL, habit_forming TEXT NOT NULL, primary_use TEXT NOT NULL, how_to_use TEXT NOT NULL, storage TEXT NOT NULL, country_of_origin TEXT NOT NULL, n_ingredients INTEGER NOT NULL, n_interactions INTEGER NOT NULL);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
"""
CONTENT = "ab" * 32

# molecules of the fake table: 1 warfarin, 2 aspirin, 3 acetaminophen, 4 amoxicillin, 5 clavulanate, 6 fluconazole
MOLS = {1: "warfarin", 2: "aspirin", 3: "acetaminophen", 4: "amoxicillin", 5: "clavulanate", 6: "fluconazole"}


def _prod(db, pid, name, mols, mrp, form="Tablet", marketer="Acme", use="Pain", n_int=0):
    comp = " + ".join("%s (%smg)" % (MOLS.get(m, "x"), s) for m, s in mols)
    db.execute("INSERT INTO products VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (pid, "d.csv", name, norm(name), marketer, comp, "drugs", form, "strip of 10", "Strip", "10",
                "" if mrp is None else str(mrp), mrp, "Rx", "No", use, "Take %s as advised" % name, "Store cool", "India", len(mols), n_int))
    for i, (m, s) in enumerate(mols, 1):
        db.execute("INSERT INTO product_ingredients VALUES (?,?,?,?,?,?,?,?)", (pid, i, MOLS[m], m, "exact", "%smg" % s, float(s), "mg"))
    db.execute("INSERT INTO product_classes VALUES (?,?,?,?)", (pid, 1, "Therapeutic Class", "ANALGESICS"))
    db.execute("INSERT INTO product_classes VALUES (?,?,?,?)", (pid, 2, "Chemical Class", "CHEM"))
    db.execute("INSERT INTO product_classes VALUES (?,?,?,?)", (pid, 3, "Action Class", "ACT"))
    for i, (dom, cat) in enumerate((("alcohol", "UNSAFE"), ("pregnancy", "CAUTION"), ("lactation", "SAFE"), ("driving", "SAFE"),
                                    ("kidney", "CAUTION"), ("liver", "CAUTION")), 1):
        db.execute("INSERT INTO product_safety VALUES (?,?,?,?,?)", (pid, i, dom, cat, "%s text for %s" % (dom, name)))


def build_dr(path, with_sidecar=True, content=CONTENT):
    if os.path.exists(path):
        os.unlink(path)
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    _prod(db, "DRS000001", "Dolo 650 Tablet", [(3, 650)], 30.0, use="Fever")
    _prod(db, "DRS000002", "Dolo 650 Suspension", [(3, 650)], 45.0, form="Suspension", use="Fever")
    _prod(db, "DRS000003", "Crocin 650 Tablet", [(3, 650)], 28.5, use="Fever")
    _prod(db, "DRS000004", "Paracip 650 Tablet", [(3, 650)], None, use="Fever")
    _prod(db, "DRS000005", "Calpol 500 Tablet", [(3, 500)], 10.0, use="Fever")
    _prod(db, "DRS000006", "Ecosprin 75 Tablet", [(2, 75)], 6.0, use="Prevention of clots", n_int=1)
    _prod(db, "DRS000007", "Warf 5 Tablet", [(1, 5)], 20.0, use="Prevention of clots", n_int=3)
    _prod(db, "DRS000008", "Augmentin 625 Duo Tablet", [(4, 500), (5, 125)], 200.0, use="Infection")
    _prod(db, "DRS000009", "Moxikind CV 625 Tablet", [(4, 500), (5, 125)], 150.0, marketer="Mankind", use="Infection")
    _prod(db, "DRS000010", "Mox CV 625 Tablet", [(4, 500), (5, 125)], 150.0, marketer="Zed", use="Infection")
    _prod(db, "DRS000011", "Moxikind CV 375 Tablet", [(4, 250), (5, 125)], 100.0, use="Infection")
    _prod(db, "DRS000012", "Zorin Tablet", [(6, 150)], 40.0, use="Fungal infection")
    for i in range(30):          # 30 more products with warfarin 5 mg: the substitute list is cut at 25
        _prod(db, "DRS0001%02d" % i, "Warfarex %d Tablet" % i, [(1, 5)], 30.0 + i)
    # DR interactions of the single-ingredient products
    ins = [("DRS000007", 1, "Aspirin", 2, "Severe", "oral", "Avoid aspirin with warfarin."),
           ("DRS000007", 2, "Fluconazole", 6, "Mild", "oral", "Watch the INR."),
           ("DRS000007", 3, "Purified Typhoid Vaccine", None, "Moderate", "injection", "Space the doses."),
           ("DRS000006", 1, "Warfarin", 1, "Life-threatening", "oral", "Bleeding risk."),
           ("DRS000006", 2, "Fluconazole", 6, "Moderate", "oral", "Raised aspirin level.")]
    for pid, ix, praw, pm, sev, route, adv in ins:
        db.execute("INSERT INTO product_interactions VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (pid, ix, praw, pm, "exact", route, sev, adv, "partner_route_severity", ""))
    db.execute("INSERT INTO images VALUES (?,?,?,?)", ("DRS000001", "drugs", 2, "https://x/1.jpg | https://x/2.jpg"))
    db.execute("INSERT INTO otc_products VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               ("DR000001", "otc.csv", "Arnica Montana 30 Dilution", norm("Arnica Montana 30 Dilution"), "Home > Homeopathy", "Home", "Homeopathy",
                "Dilutions", "Homeo Co", "Dilutions", "Bottle of 30 ml", "Bottle", "30 ml", "Liquid", "120", 120.0, "Arnica montana",
                "As directed", "Read the label", "India"))
    db.execute("INSERT INTO otc_products VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               ("DR000002", "otc.csv", "Arnica Gel", norm("Arnica Gel"), "Home > Skin", "Home", "Skin", "Gels", "Homeo Co", "Gel",
                "Tube of 20 g", "Tube", "20 g", "Gel", "", None, "Arnica; Aloe vera", "Apply", "External use", "India"))
    db.execute("INSERT INTO otc_ingredients VALUES (?,?,?,?)", ("DR000001", 1, "Arnica montana.", "arnica montana"))
    db.execute("INSERT INTO otc_ingredients VALUES (?,?,?,?)", ("DR000002", 1, "Aloe vera", "aloe vera"))
    for k, v in (("pack_format", "ddidrdata-1"), ("content_sha256", content), ("table_id", "ddi-drdata-202610"), ("period", "202610")):
        db.execute("INSERT INTO meta VALUES (?,?)", (k, v))
    db.commit()
    db.close()
    if with_sidecar:
        with open(path, "rb") as fh:
            h = hashlib.sha256(fh.read()).hexdigest()
        with open(path + ".sha256", "w") as f:
            f.write("file_sha256 %s\ncontent_sha256 %s\n" % (h, content))


def _sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def pair(a, b, grade):
    return {"mol_a": str(a), "mol_b": str(b), "grade": grade, "grade_basis": "label", "action": "avoid", "action_text": "text %s" % grade,
            "mechanism": "mech", "evidence": "E1;E2", "rule_ids": "R1", "name_a": MOLS[a], "name_b": MOLS[b]}


class MonoResolver:
    """Brands and generics of the fixture table."""
    table_id = "ddi-table-v0.9-fix00mono"
    GEN = {"warfarin": [1], "aspirin": [2], "acetaminophen": [3], "paracetamol": [3], "amoxicillin": [4], "fluconazole": [6],
           "amoxicillin clavulanate": [4, 5], "arnica montana": [7]}
    BRANDS = {"dolo 650": [3], "ecosprin 75": [2], "augmentin 625": [4, 5], "zzbrand": [3]}

    def __init__(self):
        self.alias = {k: (tuple(v), "exact_alias") for k, v in self.GEN.items() if all(m in MOLS for m in v)}
        self._bkey = sorted(self.BRANDS)
        self._bpid = list(range(len(self._bkey)))
        self.brand_idx = {k: i for i, k in enumerate(self._bkey)}

    def _vocab(self):
        return {w for k in list(self.GEN) + list(self.BRANDS) for w in k.split()}

    def _brand_mols(self, i):
        return self.BRANDS[self._bkey[i]]

    def resolve(self, text, code=None, form=None, route=None):
        self.calls = getattr(self, "calls", 0) + 1
        t = norm(text)
        out = {"input": text, "status": "unresolved", "ingredients": [], "unresolved_reason": "no_match"}
        mols = self.BRANDS.get(t) or self.GEN.get(t)
        if mols:
            out.update(status="resolved", unresolved_reason=None,
                       ingredients=[{"mol_id": m, "name": MOLS.get(m, "arnica montana extract"), "match": "exact_alias"} for m in mols])
        return out


class MonoEngine:
    table_id = "ddi-table-v0.9-fix00mono"
    refuted = False
    merged = {}

    def __init__(self):
        self.mol_names = dict(MOLS)
        self._pairs = {(1, 2): pair(1, 2, "major"), (1, 6): pair(1, 6, "moderate"), (2, 6): pair(2, 6, "moderate"),
                       (1, 3): pair(1, 3, "insufficient"), (2, 3): pair(2, 3, "minor")}

    def lookup(self, a, b):
        k = (a, b) if a < b else (b, a)
        return self._pairs.get(k)


V4 = {"table_id": "ddi-v4data-1-test", "allergy": {"members": {"nsaid": [2], "penicillin": [4]}}, "geri": {}}
V5 = {"table_id": "ddi-v5data-1-test", "substances": {"aloe": ["^aloe\\b", "aloe vera"]},
      "remedies": {"arnica montana": {"name": "arnica", "substance": "arnica"}}}
V6 = {"table_id": "ddi-v6data-1-test",
      "renal": {"warfarin": [{"act": "monitor", "quote": "renal quote"}]}, "hepatic": {"aspirin": [{"act": "avoid", "quote": "liver"}]},
      "pregnancy": {"warfarin": [{"quote": "preg"}]}, "lactation": {"aspirin": [{"quote": "lact"}]}, "lactmed": {"aspirin": [{"drug": "aspirin"}]},
      "beers": [{"item": "Aspirin", "members": [{"mol": "aspirin"}, {"mol": "other"}]}],
      "qt": {"fluconazole": {"quote": "qt"}}, "acb": {"aspirin": {"score": 1}},
      "pgx_rules": {"CYP2C9|warfarin": [{"action": "lower dose"}], "X|other": [{}]}}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="mono-test-")
        cls.path = os.path.join(cls.tmp, "ddi-drdata-test.ddipack")
        build_dr(cls.path)
        cls.dr = drdata.load(cls.path, CONTENT)
        cls.m = Monograph(cls.dr, MonoResolver(), MonoEngine(), V4, V5, V6)

    @classmethod
    def tearDownClass(cls):
        cls.dr.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def mono(self, q, hint=None):
        st, body, _ = self.m.monograph(q, hint)
        self.assertEqual(st, 200)
        return body

    def sec(self, body, name, i=0):
        return [s for s in body["sections"] if s["section"] == name][i]


class TestLoader(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mono-load-")
        self.path = os.path.join(self.tmp, "p.ddipack")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_pin_ok_and_read_only(self):
        build_dr(self.path)
        dr = drdata.load(self.path, CONTENT)
        self.assertEqual(dr.content_sha256, CONTENT)
        self.assertEqual(dr.period, "202610")
        with self.assertRaises(sqlite3.OperationalError):
            dr.db.execute("INSERT INTO meta VALUES ('x','y')")
        dr.close()

    def test_wrong_pin(self):
        build_dr(self.path)
        with self.assertRaises(VerifyError):
            drdata.load(self.path, "00" * 32)

    def test_file_changed_after_sidecar(self):
        build_dr(self.path)
        with open(self.path, "ab") as f:
            f.write(b"x")
        with self.assertRaises(VerifyError):
            drdata.load(self.path)

    def test_missing_sidecar_and_not_a_pack(self):
        build_dr(self.path, with_sidecar=False)
        with self.assertRaises(VerifyError):
            drdata.load(self.path)
        with open(self.path, "wb") as f:
            f.write(b"hello")
        with self.assertRaises(PackError):
            drdata.load(self.path)

    def test_sidecar_content_must_equal_pack_content(self):
        build_dr(self.path, content="cd" * 32)
        with open(self.path + ".sha256", "w") as f:
            f.write("file_sha256 %s\ncontent_sha256 %s\n" % (_sha(self.path), CONTENT))
        with self.assertRaises(VerifyError):
            drdata.load(self.path)

    def test_pin_needs_pack_and_pack_needs_pin(self):
        from api.serve import NoPin, open_dr
        self.assertIsNone(open_dr(None, None, False))
        with self.assertRaises(ValueError):
            open_dr(None, CONTENT, False)
        build_dr(self.path)
        with self.assertRaises(NoPin):
            open_dr(self.path, None, False)
        dr = open_dr(self.path, None, True)
        dr.close()


class TestSearch(Base):
    def test_min_length_and_limit(self):
        st, b, _ = self.m.search("a", 5)
        self.assertEqual(st, 400)
        st, b, _ = self.m.search("do", "x")
        self.assertEqual(st, 400)
        st, b, _ = self.m.search("o", None)
        self.assertEqual(st, 400)
        st, b, _ = self.m.search("wa", 1000)
        self.assertEqual(b["limit"], 50)
        st, b, _ = self.m.search("wa", 3)
        self.assertEqual(len(b["results"]), 3)
        st, b, _ = self.m.search("wa", None)
        self.assertEqual(b["limit"], 20)

    def test_fields_and_kinds(self):
        st, b, _ = self.m.search("arnica", 20)
        kinds = {r["name"]: r["kind"] for r in b["results"]}
        self.assertEqual(kinds["Arnica Montana 30 Dilution"], "otc")
        self.assertEqual(kinds["Arnica Gel"], "otc")
        for r in b["results"]:
            self.assertTrue({"id", "name", "kind", "composition", "form"} <= set(r))
        st, b, _ = self.m.search("warfarin", 5)
        self.assertEqual(b["results"][0]["kind"], "generic")
        self.assertEqual(b["results"][0]["name"], "warfarin")

    def test_ranking_exact_then_prefix_then_word_prefix(self):
        st, b, _ = self.m.search("dolo 650 tablet", 5)
        self.assertEqual(b["results"][0]["name"], "Dolo 650 Tablet")
        st, b, _ = self.m.search("tablet", 60)
        names = [r["name"] for r in b["results"]]
        self.assertIn("Dolo 650 Tablet", names)         # a word prefix
        st, b, _ = self.m.search("crocin", 5)
        self.assertEqual(b["results"][0]["name"], "Crocin 650 Tablet")
        st, b, _ = self.m.search("650 dolo", 5)          # every token must prefix a word
        self.assertEqual({r["name"] for r in b["results"]}, {"Dolo 650 Tablet", "Dolo 650 Suspension", "dolo 650"})

    def test_popularity_then_mrp_present(self):
        st, b, _ = self.m.search("650", 10)
        names = [r["name"] for r in b["results"]]
        self.assertLess(names.index("Dolo 650 Tablet"), names.index("Paracip 650 Tablet"))   # MRP present ranks first among equals

    def test_brand_of_the_checker_is_found(self):
        st, b, _ = self.m.search("zzbr", 5)
        self.assertEqual(b["results"][0]["name"], "zzbrand")
        self.assertEqual(b["results"][0]["composition"], "acetaminophen")

    def test_no_match(self):
        st, b, _ = self.m.search("qqqzzz", 5)
        self.assertEqual((st, b["results"]), (200, []))


class TestMonograph(Base):
    def test_product_by_id_and_by_name(self):
        a = self.mono("DRS000001")
        b = self.mono("Dolo 650 Tablet")
        self.assertEqual(a["status"], "ok")
        self.assertEqual(a["sections"], b["sections"])
        p = self.sec(a, "product")
        self.assertEqual((p["id"], p["name"], p["form"], p["marketer"], p["mrp"]), ("DRS000001", "Dolo 650 Tablet", "Tablet", "Acme", 30.0))
        self.assertEqual(p["classes"], {"therapeutic": "ANALGESICS", "chemical": "CHEM", "action": "ACT"})
        self.assertEqual(p["habit_forming"], "No")
        self.assertEqual(p["images"], ["https://x/1.jpg", "https://x/2.jpg"])
        self.assertIsNone(p["discontinued"])
        ing = p["ingredients"][0]
        self.assertEqual((ing["strength"], ing["molecule_id"], ing["molecule"]), ("650mg", 3, "acetaminophen"))

    def test_brand_resolves_to_unique_product(self):
        b = self.mono("Ecosprin 75")
        self.assertEqual(b["status"], "ok")
        self.assertEqual(self.sec(b, "product")["id"], "DRS000006")

    def test_ambiguous_brand_is_choose_and_hint_narrows(self):
        b = self.mono("Dolo 650")
        self.assertEqual(b["status"], "choose")
        self.assertEqual({c["id"] for c in b["candidates"]}, {"DRS000001", "DRS000002"})
        self.assertEqual(set(b["candidates"][0]), {"id", "name", "kind", "composition", "form", "marketer"})
        self.assertEqual(b["sections"], [])
        h = self.mono("Dolo 650", "suspension")
        self.assertEqual(h["status"], "ok")
        self.assertEqual(self.sec(h, "product")["id"], "DRS000002")

    def test_choose_is_cut_at_ten(self):
        b = self.mono("Warfarex")
        self.assertEqual(b["status"], "choose")
        self.assertEqual(len(b["candidates"]), 10)
        self.assertEqual(b["n_matches"], 30)

    def test_not_found_has_did_you_mean(self):
        b = self.mono("Dolo 65O Tabet")
        self.assertEqual(b["status"], "not_found")
        self.assertTrue(b["did_you_mean"])
        self.assertIn("Dolo 650 Tablet", [s["name"] for s in b["did_you_mean"]])
        z = self.mono("qqqzzz")
        self.assertEqual((z["status"], z["sections"]), ("not_found", []))

    def test_unreadable_text_never_reaches_the_slow_resolver(self):
        calls = self.m.resolver.calls = 0
        self.assertEqual(self.mono("Dolo 65O Tabet")["status"], "not_found")
        self.assertEqual(self.m.resolver.calls, 0)
        self.assertEqual(self.mono("warfarin")["status"], "ok")
        self.assertEqual(self.m.resolver.calls, 1)

    def test_hint_matched_flag(self):
        self.assertTrue(self.mono("Dolo 650", "suspension")["hint_matched"])
        self.assertFalse(self.mono("Dolo 650", "injection")["hint_matched"])
        self.assertNotIn("hint_matched", self.mono("Dolo 650"))

    def test_empty_q(self):
        st, b, _ = self.m.monograph("  ")
        self.assertEqual(st, 400)

    def test_generic_has_no_product_section(self):
        b = self.mono("paracetamol")
        self.assertEqual(b["status"], "ok")
        self.assertEqual([s["section"] for s in b["sections"]], ["molecule"])
        mol = b["sections"][0]
        self.assertEqual((mol["mol_id"], mol["name"]), (3, "acetaminophen"))

    def test_section_order_and_sources(self):
        b = self.mono("DRS000008")
        self.assertEqual([s["section"] for s in b["sections"]], ["product", "molecule", "molecule", "substitutes"])
        self.assertEqual([s["mol_id"] for s in b["sections"] if s["section"] == "molecule"], [4, 5])
        for s in b["sections"]:
            self.assertTrue(s["source"], s["section"])
            for sub in s.get("sections", []):
                self.assertIn("source", sub)
        self.assertIn("Data Requisite Oct 2026", b["sources"])
        self.assertEqual(b, self.mono("DRS000008"))                 # stable

    def test_dr_text_and_safety(self):
        b = self.mono("DRS000001")
        t = self.sec(self.sec(b, "molecule"), "dr_text") if False else [x for x in self.sec(b, "molecule")["sections"] if x["section"] == "dr_text"][0]
        self.assertEqual(t["uses"], "Fever")
        self.assertIn("Take Dolo 650 Tablet", t["how_to_use"])
        self.assertEqual(list(t["safety"]), ["alcohol", "pregnancy", "lactation", "driving", "kidney", "liver"])
        self.assertEqual(t["safety"]["alcohol"]["category"], "UNSAFE")
        self.assertIn("alcohol text", t["safety"]["alcohol"]["text"])

    def test_v6_rows_and_allergy(self):
        b = self.mono("aspirin")
        mol = b["sections"][0]
        v6 = [x for x in mol["sections"] if x["section"] == "v6"][0]
        self.assertEqual(v6["hepatic"][0]["act"], "avoid")
        self.assertEqual(v6["anticholinergic_burden"]["score"], 1)
        self.assertEqual([m["mol"] for r in v6["beers"] for m in r["members"]], ["aspirin"])
        self.assertEqual(v6["renal"], [])
        al = [x for x in mol["sections"] if x["section"] == "allergy"][0]
        self.assertEqual(al["cross_reactivity_groups"], ["nsaid"])
        w = self.mono("warfarin")["sections"][0]
        v6w = [x for x in w["sections"] if x["section"] == "v6"][0]
        self.assertEqual(list(v6w["pgx_rules"]), ["CYP2C9|warfarin"])
        self.assertEqual(v6w["renal"][0]["act"], "monitor")

    def test_interactions_flags(self):
        mol = self.mono("warfarin")["sections"][0]
        it = [x for x in mol["sections"] if x["section"] == "interactions"][0]
        self.assertTrue(it["info_only"])
        rows = {r["partner"]: r for r in it["partners"]}
        asp = rows["aspirin"]                        # checker major, DR Severe: same level
        self.assertEqual((asp["checker_grade"], asp["dr_severity"], asp["only_in"], asp["sources_disagree"]), ("major", "Severe", "both", False))
        flu = rows["fluconazole"]                    # checker moderate, DR Mild: DR lower
        self.assertEqual((flu["checker_grade"], flu["dr_severity"], flu["sources_disagree"]), ("moderate", "Mild", False))
        self.assertNotIn("acetaminophen", rows)      # an "insufficient" table row is not a graded partner
        self.assertEqual(it["n_checker_ungraded"], 1)
        dr_only = rows["Purified Typhoid Vaccine"]
        self.assertEqual((dr_only["only_in"], dr_only["checker_grade"], dr_only["dr_severity"]), ("dr", None, "Moderate"))
        self.assertEqual(it["n_dr_only"], 1)
        self.assertEqual(asp["checker_source"], "Even DDI table ddi-table-v0.9-fix00mono")
        self.assertTrue(asp["checker_evidence"])

    def test_dr_higher_sets_sources_disagree(self):
        it = [x for x in self.mono("aspirin")["sections"][0]["sections"] if x["section"] == "interactions"][0]
        rows = {r["partner"]: r for r in it["partners"]}
        w = rows["warfarin"]                         # checker major, DR Life-threatening
        self.assertEqual((w["checker_grade"], w["dr_severity"], w["sources_disagree"]), ("major", "Life-threatening", True))
        f = rows["fluconazole"]                      # checker moderate, DR Moderate
        self.assertFalse(f["sources_disagree"])
        self.assertEqual(it["n_disagree"], 1)
        self.assertEqual(rows["acetaminophen"]["dr_severity"], None)   # checker-only row (minor)
        self.assertEqual(rows["acetaminophen"]["only_in"], "checker")

    def test_substitutes(self):
        b = self.mono("DRS000008")
        s = self.sec(b, "substitutes")
        self.assertEqual([p["id"] for p in s["products"]], ["DRS000009", "DRS000010"])   # same ingredients and strengths, by MRP then id
        self.assertEqual(s["products"][0]["marketer"], "Mankind")
        self.assertNotIn("DRS000011", [p["id"] for p in s["products"]])               # other strengths
        w = self.sec(self.mono("DRS000007"), "substitutes")
        self.assertEqual(len(w["products"]), 25)
        self.assertEqual(w["total"], 30)
        mrps = [p["mrp"] for p in w["products"]]
        self.assertEqual(mrps, sorted(mrps))
        self.assertEqual(self.sec(self.mono("DRS000012"), "substitutes")["products"], [])

    def test_otc_product_and_ingredients(self):
        b = self.mono("Arnica Montana 30 Dilution")
        self.assertEqual([s["section"] for s in b["sections"]], ["product", "otc_ingredients"])
        self.assertEqual(b["resolved_as"], "otc")
        ing = self.sec(b, "otc_ingredients")["ingredients"][0]
        self.assertEqual((ing["v5_remedy"], ing["v5_substance"]), ("arnica", "arnica"))
        g = self.sec(self.mono("DR000002"), "otc_ingredients")["ingredients"][0]
        self.assertEqual(g["v5_substance"], "aloe")
        self.assertEqual(self.sec(self.mono("DR000002"), "otc_ingredients")["ingredients"][0]["molecule_id"], None)
        self.m.resolver.alias["aloe vera"] = ((6,), "exact_alias")       # a table alias maps the ingredient to a table molecule
        self.m._cache.clear()
        g = self.sec(self.mono("DR000002"), "otc_ingredients")["ingredients"][0]
        self.assertEqual((g["molecule_id"], g["molecule"]), (6, "fluconazole"))
        del self.m.resolver.alias["aloe vera"]


class TestService(unittest.TestCase):
    def test_without_dr_pack_503_and_health_unchanged(self):
        svc = Service(FakeResolver(), FakeEngine())
        st, body, _ = svc.monograph_api("monograph", "x")
        self.assertEqual(st, 503)
        self.assertNotIn("dr_data", svc.health())
        self.assertNotIn("dr_data", svc.version())

    def test_with_dr_pack_health_and_version_report_it(self):
        tmp = tempfile.mkdtemp(prefix="mono-svc-")
        try:
            path = os.path.join(tmp, "p.ddipack")
            build_dr(path)
            dr = drdata.load(path, CONTENT)
            svc = Service(MonoResolver(), MonoEngine(), dr_pack=dr)
            h, v = svc.health(), svc.version()
            self.assertEqual(h["dr_data"]["content_sha256"], CONTENT)
            self.assertEqual(v["dr_data"]["table_id"], "ddi-drdata-202610")
            st, body, _ = svc.monograph_api("monograph", "DRS000001")
            self.assertEqual((st, body["status"]), (200, "ok"))
            self.assertEqual(body["table_id"], "ddi-table-v0.9-fix00mono")
            st, body, _ = svc.monograph_api("search", "dolo", limit="3")
            self.assertEqual((st, len(body["results"])), (200, 3))
            self.assertEqual(svc.monograph_api("search", "d")[0], 400)
            dr.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
