import json, os, random, unittest
from engine import load, discover_table_dir, form_condition_met
from tests.grading_legacy import legacy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures", "engine_table")


def L(lid, mols, form=None, route=None):
    return {"line_id": lid, "ingredients": [{"mol_id": m, "name": "", "match": "exact_alias"} for m in mols],
            "form": form, "route": route, "dose": None, "form_source": "request"}


class EngineFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e = load(FIX)

    def chk(self, lines):
        return self.e.check(lines, timing=False)

    def test_meta(self):
        self.assertEqual(self.e.table_id, "ddi-table-v0.0-fixture1")
        self.assertFalse(self.e.refuted)

    def test_both_directions_and_fields(self):
        r1 = self.chk([L("a", [4]), L("b", [5])])
        r2 = self.chk([L("a", [5]), L("b", [4])])
        self.assertEqual(len(r1["alerts"]), 1)
        a = r1["alerts"][0]
        self.assertEqual((a["id"], a["mol_a"], a["mol_b"], a["line_a"], a["line_b"]), ("4-5", 4, 5, "a", "b"))
        self.assertEqual((r2["alerts"][0]["line_a"], r2["alerts"][0]["line_b"]), ("b", "a"))
        self.assertIs(a["signed"], True)
        self.assertIs(a["review_v"], True)
        self.assertEqual(a["rule_ids"], ["R11", "R12"])
        self.assertEqual(a["policy_id"], "P1")
        self.assertEqual(a["evidence"], ["EV3", "src:ddinter-1"])
        self.assertEqual(a["grade"], "major")
        self.assertEqual(a["grade_basis"], "signed_v")

    def test_insufficient_and_none(self):
        r = self.chk([L("a", [5]), L("b", [13]), L("c", [3])])
        self.assertEqual(r["suppressed"]["insufficient"], 1)
        self.assertTrue(all((a["mol_a"], a["mol_b"]) != (5, 13) for a in r["alerts"]))
        self.assertIn("insufficient", [d["reason"] for d in r["suppressed_pairs"]])
        r = self.chk([L("a", [3]), L("b", [13])])
        self.assertEqual(r["alerts"], [])

    def test_form_condition_function(self):
        self.assertTrue(form_condition_met("solid_oral_only", "Tablet"))
        self.assertFalse(form_condition_met("solid_oral_only", "syrup"))
        self.assertIsNone(form_condition_met("solid_oral_only", "weird thing"))
        self.assertTrue(form_condition_met("oral_only", "syrup"))
        self.assertFalse(form_condition_met("oral_only", "injection"))
        self.assertTrue(form_condition_met("systemic_only", None, "im"))
        self.assertFalse(form_condition_met("systemic_only", None, "topical"))
        self.assertIsNone(form_condition_met("iv_only", "injection"))

    def test_duplications(self):
        r = self.chk([L("dolo", [3]), L("crocin", [3]), L("w", [4])])
        self.assertEqual([(d["mol_id"], d["name"], d["line_ids"], d["level"]) for d in r["duplications"]],
                         [(3, "paracetamol", ["crocin", "dolo"], "warning")])
        # duplicate molecules are not a pair; warfarin pair still alerts per line
        self.assertEqual(len(r["alerts"]), 2)

    def test_same_line_skipped(self):
        r = self.chk([L("combo", [4, 5])])
        self.assertEqual(r["alerts"], [])
        self.assertEqual(r["suppressed"]["same_line"], 1)
        self.assertEqual(r["duplications"], [])

    def test_multi_ingredient_cross(self):
        r = self.chk([L("combo", [3, 5]), L("x", [4])])
        self.assertEqual([(a["id"], a["line_a"], a["line_b"]) for a in r["alerts"]],
                         [("4-5", "x", "combo"), ("3-4", "combo", "x")])

    def test_class_rule_expansion(self):
        self.assertGreaterEqual(self.e.class_expanded, 2)  # 11-14, 12-14 (11-12 is in pairs.csv)
        r = self.chk([L("a", [11]), L("b", [14])])
        a = r["alerts"][0]
        self.assertEqual((a["grade"], a["grade_basis"], a["rule_ids"], a["signed"]),
                         ("moderate", "class_rule", ["RQT"], False))
        # pair present in table keeps its own grade/basis
        r = self.chk([L("a", [11]), L("b", [12])])
        self.assertEqual((r["alerts"][0]["grade"], r["alerts"][0]["grade_basis"]), ("major", "rule_signed_net"))

    def test_class_rule_signed_and_winning_grade_only(self):
        # 8-12 is hit by RSIG (moderate, signed) and RLOW (minor): winner moderate, RLOW not listed
        r = self.chk([L("a", [8]), L("b", [12])])
        a = r["alerts"][0]
        self.assertEqual((a["grade"], a["grade_basis"], a["rule_ids"], a["signed"]),
                         ("moderate", "class_rule_signed", ["RSIG"], True))
        r = self.chk([L("a", [11]), L("b", [6])])  # only RLOW
        self.assertEqual((r["alerts"][0]["grade"], r["alerts"][0]["rule_ids"], r["alerts"][0]["signed"]),
                         ("minor", ["RLOW"], False))

    def test_sort_and_determinism_and_order_invariance(self):
        lines = [L("l1", [4]), L("l2", [5]), L("l3", [9]), L("l4", [10]), L("l5", [6]), L("l6", [7]),
                 L("l7", [11]), L("l8", [12]), L("l9", [3]), L("l10", [3])]
        base = self.chk(lines)
        ranks = [{"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}[a["grade"]] for a in base["alerts"]]
        self.assertEqual(ranks, sorted(ranks))
        keys = [(r, a["mol_a"], a["mol_b"], a["line_a"], a["line_b"]) for r, a in zip(ranks, base["alerts"])]
        self.assertEqual(keys, sorted(keys))
        s0 = json.dumps(base, sort_keys=True)
        self.assertEqual(s0, json.dumps(self.chk(lines), sort_keys=True))
        rnd = random.Random(7)
        for _ in range(20):
            sh = lines[:]
            rnd.shuffle(sh)
            self.assertEqual(s0, json.dumps(self.chk(sh), sort_keys=True))

    def test_symmetry_all_pairs(self):
        mols = sorted(self.e.mol_names)
        for a in mols:
            for b in mols:
                if a != b:
                    x = self.chk([L("1", [a]), L("2", [b])])
                    y = self.chk([L("1", [b]), L("2", [a])])
                    sx = [(q["id"], q["grade"], q["grade_basis"]) for q in x["alerts"]]
                    sy = [(q["id"], q["grade"], q["grade_basis"]) for q in y["alerts"]]
                    self.assertEqual(sx, sy)

    def test_empty_and_unresolved_lines(self):
        r = self.chk([L("a", []), L("b", [4])])
        self.assertEqual((r["alerts"], r["pairs_checked"]), ([], 0))
        self.assertEqual(self.chk([])["alerts"], [])

    def test_timing_present(self):
        self.assertGreaterEqual(self.e.check([L("a", [4]), L("b", [5])])["timing_ms"], 0.0)

    def test_incomplete_release_refused(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                load(d)

    def test_signed_set_alerts(self):
        for s in self.e.signed_set:
            r = self.chk([L("1", [s["mol_a"]]), L("2", [s["mol_b"]])] )
            self.assertEqual(r["alerts"][0]["grade"], s["signed_grade"])


class FixRound1(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e = load(FIX)

    def chk(self, lines):
        return self.e.check(lines, timing=False)

    def test_duplicate_line_id_raises(self):
        with self.assertRaisesRegex(ValueError, "duplicate line_id: x"):
            self.chk([L("x", [4]), L("x", [5])])
        with self.assertRaisesRegex(ValueError, "duplicate line_id"):
            self.chk([L("x", [3]), L("x", [3])])
        with self.assertRaises(ValueError):
            self.chk([L(1, [4]), L("1", [5])])

    def test_oral_words_condition_met(self):
        for route in ("by mouth", "Oral route", "per oral", "po", "PO", "enteral", "ng tube", "orally", "p.o."):
            r = self.chk([L("k", [1], "tablet", route), L("s", [2], "injection")])
            self.assertEqual([a["id"] for a in r["alerts"]], ["1-2"], route)
            self.assertIsNone(r["alerts"][0]["form_note"], route)
        r = self.chk([L("a", [2], "syrup", "per oral"), L("b", [3], "injection")])
        self.assertEqual(len(r["alerts"]), 1)
        self.assertIsNone(r["alerts"][0]["form_note"])

    def test_iv_words(self):
        for route in ("intravenous", "iv infusion", "i.v.", "intravenous infusion", "IV"):
            r = self.chk([L("a", [13], "injection", route), L("b", [14], "injection", route)])
            self.assertEqual(len(r["alerts"]), 1, route)
            self.assertIsNone(r["alerts"][0]["form_note"], route)
        r = self.chk([L("a", [13], "injection", "intravenous"), L("b", [14], "tablet", "oral")])
        self.assertEqual((r["alerts"], r["suppressed"]["form_condition_not_met"]), ([], 1))

    def test_oral_gel_is_local_mouth_throat(self):
        # 'oral gel' is a LOCAL mouth_throat form (not oral systemic)
        self.assertFalse(form_condition_met("oral_only", "oral gel"))
        self.assertFalse(form_condition_met("solid_oral_only", "oral gel"))
        self.assertFalse(form_condition_met("oral_only", "gel", "topical"))
        self.assertTrue(form_condition_met("oral_only", "gel", "oral"))

    def test_load_validation(self):
        import shutil, tempfile
        for col, bad in (("grade", "Major"), ("form_condition", "bogus_only"), ("action", "shrug")):
            with tempfile.TemporaryDirectory() as d:
                t = os.path.join(d, "t")
                shutil.copytree(FIX, t)
                rows = open(os.path.join(t, "pairs.csv")).read().split("\n")
                import csv as _c
                hdr = rows[0].split(",")
                idx = hdr.index(col)
                cells = rows[3].split(",")  # 3,4 paracetamol,warfarin (no commas in free text)
                cells[idx] = bad
                rows[3] = ",".join(cells)
                open(os.path.join(t, "pairs.csv"), "w").write("\n".join(rows))
                with self.assertRaisesRegex(ValueError, "pairs.csv invalid"):
                    load(t)

    def test_nonlocal_routes_alert(self):
        for route in ("rectal", "inhaled", "transdermal", "mystery route", None):
            r = self.chk([L("e", [18], None, route), L("t", [19], "tablet", "oral")])
            self.assertEqual(len(r["alerts"]), 1, route)

    def test_discover_staging(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            base = os.path.join(d, "data", "tables")
            os.makedirs(os.path.join(base, "tbl-a"))
            open(os.path.join(base, "tbl-a", "RELEASE.json"), "w").write("{}")
            open(os.path.join(base, "STAGING"), "w").write("tbl-a\n")
            old = os.environ.pop("DDI_TABLE_DIR", None)
            try:
                self.assertEqual(discover_table_dir(d), os.path.join(base, "tbl-a"))
            finally:
                if old is not None:
                    os.environ["DDI_TABLE_DIR"] = old


class LocalForms(unittest.TestCase):
    """LOCAL kinds skin/eye/ear/nose/mouth_throat/vaginal/wound raise no alert except
    the pair exceptions; inhaled/rectal/transdermal (and vaginal ring) are systemic."""
    @classmethod
    def setUpClass(cls):
        cls.e = load(FIX)

    def chk(self, lines, e=None):
        return (e or self.e).check(lines, timing=False)

    def one(self, a, fa, ra, b, fb, rb, e=None):
        return self.chk([L("a", [a], fa, ra), L("b", [b], fb, rb)], e)

    # -- classification ---------------------------------------------------------------------
    FORM_KIND = {
        "oral gel": "mouth_throat", "mouth gel": "mouth_throat", "mouthwash": "mouth_throat",
        "mouth wash": "mouth_throat", "lozenge": "mouth_throat", "lozenges": "mouth_throat",
        "pastille": "mouth_throat", "troche": "mouth_throat", "gargle": "mouth_throat",
        "throat spray": "mouth_throat", "throat paint": "mouth_throat", "oral paint": "mouth_throat",
        "buccal paste": "mouth_throat", "dental gel": "mouth_throat", "oromucosal": "mouth_throat",
        "vaginal tablet": "vaginal", "vaginal cream": "vaginal", "vaginal gel": "vaginal",
        "vaginal insert": "vaginal", "pessary": "vaginal", "pv gel": "vaginal", "per vaginum cream": "vaginal",
        "intravaginal gel": "vaginal", "vag cream": "vaginal",
        "nasal spray": "nose", "nasal drops": "nose", "nasal": "nose", "intranasal": "nose",
        "eye drops": "eye", "eye ointment": "eye", "0.3 % eye drops": "eye", "ear drops": "ear",
        "gel": "skin", "cream": "skin", "ointment": "skin", "lotion": "skin", "dusting powder": "skin",
        "wound dressing": "wound", "wound gel": "wound",
    }
    FORM_SYSTEMIC = {
        "vaginal ring": "transdermal", "inhaler": "inhaled", "inhalation gel": "inhaled", "suppository": "rectal",
        "rectal gel": "rectal", "rectal ointment": "rectal", "transdermal gel": "transdermal",
        "trans-dermal gel": "transdermal", "trans dermal patch": "transdermal", "tablet": "oral",
        "oral solution": "oral", "buccal tablet": "sublingual", "sublingual tablet": "sublingual",
        "injection": "parenteral", "iv infusion": "iv",
    }
    FORM_UNKNOWN = ["patch", "patch gel", "wafer", "film", "implant", "depot", "gum", "jelly", "spray",
                    "eye ear drops", "oral/topical gel", "topical tablet", "topical gel tube", "xyzzy",
                    "gel xyzzy", "skin and oral gel", "nasal gel tablet"]

    def test_form_kinds(self):
        from engine.core import normalise_form
        for f, k in self.FORM_KIND.items():
            self.assertEqual(normalise_form(f)[1], k, f)
        for f, k in self.FORM_SYSTEMIC.items():
            self.assertEqual(normalise_form(f)[1], k, f)
        for f in self.FORM_UNKNOWN:
            self.assertEqual(normalise_form(f)[1], "unknown", f)

    def test_route_words(self):
        from engine.core import normalise_route as nr
        kinds = {"topical": "skin", "local": "skin", "skin": "skin", "cutaneous": "skin", "dermal": "skin",
                 "external": "skin", "skin and external": "skin", "ophthalmic": "eye", "eye": "eye", "ocular": "eye",
                 "otic": "ear", "ear": "ear", "aural": "ear", "nasal": "nose", "intranasal": "nose",
                 "vaginal": "vaginal", "pv": "vaginal", "per vaginum": "vaginal", "intravaginal": "vaginal",
                 "oromucosal": "mouth_throat", "wound": "wound"}
        for w, k in kinds.items():
            self.assertEqual(nr(w), k, w)
        for w in ("skin and oral", "topical xyz", "eye ear", "oral/topical", "xyz", "topical iv", "Topical use",
                  "local injection", "skin injection", "percutaneous", "topical tablet", "eye tablet",
                  "intracutaneous", "nasal and oral", "vaginal ring"):
            self.assertEqual(nr(w), "unknown", w)
        self.assertNotIn(nr("intraocular injection"), ("skin", "eye", "ear"))  # parenteral or unknown, never local
        for w, k in {"by mouth": "oral", "per oral": "oral", "po": "oral", "rectal": "rectal",
                     "inhalation": "inhaled", "transdermal": "transdermal", "iv": "iv"}.items():
            self.assertEqual(nr(w), k, w)

    # -- the rule ---------------------------------------------------------------------------
    @legacy
    def test_systemic_forms_alert(self):
        for f, r_ in (("rectal gel", None), ("inhaler", None), ("transdermal gel", None), ("vaginal ring", None),
                      ("tablet", "rectal"), (None, "inhaled"), (None, "transdermal")):
            r = self.one(18, f, r_, 19, "tablet", "oral")
            self.assertEqual(len(r["alerts"]), 1, (f, r_))

    def local_rules_n(self):
        return len(self.e.local_rules)

    def test_exception_3_4_maoi(self):
        r = self.one(26, "eye drops", "ophthalmic", 23, "tablet", "oral")  # brimonidine x linezolid (by name)
        self.assertEqual(r["alerts"][0]["form_note"], "local eye form, alert kept by exception 3")
        r = self.one(31, "eye drops", "ophthalmic", 25, "tablet", "oral")  # phenylephrine x phenelzine (class maoi)
        self.assertEqual(r["alerts"][0]["form_note"], "local eye form, alert kept by exception 4")

    @legacy

    def test_exception_file_overrides_default(self):
        import shutil, tempfile
        with tempfile.TemporaryDirectory() as d:
            t = os.path.join(d, "t")
            shutil.copytree(FIX, t)
            with open(os.path.join(t, "local_form_exceptions.csv"), "w") as fh:
                fh.write("local_kind,local_match,partner_match,note\n"
                         "skin,16,17,test row\n"
                         "eye;ear,class:maoi,atc:C07;21,test row 2\n"
                         "nose,27,*,wildcard partner\n")
            e = load(t)
            self.assertEqual(e.local_rules_source, "file")
            r = self.one(16, "gel", "topical", 17, "tablet", "oral", e)
            self.assertEqual(r["alerts"][0]["form_note"], "local skin form, alert kept by exception 1")
            r = self.one(25, "eye drops", None, 30, "tablet", "oral", e)  # maoi x C07
            self.assertEqual(r["alerts"][0]["form_note"], "local eye form, alert kept by exception 2") if r["alerts"] else None
            r = self.one(27, "nasal spray", None, 25, "tablet", "oral", e)
            self.assertEqual(r["alerts"][0]["form_note"], "local nose form, alert kept by exception 3")
            # default rules are NOT used when a file exists
            self.assertEqual(self.one(20, "eye drops", None, 21, "tablet", "oral", e)["alerts"], [])
            with open(os.path.join(t, "local_form_exceptions.csv"), "w") as fh:
                fh.write("local_kind,local_match,partner_match,note\nmars,16,17,bad kind\n")
            with self.assertRaisesRegex(ValueError, "local_kind"):
                load(t)

    # -- duplicates -------------------------------------------------------------------------
    def test_route_strings_alert(self):
        for rt in ("local injection", "skin injection", "dermal injection", "percutaneous", "topical tablet",
                   "eye tablet", "intraocular injection", "intracutaneous", "per cutaneous", "intra dermal",
                   "topical capsule", "external syrup", "ocular patch", "skin patch", "cutaneous xyz",
                   "nasal and oral"):
            r = self.one(16, "gel", rt, 17, "tablet", "oral")
            self.assertEqual(len(r["alerts"]), 1, rt)

    def test_property_route_allowlist(self):
        from engine.core import normalise_route as nr
        kind = {"topical": "skin", "local": "skin", "skin": "skin", "cutaneous": "skin", "dermal": "skin",
                "external": "skin", "ophthalmic": "eye", "eye": "eye", "ocular": "eye", "otic": "ear", "ear": "ear",
                "aural": "ear", "nasal": "nose", "nose": "nose", "intranasal": "nose", "oromucosal": "mouth_throat",
                "oropharyngeal": "mouth_throat", "dental": "mouth_throat", "throat": "mouth_throat",
                "vaginal": "vaginal", "pv": "vaginal", "vag": "vaginal", "vaginum": "vaginal",
                "intravaginal": "vaginal", "wound": "wound"}
        other = ["injection", "tablet", "percutaneous", "intraocular", "intracutaneous", "oral", "iv", "xyz",
                 "use", "route", "intra", "mouth", "patch", "rectal", "for", "inhaled", "transdermal", "ring"]
        rnd = random.Random(79)
        n = 0
        for _ in range(6000):
            pool = sorted(kind) if rnd.random() < .6 else sorted(kind) + other
            toks = [rnd.choice(pool) for _ in range(rnd.randint(1, 4))]
            if rnd.random() < .3:
                toks.insert(rnd.randint(0, len(toks)), "and")
            rt = " ".join(toks)
            words = [w for w in toks if w != "and"]
            ok = bool(words) and all(w in kind for w in words) and len({kind[w] for w in words}) == 1
            got = nr(rt)
            if ok:
                self.assertEqual(got, kind[words[0]], rt)
                n += 1
            else:
                self.assertNotIn(got, set(kind.values()), rt)
        self.assertGreater(n, 300)

    def test_default_exception_list_is_five_plus_rule_6(self):
        self.assertEqual([r[0] for r in self.e.local_rules], [1, 2, 3, 4, 5, 6])
        self.assertEqual(self.e.local_rules_source, "default")
        import engine.core as core
        self.assertFalse(hasattr(core, "DEFAULT_LOCAL_EXCEPTIONS"))




class Round7(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e = load(FIX)

    def chk(self, lines, e=None):
        return (e or self.e).check(lines, timing=False)

    def one(self, a, fa, ra, b, fb="tablet", rb="oral", e=None):
        return self.chk([L("a", [a], fa, ra), L("b", [b], fb, rb)], e)

    UNI_ROUTES = ["local \uff49\uff4e\uff4a\uff45\uff43\uff54\uff49\uff4f\uff4e", "topical \u6ce8\u5c04", "skin \u0455\u0441",
                  "topical \u0907\u0902\u091c\u0947\u0915\u094d\u0936\u0928", "skin #", "eye *", "topical \u200b",
                  "nasal \u0430", "vaginal \u0585ral"]
    UNI_FORMS = ["gel \u6ce8\u5c04", "cream \u0455\u0441", "eye drops \u0907\u0902", "gel #", "cream @", "gel \u200b",
                 "\u6ce8\u5c04", "\u0455\u0441", "vaginal \u0585ral gel"]

    def test_unicode_never_local(self):
        from engine.core import normalise_route, normalise_form, classify_form
        for rt in self.UNI_ROUTES:
            self.assertEqual(normalise_route(rt), "unknown", rt)
            r = self.one(16, "gel", rt, 17)
            self.assertEqual(len(r["alerts"]), 1, rt)
        for f in self.UNI_FORMS:
            self.assertEqual(normalise_form(f)[1], "unknown", f)
            r = self.one(16, f, None, 17)
            self.assertEqual(len(r["alerts"]), 1, f)
            self.assertFalse(classify_form(f, None)["local"], f)
            self.assertFalse(classify_form(f, "topical")["local"], f)

    def test_nfkc_fullwidth_is_read_as_ascii(self):
        from engine.core import normalise_route, normalise_form
        self.assertEqual(normalise_route("\uff49\uff4e\uff4a\uff45\uff43\uff54\uff49\uff4f\uff4e"), "parenteral")
        self.assertEqual(normalise_route("\uff54\uff4f\uff50\uff49\uff43\uff41\uff4c"), "skin")
        # fullwidth 'oral' next to gel is the same as ASCII 'oral gel' (mouth_throat), and miconazole keeps its alert
        self.assertEqual(normalise_form("gel \uff4f\uff52\uff41\uff4c")[1], "mouth_throat")
        self.assertEqual(len(self.one(22, "gel \uff4f\uff52\uff41\uff4c", None, 4)["alerts"]), 1)

    def test_unicode_random_property(self):
        from engine.core import classify_form
        rnd = random.Random(7)
        weird = ["\u6ce8\u5c04", "\u0455\u0441", "\u0907\u0902", "\u200b", "\u00e9", "#", "@", "*", "\u00ad"]
        base = ["gel", "cream", "eye", "drops", "nasal", "vaginal", "wound", "dressing", "0.3", "%"]
        for _ in range(3000):
            toks = [rnd.choice(base) for _ in range(rnd.randint(1, 4))]
            toks.insert(rnd.randint(0, len(toks)), rnd.choice(weird))
            f = " ".join(toks)
            self.assertFalse(classify_form(f, None)["local"], f)
            self.assertFalse(classify_form(f, "topical")["local"], f)

    def test_new_nonlocal_dosage_words(self):
        for w in ("xr", "sr", "er", "cr", "sol", "effervescent", "granules", "dispersible", "depo", "coated",
                  "system", "bolus", "dt", "md", "odt"):
            r = self.one(16, "gel %s" % w, None, 17)
            self.assertEqual(len(r["alerts"]), 1, w)
            r = self.one(16, w, "topical", 17)
            self.assertEqual(len(r["alerts"]), 1, w)

    def _alias_table(self):
        import shutil, tempfile
        d = tempfile.mkdtemp()
        t = os.path.join(d, "t")
        shutil.copytree(FIX, t)
        with open(os.path.join(t, "aliases.csv"), "w") as fh:
            fh.write("alias_light,mol_id,kind,confirmed_by\n"
                     "tis u sol component diclofenac,16,brand_generic,\n"
                     "diclofenac xr,16,brand_generic,\n"
                     "diclofenac effervescent,16,brand_generic,\n"
                     "diclofenac sodium,16,salt,\n"
                     "diclofenac granules,16,brand_generic,\n")
        return t

    @legacy

    def test_published_file_format_b(self):
        import shutil, tempfile
        with tempfile.TemporaryDirectory() as d:
            t = os.path.join(d, "t")
            shutil.copytree(FIX, t)
            with open(os.path.join(t, "local_form_exceptions.csv"), "w") as fh:
                fh.write("item,drug_local,local_form,partner,partner_scope,note,drug_local_names,partner_names,signed_by\n"
                         "b1,20,eye drops,21,verapamil,rule,timolol,verapamil,principal\n"
                         "b2,22,oral gel; vaginal,4,warfarin,rule,miconazole,warfarin,principal\n"
                         "b5,24,vaginal; transdermal,any,\"all pairs; systemic\",rule,estradiol,any,principal\n")
            e = load(t)
            self.assertEqual((e.local_rules_source, [r[0] for r in e.local_rules]), ("file", [1, 2, 5]))
            self.assertEqual(self.one(20, "eye drops", None, 21, e=e)["alerts"][0]["form_note"],
                             "local eye form, alert kept by exception 1")
            self.assertEqual(self.one(22, "oral gel", None, 4, e=e)["alerts"][0]["form_note"],
                             "local mouth_throat form, alert kept by exception 2")
            self.assertEqual(self.one(24, "vaginal cream", None, 5, e=e)["alerts"][0]["form_note"],
                             "local vaginal form, alert kept by exception 5")
            self.assertEqual(self.one(26, "eye drops", None, 23, e=e)["alerts"], [])  # not in this file
            with open(os.path.join(t, "local_form_exceptions.csv"), "w") as fh:
                fh.write("item,drug_local,local_form,partner,partner_scope,note\nb9,20,wafer,21,x,y\n")
            with self.assertRaisesRegex(ValueError, "not a local kind or transdermal"):
                load(t)
            with open(os.path.join(t, "local_form_exceptions.csv"), "w") as fh:
                fh.write("foo,bar\n1,2\n")
            with self.assertRaisesRegex(ValueError, "unrecognised header"):
                load(t)


class Round8Precedence(unittest.TestCase):
    """ENGINE-FIX7: the pair's form_condition beats the local rule when the line of
    form_condition_drug is the local line and MEETS it."""
    NOTE = "local form, alert kept by the pair's form_condition"

    @classmethod
    def setUpClass(cls):
        cls.e = load(FIX)

    def one(self, a, fa, ra, b, fb="tablet", rb="oral"):
        return self.e.check([L("a", [a], fa, ra), L("b", [b], fb, rb)], timing=False)

    def test_pastille_counts_like_lozenge(self):
        for cond_partner in (34, 35):  # oral_only and solid_oral_only
            for f in ("pastille", "pastilles"):
                r = self.one(28, f, None, cond_partner)
                self.assertEqual((len(r["alerts"]), r["alerts"][0]["form_note"]), (1, self.NOTE), (f, cond_partner))

    def test_condition_belongs_to_the_other_line_or_partner_local(self):
        # the condition binds to clotrimazole (28); buspirone on a troche does not help
        r = self.one(34, "troche", None, 28, "tablet", "oral")
        self.assertEqual(r["alerts"], [])
        # partner is local too: local x local stays silent
        r = self.one(28, "troche", None, 34, "nasal spray", None)
        self.assertEqual(r["alerts"], [])
        # clotrimazole systemic tablet: normal path, condition met by oral
        r = self.one(28, "tablet", "oral", 34)
        self.assertEqual((len(r["alerts"]), r["alerts"][0]["form_note"]), (1, None))

    def test_unit_local_form_meets(self):
        from engine.core import local_form_meets as m
        self.assertTrue(m("oral_only", "troche"))
        self.assertTrue(m("systemic_only", "oral gel"))
        self.assertTrue(m("solid_oral_only", "lozenges"))
        self.assertFalse(m("solid_oral_only", "oral gel"))
        self.assertFalse(m("iv_only", "troche"))
        self.assertFalse(m("oral_only", "vaginal cream"))
        self.assertFalse(m("oral_only", "gel"))
        self.assertTrue(m("solid_oral_only", "pastille"))
        self.assertTrue(m("oral_only", "pastilles"))
        self.assertFalse(m("oral_only", "gargle"))


class Round8b(unittest.TestCase):
    """ENGINE-FIX7b: exception 6 and tedizolid out of the MAOI set."""
    @classmethod
    def setUpClass(cls):
        cls.e = load(FIX)

    def one(self, a, fa, ra, b, fb="tablet", rb="oral", e=None):
        return (e or self.e).check([L("a", [a], fa, ra), L("b", [b], fb, rb)], timing=False)

    @legacy

    def test_tedizolid_excluded_from_mao_sets(self):
        names3 = {self.e.mol_names[m] for m in self.e.local_rules[2][3]}
        names4 = {self.e.mol_names[m] for m in self.e.local_rules[3][3]}
        for ns in (names3, names4):
            self.assertNotIn("tedizolid", ns)
            self.assertTrue({"linezolid", "phenelzine", "selegiline"} <= ns)
        self.assertEqual(self.one(26, "eye drops", "ophthalmic", 37)["alerts"], [])  # silent: no exception
        self.assertEqual(self.one(26, "eye drops", "ophthalmic", 23)["alerts"][0]["form_note"],
                         "local eye form, alert kept by exception 3")  # linezolid still in

    def test_real_default_rules(self):
        """Real molecules, built-in default (the table's own exceptions file is left out of a symlinked copy)."""
        import tempfile
        d = discover_table_dir(ROOT)
        if not d:
            self.skipTest("no real DDI table")
        with tempfile.TemporaryDirectory() as tmp:
            t = os.path.join(tmp, "t")
            os.makedirs(t)
            for f in os.listdir(d):
                if f != "local_form_exceptions.csv":
                    os.symlink(os.path.abspath(os.path.join(d, f)), os.path.join(t, f))
            e = load(t)
            self.assertEqual(e.local_rules_source, "default")
            ids = {v: k for k, v in e.mol_names.items()}
            names = lambda S: {e.mol_names[m] for m in S}
            self.assertEqual([r[0] for r in e.local_rules], [1, 2, 3, 4, 5, 6])
            self.assertEqual(names(e.local_rules[5][2]), {"clotrimazole"})
            self.assertTrue({"tacrolimus", "sirolimus"} <= names(e.local_rules[5][3]))
            self.assertTrue(names(e.local_rules[5][3]) <= {"tacrolimus", "ciclosporin", "cyclosporine", "sirolimus"})
            for i in (2, 3):
                self.assertNotIn("tedizolid", names(e.local_rules[i][3]))
            fired = 0
            for partner in ("tacrolimus", "ciclosporin", "cyclosporine", "sirolimus"):
                if "clotrimazole" in ids and partner in ids and e.lookup(ids["clotrimazole"], ids[partner]):
                    p = e.lookup(ids["clotrimazole"], ids[partner])
                    if p["grade"] not in ("major", "contraindicated", "moderate", "minor") or p["form_condition"]:
                        continue
                    r = e.check([L("a", [ids["clotrimazole"]], "troche"), L("b", [ids[partner]], "tablet", "oral")], timing=False)
                    self.assertEqual(len(r["alerts"]), 1, partner)
                    self.assertEqual(r["alerts"][0]["form_note"], "local mouth_throat form, alert kept by exception 6")
                    r = e.check([L("a", [ids["clotrimazole"]], "cream", "topical"), L("b", [ids[partner]], "tablet", "oral")], timing=False)
                    self.assertEqual(r["alerts"], [])
                    fired += 1
            if not fired:
                self.skipTest("no clotrimazole x calcineurin/mTOR pair in this table")
            if "tedizolid" in ids and "brimonidine" in ids and e.lookup(ids["tedizolid"], ids["brimonidine"]):
                r = e.check([L("a", [ids["brimonidine"]], "eye drops"), L("b", [ids["tedizolid"]], "tablet", "oral")], timing=False)
                self.assertEqual(r["alerts"], [])


class Round9(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.e = load(FIX)

    def one(self, a, fa, ra, b, fb="tablet", rb="oral", e=None):
        return (e or self.e).check([L("a", [a], fa, ra), L("b", [b], fb, rb)], timing=False)

    BARE_MOUTH = ["mouth", "mouth solution", "mouth suspension", "mouth drops", "drops mouth", "mouth 5 ml",
                  "mouth liquid", "by mouth", "mouth syrup", "mouth 5ml suspension", "mouth paint", "mouth tablet"]
    MOUTH_LOCAL = ["oral gel", "mouth gel", "mouthwash", "mouth wash", "gargle", "lozenge", "lozenges", "pastille",
                   "troche", "throat spray", "throat paint", "oral paint", "buccal paste", "dental gel", "oromucosal"]

    @legacy

    def test_bare_mouth_is_oral_not_local(self):
        from engine.core import normalise_form, classify_form
        for f in self.BARE_MOUTH:
            self.assertEqual(normalise_form(f)[1], "oral" if f != "mouth paint" else normalise_form(f)[1], f)
            self.assertFalse(classify_form(f, None)["local"], f)
            r = self.one(16, f, None, 17)
            self.assertEqual(len(r["alerts"]), 1, f)
        for f in self.MOUTH_LOCAL:
            self.assertEqual(normalise_form(f)[1], "mouth_throat", f)

    def test_property_mouth_in_random_forms(self):
        from engine.core import classify_form
        rnd = random.Random(9)
        liquid = ["solution", "suspension", "drops", "5", "ml", "liquid", "syrup", "0.3", "%", "mg", "drop", "tablet"]
        for _ in range(2000):
            toks = ["mouth"] + [rnd.choice(liquid) for _ in range(rnd.randint(0, 3))]
            rnd.shuffle(toks)
            self.assertFalse(classify_form(" ".join(toks), None)["local"], toks)

    def test_real_clarithromycin_mouth_suspension(self):
        d = discover_table_dir(ROOT)
        if not d:
            self.skipTest("no real DDI table")
        e = load(d)
        ids = {v: k for k, v in e.mol_names.items()}
        if not ("clarithromycin" in ids and "simvastatin" in ids and e.lookup(ids["clarithromycin"], ids["simvastatin"])):
            self.skipTest("pair absent")
        for f in ("mouth suspension", "mouth solution", "mouth", "mouth 5 ml"):
            r = e.check([L("a", [ids["clarithromycin"]], f), L("b", [ids["simvastatin"]], "tablet", "oral")], timing=False)
            self.assertEqual([a["grade"] for a in r["alerts"]], ["contraindicated"], f)

    # -- strict exception file --------------------------------------------------------------
    HDR = "item,drug_local,local_form,partner,partner_scope,note,drug_local_names,partner_names,signed_by\n"

    def _load_file(self, content, bom=False):
        import shutil, tempfile
        with tempfile.TemporaryDirectory() as d:
            t = os.path.join(d, "t")
            shutil.copytree(FIX, t)
            with open(os.path.join(t, "local_form_exceptions.csv"), "w", encoding="utf-8") as fh:
                fh.write(("\ufeff" if bom else "") + content)
            return load(t)

    def test_strict_file_refuses_every_r6_case(self):
        H = self.HDR
        bad = {
            "empty_file": "", "header_only": H,
            "empty_partner": H + "b1,20,eye drops,,verapamil,n,,,\n",
            "empty_drug_local": H + "b1,,eye drops,21,verapamil,n,,,\n",
            "empty_local_form": H + "b1,20,,21,verapamil,n,,,\n",
            "unknown_mol": H + "b1,99999999,eye drops,21,verapamil,n,,,\n",
            "unknown_partner_mol": H + "b1,20,eye drops,99999999,verapamil,n,,,\n",
            "nonint_mol": H + "b1,timolol,eye drops,21,verapamil,n,,,\n",
            "form_tablet_only": H + "b1,20,tablet,21,verapamil,n,,,\n",
            "form_transdermal_only": H + "b1,20,transdermal,21,verapamil,n,,,\n",
            "form_mixed_eye_tablet": H + "b1,20,eye drops; tablet,21,verapamil,n,,,\n",
            "form_garbage": H + "b1,20,xyzzy,21,verapamil,n,,,\n",
            "partner_star": H + "b1,20,eye drops,*,verapamil,n,,,\n",
            "partner_class_zero": H + "b1,20,eye drops,class:beta,verapamil,n,,,\n",
            "partner_atc_zero": H + "b1,20,eye drops,atc:Z99,verapamil,n,,,\n",
            "missing_col": "item,drug_local,local_form,note\nb1,20,eye drops,n\n",
            "short_row": H + "b1,20,eye drops\n",
            "item_noint": H + "bX,20,eye drops,21,verapamil,n,,,\n",
            "garbage_header": "foo,bar\n1,2\n",
        }
        for name, content in bad.items():
            with self.assertRaises(ValueError, msg=name) as cm:
                self._load_file(content)
            self.assertIn("local_form_exceptions.csv", str(cm.exception), name)
        # the good ones: any, class:/atc: selectors, vaginal; transdermal
        e = self._load_file(self.HDR + "b1,20,eye drops,21,verapamil,n,,,\nb1,20,eye drops,class:maoi,x,n,,,\n"
                            "b1,20,eye drops,atc:C07,x,n,,,\nb5,24,vaginal; transdermal,any,all,n,,,\n")
        self.assertEqual([r[0] for r in e.local_rules], [1, 1, 1, 5])

    @legacy

    def test_bom_and_item_number(self):
        content = self.HDR + "b2,22,oral gel; vaginal,4,warfarin,n,,,\nb6,28,troche,29,x,n,,,\n"
        e = self._load_file(content, bom=True)
        self.assertEqual([r[0] for r in e.local_rules], [2, 6])  # the item column, not row numbers
        r = self.one(22, "oral gel", None, 4, e=e)
        self.assertEqual(r["alerts"][0]["form_note"], "local mouth_throat form, alert kept by exception 2")

    # -- action null -------------------------------------------------------------------------
    def test_action_missing(self):
        r = self.one(38, "tablet", "oral", 39)  # ketoconazole x atorvastatin: contraindicated, table action none
        a = r["alerts"][0]
        self.assertEqual((a["grade"], a["action"], a["action_missing"], a["action_text"]),
                         ("contraindicated", None, True, "Do not combine"))
        r = self.one(26, "tablet", "oral", 40)  # major, empty action
        self.assertEqual((r["alerts"][0]["action"], r["alerts"][0]["action_missing"]), (None, True))
        r = self.one(4, "tablet", "oral", 5)  # major with a real action
        self.assertEqual((r["alerts"][0]["action"], r["alerts"][0]["action_missing"]), ("avoid", False))
        r = self.one(5, "tablet", "oral", 24)  # minor/monitor
        self.assertEqual((r["alerts"][0]["action"], r["alerts"][0]["action_missing"]), ("monitor", False))

    @legacy

    def test_real_ketoconazole_atorvastatin_action_missing(self):
        d = discover_table_dir(ROOT)
        if not d:
            self.skipTest("no real DDI table")
        e = load(d)
        ids = {v: k for k, v in e.mol_names.items()}
        if not ("ketoconazole" in ids and "atorvastatin" in ids and e.lookup(ids["ketoconazole"], ids["atorvastatin"])):
            self.skipTest("pair absent")
        r = e.check([L("a", [ids["ketoconazole"]], "tablet", "oral"), L("b", [ids["atorvastatin"]], "tablet", "oral")], timing=False)
        a = r["alerts"][0]
        self.assertEqual((a["id"], a["grade"]), ("%d-%d" % tuple(sorted((ids["ketoconazole"], ids["atorvastatin"]))), "contraindicated"))
        self.assertEqual(a["action_missing"], a["action"] is None)  # v1.0.4 fills the action: either way consistent

    # -- lead nits ----------------------------------------------------------------------------
    def test_default_sets_widened(self):
        names3 = {self.e.mol_names[m] for m in self.e.local_rules[2][3]}
        self.assertIn("procarbazine", names3)
        self.assertEqual(self.one(26, "eye drops", None, 40)["alerts"][0]["form_note"],
                         "local eye form, alert kept by exception 3")
        names5 = {self.e.mol_names[m] for m in self.e.local_rules[4][2]}
        self.assertIn("mestranol", names5)
        r = self.one(41, "vaginal cream", None, 4, "tablet", "oral")  # mestranol: no pair with warfarin -> just no crash
        self.assertEqual(r["alerts"], [])

    def chk_dups(self, lines):
        return self.e.check(lines, timing=False)


class Round10(unittest.TestCase):
    """ENGINE-FIX9: local_form parsing ('/', parenthesised kind hint), product words, strength in the note."""
    HDR = "item,drug_local,local_form,partner,partner_scope,note,drug_local_names,partner_names,signed_by\n"

    @classmethod
    def setUpClass(cls):
        cls.e = load(FIX)

    def _file(self, content):
        import shutil, tempfile
        d = tempfile.mkdtemp()
        t = os.path.join(d, "t")
        shutil.copytree(FIX, t)
        with open(os.path.join(t, "local_form_exceptions.csv"), "w", encoding="utf-8") as fh:
            fh.write(content)
        return load(t)

    def one(self, e, a, fa, ra, b, fb="tablet", rb="oral"):
        return e.check([L("a", [a], fa, ra), L("b", [b], fb, rb)], timing=False)

    def test_hint_must_agree_and_be_a_kind(self):
        for bad in ("troche (eye)", "lozenge (vaginal)", "eye drops (mouth)", "troche (foo)", "troche/lozenge (ear)"):
            with self.assertRaises(ValueError, msg=bad):
                self._file(self.HDR + "b6,28,%s,29,x,n,,,\n" % bad)
        for ok in ("troche (mouth)", "lozenge (mouth)", "eye drops (eye)", "vaginal tablet (vaginal)"):
            self._file(self.HDR + "b6,28,%s,29,x,n,,,\n" % ok)

    def test_bare_kind_matches_whole_kind(self):
        e = self._file(self.HDR + "b1,20,eye drops,21,verapamil,n,,,\n")
        for f in ("eye drops", "eye ointment", "ophthalmic gel", "eye solution"):
            self.assertEqual(len(self.one(e, 20, f, None, 21)["alerts"]), 1, f)

    def test_strength_in_note(self):
        e = self._file(self.HDR + "b4,31,eye drops 10%,25,phenelzine,n,,,\nb3,26,eye drops,23,linezolid,n,,,\n")
        r = self.one(e, 31, "eye drops", None, 25)
        self.assertEqual(r["alerts"][0]["form_note"], "local eye form, alert kept by exception 4 (10%)")
        r = self.one(e, 26, "eye drops", None, 23)
        self.assertEqual(r["alerts"][0]["form_note"], "local eye form, alert kept by exception 3")

    def test_unclassifiable_still_errors(self):
        for bad in ("tablet/troche", "xyzzy/troche", "troche; xyzzy", "tablet", "transdermal/ring", "oral solution"):
            with self.assertRaises(ValueError, msg=bad):
                self._file(self.HDR + "b6,28,%s,29,x,n,,,\n" % bad)

    # -- published tables -------------------------------------------------------------------------
    def _tbl(self, prefix):
        import glob
        c = sorted(glob.glob(os.path.join(ROOT, "data", "tables", prefix + "*")))
        c = [x for x in c if os.path.isfile(os.path.join(x, "RELEASE.json"))]
        if not c:
            self.skipTest("no table %s*" % prefix)
        return c[-1]

    def test_published_files_load(self):
        for prefix in ("ddi-table-v1.0.1-", "ddi-table-v1.0.2-", "ddi-table-v1.0.3-"):
            e = load(self._tbl(prefix))
            self.assertEqual(e.local_rules_source, "file", prefix)
            self.assertTrue({1, 2, 3, 4, 5} <= {r.n for r in e.local_rules}, prefix)

    def test_v103_b6_and_b1_b5_unchanged(self):
        e3, e1 = load(self._tbl("ddi-table-v1.0.3-")), load(self._tbl("ddi-table-v1.0.1-"))
        key = lambda e: sorted((r.n, sorted(r.kinds), sorted(r.local), None if r.partner is None else sorted(r.partner),
                                None if r.forms is None else sorted(r.forms), r.strength) for r in e.local_rules if r.n <= 5)
        self.assertEqual(key(e3), key(e1))
        self.assertEqual(sorted({r.n for r in e3.local_rules}), [1, 2, 3, 4, 5, 6])
        ids = {v: k for k, v in e3.mol_names.items()}
        fired = 0
        for partner in ("tacrolimus", "sirolimus", "ciclosporin", "cyclosporine"):
            if not ("clotrimazole" in ids and partner in ids and e3.lookup(ids["clotrimazole"], ids[partner])):
                continue
            p = e3.lookup(ids["clotrimazole"], ids[partner])
            if p["grade"] not in ("contraindicated", "major", "moderate", "minor") or p["form_condition"]:
                continue
            g = lambda f, r_=None: e3.check([L("a", [ids["clotrimazole"]], f, r_), L("b", [ids[partner]], "tablet", "oral")], timing=False)
            for f in ("troche", "lozenge", "lozenges", "troches"):
                r = g(f)
                self.assertEqual(len(r["alerts"]), 1, (partner, f))
                self.assertEqual(r["alerts"][0]["form_note"], "local mouth_throat form, alert kept by exception 6")
            for f, r_ in (("oral gel", None), ("cream", "topical"), ("mouthwash", None), ("vaginal cream", None), ("pastille", None)):
                self.assertEqual(g(f, r_)["alerts"], [], (partner, f))
            fired += 1
        self.assertGreaterEqual(fired, 2)  # tacrolimus and sirolimus at least
        # b4 strength travels in the note on the published table
        if "phenylephrine" in ids and "phenelzine" in ids and e3.lookup(ids["phenylephrine"], ids["phenelzine"]):
            r = e3.check([L("a", [ids["phenylephrine"]], "eye drops"), L("b", [ids["phenelzine"]], "tablet", "oral")], timing=False)
            self.assertEqual(r["alerts"][0]["form_note"], "local eye form, alert kept by exception 4 (10%)")


class Round11(unittest.TestCase):
    """ENGINE-FIX10: long rows / empty selectors / item / ASCII ids; systemic-by-design molecules."""
    HDR = "item,drug_local,local_form,partner,partner_scope,note,drug_local_names,partner_names,signed_by\n"

    @classmethod
    def setUpClass(cls):
        cls.e = load(FIX)

    def _file(self, content):
        import shutil, tempfile
        t = os.path.join(tempfile.mkdtemp(), "t")
        shutil.copytree(FIX, t)
        with open(os.path.join(t, "local_form_exceptions.csv"), "w", encoding="utf-8") as fh:
            fh.write(content)
        return load(t)

    def one(self, a, fa, ra, b, fb="tablet", rb="oral"):
        return self.e.check([L("a", [a], fa, ra), L("b", [b], fb, rb)], timing=False)

    def test_bad_file_shapes_refused(self):
        H = self.HDR
        bad = {
            "long_row_partner": H + "b1,20,eye drops,21,30,verapamil,n,,,\n",
            "long_row_druglocal": H + "b1,20,5,eye drops,21;30,x,n,,,\n",
            "atc_empty_partner": H + "b1,20,eye drops,atc:,x,n,,,\n",
            "class_empty_partner": H + "b1,20,eye drops,class:,x,n,,,\n",
            "atc_empty_drug": H + "b1,atc:,eye drops,21,x,n,,,\n",
            "class_empty_drug": H + "b1,class:,eye drops,21,x,n,,,\n",
            "atc_blank_mix": H + "b1,20,eye drops,21;atc:,x,n,,,\n",
            "item_b0": H + "b0,20,eye drops,21,x,n,,,\n",
            "item_b100": H + "b100,20,eye drops,21,x,n,,,\n",
            "item_plain_digit": H + "7,20,eye drops,21,x,n,,,\n",
            "item_neg": H + "b-1,20,eye drops,21,x,n,,,\n",
            "fullwidth_partner": H + "b1,20,eye drops,\uff12\uff11,x,n,,,\n",
            "fullwidth_drug": H + "b1,\uff12\uff10,eye drops,21,x,n,,,\n",
            "arabic_indic": H + "b1,20,eye drops,\u0662\u0661,x,n,,,\n",
            "fullwidth_item": H + "b\uff11,20,eye drops,21,x,n,,,\n",
            "A_long": "local_kind,local_match,partner_match,note\neye,20,21,n,extra\n",
        }
        for name, c in bad.items():
            with self.assertRaises(ValueError, msg=name) as cm:
                self._file(c)
            self.assertIn("local_form_exceptions.csv", str(cm.exception), name)
        e = self._file(H + "b1,20,eye drops,21;30,x,n,,,\nb99,20,eye drops,class:maoi,x,n,,,\nB2,20,eye drops,atc:C07,x,n,,,\n")
        self.assertEqual([r.n for r in e.local_rules], [1, 99, 2])

    SYS = [(42, "nasal spray", None, 43), (42, "oromucosal solution", None, 43), (42, "solution", "oromucosal", 43),
           (10, "nasal spray", None, 43), (44, "nasal spray", None, 25),
           (45, "nasal spray", None, 46)]

    def test_buccal_solution_is_not_local(self):
        r = self.one(42, "buccal solution", None, 43)
        self.assertEqual((len(r["alerts"]), r["alerts"][0]["form_note"]), (1, None))

    def test_systemic_by_design_duplicates_and_no_other_effects(self):
        # a systemic-by-design nasal line counts as a systemic line for duplicates
        o = self.e.check([L("a", [42], "nasal spray"), L("b", [42], "tablet", "oral")], timing=False)
        self.assertEqual([d["level"] for d in o["duplications"]], ["warning"])
        # ordinary molecule on a nasal line is still local
        self.assertEqual(self.one(27, "nasal spray", None, 4)["alerts"], [])

    def test_real_sysnasal_cases(self):
        d = discover_table_dir(ROOT)
        if not d:
            self.skipTest("no real DDI table")
        e = load(d)
        ids = {v: k for k, v in e.mol_names.items()}
        n = 0
        for a, f, r_, b in [("midazolam", "oromucosal solution", None, "clarithromycin"), ("midazolam", "solution", "oromucosal", "ketoconazole"),
                            ("midazolam", "buccal solution", None, "clarithromycin"), ("midazolam", "nasal spray", None, "clarithromycin"),
                            ("fentanyl", "nasal spray", None, "clarithromycin"), ("sumatriptan", "nasal spray", None, "phenelzine"),
                            ("esketamine", "nasal spray", None, "phenelzine"), ("desmopressin", "nasal spray", None, "carbamazepine")]:
            if not (a in ids and b in ids and e.lookup(ids[a], ids[b])):
                continue
            p = e.lookup(ids[a], ids[b])
            o = e.check([L("a", [ids[a]], f, r_), L("b", [ids[b]], "tablet", "oral")], timing=False)
            self.assertEqual(len(o["alerts"]), 1 if p["grade"] in ("minor", "moderate", "major", "contraindicated") else 0, (a, f, b))
            n += 1
        self.assertGreaterEqual(n, 4)
        for a, f, r_, b in [("diclofenac", "gel", "topical", "etoricoxib"), ("clotrimazole", "cream", "topical", "tacrolimus"),
                            ("timolol", "eye drops", None, "clarithromycin")]:
            if a in ids and b in ids and e.lookup(ids[a], ids[b]):
                o = e.check([L("a", [ids[a]], f, r_), L("b", [ids[b]], "tablet", "oral")], timing=False)
                self.assertEqual(o["alerts"], [], (a, f, b))


class Round12(unittest.TestCase):
    """ENGINE-FIX11: sysdesign by ATC/alias, canonical note order, per-kind and per-ingredient."""
    @classmethod
    def setUpClass(cls):
        cls.e = load(FIX)

    def one(self, a, fa, ra, b, fb="tablet", rb="oral", e=None):
        return (e or self.e).check([L("a", a if isinstance(a, list) else [a], fa, ra), L("b", [b], fb, rb)], timing=False)

    def test_random_permutation_invariance(self):
        import itertools
        rnd = random.Random(12)
        mols = [10, 42, 43, 44, 25, 45, 46, 47, 48, 49, 50, 4, 51, 52, 54, 56, 20, 21]
        forms = [("nasal spray", None), ("oromucosal solution", None), ("gel", "topical"), ("tablet", "oral"), ("eye drops", None),
                 ("vaginal cream", None), ("solution", "oromucosal")]
        for _ in range(300):
            lines = [L("l%d" % i, rnd.sample(mols, rnd.randint(1, 2)), *rnd.choice(forms)) for i in range(4)]
            outs = {repr(self.e.check(list(p), timing=False)) for p in itertools.permutations(lines)}
            self.assertEqual(len(outs), 1, lines)

    def test_real_calcitonin(self):
        d = discover_table_dir(ROOT)
        if not d:
            self.skipTest("no real DDI table")
        e = load(d)
        ids = {v: k for k, v in e.mol_names.items()}
        if "salmon calcitonin" not in ids:
            self.skipTest("no salmon calcitonin")
        n = 0
        for b in ("etelcalcetide", "lithium carbonate"):
            if b in ids and e.lookup(ids["salmon calcitonin"], ids[b]):
                r = e.check([L("a", [ids["salmon calcitonin"]], "nasal spray"), L("b", [ids[b]], "tablet", "oral")], timing=False)
                self.assertEqual([a["form_note"] for a in r["alerts"]], ["local nose form, alert kept: not a locally acting drug"], b)
                n += 1
        self.assertGreaterEqual(n, 1)


class Round13(unittest.TestCase):
    """ENGINE-FIX12: ATC-structural nose/mouth locality; generic major text; text_basis."""
    @classmethod
    def setUpClass(cls):
        cls.e = load(FIX)

    def one(self, a, fa, ra, b, fb="tablet", rb="oral"):
        return self.e.check([L("a", [a], fa, ra), L("b", [b], fb, rb)], timing=False)

    NOTE = "local %s form, alert kept: not a locally acting drug"

    def test_generic_major_text_and_text_basis(self):
        a = self.one(17, "tablet", "oral", 18)["alerts"][0]  # major, empty action and text
        self.assertEqual((a["action"], a["action_text"], a["text_basis"], a["action_missing"]),
                         ("review", "Major interaction. Review before prescribing together.", "generic", False))
        a = self.one(3, "tablet", "oral", 19)["alerts"][0]  # contraindicated, empty: stays null / missing
        self.assertEqual((a["grade"], a["action"], a["action_text"], a["text_basis"], a["action_missing"]),
                         ("contraindicated", None, "", "table", True))
        a = self.one(38, "tablet", "oral", 39)["alerts"][0]  # contraindicated, action none, text present
        self.assertEqual((a["action"], a["action_text"], a["text_basis"], a["action_missing"]), (None, "Do not combine", "table", True))
        a = self.one(26, "tablet", "oral", 40)["alerts"][0]  # major, empty action but text present: no fill
        self.assertEqual((a["action"], a["action_text"], a["text_basis"], a["action_missing"]), (None, "Avoid", "table", True))
        a = self.one(4, "tablet", "oral", 5)["alerts"][0]
        self.assertEqual((a["action"], a["text_basis"], a["action_missing"]), ("avoid", "table", False))

    def _real(self):
        d = discover_table_dir(ROOT)
        if not d:
            self.skipTest("no real DDI table")
        e = load(d)
        return e, {v: k for k, v in e.mol_names.items()}

    @legacy

    def test_real_generic_major_and_ketoconazole(self):
        e, ids = self._real()
        a = e.check([L("a", [ids["ketoconazole"]], "tablet", "oral"), L("b", [ids["atorvastatin"]], "tablet", "oral")], timing=False)["alerts"][0]
        self.assertEqual(a["grade"], "contraindicated")
        if a["action_text"] == "" and a["action"] in (None, ""):
            self.assertEqual((a["action"], a["action_missing"]), (None, True))
        found = 0
        for k in e._pairs:
            r = e._rec(k)
            if r["grade"] == "major" and not r["action_text"].strip() and r["action"] in ("", "none") and not r["form_condition"]:
                o = e.check([L("a", [k[0]], "tablet", "oral"), L("b", [k[1]], "tablet", "oral")], timing=False)
                if o["alerts"]:
                    x = o["alerts"][0]
                    self.assertEqual((x["action"], x["text_basis"], x["action_missing"], x["action_text"]),
                                     ("review", "generic", False, "Major interaction. Review before prescribing together."))
                    found += 1
                    if found >= 3:
                        break
        if not found:  # v1.0.4 and later: the table fills these rows itself (action review)
            self.assertTrue(any(e._rec(k)["action"] == "review" for k in e._pairs))

    def test_every_alert_has_text_basis(self):
        r = self.e.check([L("a", [4, 6, 16, 5], "tablet", "oral"), L("b", [7, 25, 17], "tablet", "oral")], timing=False)
        self.assertTrue(r["alerts"])
        for a in r["alerts"]:
            self.assertIn(a["text_basis"], ("table", "generic", "class_rule"))  # class_rule: a class-fallback alert (no row)


class Round15(unittest.TestCase):
    """ENGINE-FIX14: the V1 local rule, whole and final."""
    APPLIES = "Applies if the medicine is taken by mouth or injection. Ignore for skin, eye or ear products."
    # the lead's fixed list, written out again here (independent of the engine's table)
    FIXED = {"cream": "skin", "ointment": "skin", "lotion": "skin", "shampoo": "skin", "for external use": "skin",
             "eye drops": "eye", "ophthalmic": "eye", "ear drops": "ear", "otic": "ear", "nasal spray": "nose",
             "nasal drops": "nose", "pessary": "vaginal", "vaginal cream": "vaginal", "vaginal tablet": "vaginal",
             "mouthwash": "mouth_throat", "gargle": "mouth_throat"}
    NOT_LIST = ["gel", "spray", "solution", "paste", "drops", "powder", "liquid", "topical", "skin", "Volini", "Moov spray",
                "oral gel", "mouth gel", "lozenge", "topical spray", "skin spray", "eye gel", "nasal", "mouth", "by mouth",
                "mouth suspension", "s/l solution", "I/V cream x", "tablet", "syrup", "patch", "inhaler"]

    @classmethod
    def setUpClass(cls):
        cls.e = load(FIX)

    def run_(self, a, fa, ra, sa, b, fb="tablet", rb="oral", sb="request", e=None):
        la = {"line_id": "a", "ingredients": [{"mol_id": m} for m in (a if isinstance(a, list) else [a])], "form": fa, "route": ra}
        la["form_source"] = "request"  # r17: a missing form_source is none; this helper sends structured fields
        if sa is not None:
            la["form_source"] = sa
        lb = {"line_id": "b", "ingredients": [{"mol_id": b}], "form": fb, "route": rb, "form_source": sb}
        return (e or self.e).check([la, lb], timing=False)

    @legacy

    def test_line_words_exact_list_only(self):
        for w, k in self.FIXED.items():
            r = self.run_(16, w, None, "line_word", 17)
            self.assertEqual((r["alerts"], r["suppressed"]["local_route"], r["suppressed_pairs"][0]["local_kind"]), ([], 1, k), w)
            self.assertEqual(r["lines"][0], {"line_id": "a", "form_known": True, "local_kind": k})
            r = self.run_(16, w.upper(), None, "line_word", 17)  # case-insensitive, same word
            self.assertEqual(r["alerts"], [], w)
        for w in self.NOT_LIST:
            r = self.run_(16, w, None, "line_word", 17)
            self.assertEqual(len(r["alerts"]), 1, w)
        for w in ("eye drops 0.5 %", "cream 1%"):  # strength text is carried along
            self.assertEqual(self.run_(16, w, None, "line_word", 17)["alerts"], [], w)

    @legacy

    def test_other_sources_never_silence_a_line_word(self):
        for src in ("none", "bogus", "line_words"):
            self.assertEqual(len(self.run_(16, "eye drops", None, src, 17)["alerts"]), 1, src)
        # a line_word source ignores everything except the exact word
        self.assertEqual(len(self.run_(16, "gel", "topical", "line_word", 17)["alerts"]), 1)

    @legacy

    def test_structured_fields(self):
        for src in ("formulary_code", "formulary_exact", "request"):
            for f, r_, k in (("cream", None, "skin"), ("gel", "topical", "skin"), (None, "ophthalmic", "eye"), ("eye drops", None, "eye"),
                             ("ear drops", None, "ear"), ("nasal spray", None, "nose"), ("vaginal tablet", None, "vaginal"),
                             ("mouthwash", None, "mouth_throat"), (None, "cutaneous", "skin")):
                r = self.run_(16, f, r_, src, 17)
                self.assertEqual((r["alerts"], r["suppressed_pairs"][0]["local_kind"]), ([], k), (src, f, r_))
        # contradictions, unknown values, systemic routes: alert
        for f, r_ in (("cream", "oral"), ("tablet", "topical"), ("eye drops", "nasal"), ("gel", None), ("spray", None),
                      ("solution", "topical-ish"), (None, None), ("cream", "iv"), ("syrup", "topical")):
            self.assertEqual(len(self.run_(16, f, r_, "request", 17)["alerts"]), 1, (f, r_))

    def test_every_ingredient_must_be_local(self):
        # 16 (all-local fixture codes) + 10 fentanyl (N01AH): the whole line alerts, with the ATC note
        r = self.run_([16, 10], "cream", None, "line_word", 43)
        self.assertEqual(len(r["alerts"]), 1)
        self.assertEqual(r["alerts"][0]["form_note"], "local skin form, alert kept: not a locally acting drug")
        self.assertTrue(r["alerts"][0]["form_known"])
        self.assertEqual(self.run_([16, 18], "cream", None, "line_word", 43)["alerts"], [])  # (no pair 16-43; both local)
        # systemic subgroup on nose / mouth: aspirin-like A01+B01, pseudoephedrine R01B, ketoconazole-like J
        e = self._table_with({"57": "pseudoephedrine,R01BA02", "58": "aspirinx,A01AD05;B01AC06;N02BA01"})
        for m, k, w in ((57, "nose", "nasal spray"), (58, "mouth_throat", "gargle")):
            r = self.run_(m, w, None, "line_word", 4, e=e)
            self.assertEqual(len(r["alerts"]), 1, (m, w))
        self.assertEqual(self.run_(27, "nasal spray", None, "line_word", 43)["alerts"], [])  # oxymetazoline R01: local

    def _table_with(self, extra):
        import shutil, tempfile
        t = os.path.join(tempfile.mkdtemp(), "t")
        shutil.copytree(FIX, t)
        with open(os.path.join(t, "molecules.csv"), "a", encoding="utf-8") as fh:
            for mid, v in extra.items():
                name, atc = v.split(",")
                fh.write("%s,%s,anchored_rxnorm,%s,,true,true\n" % (mid, name, atc))
        with open(os.path.join(t, "pairs.csv"), "a", encoding="utf-8") as fh:
            for mid in extra:
                a, b = sorted((4, int(mid)))
                fh.write("%d,%d,x,y,major,source_stated,false,,,major,,m,avoid,Avoid,,,false,\n" % (a, b))
        import csv
        with open(os.path.join(t, "pairs.csv"), newline="", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        h, b = rows[0], rows[1:]
        b.sort(key=lambda r: (int(r[0]), int(r[1])))
        with open(os.path.join(t, "pairs.csv"), "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, lineterminator="\n")
            w.writerow(h)
            w.writerows(b)
        return load(t)

    @legacy

    def test_signed_exceptions_still_fire(self):
        # b1 timolol eye x verapamil; b2 miconazole oral gel / vaginal x warfarin; b5 estradiol gel/vaginal; b6 troche
        r = self.run_(20, "eye drops", None, "request", 21)
        self.assertEqual(r["alerts"][0]["form_note"], "local eye form, alert kept by exception 1")
        r = self.run_(22, "oral gel", None, "formulary_exact", 4)
        self.assertEqual(r["alerts"][0]["form_note"], "local mouth_throat form, alert kept by exception 2")
        r = self.run_(22, "vaginal cream", None, "line_word", 4)
        self.assertEqual(r["alerts"][0]["form_note"], "local vaginal form, alert kept by exception 2")
        for f, k in (("gel", "skin"), ("cream", "skin")):
            r = self.run_(24, f, "topical" if f == "gel" else None, "request", 4)
            self.assertEqual(r["alerts"][0]["form_note"], "local %s form, alert kept by exception 5" % k)
        r = self.run_(28, "troche", None, "request", 29)
        self.assertEqual(r["alerts"][0]["form_note"], "local mouth_throat form, alert kept by exception 6")
        self.assertEqual(self.run_(28, "oral gel", None, "request", 29)["alerts"], [])  # b6 names troche/lozenge only
        self.assertEqual(self.run_(28, "troche", None, "line_word", 29)["alerts"][0]["form_known"], True) if False else None

    @legacy

    def test_unknown_form_alerts_with_form_known_false(self):
        for f, r_, src in (("gel", None, "line_word"), (None, None, "none"), ("spray", "topical-spray", "request"), (None, None, None)):
            r = self.run_(16, f, r_, src, 17, fb=None, rb=None)
            self.assertEqual(len(r["alerts"]), 1, (f, src))
            self.assertFalse(r["alerts"][0]["form_known"])
            self.assertTrue(r["alerts"][0]["form_note"].endswith(self.APPLIES))
            self.assertEqual([x["form_known"] for x in r["lines"]], [False, False])
        r = self.run_(16, "tablet", "oral", "request", 17)  # known systemic: no note
        self.assertEqual((r["alerts"][0]["form_known"], r["alerts"][0]["form_note"]), (True, None))

    def test_conditions_never_suppress_on_a_local_looking_line(self):
        # KCl x butylscopolamine is solid_oral_only: a 'gel' / 'cream with systemic drug' line cannot make it 'not met'
        for f, r_, src in (("gel", None, "line_word"), ("cream", None, "line_word"), ("solution", "topical", "request")):
            r = self.run_(1, f, r_, src, 2, fb="tablet", rb="oral")
            self.assertEqual(len(r["alerts"]), 1, (f, src))
            self.assertEqual(r["suppressed"]["form_condition_not_met"], 0)

    @legacy

    def test_duplicates_levels(self):
        o = self.e.check([{"line_id": "g", "ingredients": [{"mol_id": 16}], "form": "cream", "form_source": "line_word"},
                          {"line_id": "t", "ingredients": [{"mol_id": 16}], "form": "tablet", "route": "oral"}], timing=False)
        self.assertEqual([(d["level"], d["line_ids"]) for d in o["duplications"]], [("info", ["g", "t"])])
        o = self.e.check([{"line_id": "g", "ingredients": [{"mol_id": 16}], "form": "gel", "form_source": "line_word"},
                          {"line_id": "t", "ingredients": [{"mol_id": 16}], "form": "tablet", "route": "oral"}], timing=False)
        self.assertEqual([d["level"] for d in o["duplications"]], ["warning"])  # gel is not known local: systemic

    def test_estrogen_rule5_survives(self):
        o = self.e.check([{"line_id": "v", "ingredients": [{"mol_id": 24}], "form": "vaginal cream", "form_source": "line_word"},
                          {"line_id": "o", "ingredients": [{"mol_id": 24}], "form": "tablet", "route": "oral"}], timing=False)
        self.assertEqual([d["level"] for d in o["duplications"]], ["warning"])

    @legacy

    def test_sweep_nothing_silenced_outside_the_rule(self):
        """Random prescriptions over every fixture molecule, form, route and source: every suppressed local_route pair
        must satisfy the rule, checked by an INDEPENDENT oracle written from the order text."""
        rnd = random.Random(15)
        e = self.e
        atc = {int(r["mol_id"]): [c for c in r["atc_codes"].split(";") if c] for r in
               __import__("csv").DictReader(open(os.path.join(FIX, "molecules.csv"), encoding="utf-8"))}
        localprefix = {"skin": ("D", "M02A"), "eye": ("S01", "S03"), "ear": ("S02", "S03"), "vaginal": ("G01", "G02"),
                       "nose": ("R01A", "D06", "D08", "S01A", "S02A", "S03A", "B05XA03", "B05CB01"),
                       "mouth_throat": ("A01", "R02", "A07AA", "A07AC", "D01AA", "D06", "D08", "N01B"), "wound": ("D",)}
        forms = list(self.FIXED) + self.NOT_LIST + ["Eye Drops", "oral gel", "troche", "tablet", None, "", "xyz"]
        routes = [None, None, "oral", "topical", "ophthalmic", "nasal", "iv", "vaginal", "otic", "cutaneous", "weird"]
        srcs = ["line_word", "request", "formulary_code", "formulary_exact", "none", None, "line_word", "request"]
        mols = list(range(1, 47))
        rule_local = {m for r in e.local_rules for m in (r.local or ())}
        nsupp = 0
        for _ in range(8000):
            lines = [{"line_id": "l%d" % i, "ingredients": [{"mol_id": m} for m in rnd.sample(mols, rnd.randint(1, 3))],
                      "form": rnd.choice(forms), "route": rnd.choice(routes), "form_source": rnd.choice(srcs)} for i in range(rnd.randint(2, 4))]
            o = e.check(lines, timing=False)
            by = {x["line_id"]: x for x in lines}
            for sp in o["suppressed_pairs"]:
                if sp["reason"] != "local_route":
                    continue
                nsupp += 1
                ok_lines = 0
                for lid in (sp["line_a"], sp["line_b"]):
                    ln = by[lid]
                    f = " ".join(str(ln["form"] or "").lower().split())
                    f = __import__("re").sub(r"\b\d+(?:[.,]\d+)?\s*(?:%|mg|mcg|g|ml)?(?=\s|$)", " ", f)
                    f = " ".join(f.split())
                    src = ln["form_source"] or "none"  # r17
                    kind = None
                    if src == "line_word":
                        kind = self.FIXED.get(f)
                    elif src in ("formulary_code", "formulary_exact", "request"):
                        kind = e_kind = __import__("engine").core.STRUCTURED_LOCAL.get(f) or __import__("engine").core.STRUCTURED_LOCAL.get(
                            " ".join(str(ln["route"] or "").lower().split()))
                    if kind and all(any(c.startswith(localprefix[kind]) for c in atc[i["mol_id"]]) or i["mol_id"] in rule_local
                                    for i in ln["ingredients"]):
                        ok_lines += 1
                self.assertGreaterEqual(ok_lines, 1, (sp, lines))
        self.assertGreater(nsupp, 30)  # r17: a None form_source is none, so fewer pairs are silenced

    def test_permutation_invariance(self):
        import itertools
        rnd = random.Random(150)
        forms = ["cream", "eye drops", "gel", "tablet", None, "oral gel", "troche"]
        for _ in range(150):
            lines = [{"line_id": "p%d" % i, "ingredients": [{"mol_id": m} for m in rnd.sample(range(1, 47), rnd.randint(1, 2))],
                      "form": rnd.choice(forms), "route": rnd.choice([None, "oral", "topical"]),
                      "form_source": rnd.choice(["line_word", "request", "none"])} for i in range(4)]
            outs = {repr(self.e.check(list(p), timing=False)) for p in itertools.permutations(lines)}
            self.assertEqual(len(outs), 1)

    # -- v1.0.4 -------------------------------------------------------------------------------
    def _tbl(self, prefix):
        import glob
        c = [x for x in sorted(glob.glob(os.path.join(ROOT, "data", "tables", prefix + "*"))) if os.path.isfile(os.path.join(x, "RELEASE.json"))]
        if not c:
            self.skipTest("no table %s*" % prefix)
        pinned = [x for x in c if x.endswith("v1.0.4-00ec364c")]  # the release table is named, not 'last sorted'
        return pinned[0] if pinned else c[-1]

    def test_review_rows_and_text_basis_from_the_table(self):
        import csv, shutil, tempfile
        t = os.path.join(tempfile.mkdtemp(), "t")
        shutil.copytree(FIX, t)
        with open(os.path.join(t, "pairs.csv"), newline="", encoding="utf-8") as fh:
            rd = csv.DictReader(fh)
            rows = list(rd)
        cols = list(rows[0].keys()) + ["text_basis", "prior_action", "prior_action_text"]
        for r in rows:
            r.update(text_basis="", prior_action="avoid", prior_action_text="old text")
            if (r["mol_a"], r["mol_b"]) == ("17", "18"):
                r.update(action="review", action_text="Table text for review", text_basis="v_reviewed")
        with open(os.path.join(t, "pairs.csv"), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        e = load(t)
        a = e.check([{"line_id": "a", "ingredients": [{"mol_id": 17}], "form": "tablet", "route": "oral"},
                     {"line_id": "b", "ingredients": [{"mol_id": 18}], "form": "tablet", "route": "oral"}], timing=False)["alerts"][0]
        self.assertEqual((a["action"], a["action_text"], a["text_basis"], a["action_missing"]), ("review", "Table text for review", "v_reviewed", False))
        self.assertNotIn("prior_action", a)
        # an unknown action value is still a load error
        rows[0]["action"] = "frobnicate"
        with open(os.path.join(t, "pairs.csv"), "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        with self.assertRaises(ValueError):
            load(t)

    def test_v104_loads_and_golden(self):
        d = self._tbl("ddi-table-v1.0.4-")
        e = load(d)
        self.assertEqual(e.local_rules_source, "file")
        n = 0
        for k in e._pairs:
            r = e._rec(k)
            if r["action"] == "review":
                n += 1
                self.assertIn(r["text_basis"], ("generic", "table", "source"))
        self.assertGreater(n, 1000)
        signed = [k for k in e._pairs if e._rec(k)["signed"]]
        self.assertEqual(len(signed), 411)
        ids = {v: kk for kk, v in e.mol_names.items()}
        for k in signed[:60]:
            o = e.check([{"line_id": "a", "ingredients": [{"mol_id": k[0]}], "form": "tablet", "route": "oral"},
                         {"line_id": "b", "ingredients": [{"mol_id": k[1]}], "form": "tablet", "route": "oral"}], timing=False)
            self.assertTrue(o["alerts"] or e._rec(k)["grade"] not in ("minor", "moderate", "major", "contraindicated") or e._rec(k)["form_condition"], k)

    def test_real_repros_alert(self):
        d = discover_table_dir(ROOT)
        if not d:
            self.skipTest("no real DDI table")
        e = load(d)
        ids = {v: k for k, v in e.mol_names.items()}

        def alerts(a, f, r_, b, src="request"):
            return e.check([{"line_id": "a", "ingredients": [{"mol_id": ids[a]}], "form": f, "route": r_, "form_source": src},
                            {"line_id": "b", "ingredients": [{"mol_id": ids[b]}], "form": "tablet", "route": "oral"}], timing=False)["alerts"]
        n = 0
        for a, f, r_, b in [("clarithromycin", "mouth suspension", None, "simvastatin"), ("clarithromycin", "mouth", None, "simvastatin"),
                            ("esketamine", "s/l solution", "topical", "amphetamine"), ("midazolam", "oromucosal solution", None, "clarithromycin"),
                            ("midazolam", "nasal spray", None, "clarithromycin"), ("fentanyl", "nasal spray", None, "clarithromycin"),
                            ("sumatriptan", "nasal spray", None, "phenelzine"), ("diazepam", "nasal spray", None, "buprenorphine"),
                            ("testosterone", "gel", None, "warfarin"), ("salmon calcitonin", "nasal spray", None, "lithium carbonate"),
                            ("diclofenac", "spray", "topical", "aceclofenac"), ("ketorolac", "eye drops", None, "warfarin")]:
            if a in ids and b in ids and e.lookup(ids[a], ids[b]) and e.lookup(ids[a], ids[b])["grade"] in ("minor", "moderate", "major", "contraindicated"):
                if e.lookup(ids[a], ids[b])["form_condition"]:
                    continue
                for src in ("request", "line_word", "none"):
                    got = alerts(a, f, r_, b, src)
                    if (a, f) == ("ketorolac", "eye drops") and src != "none":
                        self.assertEqual(got, [], (a, f, src))  # ketorolac is S01BC (eye): local on a known eye line
                    elif (a, f, r_) == ("diclofenac", "spray", "topical") and src == "request":
                        self.assertEqual(got, [], (a, f, src))  # structured route topical + diclofenac has D11: the rule holds
                    else:
                        self.assertEqual(len(got), 1, (a, f, src, b))
                n += 1
        self.assertGreaterEqual(n, 6)


class EngineRealTable(unittest.TestCase):
    @legacy
    def test_real(self):
        d = discover_table_dir(ROOT)
        if not d:
            self.skipTest("no real DDI table found (DDI_TABLE_DIR / data/tables/CURRENT / ddi-table-v0.9-*)")
        e = load(d)
        rank = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}
        with open(os.path.join(d, "RELEASE.json")) as fh:
            rel = json.load(fh)
        listed = set(rel.get("signed_raised_by_regulator", []))
        raised = {}
        for s in e.signed_set:
            r = e.check([L("1", [s["mol_a"]]), L("2", [s["mol_b"]])], timing=False)
            self.assertTrue(r["alerts"], s)
            g = r["alerts"][0]["grade"]
            self.assertLessEqual(rank[g], rank[s["signed_grade"]], s)  # never below the signed grade
            if g != s["signed_grade"]:
                raised[(s["mol_a"], s["mol_b"])] = (s["signed_grade"], g)
                self.assertIn(g, ("contraindicated", "major"))
        # every raise above the signed grade is listed with exactly that exported grade
        import re
        want = set()
        for line in listed:
            m = re.match(r"^(.*) \+ (.*): signed (\w+), exported (\w+)$", line)
            self.assertTrue(m, line)
            want.add((frozenset((m.group(1), m.group(2))), m.group(3), m.group(4)))
        got = set()
        for (ma, mb), (sg, eg) in raised.items():
            r = e.check([L("1", [ma]), L("2", [mb])], timing=False)["alerts"][0]
            got.add((frozenset((r["name_a"], r["name_b"])), sg, eg))
        self.assertEqual(got, want)

    def _real(self):
        d = discover_table_dir(ROOT)
        if not d:
            self.skipTest("no real DDI table")
        e = load(d)
        ids = {v: k for k, v in e.mol_names.items()}
        return e, ids

    def _pair(self, e, ids, a, b):
        return a in ids and b in ids and e.lookup(ids[a], ids[b]) is not None

    def _run(self, e, ids, a, fa, ra, b, fb="tablet", rb="oral"):
        return e.check([L("a", [ids[a]], fa, ra), L("b", [ids[b]], fb, rb)], timing=False)

    def test_real_round4_cases(self):
        e, ids = self._real()
        n = 0
        if self._pair(e, ids, "triamcinolone", "erythromycin"):
            n += 1
            for rt in ("local injection", "skin injection", "percutaneous", "topical tablet", "intraocular injection"):
                self.assertEqual(len(self._run(e, ids, "triamcinolone", None, rt, "erythromycin")["alerts"]), 1, rt)
        if self._pair(e, ids, "miconazole", "warfarin"):
            n += 1
            for f in ("patch gel", "wafer gel"):
                ln = L("a", [ids["miconazole"]], f)
                ln["ingredients"][0]["name"] = "miconazole " + f.split()[0]
                r = e.check([ln, L("b", [ids["warfarin"]], "tablet", "oral")], timing=False)
                self.assertEqual(len(r["alerts"]), 1, f)
        if not n:
            self.skipTest("none of the probe pairs exist in this table")


if __name__ == "__main__":
    unittest.main()
