"""7.0.5 fix 25 (D-232, D-238, D-239): every reading conflict is reported, and nothing else in the answer changes.
Unit tests (a stub resolver) run anywhere; the Real class needs the real table and the Data Requisite constituents file
(DDI_TABLE_DIR, DDI_DR_CONSTITUENTS) and the client catalogue v10 (DDI_CLIENT_CATALOGUE) and is skipped without them."""
import copy
import os
import unittest

from api import conflict
from tests.test_api_support import real_table

BENCH = [
    ('Volini Activ Pain Relief Gel', 'diclofenac', '', True),
    ('Androanagen Tablet', 'minoxidil', '', True),
    ('Moiz Lmf 48 Face & Body Lotion |  For Normal, Dry to Very Dry, Sensitive Skin | Paraben & Cruelty-Free', 'mometasone', '', True),
    ('Moiz Cleansing Face & Body Lotion | Paraben & Sulphate Free', 'mometasone', '', True),
    ('Atarax Cream For Distressed Dry And Itchy Skin', 'hydroxyzine', '', True),
    ('Diclofenac Diethylamine & Alcohol Non Aqueos Topical Solution Dynapar Qps 30 Ml', 'acetaminophen', '', True),
    ('Candid Mouth Paint', 'choline salicylate', 'Clotrimazole', True),
    ('Fluticasone Furoate Nasal Spray Allegra', 'fexofenadine', '', True),
    ('Powergesic Plus Gel', 'acetaminophen', '', True),
    ('Otrivin S Nasal Spray', 'xylometazoline', '', True),
    ('Lactifiber Granules 120gm', 'lactulose', '', True),
    ('CREMAFFIN MINT SYP', 'picosulfurate', 'Milk of Magnesia + Liquid Paraffin (11.25ml + 3.75ml (Per 15ml)/5ml)', True),
    ('Ovacare Tablet', 'letrozole', '', True),
    ('Zeropain SP Tablet', 'diclofenac', 'Aceclofenac+Paracetamol+Serratiopeptidase', True),
    ('Clotriwal 1% Ointment', 'beclomethasone', 'Clotrimazole', False),
    ('IBUGESIC 100ML SYP', 'acetaminophen', 'Ibuprofen', True),
    ('Tolfen Capsule', 'acetaminophen', 'Polmacoxib', True),
    ('Olap 0.1% Eye Drop', 'olanzapine', 'Olopatadine', True),
    ('PROPYSALIC NF 6 OINT 20GM', 'domperidone', 'Clobetasol Propionate 0.05% W/W', True),
    ('Cartigen Pro Tablet', 'hydrocortisone', '', True),
    ('Xenia Tab 25mg', 'hydrochlorothiazide', '', True),
    ('TUSQ DX SYP', 'terbutaline', 'Dextromethorphan + Phenylephrine + CPM* (10mg + 5mg + 2mg/5ml)', True),
    ('Dynapar Gel for Pain & Inflammation Relief', 'acetaminophen', '', True),
    ('Aquaderm Face & Body Wash', 'mometasone', '', True),
    ('Acnicin Gel', 'erythromycin', 'Adapalene+Clindamycin', True),
    ('TAB GABAGESIC', 'baclofen', '', True),
    ('Tusq Dx Syp', 'terbutaline', '', True),
    ('Oosure Tablet', 'metformin', '', True),
    ('Ritch Lotion', 'fexofenadine', '', True),
    ('CANDID OINTMENT', 'choline salicylate', '', True),
    ('CANDID mouth paint', 'choline salicylate', '', True),
    ('IBUGESIC 60 ML SYP', 'acetaminophen', 'Ibuprofen 60 Ml', True),
    ('Lacitol+isphagula Granules 210gm Lactifiber', 'lactulose', '', True),
    ('Laxopeg Sachet', 'lactulose', '', True),
    ('TUSQ X SYP', 'dextromethorphan', 'Terbutaline + Bromhexine + Guaiphenesin (1.25mg + 4mg + 50mg/5ml)', True),
    ('LINVAS 4MG', 'lisinopril', '', True),
    ('CANDID MOUTH PAINT', 'choline salicylate', 'Clotrimazole 25 Ml', True),
    ('HH zole cream', 'fluconazole', '', True),
    ('CANDIFORCE POWDER', 'itraconazole', '', True),
    ('Fucidin Cream 15gm', 'betamethasone', '', True),
    ('Linvas 4mg', 'lisinopril', '', True),
    ('Trichoton Syrup', 'minoxidil', '', True),
    ('Linvas Tablet', 'lisinopril', 'Saroglitazar', True),
    ('ALLEGRA (fluticasone furoate) nasal spray', 'fexofenadine', '', True),
    ('Cef-Tab 200 Tablet', 'cefuroxime', 'Cefixime', True),
    ('Cefe', 'cefepime', '', True),
    ('Vildapro 50mg Tablet', 'metformin', 'Vildagliptin', True),
    ('Vono 20', 'domperidone', '', True),
    ('XENIA 10 MG', 'hydrochlorothiazide', '', True),
    ('Zenace MR 300mg/4mg Tablet', 'acetaminophen', 'Etodolac+Thiocolchicoside', True),
    ('candid Ointment', 'choline salicylate', '', True),
    ('Allegra (fluticasone furoate) nasal spray', 'fexofenadine', '', True),
    ('Allegra nasal spray (fluticasone furoate)', 'fexofenadine', '', True),
    ('Cartigen Pro Tab', 'hydrocortisone', '', True),
    ('Glutone Serum | Improves Skin Tone, Glow & Radiance', 'mometasone', '', True),
    ('Oxidox Capsule', 'doxylamine', '', True),
    ('Rabefar 20mg Tablet', 'domperidone', 'Rabeprazole', True),
    ('TAB. GABAGESIC 300MG', 'baclofen', '', True),
    ('Vocid 10mg', 'omeprazole', '', True),
    ('Candid ointment for local application', 'choline salicylate', '', True),
    ('Gabap-M Tablet', 'pregabalin', 'Gabapentin+Methylcobalamin', True),
    ('HH Zole cream', 'fluconazole', '', True),
    ('Nocold Syrup', 'acetaminophen', 'Chlorpheniramine Maleate+Phenylephrine', True),
    ('TAB GABAGESIC 100MG', 'baclofen', '', True),
    ('TAB LINVAS', 'lisinopril', '', True),
    ('allegra (Fluticasone furoate) nasal spray', 'fexofenadine', '', True),
]


LEGACY_KEYS = {"brand", "table_reading", "dr_composition", "reading_used", "note"}
NEW_KEYS = {"disputed", "not_read", "sources"}
NO_CONFLICT = ("Paracetamol 500", "Augmentin 625 Duo Tablet", "Pan D", "Dolo 650")


# ------------------------------------------------------------------------------------------------ unit tests, no real table
class StubResolver:
    names = {1: "warfarin", 2: "aspirin", 3: "cholecalciferol", 4: "vitamin D3", 5: "ibuprofen", 6: "water"}
    READS = {"warfarin": [1], "aspirin": [2], "vitamin d3": [4], "cholecalciferol": [3], "ibuprofen": [5], "aspirin + warfarin": [2, 1]}

    def has_pairs(self, m):
        return m in (1, 2)

    def _r(self, s):
        ids = self.READS.get(" ".join(str(s).lower().split()))
        if not ids:
            return {"status": "unresolved", "ingredients": []}
        return {"status": "resolved", "ingredients": [{"mol_id": m, "name": self.names[m], "has_pairs": self.has_pairs(m)} for m in ids]}

    def resolve(self, text, **k):
        return self._r(text)

    def resolve_fields(self, text=None, generic_name=None, **k):
        return self._r(generic_name or text)


class StubCat:
    def __init__(self, row):
        self.row = row

    def lookup(self, it):
        return (self.row, "text") if self.row else (None, None)


class StubSvc:
    def __init__(self, cat=None):
        self.resolver, self.drc, self.client_cat = StubResolver(), None, cat

    def _dr_nametokens(self):
        return frozenset()


def line(*names):
    return {"status": "resolved", "ingredients": [{"mol_id": m, "name": StubResolver.names[m], "has_pairs": m in (1, 2)} for m in names]}


class UnitTests(unittest.TestCase):
    def build(self, svc, it, r, legacy=None):
        return conflict.Conflict(svc).build(it, r, legacy)

    def test_a_catalogue_row_that_lists_another_medicine_is_a_source(self):
        row = {"kind": "medicine", "ingredients": "aspirin", "confidence": "low", "source": "checker_data", "key": "zorbex"}
        bc = self.build(StubSvc(StubCat(row)), {"text": "Zorbex"}, line(1))
        self.assertEqual([d["name"] for d in bc["disputed"]], ["warfarin"])
        self.assertEqual([d["name"] for d in bc["not_read"]], ["aspirin"])
        s = bc["sources"][0]
        self.assertEqual((s["source"], s["agrees"], s["confidence"], s["basis"]), ("client_catalogue", False, "low", "checker_data"))
        self.assertTrue(NEW_KEYS | LEGACY_KEYS <= set(bc))
        self.assertTrue(bc["disputed"][0]["has_pairs"])

    def test_a_catalogue_row_that_agrees_gives_no_key(self):
        row = {"kind": "medicine", "ingredients": "warfarin", "confidence": "high", "source": "reviewed", "key": "zorbex"}
        self.assertIsNone(self.build(StubSvc(StubCat(row)), {"text": "Zorbex"}, line(1)))

    def test_a_non_medicine_row_is_skipped(self):
        row = {"kind": "non_medicine", "ingredients": "aspirin", "confidence": "high", "source": "reviewed", "key": "zorbex"}
        self.assertIsNone(self.build(StubSvc(StubCat(row)), {"text": "Zorbex"}, line(1)))

    def test_a_name_field_that_lists_another_medicine_is_a_source(self):
        bc = self.build(StubSvc(), {"text": "warfarin", "generic_name": "aspirin"}, line(1))
        self.assertEqual([(s["source"], s["agrees"]) for s in bc["sources"]], [("request_generic", False), ("request_text", True)])
        self.assertEqual(bc["disputed"][0]["not_listed_by"], ["request_generic"])
        self.assertEqual(bc["not_read"][0]["listed_by"], ["request_generic"])

    def test_the_text_is_a_source_when_a_name_field_is_sent_beside_it(self):
        bc = self.build(StubSvc(), {"text": "ibuprofen", "generic_name": "aspirin"}, line(2))
        self.assertEqual([(s["source"], s["agrees"]) for s in bc["sources"]], [("request_generic", True), ("request_text", False)])
        self.assertEqual(bc["not_read"][0]["name"], "ibuprofen")

    def test_text_alone_has_no_request_source(self):
        self.assertIsNone(self.build(StubSvc(), {"text": "warfarin"}, line(1)))

    def test_the_same_active_under_two_names_agrees(self):
        self.assertIsNone(self.build(StubSvc(), {"text": "cholecalciferol", "generic_name": "vitamin D3"}, line(3)))

    def test_a_legacy_object_keeps_its_five_keys_and_values(self):
        leg = {"brand": "zorbex", "table_reading": ["warfarin"], "dr_composition": ["aspirin"], "reading_used": "table", "note": "n"}
        bc = self.build(StubSvc(), {"text": "zorbex"}, line(1), copy.deepcopy(leg))
        self.assertEqual({k: bc[k] for k in LEGACY_KEYS}, leg)
        self.assertEqual((bc["disputed"], bc["not_read"], bc["sources"]), ([], [], []))

    def test_a_comparison_that_raises_leaves_the_line_and_says_so(self):
        svc, r = StubSvc(), line(1)
        before = copy.deepcopy(r)
        orig = conflict.Conflict.build
        conflict.Conflict.build = lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            with self.assertLogs("ddi.conflict", level="WARNING"):
                conflict.annotate(svc, "warfarin", {"text": "warfarin"}, r)
        finally:
            conflict.Conflict.build = orig
        self.assertIs(r.pop("brand_conflict_checked"), False)
        self.assertEqual(r, before)

    def test_the_fold_list_and_excipients_load_as_data(self):
        self.assertEqual(conflict._key("cholecalciferol"), conflict._key("vitamin D3"))
        self.assertEqual(conflict._key("esomeprazole"), conflict._key("omeprazole"))
        self.assertNotEqual(conflict._key("warfarin"), conflict._key("aspirin"))
        self.assertTrue(conflict._isx("polyethylene glycol 3350"))
        self.assertFalse(conflict._isx("warfarin"))


# ------------------------------------------------------------------------------------------------ the real table
class Real(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from api.lib import open_checker
        t, why = real_table()
        if not t or not os.environ.get("DDI_DR_CONSTITUENTS") or not os.environ.get("DDI_CLIENT_CATALOGUE"):
            raise unittest.SkipTest(why or "set DDI_DR_CONSTITUENTS and DDI_CLIENT_CATALOGUE")
        cls.c = open_checker(t, no_pin=True)

    def one(self, **it):
        st, out = self.c.check_status({"items": [dict(line_id="L0", **it)], "options": {"v4": True, "v5": True, "v6": True}})
        self.assertEqual(st, 200)
        return [r for r in out["resolved"] if r.get("status") == "resolved"]

    def disputed(self, **it):
        return {d["name"].lower() for r in self.one(**it) for d in (r.get("brand_conflict") or {}).get("disputed", [])}

    def not_read(self, **it):
        return {d["name"].lower() for r in self.one(**it) for d in (r.get("brand_conflict") or {}).get("not_read", [])}

    def test_benchmark_text_alone(self):
        missed = []
        for text, wrong, generic, text_only in BENCH:
            d = self.disputed(text=text)
            if text_only and not any(wrong in x or x in wrong for x in d):
                missed.append(text)
            if not text_only:
                self.assertFalse(d, text)
        self.assertEqual(missed, [])

    def test_benchmark_with_the_generic_sent(self):
        missed = []
        for text, wrong, generic, _ in BENCH:
            it = {"text": text, "generic_name": generic} if generic else {"text": text}
            d, n = self.disputed(**it), self.not_read(**it)
            if not any(wrong in x or x in wrong for x in d | n):
                missed.append(text)
        self.assertEqual(missed, [])

    def test_clotriwal_only_the_pulse_generic_disagrees(self):
        self.assertEqual(self.disputed(text="Clotriwal 1% Ointment"), set())
        self.assertIn("beclomethasone", self.disputed(text="Clotriwal 1% Ointment", generic_name="Clotrimazole"))

    def test_cefeprime_is_cefepime_and_is_not_disputed(self):
        for it in ({"text": "Cefeprime 1gm Injection"}, {"text": "Cefeprime 1gm Injection", "generic_name": "Cefepime"}):
            self.assertNotIn("cefepime", self.disputed(**it))

    def test_each_source_on_its_own(self):
        by = lambda **it: {s["source"] for r in self.one(**it) for s in (r.get("brand_conflict") or {}).get("sources", []) if not s["agrees"]}
        self.assertIn("dr_product", by(text="Volini Activ Pain Relief Gel"))
        self.assertIn("client_catalogue", by(text="Volini Activ Pain Relief Gel"))
        self.assertIn("dr_brand_family", by(text="Tricium Tablet"))
        self.assertEqual(by(text="Clotriwal 1% Ointment", generic_name="Clotrimazole"), {"request_generic"})

    def test_a_trailing_brand_and_an_excipient_only_composition_are_found(self):
        self.assertIn("lactulose", self.disputed(text="Lacitol+isphagula Granules 210gm Lactifiber"))
        self.assertIn("lactulose", self.disputed(text="Laxopeg Sachet"))

    def test_legacy_lines_keep_their_five_keys(self):
        for t, table in (("Vibact Capsule", "Bifidobacterium animalis"), ("Candiforce 100 Capsule", "itraconazole"), ("Linvas 5mg Tablet", "lisinopril"), ("Rebagen Tablet", "thioctate")):
            with self.subTest(t=t):
                bc = self.one(text=t)[0]["brand_conflict"]
                self.assertTrue((LEGACY_KEYS | NEW_KEYS) <= set(bc), bc)
                self.assertIn(bc["reading_used"], ("table", "dr"))
                self.assertTrue(bc["dr_composition"] and table in bc["table_reading"])
                self.assertTrue(bc["note"].startswith("the table reads this brand name as"))

    def test_lines_that_agree_carry_no_key(self):
        for t in NO_CONFLICT:
            with self.subTest(t=t):
                for r in self.one(text=t):
                    self.assertNotIn("brand_conflict", r)
                    self.assertNotIn("brand_conflict_checked", r)

    def test_the_object_has_every_documented_key(self):
        bc = self.one(text="Tricium Tablet")[0]["brand_conflict"]
        self.assertTrue((LEGACY_KEYS | NEW_KEYS) <= set(bc))
        self.assertEqual(bc["reading_used"], "dr")
        self.assertTrue(all({"name", "mol_id", "has_pairs", "not_listed_by"} <= set(d) for d in bc["disputed"]))
        self.assertTrue(all({"source", "name", "lists", "agrees"} <= set(s) for s in bc["sources"]))
        self.assertEqual(bc["sources"][0]["n_products"], 1)
        self.assertIn("not changed", bc["note"])

    def test_a_code_beside_the_text_changes_nothing(self):
        a = self.disputed(text="Volini Activ Pain Relief Gel")
        self.assertEqual(self.disputed(text="Volini Activ Pain Relief Gel", code="zz-not-a-code"), a)

    def test_the_resolve_endpoint_carries_it_too(self):
        st, body, _ = self.c.service.resolve("Linvas 5mg Tablet")
        self.assertEqual(st, 200)
        bc = body["resolved"]["brand_conflict"]
        self.assertTrue((LEGACY_KEYS | NEW_KEYS) <= set(bc))
        st, body, _ = self.c.service.resolve("Dolo 650")
        self.assertNotIn("brand_conflict", body["resolved"])

    def test_a_failing_comparison_answers_as_before_and_says_so(self):
        orig = conflict.Conflict.build
        conflict.Conflict.build = lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            plain = self.one(text="Tricium Tablet")[0]
            legacy = self.one(text="Linvas 5mg Tablet")[0]
            st, body, _ = self.c.service.resolve("Linvas 5mg Tablet")
        finally:
            conflict.Conflict.build = orig
        self.assertIs(plain["brand_conflict_checked"], False)
        self.assertNotIn("brand_conflict", plain)
        self.assertIs(body["resolved"]["brand_conflict_checked"], False)
        self.assertEqual(set(body["resolved"]["brand_conflict"]), LEGACY_KEYS)
        self.assertEqual(set(legacy["brand_conflict"]), LEGACY_KEYS)
        self.assertIs(legacy["brand_conflict_checked"], False)

    def test_the_conflict_changes_no_reading(self):
        orig = conflict.Conflict.build
        a = self.one(text="Tricium Tablet")[0]
        conflict.Conflict.build = lambda *a_: None
        try:
            b = self.one(text="Tricium Tablet")[0]
        finally:
            conflict.Conflict.build = orig
        a.pop("brand_conflict", None)
        self.assertEqual(a, b)

    def test_repeat_is_cached(self):
        import time
        self.one(text="Volini Activ Pain Relief Gel")
        t = time.perf_counter()
        for _ in range(20):
            self.one(text="Volini Activ Pain Relief Gel")
        self.assertLess(time.perf_counter() - t, 20 * 1.0)


if __name__ == "__main__":
    unittest.main()


class Support(unittest.TestCase):
    """_nin decides whether the written text itself names a molecule the checker read. A True SUPPRESSES the dispute,
    so a shared prefix must never be enough (orchestrator, 23 Dec 2026, D-243 sibling)."""

    def test_a_shared_prefix_does_not_vouch_for_another_molecule(self):
        for name, txt in (("hydroxychloroquine", "tab hydroxyzine 25mg"),
                          ("prednisolone", "tab prednisone 10mg"),
                          ("methylprednisolone", "methylcobalamin 1500 mcg"),
                          ("clotrimazole", "clobetasol cream"),
                          ("chlorpheniramine", "chlorpromazine 25")):
            with self.subTest(name=name):
                self.assertFalse(conflict._nin(name, txt))

    def test_the_name_written_out_does_vouch_for_it(self):
        for name, txt in (("hydroxyzine", "atarax hydroxyzine cream"),
                          ("paracetamol", "dolo 650 paracetamol tablet"),
                          ("diclofenac", "volini activ diclofenac gel"),
                          ("ferrous ascorbate", "ferrous ascorbate and folic acid"),
                          ("prednisolone", "wysolone prednisolone 10")):
            with self.subTest(name=name):
                self.assertTrue(conflict._nin(name, txt))

    def test_every_distinctive_word_must_appear_not_merely_one(self):
        self.assertFalse(conflict._nin("ferrous ascorbate", "folic acid and ascorbate"))
        self.assertFalse(conflict._nin("calcium dobesilate", "calcium carbonate 500"))

    def test_a_name_of_salt_words_alone_still_compares(self):
        self.assertTrue(conflict._nin("sodium chloride", "sodium chloride 0 9"))
        self.assertFalse(conflict._nin("sodium chloride", "nacl infusion"))
