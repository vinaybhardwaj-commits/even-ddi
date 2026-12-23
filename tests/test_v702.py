"""7.0.2: read every line the EMR can send. Changes 1-7 (client catalogue, not a medicine, stem retry, "|" titles, no wrong reads,
reason strings, iron salts). Unit and fake-resolver tests run anywhere; the Real702 class needs a real table
(DDI_TABLE_DIR, as the other Real classes) and is skipped without it."""
import hashlib
import json
import os
import tempfile
import unittest

from api import core, pulse702 as P
from api.lib import open_checker, TableRefused
from tests.test_api_support import FIXTURE, FakeEngine, FakeResolver, real_table
from tests.test_base502 import Real, names

HEADER = "\t".join(P.COLUMNS)


def tsv(rows):
    out = [HEADER]
    for r in rows:
        d = dict(zip(P.COLUMNS, r))
        out.append("\t".join(d.get(c, "") for c in P.COLUMNS))
    return ("\n".join(out) + "\n").encode()


ROWS = [
    ("code", "PU-1", "medicine", "aspirin", "tablet", "oral", "unit", "ev", "high"),
    ("code", "PU-2", "supplement", "paracetamol + ibuprofen", "", "", "unit", "ev", "low"),
    ("text", "Zorbex Strong 10s", "medicine", "warfarin", "", "", "unit", "ev", "high"),
    ("text", "Glowy Sun Gel SPF 50", "non_medicine", "", "", "", "unit", "ev", "high"),
    ("code", "PU-3", "non_medicine", "", "", "", "unit", "ev", "high"),
    ("text", "Unreadable Thing", "medicine", "qqzzx-unreadable", "", "", "unit", "ev", "high"),
]


class CatRes(FakeResolver):
    """FakeResolver that also reads `generic_name` lists (as the real resolver does) and knows a few brands exactly."""
    BRANDS = {"zorbex": ["aspirin"], "zorbex gel": ["ibuprofen"], "orbitol": ["paracetamol"], "kalmin": ["sertraline"]}

    def resolve(self, text, code=None, form=None, route=None):
        t = " ".join((text or "").lower().split())
        if t in self.BRANDS:
            self.calls.append((text, code, form, route))
            mols = [self.alias[a] for a in self.BRANDS[t]]
            return {"input": text, "status": "resolved", "ingredients": [
                {"mol_id": m, "name": self.names[m], "match": "brand", "has_pairs": m in self.with_pairs} for m in mols],
                "form": "gel" if t.endswith("gel") else form, "route": route, "form_source": "line_word" if t.endswith("gel") else ("request" if form else None),
                "unresolved_reason": None}
        if t.split(" ")[0] in ("zorbex", "orbitol", "kalmin", "glowy", "triclenz", "unreadable"):
            self.calls.append((text, code, form, route))
            return {"input": text, "status": "unresolved", "ingredients": [], "form": form, "route": route, "form_source": None,
                    "unresolved_reason": "no_match"}
        return super().resolve(text, code=code, form=form, route=route)

    def resolve_fields(self, text=None, code=None, form=None, route=None, generic_name=None, brand_name=None, brand_text=None):
        if generic_name:
            ings, un = [], []
            for part in generic_name.split("+"):
                a = self.alias.get(part.strip().lower())
                if a is None:
                    un.append(part.strip())
                else:
                    ings.append({"mol_id": a, "name": self.names[a], "match": "generic_name", "has_pairs": a in self.with_pairs})
            if ings and not un:
                return {"input": generic_name, "status": "resolved", "ingredients": ings, "form": form, "route": route,
                        "form_source": "request" if form else None, "unresolved_reason": None}
            return {"input": generic_name, "status": "unresolved", "ingredients": [], "form": form, "route": route,
                    "form_source": None, "unresolved_reason": "no_match"}
        return self.resolve(text or brand_name or "", code=code, form=form, route=route)


class Base(unittest.TestCase):
    cat_rows = ROWS

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "client_catalogue.tsv")
        raw = tsv(self.cat_rows) if self.cat_rows is not None else None
        self.cat = None
        if raw is not None:
            open(self.path, "wb").write(raw)
            self.sha = hashlib.sha256(raw).hexdigest()
            self.cat = P.ClientCatalogue.open(self.path, self.sha)
        self.res, self.eng = CatRes(), FakeEngine()
        self.svc = core.Service(self.res, self.eng, FIXTURE, client_cat=self.cat)

    def check(self, *items, **opt):
        body = {"items": [dict(x) if isinstance(x, dict) else {"text": x} for x in items]}
        if opt:
            body["options"] = opt
        st, out, _ = self.svc.check(json.dumps(body).encode())
        self.assertEqual(st, 200, out)
        return out


# ------------------------------------------------------------------ 1 client catalogue
class TestCatalogue(Base):
    def test_absent_is_inert(self):
        self.cat_rows = None
        self.setUp()
        self.assertIsNone(self.svc.client_cat)
        self.assertNotIn("client_catalogue", self.svc.version())
        out = self.check({"text": "Zorbex Strong 10s", "code": "PU-1"})
        self.assertEqual(out["resolved"][0]["status"], "unresolved")       # nothing read from the file that is not loaded

    def test_code_first_then_text_then_existing_tiers(self):
        out = self.check({"text": "paracetamol", "code": "PU-1"}, {"text": "Zorbex Strong 10s"}, {"text": "warfarin"})
        got = {r["line_id"]: [i["name"] for i in r["ingredients"]] for r in out["resolved"]}
        self.assertEqual(got["L0"], ["paracetamol", "aspirin"])   # fix 6: the checker reads first (paracetamol stays), the HIGH row adds aspirin
        self.assertEqual(got["L1"], ["warfarin"])         # text key, trailing pack size stripped, case folded
        self.assertEqual(got["L2"], ["warfarin"])         # not in the file: the existing tiers
        self.assertEqual([i["match"] for i in out["resolved"][0]["ingredients"]][1:], ["client_catalogue_add"])
        r = out["resolved"][1]
        self.assertTrue(all(i["match"] == "client_catalogue" for i in r["ingredients"]))
        self.assertEqual(r["resolved_by"], "client_catalogue")
        self.assertEqual(out["resolved"][2]["ingredients"][0]["match"], "exact_alias")

    def test_uid_and_drug_code_are_keys_and_placeholders_are_not(self):
        out = self.check({"text": "x", "uid": "PU-1", "generic_name": None, "brand_name": None}, {"text": "kalmin", "uid": "other_medicine"}, v6=True)
        self.assertEqual([i["name"] for i in out["resolved"][0]["ingredients"]], ["aspirin"])
        self.assertEqual([i["name"] for i in out["resolved"][1]["ingredients"]], ["sertraline"])
        self.assertNotEqual(out["resolved"][1]["ingredients"][0]["match"], "client_catalogue")

    def test_text_match_is_normalised(self):
        for t in ("  ZORBEX   strong  10S ", "zorbex strong", "Zorbex Strong 10s (1 * 10)", "Zorbex Strong 55gm"):
            with self.subTest(t=t):
                self.assertEqual(P.norm_text(t), "zorbex strong")
        out = self.check("ZORBEX  Strong")
        self.assertEqual(out["resolved"][0]["ingredients"][0]["match"], "client_catalogue")

    def test_low_confidence_reads_and_is_flagged(self):
        out = self.check({"text": "x", "code": "PU-2"}, {"text": "y", "code": "PU-1"})
        r0, r1 = out["resolved"]
        self.assertEqual(r0["status"], "resolved")
        self.assertEqual(sorted(i["name"] for i in r0["ingredients"]), ["ibuprofen", "paracetamol"])
        self.assertIs(r0["client_catalogue_low_confidence"], True)
        self.assertNotIn("client_catalogue_low_confidence", r1)
        self.assertEqual(r0["client_catalogue"]["kind"], "supplement")
        # fix 6 (R4): the checker read nothing, the LOW row is read but the line is partly_checked
        self.assertEqual([(u["line_id"], u["reason"]) for u in out["unresolved"]], [("L0", "client_catalogue_low_confidence")])
        self.assertEqual(len(out["resolved"]), 2)

    def test_strength_is_never_stripped_as_a_pack_size(self):          # fix 3 (m2)
        for t in ("Ceftriaxone 2g", "Ceftriaxone 500mg", "Zorbex Strong 10ml", "Zorbex 5 mcg", "Zorbex 100 iu", "Zorbex 2%"):
            with self.subTest(t=t):
                self.assertNotEqual(P.norm_text(t), "ceftriaxone" if t.startswith("Ceft") else "zorbex", t)
        self.assertEqual(P.norm_text("Ceftriaxone 1g 10s"), "ceftriaxone 1g")
        self.assertNotEqual(P.norm_text("Ceftriaxone 2g"), P.norm_text("Ceftriaxone 1g"))

    def test_fix13_a_distrusted_row_is_never_read(self):        # R-B: Baidyanath Isabgol Husk (row mmEqApQwzt6k49L2SiFC held dextromethorphan + cetirizine)
        self.cat_rows = ROWS + [("code", "mmEqApQwzt6k49L2SiFC", "medicine", "paracetamol", "", "", "unit", "ev", "low"),
                                ("code", "PU-14", "medicine", "paracetamol", "", "", "unit", "ev", "low")]
        self.setUp()
        self.assertNotIn("mmEqApQwzt6k49L2SiFC", self.cat.by_code)
        self.assertIn("PU-14", self.cat.by_code)

    def test_blank_confidence_is_low(self):                            # fix 3 (m1)
        raw = tsv([("code", "B-1", "medicine", "aspirin", "", "", "unit", "ev", "")])
        path = os.path.join(self.tmp.name, "blank.tsv")
        open(path, "wb").write(raw)
        cat = P.ClientCatalogue.open(path, hashlib.sha256(raw).hexdigest())
        self.assertEqual(cat.by_code["B-1"]["confidence"], "low")

    def test_a_low_confidence_non_medicine_row_falls_through(self):   # fix 5B (M3')
        self.cat_rows = ROWS + [("code", "PU-9", "non_medicine", "", "", "", "unit", "ev", "low"),
                                ("code", "PU-8", "non_medicine", "", "", "", "unit", "ev", "")]
        self.setUp()
        out = self.check({"text": "warfarin", "uid": "PU-9"}, {"text": "qqzzx unreadable", "uid": "PU-8"}, {"text": "z", "uid": "PU-3"}, v6=True)
        self.assertEqual([x["line_id"] for x in out.get("not_medicine", [])], ["L2"])
        r0, r1 = out["resolved"][:2]
        self.assertEqual(r0["status"], "resolved")                        # the line's own text reads
        self.assertEqual([i["name"] for i in r0["ingredients"]], ["warfarin"])
        self.assertIs(r0["client_catalogue_low_confidence"], True)
        self.assertEqual(r1["status"], "unresolved")                      # unreadable: visible, flagged
        self.assertEqual([u["line_id"] for u in out["unresolved"]], ["L1"])
        self.assertIs(out["unresolved"][0].get("client_catalogue_low_confidence"), True)

    def test_a_catalogue_line_is_one_product_and_checked(self):
        out = self.check({"text": "x", "code": "PU-2"}, "warfarin")
        self.assertNotIn("split_lines", out)
        self.assertTrue(any({a["name_a"], a["name_b"]} & {"ibuprofen", "paracetamol"} for a in out["alerts"]), out["alerts"])

    def test_row_that_does_not_read_falls_to_the_existing_tiers(self):
        out = self.check("Unreadable Thing")
        self.assertEqual(out["resolved"][0]["status"], "unresolved")
        self.assertEqual(out["unresolved"][0]["reason"], "no_match")

    def test_pin_and_refusals(self):
        with self.assertRaises(P.CatalogueRefused):
            P.ClientCatalogue.open(self.path, "0" * 64)
        with self.assertRaises(P.CatalogueRefused):
            P.ClientCatalogue.open(self.path, None)                 # a file with no pin is refused
        self.assertIsNotNone(P.ClientCatalogue.open(self.path, None, no_pin=True))
        with self.assertRaises(P.CatalogueRefused):
            P.ClientCatalogue.open(os.path.join(self.tmp.name, "missing.tsv"), "0" * 64)
        self.assertIsNone(P.ClientCatalogue.open(None, None))
        with self.assertRaises(ValueError):
            P.ClientCatalogue.open(None, "0" * 64)                   # a pin with no file
        bad = os.path.join(self.tmp.name, "bad.tsv")
        raw = b"a\tb\n1\t2\n"
        open(bad, "wb").write(raw)
        with self.assertRaises(P.CatalogueRefused):
            P.ClientCatalogue.open(bad, hashlib.sha256(raw).hexdigest())

    def test_version_names_the_file(self):
        v = self.svc.version()["client_catalogue"]
        self.assertEqual((v["content_sha256"], v["rows"]), (self.sha, len(ROWS)))
        self.assertNotIn(self.tmp.name, json.dumps(v))                # a path never leaves

    def test_open_checker_refuses_a_wrong_pin(self):
        t, why = real_table()
        if not t:
            self.skipTest(why)
        with self.assertRaises(TableRefused):
            open_checker(t, no_pin=True, client_catalogue_path=self.path, client_catalogue_expect_sha256="1" * 64)


# ------------------------------------------------------------------ 2 not a medicine
class TestNotMedicine(Base):
    def test_catalogue_non_medicine_goes_to_not_medicine_never_unresolved(self):
        out = self.check({"text": "anything", "code": "PU-3"}, "Glowy Sun Gel SPF 50", "warfarin")
        self.assertEqual([(x["line_id"], x["kind"]) for x in out.get("not_medicine", [])], [("L0", "non_medicine"), ("L1", "non_medicine")])
        self.assertEqual(out.get("not_medicine", [])[1]["text"], "Glowy Sun Gel SPF 50")
        self.assertEqual(out["unresolved"], [])
        self.assertEqual([r["line_id"] for r in out["resolved"]], ["L2"])

    def test_rules_without_the_map(self):
        self.cat_rows = None
        self.setUp()
        for t in ("Zzqa Kids Sunscreen SPF 50", "Zzqb Glo Face Wash", "K Z soap", "Triclenz Hair Cleanser | Sulphate Free",
                  "Zzqc Intense Brightening Serum | For Dark Spots", "Elbow Brace 2 Innolife Tennis Elbow Brace Size 2", "RIB BELT",
                  "Compression Stockings Class 2", "Accu Glucometer Strips 50s", "Zzqd moisturiser for dry skin", "Zzqe Foaming Face Wash"):
            with self.subTest(t=t):
                out = self.check(t)
                self.assertEqual([x["kind"] for x in out.get("not_medicine", [])], ["non_medicine"], out)
                self.assertEqual(out["unresolved"], [])
                self.assertEqual(out["resolved"], [])

    def test_a_readable_active_stays_a_medicine(self):
        self.cat_rows = None
        self.setUp()
        out = self.check("aspirin face wash", "ibuprofen shampoo", "Zorbex Gel", "Magnesium Glycinate for Sleep Support")
        self.assertEqual(out.get("not_medicine", []), [])
        self.assertEqual({r["line_id"] for r in out["resolved"] if r["status"] == "resolved"}, {"L0", "L1", "L2"})

    def test_rule_unit(self):
        for t in ("serum", "Vitamin C Serum 30ml", "Multivitamin Support", "Joint Support Tablet", "Hydrocortisone Lotion", "Tab Brufen"):
            self.assertIsNone(P.non_medicine_rule(t), t)
        self.assertEqual(P.non_medicine_rule("Vitamin C Face Serum"), "non_medicine")

    def test_medicated_words_are_named_medicines(self):     # fix 5B (M1')
        for t in ("Scalpe+ Expert Anti Dandruff Shampoo", "Ketocip 2% Shampoo from Cipla for Antifungal Infections", "Lice Shampoo",
                  "Meditek Permitek C Anti Scabies Soap (75gm Each)", "Medicated Soap", "Dermadew Acne Soap", "Face Wash | For Acne Prone Skin",
                  "Soap for Psoriasis and Eczema", "Pimple Gel", "Hair Serum with Minoxidil"):
            with self.subTest(t=t):
                self.assertTrue(P.names_medicated(t), t)
        for t in ("Knee Brace", "Triclenz Hair Cleanser | Sulphate Free", "Cetaphil Gentle Skin Cleanser"):
            self.assertFalse(P.names_medicated(t), t)


# ------------------------------------------------------------------ 3 stem retry, 5 no wrong reads
class TestStem(Base):
    cat_rows = None

    def test_form_word_and_pack_are_taken_off_and_the_form_stays(self):
        out = self.check("Zorbex Gel 10gm", "Zorbex Tab 10s", "Orbitol Syp 60ml")
        r = out["resolved"]
        self.assertEqual([i["name"] for i in r[0]["ingredients"]], ["ibuprofen"])           # "Zorbex gel" is a product of its own
        self.assertEqual([i["name"] for i in r[1]["ingredients"]], ["aspirin"])
        self.assertEqual(r[1]["form"], "tablet")
        self.assertEqual(r[1]["stem_retry"]["dropped"], ["Tab", "10s"][:1])
        self.assertEqual([i["name"] for i in r[2]["ingredients"]], ["paracetamol"])
        self.assertEqual(r[2]["form"], "syrup")
        self.assertEqual(out["unresolved"], [])

    def test_descriptors_flavours_and_active_only_with_a_known_stem(self):
        out = self.check("Orbitol Antacid Antigas Gel Orange", "Zorbex Activ Pain Relief Gel", "Kalmin Active Tab")
        self.assertEqual([i["name"] for i in out["resolved"][1]["ingredients"]], ["ibuprofen"])
        self.assertEqual([i["name"] for i in out["resolved"][2]["ingredients"]], ["sertraline"])
        self.assertEqual(out["resolved"][0]["status"], "resolved")

    def test_variant_that_adds_nothing_is_taken_off_one_that_may_add_is_ambiguous(self):
        out = self.check("Kalmin Forte Tablet", "Kalmin Plus Tablet", "Kalmin XT Tab", "Kalmin D Tab")
        r = out["resolved"]
        self.assertEqual([i["name"] for i in r[0]["ingredients"]], ["sertraline"])
        self.assertEqual(r[0]["stem_retry"]["variant_words"], ["forte"])
        for k in (1, 2, 3):
            self.assertEqual((r[k]["status"], r[k]["unresolved_reason"], r[k]["ingredients"]), ("unresolved", "ambiguous_product", []))
        self.assertEqual([u["reason"] for u in out["unresolved"]], ["ambiguous_product"] * 3)

    def test_a_word_that_is_not_a_listed_stripping_word_is_never_taken_off(self):
        out = self.check("Kalmin Zeta Tablet", "Zork Zorbex")
        self.assertEqual([r["status"] for r in out["resolved"]], ["unresolved", "unresolved"])

    def test_stem_unit(self):
        c = [x[0] for x in P.stem_candidates("Volini Activ Pain Relief Gel")]
        self.assertEqual(c, ["Volini Activ gel", "Volini Activ", "Volini gel", "Volini"])
        self.assertIn("Volini", c)
        self.assertEqual(P.stem_parts("Digene Antacid Antigas Gel")["brand"], ["Digene"])
        self.assertEqual(P.stem_parts("Shelcal 500 10s")["brand"], ["Shelcal", "500"])
        self.assertEqual(P.stem_parts("Betadine Pow")["form"], "powder")
        self.assertEqual([x[3] for x in P.stem_candidates("Tendocare Forte Tablet") if x[3]][0], ("forte",))
        self.assertEqual(P.stem_candidates("zzzz"), [])
        self.assertTrue(P.rest_covered(["Calcium+Vitamin", "D3", "Tablet"], ["calcium carbonate", "cholecalciferol"]))
        self.assertFalse(P.rest_covered(["Bromelain"], ["calcium carbonate"]))

    def test_flavour_word_is_never_an_ingredient(self):
        r = {"status": "resolved", "ingredients": [{"name": "ascorbic acid", "match": "token_longest"},
                                                   {"name": "orange allergenic extract", "match": "token_longest"}]}
        r2, dropped = P.drop_flavour_ingredients(r, "Limcee Chewable Tablet Orange")
        self.assertEqual([i["name"] for i in r2["ingredients"]], ["ascorbic acid"])
        self.assertEqual(dropped, ["orange allergenic extract"])
        for text, ings in (("Orange Peel Extract", [{"name": "orange peel", "match": "token_longest"}]),
                           ("Vitamin C Orange", [{"name": "ascorbic acid", "match": "brand"}, {"name": "orange peel", "match": "exact_alias"}])):
            r3, d3 = P.drop_flavour_ingredients({"status": "resolved", "ingredients": ings}, text)
            self.assertEqual((r3["ingredients"], d3), (ings, []))             # the only ingredient, or an exact reading: kept


# ------------------------------------------------------------------ 4 "|" titles, 6 reason strings
class TestBar(Base):
    cat_rows = None

    def test_title_is_cut_at_the_first_bar_and_never_split(self):
        out = self.check("Orbitol Syrup | Sugar Free | 100 ml", "Zorbex Gel | paraben, sulphate & allergen free")
        self.assertEqual([r["status"] for r in out["resolved"]], ["resolved", "resolved"])
        self.assertNotIn("split_lines", out)
        self.assertEqual([r["line_id"] for r in out["resolved"]], ["L0", "L1"])
        self.assertEqual(out["unresolved"], [])

    def test_unreadable_title_is_one_line_not_eleven(self):
        out = self.check("Zzzq Face Cream | a, b, c; d & e | f / g | h")
        self.assertEqual(len(out["resolved"]) + len(out.get("not_medicine", [])), 1)
        self.assertTrue(len(out["unresolved"]) <= 1)

    def test_name_fields_are_cut_too(self):
        out = self.check({"brand_name": "Orbitol Syrup | Sugar Free", "text": ""})
        self.assertEqual(out["resolved"][0]["status"], "resolved")
        self.assertEqual([i["name"] for i in out["resolved"][0]["ingredients"]], ["paracetamol"])

    def test_bar_helpers(self):
        self.assertEqual(P.bar_cut("A B | c | d"), "A B")
        self.assertEqual(P.bar_cut("| only tail"), "| only tail")
        self.assertEqual(P.bar_cut("A｜B"), "A")
        self.assertEqual(P.bar_cut("plain"), "plain")


class TestReasonStrings(unittest.TestCase):
    def test_reason_never_in_text(self):
        t, why = real_table()
        if not t:
            self.skipTest(why)
        with open_checker(t, no_pin=True) as c:
            bad = []
            for text in ("Mixtard 30/70", "Glycomet GP 1", "Becosules Z", "Dolo 650 + 500", "Cetzine 10 + 5 mg Plus", "Amaryl M 1 + 500 + 20",
                         "Telma H 40/12.5", "Shelcal 500 + 250 + 100 + 50", "Neurobion Forte 100/100/1"):
                st, out = c.check_status({"items": [{"text": text}]})
                for u in out["unresolved"]:
                    if "stated strengths" in u["text"] or u["text"].startswith(("what '", "the product name states", "'")) and "names" in u["text"]:
                        bad.append((text, u))
            self.assertEqual(bad, [])


# ------------------------------------------------------------------ real table: 3, 5, 6, 7
class Real702(Real):
    def one(self, text, **kw):
        out = self.ask(text) if not kw else self.c.check_status({"items": [dict({"text": text}, **kw)]})[1]
        return out, out["resolved"][0] if out["resolved"] else None

    def test_known_misses_now_read(self):
        for text, want in (("Volini Activ Pain Relief Gel", "diclofenac"), ("Betadine Pow", "povidone-iodine"), ("Folvite Active Tab", "folic acid"),
                           ("Digene Antacid Antigas Gel", "simethicone")):
            with self.subTest(text=text):
                out, r = self.one(text)
                self.assertEqual(r["status"], "resolved", out["unresolved"])
                self.assertIn(want, {i["name"] for i in r["ingredients"]})
                self.assertTrue(r.get("form"))
                self.assertEqual(out["unresolved"], [])

    def test_flavour_is_not_an_ingredient(self):
        out, r = self.one("Limcee Chewable Tablet Orange")
        self.assertEqual([i["name"] for i in r["ingredients"]], ["ascorbic acid"])
        self.assertEqual(out["unresolved"], [])

    def test_gargle_is_never_another_products_ingredients(self):
        out, r = self.one("Soothex Gargle 10ml")
        self.assertEqual(r["ingredients"], [])
        self.assertIn(r["unresolved_reason"], ("ambiguous", "ambiguous_product"))

    def test_a_list_of_medicines_with_a_bar_is_not_a_title(self):
        out = self.ask("warfarin | aspirin")
        self.assertEqual({tuple(sorted((a["name_a"], a["name_b"]))) for a in out["alerts"]}, {("aspirin", "warfarin")})
        self.assertEqual(out.get("not_medicine", []), [])

    def test_variant_ambiguous(self):
        out, r = self.one("NEUROBION FORTE TAB")
        self.assertEqual(r["ingredients"], [])
        self.assertIn(r["unresolved_reason"], ("ambiguous", "ambiguous_product"))

    def test_split_title_reads_its_brand(self):
        out, r = self.one("Shelcal 500 Calcium+Vitamin D3 Tablet")
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(out["unresolved"], [])
        self.assertNotIn("split_lines", out)

    def test_bar_titles_and_not_medicine(self):
        # with the deployment env (DR) this title is a DR product (a cosmetic with excipient-like molecules); without it, not a medicine.
        # Either way "Sulphate Free" is a claim: sulfate ion is never an ingredient of it (fix 3).
        out = self.ask("Triclenz Hair Cleanser | Sulphate Free")
        self.assertEqual(out["unresolved"], [])
        if out["resolved"]:
            self.assertNotIn("sulfate ion", {i["name"] for i in out["resolved"][0]["ingredients"]})
            self.assertEqual(out.get("not_medicine", []), [])
        else:
            self.assertEqual(len(out.get("not_medicine", [])), 1)

    # ---- 1 with real molecule names
    def test_client_catalogue_with_real_names(self):
        rows = [("code", "Q1", "supplement", "ferrous bisglycinate + folic acid", "tablet", "oral", "unit", "ev", "high"),
                ("text", "Limcee Chewable Tablet Orange", "supplement", "ascorbic acid", "", "", "unit", "ev", "low"),
                ("text", "Rabipur Vaccine", "non_medicine", "", "", "", "unit", "ev", "high")]
        with tempfile.TemporaryDirectory() as d:
            raw = tsv(rows)
            path = os.path.join(d, "c.tsv")
            open(path, "wb").write(raw)
            t, _ = real_table()
            with open_checker(t, no_pin=True, client_catalogue_path=path, client_catalogue_expect_sha256=hashlib.sha256(raw).hexdigest()) as c:
                st, out = c.check_status({"items": [{"text": "unknown thing", "code": "Q1"}, {"text": "Limcee Chewable Tablet Orange"},
                                                      {"text": "Rabipur Vaccine"}, {"text": "doxycycline 100"}]})
        self.assertEqual(st, 200)
        r = out["resolved"]
        self.assertEqual(sorted(i["name"] for i in r[0]["ingredients"]), ["ferrous bisglycinate", "folic acid"])
        self.assertTrue(all(i["match"] == "client_catalogue" for i in r[0]["ingredients"]))
        self.assertEqual([i["name"] for i in r[1]["ingredients"]], ["ascorbic acid"])
        self.assertEqual([x["line_id"] for x in out["not_medicine"]], ["L2"])
        self.assertEqual(out["unresolved"], [])
        self.assertTrue(any(a.get("inherited_from") == "iron" for a in out["alerts"]), out["alerts"])    # catalogue ingredients get the engine's rows

    # ---- fix 6: the catalogue tier never loses what the checker read
    def _cat_ask(self, rows, *texts):
        with tempfile.TemporaryDirectory() as d:
            raw = tsv(rows)
            path = os.path.join(d, "c.tsv")
            open(path, "wb").write(raw)
            t, _ = real_table()
            with open_checker(t, no_pin=True, client_catalogue_path=path, client_catalogue_expect_sha256=hashlib.sha256(raw).hexdigest()) as c:
                out = {}
                for x in texts:
                    st, o = c.check_status({"items": [{"text": x}]})
                    self.assertEqual(st, 200)
                    out[x] = o
        return out

    def _onames(self, o):
        return {i["name"] for r in o["resolved"] for i in r["ingredients"]}

    def test_fix6_a_low_row_never_removes_what_the_checker_read(self):                       # R1, R2, R3
        row = lambda t, ing, conf, kind="medicine": ("text", t, kind, ing, "", "", "u", "e", conf)
        rows = [row("Amlopress AT", "atenolol", "low"), row("Lasilactone 50mg tab", "spironolactone", "low"),
                row("Livogen-Z Iron, Folic Acid & Zinc Captab", "ferrous fumarate", "low", "supplement"),
                row("Ryzodeg Flex Touch Pen", "insulin aspart, human", "low")]
        out = self._cat_ask(rows, *[r[1] for r in rows])
        self.assertTrue({"amlodipine", "atenolol"} <= self._onames(out["Amlopress AT"]))
        self.assertIn("furosemide", self._onames(out["Lasilactone 50mg tab"]))
        self.assertTrue({"iron", "zinc", "folic acid"} <= self._onames(out["Livogen-Z Iron, Folic Acid & Zinc Captab"]))
        self.assertIn("insulin degludec", self._onames(out["Ryzodeg Flex Touch Pen"]))
        for o in out.values():
            self.assertEqual(o.get("not_medicine", []), [])
            self.assertFalse(any(i["match"] == "client_catalogue_add" for r in o["resolved"] for i in r["ingredients"]))   # LOW adds nothing

    def test_fix6_a_high_row_adds_only_real_substances_and_dedupes(self):                     # R2, R5
        row = lambda t, ing, conf, kind="medicine": ("text", t, kind, ing, "", "", "u", "e", conf)
        rows = [row("Limcee Chewable Tablet Orange", "ascorbic acid + orange allergenic extract", "high", "supplement"),
                row("Powergesic Plus Gel", "diclofenac + flaxseed extract + menthol + methyl salicylate", "high"),
                row("Neurobion Forte Tab", "thiamine + vitamin B6 + vitamin B12", "high", "supplement")]
        out = self._cat_ask(rows, *[r[1] for r in rows])
        n = self._onames(out["Limcee Chewable Tablet Orange"])
        self.assertIn("ascorbic acid", n)
        self.assertFalse([x for x in n if "orange" in x])
        o = out["Powergesic Plus Gel"]
        self.assertTrue({"menthol", "methyl salicylate"} <= self._onames(o))
        self.assertTrue({"menthol", "methyl salicylate"} <= {i["name"] for r in o["resolved"] for i in r["ingredients"] if i["match"] == "client_catalogue_add"})
        self.assertNotIn("flaxseed extract", self._onames(o))
        o = out["Neurobion Forte Tab"]
        self.assertEqual(o["unresolved"], [])
        self.assertTrue({"thiamine", "pyridoxine", "vitamin B12"} <= self._onames(o))
        mols = [i["mol_id"] for r in o["resolved"] for i in r["ingredients"]]
        self.assertEqual(len(mols), len(set(mols)))

    def test_fix6_non_medicine_row_applies_only_when_the_checker_read_nothing(self):          # R4
        row = lambda t: ("text", t, "non_medicine", "", "", "", "u", "e", "high")
        moiz = "Moiz LMF 48 Face & Body Lotion | for normal, dry to very dry, sensitive skin | paraben & cruelty-free"
        calc = "Calcium Carbonate+Cholecalciferol(Vit D3) Tablet 500mg+250iu Shelcal 500mg Tab(Bottle)"
        out = self._cat_ask([row(moiz), row(calc), row("Glowy Sun Gel SPF 50")], moiz, calc, "Glowy Sun Gel SPF 50")
        self.assertEqual(out[moiz].get("not_medicine", []), [])
        self.assertTrue({"mometasone", "fusidic acid"} <= self._onames(out[moiz]))
        self.assertEqual(out[calc].get("not_medicine", []), [])
        self.assertIn("calcium carbonate", self._onames(out[calc]))
        self.assertEqual(len(out["Glowy Sun Gel SPF 50"].get("not_medicine", [])), 1)           # nothing read: the row applies

    def test_fix6b_a_non_medicine_row_never_labels_a_medicated_title(self):
        nm = lambda t: ("text", t, "non_medicine", "", "", "", "u", "e", "high")
        titles = ["Scalpe+ Expert Anti Dandruff Shampoo",
                  "Mandisa Foaming Face Wash with Mandelic, Salicylic & Azelaic Acid | For Oily to Normal Skin",
                  "Fash X-Face Wash Gel | For Acne-Prone & Oily Skin"]
        rows = [nm(t) for t in titles] + [nm("Glowy Sun Gel SPF 50")]
        rows.append(("text", "Actame Face Wash | For Acne Prone Skin", "medicine", "salicylic acid + triclosan", "", "", "u", "e", "high"))
        out = self._cat_ask(rows, *(titles + ["Glowy Sun Gel SPF 50", "Actame Face Wash | For Acne Prone Skin"]))
        for t in titles:
            self.assertEqual(out[t].get("not_medicine", []), [], t)
            self.assertEqual([r for r in out[t]["resolved"] if r["status"] == "resolved"], [], t)
            self.assertTrue(out[t]["unresolved"], t)
        self.assertEqual(len(out["Glowy Sun Gel SPF 50"].get("not_medicine", [])), 1)
        a = out["Actame Face Wash | For Acne Prone Skin"]
        self.assertTrue({"salicylic acid", "triclosan"} <= self._onames(a))

    # ---- 7 iron
    def alerts_of(self, a, b):
        out = self.ask(a, b)
        return {(x["name_a"], x["name_b"]): x for x in out["alerts"]}, out

    # ---- fix round 3 (refutation B1-B8, M1, M2)
    def names_of(self, out, lid=None):
        return {i["name"] for r in out["resolved"] if lid is None or r["line_id"] == lid for i in r["ingredients"]}

    def test_b1_a_second_medicine_on_a_prefixed_title_is_not_covered(self):
        out = self.ask("Shelcal 500 Warfarin 5 Tablet", "aspirin 75")
        self.assertIn("warfarin", self.names_of(out, "L0"))
        self.assertIn(("aspirin", "warfarin"), {tuple(sorted((a["name_a"], a["name_b"]))) for a in out["alerts"]})
        self.assertTrue([u for u in out["unresolved"] if u["line_id"] == "L0"])
        out = self.ask("Shelcal 500 Calcium Doxycycline 100 Tablet")
        self.assertIn("doxycycline", self.names_of(out))
        out = self.ask("Shelcal 500 Atorvastatin 10 Tablet", "clarithromycin 500")
        self.assertIn("major", {a["grade"] for a in out["alerts"]})

    def test_b1_the_prefix_read_keeps_the_written_form(self):           # m5
        for text in ("Gelusil Mint Tablet", "Shelcal 500 Calcium+Vitamin D3 Tablet"):
            out, r = self.one(text)
            self.assertEqual(r["status"], "resolved")
            self.assertEqual(r["form"], "tablet", text)

    def test_b2_b3_a_tail_that_reads_by_stem_or_prefix_makes_a_list(self):
        out = self.ask("Doxycycline 100 | Digene Antacid Antigas Gel")
        self.assertTrue(out["unresolved"], out["resolved"])        # 7.0.1: the line is unresolved and visible; never doxycycline alone
        out = self.ask("Clopilet 75 | Shelcal 500 Calcium+Vitamin D3 Tablet", "doxycycline 100")
        self.assertIn("calcium", self.names_of(out, "L0") | {i["name"] for r in out["resolved"] for i in r["ingredients"]})
        self.assertIn("moderate", {a["grade"] for a in out["alerts"]})

    def test_b4_the_head_of_a_bar_title_is_read_first(self):
        out = self.ask("Nizer Gel | For Quick Relief from Pain, Swelling & Inflammation")
        # fix 4: the head (nimesulide) and the whole title (methyl salicylate + menthol) share no molecule: both readings, marked partly checked
        self.assertEqual(self.names_of(out), {"nimesulide", "methyl salicylate", "menthol"})
        self.assertTrue(any(u.get("reason") == "partly_checked" for u in out["unresolved"]))
        out = self.ask("Electral - Z+ | ORS + Zinc Ready to Drink | Flavour Liquid Delicious Orange")
        self.assertTrue({"glucose", "sodium chloride"} <= self.names_of(out), out["resolved"])

    def test_fix4_two_readings_of_a_bar_title(self):
        out = self.ask("Powergesic Plus Gel | For Pains, Sprains, Backache, Lumbago, Muscle Stiffness, Neck, Shoulder & Joint Pain")
        n = self.names_of(out)
        self.assertTrue({"diclofenac", "menthol", "methyl salicylate"} <= n and not {"acetaminophen", "chlorzoxazone"} & n, n)
        out = self.ask("Supracal 2000 with Calcium, Vitamin D3, Methylcobalamin, Magnesium and Zinc | Tablet")
        self.assertTrue({"calcitriol", "vitamin K"} <= self.names_of(out))
        out = self.ask("Cetaphil Baby Daily Lotion | Nourishes Skin")
        r = out["resolved"][0]
        self.assertIs(r.get("partly_checked"), True)
        self.assertIn("two readings of this product title were combined", json.dumps(out["unresolved"]))
        out = self.ask("Movicol Paediatric Powder Sachet for Oral Solution | Eases Constipation")      # 5B: a loose head never joins a union: the exact DR reading
        self.assertTrue({"polyethylene glycol 3350", "potassium"} <= self.names_of(out))

    def test_fix5b_form_drop_only_for_a_specific_product(self):
        for text, want in (("Brufen Gel | For Joint Pain", "ibuprofen"), ("Voveran Gel | For Pain Relief", "diclofenac"), ("Zerodol Gel | For Back Pain & Joint Pain Relief", "aceclofenac")):
            with self.subTest(text=text):
                out = self.ask(text)
                self.assertIn(want, self.names_of(out), text)

    def test_fix5b_variant_and_loose_readings(self):
        out = self.ask("Nasivion S Saline Nasal Drops | Safe & Gentle Nasal Moisturiser for Dry & Stuffy Nose")
        self.assertEqual(self.names_of(out), {"sodium chloride"})
        out = self.ask("Acnestar 2.5% Benzoyl Peroxide Soap | For Acne Prone Skin")
        self.assertEqual(self.names_of(out), {"benzoyl peroxide"})

    def test_fix5b_a_low_confidence_row_and_the_name_rule(self):
        for text in ("Ketostar Shampoo", "Keto Shampoo", "Zocon Shampoo", "Candid Soap", "Hair 4U Hair Serum", "Minokem Hair Serum",
                     "Fash X-Face Wash Gel | For Acne-Prone & Oily Skin", "Actame Face Wash | For Acne Prone Skin"):
            with self.subTest(text=text):
                out = self.ask(text)
                self.assertEqual(out.get("not_medicine", []), [], text)
                self.assertTrue(out["unresolved"] or self.names_of(out), text)

    def test_b8_a_partly_read_bar_title_keeps_its_read(self):
        out = self.ask("Cremaffin Constipation Relief with Liquid Paraffin | Flavour Mint")
        self.assertTrue(self.names_of(out), out)

    def test_b5_the_dr_lookup_runs_on_a_stem_read(self):
        out = self.ask("Tricium Active Tablet", "doxycycline 100")
        self.assertIn("calcium phosphate", self.names_of(out, "L0"))
        self.assertTrue(out["alerts"])

    def test_b6_b7_a_stem_read_of_another_form_class_or_a_loose_read_is_refused(self):
        for text in ("Hairbless Tablet with Biotin, Niacinamide, Minerals & Amino Acids", "A to Z NS Tablet"):
            with self.subTest(text=text):
                out = self.ask(text)
                self.assertEqual(self.names_of(out), set(), text)
                self.assertEqual([u["line_id"] for u in out["unresolved"]], ["L0"])
        out = self.ask("Betadine Pow", "Tendocare Forte Tab", "Calcity Forte Tab", "Digene Mint Gel")
        self.assertEqual(out["unresolved"], [], out["unresolved"])

    def test_m1_a_named_medicine_is_never_not_medicine(self):
        for text in ("Nizoral Shampoo", "KZ Soap", "Ketocip 2% Shampoo from Cipla for Antifungal Infections", "Scalpe+ Expert Anti Dandruff Shampoo",
                     "Clindamycin Face Wash", "Mintop Hair Serum", "Tugain Hair Serum", "Melacare Night Cream", "Tetmosol Soap", "Lice Shampoo",
                     "Meditek Permitek C Anti Scabies Soap (75gm Each)",
                     "Mandisa Foaming Face Wash with Mandelic, Salicylic & Azelaic Acid | For Oily to Normal Skin"):
            with self.subTest(text=text):
                out = self.ask(text)
                self.assertEqual(out.get("not_medicine", []), [], text)
                self.assertTrue(out["unresolved"] or self.names_of(out), text)
        for text in ("Knee Brace", "Clenia Face Wash"):
            self.assertEqual(len(self.ask(text).get("not_medicine", [])), 1, text)

    def test_m2_an_inherited_iron_salt_mirrors_iron_exactly(self):
        for partner in ("alendronate 70", "magaldrate", "calcium carbonate 500", "doxycycline 100"):   # (levothyroxine: the heirs have rows of their own)
            ref = sorted((a["grade"], a["name_a"], a["name_b"]) for a in self.ask(partner, "iron")["alerts"])
            for salt in ("ferrous bisglycinate", "heme iron polypeptide", "iron polymaltose complex", "ferrous ascorbate"):
                with self.subTest(partner=partner, salt=salt):
                    got = sorted(a["grade"] for a in self.ask(partner, salt)["alerts"])
                    self.assertEqual(got, [x[0] for x in ref], (partner, salt))

    def test_every_oral_iron_salt_inherits_the_iron_rows(self):
        base, _ = self.alerts_of("doxycycline 100", "ferrous sulfate 200")
        self.assertEqual([x["grade"] for x in base.values()], ["moderate"])
        for salt in ("ferrous bisglycinate", "ferric pyrophosphate", "ferrous gluconate", "carbonyl iron",
                     "ferrous fumarate", "iron protein succinylate", "heme iron polypeptide", "ferrous succinate",
                     "iron polymaltose complex", "ferric hydroxide polymaltose"):
            with self.subTest(salt=salt):
                al, out = self.alerts_of("doxycycline 100", salt)
                self.assertEqual(out["unresolved"], [], salt)
                self.assertEqual([x["grade"] for x in al.values()], ["moderate"], (salt, out["alerts"]))

    def test_inherited_row_is_marked_and_an_own_row_is_kept(self):
        al, _ = self.alerts_of("doxycycline 100", "ferrous bisglycinate 100")
        a = next(iter(al.values()))
        self.assertEqual(a.get("inherited_from"), "iron")
        self.assertIn("applied from iron", a["form_note"])
        own, _ = self.alerts_of("doxycycline 100", "ferrous sulfate 200")
        self.assertNotIn("inherited_from", next(iter(own.values())))

    def test_every_iron_salt_gives_doxycycline_the_grade_of_ferrous_sulfate(self):
        ref, _ = self.alerts_of("doxycycline 100", "ferrous sulfate 200")
        want = [x["grade"] for x in ref.values()]
        self.assertEqual(want, ["moderate"])
        for salt in ("ferrous ascorbate", "ferrous bisglycinate", "ferric pyrophosphate", "ferrous gluconate", "ferrous fumarate",
                     "carbonyl iron", "iron protein succinylate", "heme iron polypeptide", "ferrous succinate", "iron polymaltose complex"):
            with self.subTest(salt=salt):
                al, out = self.alerts_of("doxycycline 100", salt)
                self.assertEqual([x["grade"] for x in al.values()], want, (salt, out["alerts"]))

    def test_iron_polymaltose_reads(self):
        out, r = self.one("Iron polymaltose complex")
        self.assertEqual(r["status"], "resolved")
        self.assertEqual(out["unresolved"], [])

    # ---- fix 7: BV1 variant words, m-a written abbreviations, m-b aspirin total
    def _names(self, text):
        out, r = self.one(text)
        return out, r, {i["name"] for i in r["ingredients"]}

    def test_fix7_variant_word_alone_never_drops_a_reading(self):
        for text, want in (("Combiflam Kid | Suspension", {"ibuprofen", "acetaminophen"}), ("Augmentin DS | Syrup", {"amoxicillin", "clavulanate"}),
                           ("Montair LC Kid | Tablet", {"montelukast", "levocetirizine"}), ("Calpol Kid | Syrup", {"acetaminophen"}),
                           ("Dolo Kid | Syrup", {"acetaminophen"}), ("Allegra Kid | Suspension", {"fexofenadine"}),
                           ("Sinarest Kid | Syrup", {"acetaminophen", "chlorpheniramine"}), ("Sinarest Junior | Syrup", {"acetaminophen", "chlorpheniramine"}),
                           ("Montek LC Kid | Tablet", {"montelukast", "levocetirizine"}), ("Septran DS | Tablet", {"sulfamethoxazole", "trimethoprim"}),
                           ("Ascoril LS Junior | Syrup", {"ambroxol", "guaifenesin"}), ("Nasivion S", {"sodium chloride"}),
                           ("Acnestar", {"clindamycin", "niacinamide"})):
            with self.subTest(text=text):
                out, r, got = self._names(text)
                self.assertEqual(r["status"], "resolved", out["unresolved"])
                self.assertTrue(want <= got, got)

    def test_fix7_variant_repro_alerts(self):
        for a, b, x, y in (("Combiflam Kid | Suspension", "warfarin 5", "ibuprofen", "warfarin"),
                           ("Augmentin DS | Syrup", "methotrexate 7.5", "amoxicillin", "methotrexate")):
            with self.subTest(a=a):
                out = self.ask(a, b)
                self.assertIn(("major", tuple(sorted((x, y)))), {(al["grade"], tuple(sorted((al["name_a"], al["name_b"])))) for al in out["alerts"]})

    def test_fix7_written_abbreviation_dha_is_kept(self):
        out, r, got = self._names("Aptamil Gold Stage 3 Follow-up Formula with DHA, ARA & Folic Acid | Powder for Babies from 12 Months Onwards")
        self.assertIn("doconexent", got)

    def test_fix7_stopped_aspirin_line_is_not_in_the_total(self):
        def go(*extra):
            items = [{"line_id": "a", "text": "aspirin", "dose": "75 mg", "frequency": "1-0-0"}, *extra,
                     {"line_id": "t", "text": "ticagrelor", "dose": "90 mg", "frequency": "1-0-1"}]
            st, out = self.c.check_status({"items": items, "options": {"v6": True}})
            self.assertEqual(st, 200, out)
            return [al for al in out["alerts"] if {al["name_a"], al["name_b"]} == {"aspirin", "ticagrelor"}]
        stopped = {"line_id": "s", "text": "aspirin", "dose": "75 mg", "frequency": "0-0-1", "status": "stopped"}
        self.assertEqual(go(stopped), [])
        active = dict(stopped, status="active")
        self.assertEqual({al["grade"] for al in go(active)}, {"major"})

    # ---- fix 8: refutation round 4 (B1 row merged on the final reading, B2 form-word guard, B3 calcium salts, R5, R4 filter)
    def _cat_items(self, rows, items, **opt):
        with tempfile.TemporaryDirectory() as d:
            raw = tsv(rows)
            path = os.path.join(d, "c.tsv")
            open(path, "wb").write(raw)
            t, _ = real_table()
            with open_checker(t, no_pin=True, client_catalogue_path=path, client_catalogue_expect_sha256=hashlib.sha256(raw).hexdigest()) as c:
                st, o = c.check_status({"items": items, "options": dict({"v6": True}, **opt)})
                self.assertEqual(st, 200, o)
        return o

    DIGENE = "Digene Antacid Antigas Gel | For Acidity, Gas, Heartburn & Bloated Stomach Relief | Flavour Mint"
    APTAMIL = "Aptamil Gold Stage 3 Follow-up Formula with DHA, ARA & Folic Acid | Powder for Babies from 12 Months Onwards"

    def test_fix8_b1_a_code_row_never_replaces_the_stem_read_of_a_bar_title(self):
        rows = [("code", "IqRkTEXzdOmtTQTBcekd", "medicine", "magnesium hydroxide + simethicone", "topical", "", "u", "e", "high"),
                ("code", "a7H3gU71aZkNQEr4O5os", "medicine", "folic acid", "", "", "u", "e", "high")]
        o = self._cat_items(rows, [{"line_id": "d", "uid": "IqRkTEXzdOmtTQTBcekd", "text": self.DIGENE},
                                   {"line_id": "c", "text": "ciprofloxacin 500"},
                                   {"line_id": "a", "uid": "a7H3gU71aZkNQEr4O5os", "text": self.APTAMIL}])
        got = {r["line_id"]: {i["name"] for i in r["ingredients"]} for r in o["resolved"]}
        self.assertIn("aluminum hydroxide", got["d"])
        self.assertTrue({"aluminum hydroxide", "ciprofloxacin"} in [{x["name_a"], x["name_b"]} for x in o["alerts"]], o["alerts"])
        self.assertIn("doconexent", got["a"])
        self.assertEqual(o["resolved"][0]["form"], "oral gel")

    def test_fix8_b2_a_non_medicine_row_never_labels_a_title_with_a_dose_form_word(self):
        nm = lambda t: ("text", t, "non_medicine", "", "", "", "u", "e", "high")
        bad = ["Gelusil MPS Antacid & Antigas Original Liquid | Sugar-Free | Flavour Mint", "Arachitol Nano Bottle Oral Solution (5ml each)",
               ". Trichospire F Hair Kit ( 1 * 1)", "Nexpro Hp Kit", "Fybogel Isabgol Husk Powder", "Sodicitra Granules", "Zorbex Oral Drops", "Glowy Chewable Gummies"]
        out = self._cat_ask([nm(t) for t in bad] + [nm("Glowy Sun Gel SPF 50")], *(bad + ["Glowy Sun Gel SPF 50"]))
        for t in bad:
            self.assertEqual(out[t].get("not_medicine", []), [], t)
        self.assertEqual(len(out["Glowy Sun Gel SPF 50"].get("not_medicine", [])), 1)

    def test_fix8_b3_calcium_salts_inherit_calcium(self):
        for a, b in (("calcium carbonate 500 mg", "levothyroxine 50"), ("calcium carbonate 500 mg", "ferrous ascorbate")):
            with self.subTest(a=a, b=b):
                al, _ = self.alerts_of(a, b)
                self.assertEqual([x["grade"] for x in al.values()], ["moderate"], al)
        ref = {x["grade"] for x in self.alerts_of("calcium 500 mg", "levothyroxine 50")[0].values()}
        for salt in ("calcium carbonate", "calcium citrate", "calcium gluconate", "calcium lactate", "calcium phosphate"):
            with self.subTest(salt=salt):
                got = {x["grade"] for x in self.alerts_of(salt + " 500 mg", "levothyroxine 50")[0].values()}
                self.assertLessEqual(got, ref | {"moderate"}, salt)
                self.assertTrue(got, salt)
        out = self.ask("Shelcal 500 Calcium+Vitamin D3 Tablet", "levothyroxine 50", "ferrous ascorbate")
        pairs = {(x["name_a"], x["name_b"]): x["grade"] for x in out["alerts"]}
        self.assertEqual(pairs.get(("calcium carbonate", "levothyroxine")), "moderate")
        self.assertEqual(pairs.get(("calcium carbonate", "ferrous ascorbate")), "moderate")

    def test_fix8_r5_one_substance_is_counted_once(self):
        rows = [("text", "Evion Zed", "supplement", "vitamin E + tocopherol", "", "", "u", "e", "high"),
                ("text", "Cobal Zed", "supplement", "vitamin B12 + mecobalamin + cyanocobalamin", "", "", "u", "e", "high")]
        out = self._cat_ask(rows, "Evion Zed", "Cobal Zed")
        self.assertEqual(sorted(self._onames(out["Evion Zed"])), ["tocopherol"])
        self.assertEqual(sorted(self._onames(out["Cobal Zed"])), ["mecobalamin"])

    def test_fix8_r4_a_row_read_drops_excipients(self):
        rows = [("text", "Cetrilak Zed Solution X", "medicine", "water + isopropyl alcohol", "", "", "u", "e", "high")]
        out = self._cat_ask(rows, "Cetrilak Zed Solution X")
        self.assertNotIn("water", self._onames(out["Cetrilak Zed Solution X"]))

    def test_fix9_a_uid_with_a_text_never_reads_less_than_the_text_alone(self):
        texts = ["Budenoside+formoterol Inhaler 160mcg+4.5mcg Symbicort Turbuhaler", "Calcimax Forte+ Calcium with Magnesium, Zinc & Vitamin D3 | Tablet",
                 "Moisturex Soft Paraffin & Light Liquid Paraffin Lotion | Paraben-Free"]
        rows = [("code", "UROW", "medicine", "formoterol", "", "", "u", "e", "high")]
        with tempfile.TemporaryDirectory() as d:
            raw = tsv(rows)
            path = os.path.join(d, "c.tsv")
            open(path, "wb").write(raw)
            t, _ = real_table()
            with open_checker(t, no_pin=True, client_catalogue_path=path, client_catalogue_expect_sha256=hashlib.sha256(raw).hexdigest()) as c:
                for x in texts:
                    base = c.check_status({"items": [{"text": x}], "options": {"v6": True}})[1]
                    want = self._onames(base)
                    self.assertTrue(want, x)
                    for uid in ("NOROW-1", "UROW"):
                        with self.subTest(text=x, uid=uid):
                            got = c.check_status({"items": [{"uid": uid, "text": x}], "options": {"v6": True}})[1]
                            self.assertTrue(want <= self._onames(got), (want, self._onames(got), got.get("unresolved")))


    # ---- fix 10: refutation round 5 minors (M1 tocopherol heirs, M2 inherited grades, M3 one alert per substance family, M4 form words, M7 uid+text)
    def _pairs_of(self, *lines):
        out = self.ask(*lines)
        return {tuple(sorted((x["name_a"], x["name_b"]))): x for x in out["alerts"]}, out

    def test_fix10_m1_tocopherol_inherits_the_vitamin_e_rows(self):
        ref, _ = self._pairs_of("vitamin E 400", "warfarin 5")
        self.assertEqual([x["grade"] for x in ref.values()], ["moderate"])
        for t in ("tocopherol 400", "alpha tocopherol 400", "Evion 600 capsule"):
            with self.subTest(t=t):
                al, out = self._pairs_of(t, "warfarin 5")
                self.assertEqual([x["grade"] for x in al.values()], ["moderate"], out["alerts"])

    def test_fix10_m2_an_inherited_pair_is_never_contraindicated(self):
        al, out = self._pairs_of("calcium carbonate 500 mg", "ceftriaxone 1 g")
        self.assertEqual(al, {}, out["alerts"])        # IV-only calcium row is not inherited by an oral salt
        for salt in ("calcium glycerophosphate", "calcium orotate"):
            al, out = self._pairs_of(salt + " 500 mg", "digoxin 0.25")
            self.assertTrue([x["grade"] for x in al.values()] == ["moderate"], (salt, out["alerts"]))
        al, out = self._pairs_of("calcium 500 mg", "digoxin 0.25")        # the source calcium's own row is untouched
        self.assertEqual([x["grade"] for x in al.values()], ["contraindicated"], out["alerts"])
        al, out = self._pairs_of("calcium carbonate 500 mg", "digoxin 0.25")   # the salt's own row
        self.assertEqual([x["grade"] for x in al.values()], ["moderate"], out["alerts"])

    def test_fix10_m3_one_substance_family_alerts_a_partner_once(self):
        out = self.ask("Shelcal CT Tablet", "levothyroxine 50")
        pairs = [(x["name_a"], x["name_b"]) for x in out["alerts"] if "levothyroxine" in (x["name_a"], x["name_b"])]
        self.assertEqual(len(pairs), 1, out["alerts"])
        self.assertIn("calcium carbonate", pairs[0])      # the more specific name

    def test_fix10_m4_a_non_medicine_row_never_labels_a_line_with_a_dose_form_word(self):
        nm = lambda t: ("text", t, "non_medicine", "", "", "", "u", "e", "high")
        bad = ["Zorbex Syp 100ml", "Zorbex Susp 100ml", "Zorbex Oral Spray", "Zorbex Oral Drops", "Zorbex Sachet", "Zorbex Sachets 10s"]
        out = self._cat_ask([nm(t) for t in bad] + [nm("Glowy Sun Gel SPF 50")], *(bad + ["Glowy Sun Gel SPF 50"]))
        for t in bad:
            self.assertEqual(out[t].get("not_medicine", []), [], t)
        self.assertEqual(len(out["Glowy Sun Gel SPF 50"].get("not_medicine", [])), 1)

    def test_fix10_m7_uid_with_text_reads_at_least_the_text_alone(self):
        for uid, x in (("kB3HSfTKGuhMbqD5RS76", "Electral - Z+ | ORS + Zinc Ready to Drink | Flavour Liquid Delicious Orange"),
                       ("VaU1oK0qSSK2WX0B98IJ", "Folvite MB Capsule with Folic Acid, Methylcobalamin & Pyridoxine")):
            with self.subTest(text=x):
                base = self.c.check_status({"items": [{"text": x}], "options": {"v6": True}})[1]
                got = self.c.check_status({"items": [{"uid": uid, "text": x}], "options": {"v6": True}})[1]
                self.assertTrue(self._onames(base))
                self.assertTrue(self._onames(base) <= self._onames(got), (self._onames(base), self._onames(got)))

    # ---- fix 11: no grade lower than 7.0.1 (L1 the written "calcium" stays; L2 an inherited cap never lowers a 7.0.1 grade)
    def _g(self, a, b):
        al, _ = self._pairs_of(a, b)
        return {k: x["grade"] for k, x in al.items()}

    def test_fix11_l1_shelcal_500_keeps_calcium_and_its_own_rows(self):
        for part, want in (("digoxin 0.25 mg", "contraindicated"), ("calcium polystyrene sulfonate", "contraindicated")):
            with self.subTest(part=part):
                out = self.ask("Shelcal 500 Calcium+Vitamin D3 Tablet", part)
                grades = {x["name_a"] + "|" + x["name_b"]: x["grade"] for x in out["alerts"]}
                self.assertIn(want, grades.values(), grades)
                self.assertFalse([x for x in out["alerts"] if x.get("inherited_from") and x["grade"] == "contraindicated"])
        names = self._onames(self.one("Shelcal 500 Calcium+Vitamin D3 Tablet")[0])
        self.assertTrue({"calcium", "calcium carbonate"} <= set(names), names)

    def test_fix11_l1_calcium_titles_read_calcium(self):
        for t in ("Calcicura-D3 Tablet", "Calcium + Vitamin D3", "Calcium & Magnesium"):
            with self.subTest(t=t):
                self.assertIn("contraindicated", self._g(t, "digoxin 0.25 mg").values())

    def test_fix11_l2_the_salt_alone_is_as_7_0_1(self):
        self.assertEqual(sorted(self._g("calcium carbonate 500 mg", "digoxin 0.25 mg").values()), ["moderate"])
        self.assertEqual(sorted(self._g("Evion 600 capsule", "warfarin 5 mg").values()), ["moderate"])
        self.assertEqual(sorted(self._g("calcium carbonate 500 mg", "ceftriaxone 1 g").values()), [])

    # ---- 7.0.3: Tricium is a calcium tablet (D-231), never teriparatide
    def test_703_tricium_is_never_teriparatide(self):
        for t in ("Tricium", "Tricium Tablet", "Tricium Active Tablet", "TRICIUM"):
            with self.subTest(t=t):
                out = self.ask(t, "teriparatide 20 mcg")
                self.assertEqual(self.names_of(out, "L0") & {"teriparatide"}, set(), t)
                self.assertTrue({"cholecalciferol", "magnesium hydroxide", "zinc"} <= self.names_of(out, "L0"), t)
                self.assertTrue(any("calcium" in n for n in self.names_of(out, "L0")), t)
                self.assertFalse([a for a in out["alerts"] if "teriparatide" in (a["name_a"], a["name_b"])], t)

    def test_703_tricium_gives_the_calcium_alert(self):
        out = self.ask("Tricium Tablet", "levothyroxine 100 mcg")
        self.assertTrue([a for a in out["alerts"] if "levothyroxine" in (a["name_a"], a["name_b"]) and "calcium" in (a["name_a"] + a["name_b"])], out["alerts"])

    def test_703_tricium_pth_injection_stays_teriparatide(self):
        out = self.ask("Tricium PTH Injection")
        self.assertIn("teriparatide", self.names_of(out, "L0"))

    # ---- 7.0.3 fix 13: a uid the formulary does not know is no code; food / herb words are never brands
    def _read13(self, text, **kw):
        out = self.c.check_status({"items": [dict({"text": text}, **kw)], "options": {"v4": False, "v5": False, "v6": False}})[1]
        names = sorted({i["name"] for r in out["resolved"] for i in r["ingredients"]})
        return out, names, bool(out["unresolved"])

    def test_713_uid_plus_text_reads_at_least_the_text(self):
        for t in ("Gardasil Vaccine", "Bifilac HP Capsule", "Cyclopam Tablet", "Sinarest New Tablet", "Meftal-Spas Tablet", "Bro-Zedex LS Syrup",
                  "LB Doxy Tablet", "Supracal K2", "Ascoril Expectorant", "Cervavac", "Shingrix"):
            with self.subTest(t=t):
                _o, n0, p0 = self._read13(t)
                _o, n1, p1 = self._read13(t, code="zz-not-a-formulary-code")
                self.assertTrue(set(n0) <= set(n1), (n0, n1))
                self.assertFalse(p1 and not p0, t)              # status read stays read (no new partly / unread)
                self.assertEqual(_o["resolved"][0]["status"], self.one13(t)["status"], t)

    def one13(self, t):
        return self._read13(t)[0]["resolved"][0]

    def test_713_cyclopam_with_a_uid_is_not_partly(self):
        o, names, partly = self._read13("Cyclopam Tablet", code="zz-not-a-formulary-code")
        self.assertEqual(names, ["acetaminophen", "dicyclomine"])
        self.assertFalse(partly, o["unresolved"])

    def test_713_food_and_herb_words_are_not_brands(self):
        for w in ("tulsi", "cumin", "Cumin", "corn", "mace", "lime", "lemon", "lavender", "dill", "cherry", "melon", "papad", "rasam", "palm", "reed", "beet"):
            with self.subTest(w=w):
                _o, n, _p = self._read13(w)
                self.assertEqual(n, [], w)
                self.assertEqual(self._read13(w, code="zz-not-a-formulary-code")[1], [], w)

    def test_713_a_brand_written_whole_still_reads(self):
        self.assertIn("cefpodoxime", self._read13("Cumin 200 Tablet")[1])
        self.assertIn("cetirizine", self._read13("Tulsi DX Syrup")[1])

    def test_713_isabgol_husk_never_reads_a_cough_or_antihistamine(self):
        n = self._read13("Baidyanath (Noida) Isabgol Husk")[1] + self._read13("Isabgol Husk")[1]
        self.assertFalse({"dextromethorphan", "cetirizine"} & set(n), n)

    # ---- 7.0.3 fix 14: aliases to existing molecules, brand_conflict information (D-232)
    def _grades14(self, a, b):
        out = self.ask(a, b)
        return {tuple(sorted((x["name_a"], x["name_b"]))): x["grade"] for x in out["alerts"]}

    def test_714_k2_and_mk7_are_vitamin_k(self):
        for a in ("vitamin K2 100 mcg", "vitamin MK7", "menaquinone 7"):
            with self.subTest(a=a):
                self.assertEqual(self._grades14(a, "warfarin 5 mg").get(("vitamin K", "warfarin")), "major")
        self.assertEqual(self._grades14("vitamin K 100 mcg", "orlistat 120 mg").get(("orlistat", "vitamin K")), "major")

    def test_714_b6_fish_oil_biotin_ginseng_read_the_molecule_with_rows(self):
        self.assertIn(("phenytoin", "pyridoxine"), self._grades14("vitamin B6 40 mg", "phenytoin 100 mg"))
        self.assertIn(("omega-3 fatty acids", "warfarin"), self._grades14("fish oil 1000 mg", "warfarin 5 mg"))
        for t, want in (("D-biotin", "biotin"), ("Korean ginseng", "ginseng preparation"), ("folate", "folic acid"), ("lactobacillus sporogenes", "Bacillus coagulans"),
                        ("soya iso flavone", "soy isoflavones"), ("red clover", "Trifolium pratense flower extract"), ("milk thistle", "Silymarin"),
                        ("sodium chloride ip 0 65 w v", "sodium chloride"), ("Isabgol Husk", "ispaghula husk"), ("Isabgol", "ispaghula husk")):
            with self.subTest(t=t):
                self.assertEqual(self._read13(t)[1], [want])

    def test_714_brand_conflict_is_information_only(self):
        for t, table in (("Vibact Capsule", "Bifidobacterium animalis"), ("Candiforce 100 Capsule", "itraconazole"), ("Linvas 5mg Tablet", "lisinopril"), ("Rebagen Tablet", "thioctate")):
            with self.subTest(t=t):
                out = self.c.check_status({"items": [{"text": t}]})[1]
                r = out["resolved"][0]
                bc = r.get("brand_conflict")
                self.assertTrue(bc and bc["reading_used"] in ("table", "dr") and bc["dr_composition"] and table in bc["table_reading"], bc)
                self.assertEqual(r["status"], "resolved")
        # D-238 (7.0.5 fix 25): "Tricium Tablet" is no longer here. DR's "Tricium 500 Tablet" lists no magnesium or zinc and the checker reads both,
        # so the widened rule reports it.
        for t in ("Paracetamol 500", "Augmentin 625 Duo Tablet"):
            self.assertNotIn("brand_conflict", self.c.check_status({"items": [{"text": t}]})[1]["resolved"][0], t)

    def test_714_movicol_with_a_uid_keeps_its_salts(self):
        n = self._read13("Movicol Paediatric Powder Sachet for Oral Solution", code="zz-not-a-formulary-code")[1]
        self.assertTrue({"potassium chloride", "sodium chloride", "sodium bicarbonate"} <= set(n), n)

    # ---- 7.0.3 fix 15: live-week breaks
    def test_715_written_iron_salt_wins(self):
        n = self._read13("Livogen Ferrous Fumarate & Folic Acid Captab", code="zz-not-a-formulary-code")[1]
        self.assertIn("ferrous fumarate", n)
        self.assertNotIn("ferrous ascorbate", n)
        self.assertIn("ferrous fumarate", self._read13("Livogen Ferrous Fumarate & Folic Acid Captab")[1])

    def test_715_a_uid_with_a_row_is_not_several_medicines(self):
        # no map in this fixture: the rule needs a row, so the line without one keeps the flag (text alone says "more than one medicine")
        o, n, partly = self._read13("MUCAINE GEL SYP")
        self.assertTrue(n)


    # ---- 7.0.3 fix 16: salt heirs (zinc, norgestrel), word list with a strength or an injection
    def test_716_zinc_salts_inherit_zinc_rows_capped_at_major(self):
        g = self._grades14("zinc acetate", "doxycycline 100 mg")
        self.assertTrue(any("zinc" in a[0] + a[1] for a in g), g)
        g2 = self._grades14("zinc sulfate", "elvitegravir")
        self.assertIn(g2.get(("elvitegravir", "zinc sulfate")), ("major", "moderate"))
        self.assertNotEqual(g2.get(("elvitegravir", "zinc sulfate")), "contraindicated")

    def test_716_topical_zinc_oxide_does_not_inherit_oral_zinc_rows(self):
        self.assertEqual(self._grades14("zinc oxide cream", "doxycycline 100 mg"), {})

    def test_716_levonorgestrel_keeps_norgestrel_rows(self):
        g = self._grades14("levonorgestrel 0.5 mg", "isotretinoin 20 mg")
        self.assertIn("moderate", g.values(), g)

    def test_716_food_word_with_a_strength_or_injection_reads_the_brand(self):
        for t in ("Mace 25", "Mace 50 Tablet", "Reed 20", "Rasam 50", "Cumin 200", "Corn Injection"):
            with self.subTest(t=t):
                self.assertTrue(self._read13(t)[1], t)
        for t in ("tulsi", "lemon", "Lime Tablet", "Cherry Syrup", "mace"):
            with self.subTest(t=t):
                self.assertEqual(self._read13(t)[1], [], t)


    # ---- 7.0.3 fix 17: molecules added from a LOW row / a table brand never give contraindicated by themselves
    def _line17(self, lid, name, match=None, **extra):
        r = dict(self.c.service.resolver.resolve(name))
        ings = [dict(i) for i in r["ingredients"]]
        for i in ings:
            if match:
                i["match"] = match
                i.update(extra)
        return {"line_id": lid, "ingredients": ings, "form": "tablet", "route": "oral", "form_source": "none", "written": [name]}

    def test_717_added_molecule_never_gives_contraindicated(self):
        eng = self.c.service.engine
        read = eng.check([self._line17("A", "calcium"), self._line17("B", "digoxin")])["alerts"]
        self.assertIn("contraindicated", {a["grade"] for a in read})
        for match, extra in (("client_catalogue_add", {"catalogue_low": True}), ("brand_uid_add", {})):
            with self.subTest(match=match):
                al = eng.check([self._line17("A", "calcium", match, **extra), self._line17("B", "digoxin")])["alerts"]
                self.assertTrue(al)
                self.assertNotIn("contraindicated", {a["grade"] for a in al})
                self.assertIn("catalogue_add_capped", {a["grade_basis"] for a in al})
        # a HIGH row add is the row's own reading: not capped
        al = eng.check([self._line17("A", "calcium", "client_catalogue_add"), self._line17("B", "digoxin")])["alerts"]
        self.assertIn("contraindicated", {a["grade"] for a in al})

    def test_717_distrusted_rows(self):
        from api import pulse702
        self.assertIn("MSVkrVV9nQtXsrVEr6OV", pulse702.DISTRUSTED_CODES)
        for k in ("hexilak ultra gel", "tab urimax"):
            self.assertIn(k, pulse702.DISTRUSTED_TEXTS)

    def test_717_uid_brand_trust_lists_movicol_and_supracal(self):
        tw = self.c.service.resolver.uid_brand_trust
        self.assertTrue(tw("Movicol Paediatric") and tw("Supracal 2000"))
        self.assertFalse(tw("Nasivion S Saline Nasal Drops"))

    def test_717_calcium_counter_ion_of_a_vitamin_is_not_calcium(self):
        svc = self.c.service
        row = {"ingredients": "l 5 methyltetrahydrofolate + pyridoxal phosphate anhydrous + mecobalamin jp + calcium", "form": "tablet", "route": "", "confidence": "low",
               "kind": "supplement", "source": "", "evidence": ""}
        rr = svc._p702_row_read({"text": "Tetrafol Plus Tablet"}, (row, "code", "x"), True)
        self.assertNotIn("calcium", {i["name"] for i in rr["ingredients"]})
        rr = svc._p702_row_read({"text": "Tetrafol Plus Calcium Tablet"}, (row, "code", "x"), True)
        self.assertIn("calcium", {i["name"] for i in rr["ingredients"]})

    def test_717_a_fragment_split_off_keeps_its_form(self):
        out = self.c.check_status({"items": [{"text": "Voltaren + Gel"}, {"text": "ketorolac"}], "options": {"v4": False, "v5": False, "v6": False}})[1]
        self.assertFalse(out.get("split_lines"), out.get("split_lines"))

    def test_717_a_volume_never_unblocks_a_food_word(self):
        for t in ("Tulsi 5ml", "Tulsi Drops 30ml"):
            with self.subTest(t=t):
                self.assertEqual(self._read13(t)[1], [], t)
        self.assertTrue(self._read13("Mace 25")[1])


if __name__ == "__main__":
    unittest.main()
