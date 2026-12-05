"""V4 layers: every geriatric rule case (evaluator and layer), allergy, population, and the request path."""
import json
import os
import unittest

from ddipack import v4data
from engine import geri
from engine.v4 import Layers, age_matches, class_key, trimesters

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "fixtures", "v4_geri_tests.json"), encoding="utf-8") as f:
    CASES = json.load(f)["tests"]
PACK = os.environ.get("DDI_V4_PACK")
if not PACK:
    raise unittest.SkipTest("needs the V4 data pack: set DDI_V4_PACK to the .ddipack file")
DATA = v4data.load(PACK, os.environ.get("DDI_V4_CONTENT_SHA256"))
L = Layers(DATA)
BY_ID = {r["id"]: r for r in L.rules}
ID = {v.lower(): k for k, v in L.names.items()}


class FakeResolver:
    """Reads exactly the table's own names."""
    def resolve(self, text, code=None, form=None, route=None):
        m = ID.get(text.strip().lower())
        if m is None:
            return {"status": "unresolved"}
        return {"status": "resolved", "ingredients": [{"mol_id": m, "name": L.names[m]}]}


def line(name, n=1, **kw):
    names = name if isinstance(name, list) else [name]
    return dict({"line_id": "L%d" % n, "ingredients": [{"mol_id": ID[x.lower()], "name": x} for x in names]}, **kw)


def check(names, **context):
    return L.check([line(x, n) for n, x in enumerate(names, 1)], context, resolver=FakeResolver())


def as_request(case):
    """A rule case -> (lines, context) as the layer takes them."""
    lines = [{"line_id": "L%d" % n, "ingredients": [{"mol_id": int(d["mol_id"]), "name": d.get("molecule", "")}],
              "geri": {k: d.get(k) for k in ("prn", "release", "daily_dose", "dose_unit", "start_date", "route")}}
             for n, d in enumerate(case["prescription"], 1)]
    ctx, vitals = {"as_of": case["as_of"]}, {}
    names = {"age": "age_years", "egfr_ml_min_1_73m2": "egfr", "crcl_ml_min": "crcl", "potassium_mmol_l": "potassium",
             "sodium_mmol_l": "sodium"}
    vit = {"sbp_mmhg": "systolic_bp", "dbp_mmhg": "diastolic_bp", "heart_rate_bpm": "heart_rate"}
    for k, v in case["patient"].items():
        if k in vit:
            vitals[vit[k]] = v
        else:
            ctx[names.get(k, k)] = v
    if vitals:
        ctx["vitals"] = vitals
    return lines, ctx


def layer_result(out, rule_id):
    g = out["geriatric"]
    for w in g["warnings"]:
        if w["rule_id"] == rule_id:
            return {"status": "fires", "recommendation": w["recommendation"]}
    for c in g["consider"]:
        if rule_id in c["rule_ids"]:
            return {"status": "fires", "recommendation": "consider"}
    for n in g["needs"]:
        if rule_id in n["rule_ids"]:
            return {"status": "needs", "message": n["needs"]}
    return {"status": "absent"}


class GeriCases(unittest.TestCase):
    def test_every_case_in_the_evaluator(self):
        bad = []
        for c in CASES:
            got = geri.evaluate(BY_ID[c["rule_id"]], c["input"])
            want = c["expected"]
            if any(got.get(k) != want[k] for k in ("status", "recommendation", "needs") if k in want):
                bad.append((c["rule_id"], c["case"], got, want))
        self.assertEqual(bad[:5], [])
        self.assertEqual(len(CASES), 2209)

    def test_every_case_through_the_layer(self):
        bad = []
        for c in CASES:
            got = layer_result(L.check(*as_request(c["input"])), c["rule_id"])
            want = c["expected"]
            if want["status"] in ("not_met", "not_applicable"):
                ok = got["status"] == "absent"
            elif want["status"] == "fires":
                ok = got == {"status": "fires", "recommendation": want["recommendation"]}
            else:
                ok = got == {"status": "needs", "message": ["needs " + x for x in want["needs"]]}
            if not ok:
                bad.append((c["rule_id"], c["case"], got, want))
        self.assertEqual(bad[:5], [])

    def test_start_is_never_a_warning(self):
        out = check(["ramipril"], age_years=80, sbp=1, vitals={"systolic_bp": 170, "diastolic_bp": 95},
                    diagnoses=["heart_failure", "atrial_fibrillation"], flags={})
        self.assertFalse([w for w in out["geriatric"]["warnings"] if w["criterion_id"].startswith("START")])
        self.assertTrue(all(c["recommendation"] == "consider" for c in out["geriatric"]["consider"]))

    def test_no_age_says_needs_age(self):
        out = check(["chlorpheniramine"])
        self.assertIn("needs age", [x for n in out["geriatric"]["needs"] for x in n["needs"]])
        self.assertEqual(out["geriatric"]["warnings"], [])

    def test_young_patient_gets_nothing_geriatric(self):
        g = check(["chlorpheniramine", "naproxen", "ibuprofen"], age_years=40)["geriatric"]
        self.assertEqual((g["warnings"], g["consider"], g["needs"]), ([], [], []))

    def test_unread_diagnosis_is_unknown_not_absent(self):
        g = check(["ramipril"], age_years=80, diagnoses=["some words nobody maps"])["geriatric"]
        self.assertEqual(g["diagnoses_not_checked"], ["diagnosis not checked: some words nobody maps"])
        self.assertIn("needs diagnoses", [x for n in g["needs"] for x in n["needs"]])

    def test_icd_code_maps_a_concept(self):
        p = L.patient({"diagnoses": [{"code": "I48.0"}]})[0]
        self.assertEqual(p["diagnoses"], ["atrial_fibrillation", "paroxysmal_af"])
        self.assertNotIn("diagnoses_unread", p)

    def test_two_lines_of_one_medicine_sum_the_dose(self):
        ls = [line("aspirin", n, geri={"daily_dose": 200, "dose_unit": "mg"}) for n in (1, 2)]
        self.assertEqual({e["daily_dose"] for e in L._choices(
            {ID["aspirin"]: [(x, "aspirin") for x in ls]}, {})[str(ID["aspirin"])]}, {400})


class Allergy(unittest.TestCase):
    def grades(self, drugs, allergies):
        a = check(drugs, allergies=allergies)["allergy"]
        return {(x["name"], x["allergy"]): x["grade"] for x in a["alerts"]}, a

    def test_same_drug(self):
        g, a = self.grades(["amoxicillin"], [{"text": "Amoxicillin", "reaction": "Anaphylaxis"}])
        self.assertEqual(g, {("amoxicillin", "Amoxicillin"): "contraindicated"})
        self.assertIn("listed_drug", a["alerts"][0]["basis"])

    def test_member_of_listed_class_with_and_without_a_label_statement(self):
        for d in ("amoxicillin", "piperacillin", "cloxacillin"):
            g, a = self.grades([d], ["penicillins"])
            self.assertEqual(list(g), [(d, "penicillins")], d)
            x = a["alerts"][0]
            if x["sentence"] is None:
                self.assertEqual((x["grade"], x["note"]), ("caution", "caution: same class (code basis), check label"), d)

    def test_cross_reactive_by_label_carries_grade_and_sentence(self):
        # the label: anaphylaxis or a serious reaction to beta-lactams contraindicates
        for reaction, grade in (("anaphylaxis", "contraindicated"), ("immediate", "contraindicated"),
                                ("rash", "caution"), (None, "caution")):
            g, a = self.grades(["amoxicillin"], [{"text": "cephalosporin", "reaction": reaction}])
            self.assertEqual(g[("amoxicillin", "cephalosporin")], grade, reaction)
            x = a["alerts"][0]
            self.assertTrue(x["sentence"])
            if grade == "caution":
                self.assertIn("anaphylaxis or an immediate reaction", x["note"])
        self.assertIn("unknown", self.grades(["amoxicillin"], ["cephalosporin"])[1]["alerts"][0]["note"])

    def test_listed_drug_reaches_its_class(self):
        g, _ = self.grades(["ampicillin"], ["amoxicillin"])
        self.assertIn(("ampicillin", "amoxicillin"), g)

    def test_nsaid_and_aspirin(self):
        for text in ("NSAIDs", "aspirin", "non-steroidal anti-inflammatory drugs"):
            g, _ = self.grades(["ibuprofen"], [text])
            self.assertIn(("ibuprofen", text), g, text)

    def test_sulfa(self):
        g, _ = self.grades(["furosemide"], ["sulfa drugs"])
        self.assertEqual(g[("furosemide", "sulfa drugs")], "caution")
        g, a = self.grades(["sulfamethoxazole"], ["Sulpha allergy"])  # held (D-114): said, not guessed
        self.assertEqual(g, {})
        self.assertIn("allergy not checked for this class", a["not_checked"][0])

    def test_held_pair_with_a_quoted_sentence_says_both(self):
        g, a = self.grades(["gliclazide"], ["sulfa"])
        self.assertEqual(g[("gliclazide", "sulfa")], "contraindicated")
        self.assertIn("allergy not checked for this class", a["not_checked"][0])

    def test_no_label_sentence_is_never_contraindicated(self):
        names = sorted({L.names[m] for v in L.members.values() for m in v} )
        for k, v in L.members.items():
            for m in sorted(v):
                for who in (k, L.names[m]):
                    a = L.check([line(L.names[m])], {"allergies": [{"text": who, "reaction": "anaphylaxis"}]},
                                resolver=FakeResolver())["allergy"]
                    for x in a["alerts"]:
                        if x["sentence"] is None:
                            self.assertEqual(x["grade"], "caution", (who, x["name"]))
                            self.assertTrue(x["note"].startswith("caution:"))
        self.assertTrue(names)

    def test_unrelated(self):
        g, a = self.grades(["metformin"], ["penicillin"])
        self.assertEqual((g, a["not_checked"], a["needs"]), ({}, [], []))

    def test_unread_text_is_named(self):
        for text in ("zzqx", "penicillin and zzqx", "antibiotic (penicillin)", "no penicillin"):
            _, a = self.grades(["amoxicillin"], [text])
            self.assertEqual(a["not_checked"], ["allergy not checked: %s" % text])

    def test_missing_and_malformed(self):
        for ctx in ({}, {"allergies": "penicillin"}):
            a = check(["amoxicillin"], **ctx)["allergy"]
            self.assertEqual(a["needs"], ["needs allergies"])
        a = check(["amoxicillin"], allergies=[5, ""])["allergy"]
        self.assertEqual(len(a["not_checked"]), 2)
        a = check(["amoxicillin"], allergies=["NKDA"])["allergy"]
        self.assertEqual((a["status"], a["alerts"], a["not_checked"]), ("checked", [], []))

    def test_negated_statement_never_alerts(self):
        n = [(m, f) for m, fs in L.facts.items() for f in fs if f["negated"]]
        self.assertTrue(n)
        for m, f in n:
            if all(x["negated"] for x in L.facts[m] if x["target"] == f["target"]) and f["target"] in L.class_keys \
                    and not any(m in v for v in L.members.values()):
                a = L.check([line(L.names[m])], {"allergies": [f["target"]]}, resolver=FakeResolver())["allergy"]
                self.assertEqual(a["alerts"], [], L.names[m])

    def test_every_consensus_fact_of_a_class_alerts(self):
        for m, fs in L.facts.items():
            for f in fs:
                if f["negated"] or f["target"] not in L.class_keys:
                    continue
                a = L.check([line(L.names[m])], {"allergies": [{"text": f["target"], "reaction": "anaphylaxis"}]},
                            resolver=FakeResolver())["allergy"]
                self.assertTrue(a["alerts"] or any("for this class" in x for x in a["not_checked"]),
                                (L.names[m], f["target"], a["not_checked"]))
                if f["strength"] == "contraindicated" and a["alerts"]:
                    self.assertEqual(a["alerts"][0]["grade"], "contraindicated")

    def test_class_words(self):
        self.assertEqual(class_key("Beta-lactams"), "betalactam")
        self.assertEqual(class_key("allergic to Cephalosporins"), "cephalosporin")
        self.assertEqual(class_key("penicillin, sulfa"), "")


class Population(unittest.TestCase):
    def first(self, want_pop, statement, qualified=False):
        for m in sorted(L.population):
            for s in L.population[m]:
                if s["population"] == want_pop and s["statement"] == statement and bool(s["qualifier"]) == qualified \
                        and m in L.names:
                    return m, s
        raise AssertionError("no statement")

    def run_for(self, mol, **ctx):
        return L.check([line(L.names[mol])], ctx)["population"]

    def has(self, rows, s):
        return any(x["fact_id"] == s["fact_id"] for x in rows)

    def test_contraindicated_is_an_alert_with_its_sentence(self):
        for pop, ctx in (("pregnancy", {"pregnant": True}), ("lactation", {"lactating": True}),
                         ("paediatric", {"age_years": 1})):
            m, s = self.first(pop, "contraindicated")
            out = self.run_for(m, **ctx)
            self.assertTrue(self.has(out["alerts"], s), pop)
            self.assertIn(s["sentence"], [x["sentence"] for x in out["alerts"]])

    def test_other_statements_are_advice(self):
        for pop, ctx in (("pregnancy", {"pregnant": True}), ("lactation", {"lactating": True}),
                         ("paediatric", {"age_years": 5}), ("geriatric", {"age_years": 80})):
            m, s = self.first(pop, "caution")
            out = self.run_for(m, **ctx)
            self.assertTrue(self.has(out["advice"], s), pop)
            self.assertFalse(self.has(out["alerts"], s))

    def test_missing_input_says_needs(self):
        for pop, need in (("pregnancy", "needs pregnant"), ("lactation", "needs lactating"),
                          ("paediatric", "needs age")):
            m, s = self.first(pop, "contraindicated")
            out = self.run_for(m)
            hit = [n for n in out["needs"] if n["population"] == pop]
            self.assertEqual(hit[0]["needs"], [need])
            self.assertIn(s["sentence"], hit[0]["contraindicated_sentences"])

    def test_not_that_population(self):
        m, s = self.first("pregnancy", "caution")
        for ctx in ({"pregnant": False}, {"sex": "male"}):
            out = self.run_for(m, **ctx)
            self.assertFalse(self.has(out["advice"], s))
            self.assertFalse([n for n in out["needs"] if n["population"] == "pregnancy"])

    def test_trimester(self):
        for m in sorted(L.population):
            for s in L.population[m]:
                if s["population"] == "pregnancy" and s["qualifier"] == "3" and m in L.names:
                    rows = lambda o: o["alerts"] + o["advice"]
                    self.assertTrue(self.has(rows(self.run_for(m, pregnant=True, trimester=3)), s))
                    self.assertFalse(self.has(rows(self.run_for(m, pregnant=True, trimester=1)), s))
                    o = self.run_for(m, pregnant=True)
                    self.assertEqual([x["applicability"] for x in rows(o) if x["fact_id"] == s["fact_id"]],
                                     ["needs_trimester"])
                    return
        self.fail("no third-trimester statement")

    def test_qualifiers(self):
        self.assertEqual(trimesters("2 and 3"), {2, 3})
        self.assertIsNone(trimesters("labor or delivery"))
        for q, age, want in (("12 year and older", 12, True), ("12 year and older", 11.9, False),
                             ("less than 2 year", 2, False), ("below of 12 year", 11, True),
                             ("younger than 4 month", 0.2, True), ("10 to 17 year", 17.5, True),
                             ("10 to 17 year", 9, False), ("1 to less than 12 year", 12, False),
                             ("6 month to 17 year", 0.4, False), (">=75 year", 74, False),
                             ("neonates", 3, None), ("premature infants (weight less than 1,250 g)", 1, None)):
            self.assertIs(age_matches(q, age), want, (q, age))

    def test_layer_absent_is_said(self):
        out = Layers(dict(DATA, population=None)).check([line("aspirin")], {})
        self.assertEqual(out["population"]["status"], "layer_not_present")


class DataPack(unittest.TestCase):
    def test_round_trip_and_refusals(self):
        import tempfile
        from api.serve import NoPin, open_v4
        g, a, p = DATA["geri"], DATA["allergy"], DATA["population"]
        with tempfile.TemporaryDirectory() as d:
            r = v4data.write(g, a, p, d)
            self.assertEqual(r["content_sha256"], DATA["content_sha256"])
            self.assertEqual(v4data.load(r["out"], r["content_sha256"])["geri"], g)
            env = {k: os.environ.pop(k) for k in ("DDI_V4_PACK", "DDI_V4_CONTENT_SHA256") if k in os.environ}
            try:
                self.assertIsNone(open_v4())
                self.assertRaises(ValueError, open_v4, None, r["content_sha256"])
                self.assertRaises(NoPin, open_v4, r["out"])
                self.assertRaises(Exception, open_v4, r["out"], "f" * 64)
                with open(r["out"], "ab") as f:
                    f.write(b"x")
                self.assertRaises(Exception, open_v4, r["out"], r["content_sha256"])
                self.assertRaises(Exception, open_v4, r["out"], None, True)
            finally:
                os.environ.update(env)

    def test_without_the_pack_nothing_is_said_to_be_checked(self):
        from api import core
        from tests.test_api_fake import FIXTURE, FakeEngine, FakeResolver as Fake
        s = core.Service(Fake(), FakeEngine(), FIXTURE)
        st, o, _ = s.check(json.dumps({"items": [{"text": "aspirin"}], "options": {"v4": True}}).encode())
        self.assertEqual(st, 200)
        self.assertEqual({o["v4"][k]["status"] for k in ("geriatric", "allergy", "population")}, {"layer_not_present"})
        self.assertIn("not loaded", o["v4"]["notes"][0])


class Request(unittest.TestCase):
    """Through the service, on a real table."""
    @classmethod
    def setUpClass(cls):
        from tests.test_api_support import real_table
        t = real_table()[0]
        if not t:
            raise unittest.SkipTest("no table")
        from api.lib import open_checker
        cls.checker = open_checker(t, no_pin=True)
        cls.svc = cls.checker.service

    @classmethod
    def tearDownClass(cls):
        cls.checker.close()

    def post(self, body):
        return self.svc.check(json.dumps(body).encode())

    def test_all_layers(self):
        st, o, info = self.post({"items": [{"text": "Tab Amoxicillin 500", "line_id": "a"},
                                           {"text": "chlorpheniramine", "line_id": "b"}],
                                 "context": {"age_years": 80, "allergies": ["penicillin", "qqqzzz"]},
                                 "options": {"v4": True}})
        self.assertEqual(st, 200)
        self.assertEqual(len(o["v4"]["as_of"]), 10)
        v = o["v4"]
        self.assertEqual([x["line_id"] for x in v["allergy"]["alerts"]], ["a"])
        self.assertEqual(v["allergy"]["not_checked"], ["allergy not checked: qqqzzz"])
        self.assertIn("b", [i for w in v["geriatric"]["warnings"] for i in w["line_ids"]])
        self.assertNotIn("qqqzzz", json.dumps(info))

    def test_only_when_asked(self):
        plain = {"items": [{"text": "chlorpheniramine"}], "context": {"age_years": 80, "pregnant": True}}
        o = self.post(plain)[1]
        self.assertNotIn("v4", o)
        self.assertIn("not checked", " ".join(o["dose_advice_context"]["notes"]))
        extra = dict(plain, context=dict(plain["context"], allergies=["penicillin"], trimester=1, flags={}))
        for opts in ({}, {"options": {"v4": False}}):
            e = self.post(dict(extra, **opts))[1]
            self.assertNotIn("v4", e)
            self.assertIn("3 context field(s) are not known", " ".join(e["dose_advice_context"]["notes"]))
        self.assertEqual(self.post({"items": [{"text": "aspirin", "prn": True}]})[0], 400)
        o = self.post(dict(plain, options={"v4": True}))[1]
        self.assertIn("needs allergies", o["v4"]["allergy"]["needs"])
        self.assertNotIn("not checked by", " ".join(o["dose_advice_context"]["notes"]))
        self.assertEqual(self.post(dict(plain, options={"v4": 1}))[0], 400)

    def test_no_internal_string_in_the_layers(self):
        from tests.test_no_internal_strings import INTERNAL, faults
        names = [self.svc.layers.names[int(r["drugs"][0]["mol_id"])] for r in self.svc.layers.rules if r["drugs"]]
        names = sorted(set(names))
        quoted = ("trimester_or_age", "caveat", "verbatim_text", "recommendation_verbatim", "sentence", "translation", "contraindicated_sentences",
                  "no_cross_sensitivity_statements", "notes")
        bad = []
        # the published names of the criteria hold a slash
        titles = {r["source"] for r in self.svc.layers.rules}

        def walk(o, key):
            if isinstance(o, dict):
                for k, v in o.items():
                    walk(v, k)
            elif isinstance(o, list):
                for v in o:
                    walk(v, key)
            elif isinstance(o, str) and key != "url" and not (key == "source" and o in titles):
                if key in quoted:
                    bad.extend((key, o[:80]) for what, rx in INTERNAL if what != "path" and rx.search(o))
                elif faults(key, o):
                    bad.append((key, o[:80]))

        for i in range(0, len(names), 12):
            for ctx in ({"age_years": 80, "allergies": ["penicillin", "aspirin", "sulfa"], "pregnant": True,
                         "lactating": True}, {"age_years": 3, "allergies": []}, {}):
                st, o, _ = self.post({"items": [{"text": n} for n in names[i:i + 12]], "context": ctx,
                                      "options": {"v4": True}})
                self.assertEqual(st, 200)
                walk(o["v4"], "v4")
        self.assertEqual(bad[:10], [])

    def test_item_facts(self):
        st, o, _ = self.post({"items": [{"text": "furosemide", "prn": False}, {"text": "torsemide", "status": "prn"}],
                              "context": {"age_years": 70}, "options": {"v4": True}})
        self.assertEqual(st, 200)
        self.assertNotIn("DUP-LOOP", [w["rule_id"] for w in o["v4"]["geriatric"]["warnings"]])
        for bad in ({"prn": "yes"}, {"release": "slow"}, {"daily_dose": -1}, {"dose_unit": "g"}):
            self.assertEqual(self.post({"items": [dict({"text": "aspirin"}, **bad)], "options": {"v4": True}})[0],
                             400, bad)

    def test_population_nothing_silent_and_conditions(self):
        body = lambda drug, **ctx: {"items": [{"text": drug}], "context": ctx, "options": {"v4": True}}
        for drug in ("thalidomide", "mycophenolate", "leflunomide", "enalapril", "lithium"):
            p = self.post(body(drug, pregnant=True, trimester=1, sex="female"))[1]["v4"]["population"]
            self.assertTrue(p["alerts"] or p["advice"] or p["needs"] or p["not_held"], drug)
        p = self.post(body("warfarin", pregnant=True, sex="female"))[1]["v4"]["population"]
        c = [x for x in p["alerts"] if x["statement"] == "check_sentence"]
        self.assertTrue(c and "heart valve" in c[0]["condition"])
        self.assertEqual(self.post(body("warfarin", as_of="2026-01-02"))[1]["v4"]["as_of"], "2026-01-02")

    def test_an_unread_line_is_named_by_allergy_and_population(self):
        o = self.post({"items": [{"text": "amoxicillin"}, {"text": "zzqx dust"}],
                       "context": {"allergies": ["penicillin"], "age_years": 30}, "options": {"v4": True}})[1]
        for section in (o["v4"]["allergy"], o["v4"]["population"]):
            self.assertIn("not checked: zzqx dust", section["not_checked"])
            self.assertEqual(section["status"], "partly_checked")
        o = self.post({"items": [{"text": "zzqx dust"}], "context": {"allergies": []}, "options": {"v4": True}})[1]
        self.assertEqual(o["v4"]["population"]["status"], "not_checked")

    def test_population_statements_are_english_only(self):
        self.assertEqual([s for ss in L.population.values() for s in ss if s["translation"]], [])
        p = self.post({"items": [{"text": "dydrogesterone"}], "context": {"pregnant": True, "sex": "female"},
                       "options": {"v4": True}})[1]["v4"]["population"]
        self.assertEqual(p["alerts"], [])
        self.assertIn("no statement held: dydrogesterone", [x["note"] for x in p["not_held"]])

    def test_version_names_the_pack(self):
        v = self.svc.version()
        v = v[1] if isinstance(v, tuple) else v
        self.assertEqual(len(v["v4_data"]["content_sha256"]), 64)


if __name__ == "__main__":
    unittest.main()
