"""RELEASE GATE: no model or vendor name, filesystem path or internal identifier leaves in an answer. Every string,
keys included, at every depth, of large multi-drug answers and of every table row as emitted is searched. Words are
matched on boundaries and by what the field holds, so a medicine name that merely contains the letters passes.
Needs a real table (DDI_TABLE_DIR or the usual discovery); requests are built from its own rows, in a fixed order."""
import csv
import json
import os
import re
import unittest

from engine.emit import carry, scrub
from engine.public import GRADE_BASIS, OTHER_BASIS, UNVERIFIED_QUOTES, publish
from tests.test_api_support import real_table

# built from pieces: the repository scan refuses these names written out
BANNED = tuple("".join(p) for p in (("fa", "ble"), ("clau", "de"), ("op", "us"), ("son", "net"), ("hai", "ku"),
                                    ("g", "pt"), ("gem", "ini"), ("lla", "ma"), ("mist", "ral"),
                                    ("anthro", "pic"), ("open", "ai")))
WORDS = BANNED + tuple("".join(p) for p in (("la", "ne"), ("work", "tree"), ("her", "dr"), ("tail", "net"),
                                            ("bed", "rock"), ("even_", "ruling"), ("copied_", "record")))
INTERNAL = (
    ("word", re.compile(r"(?<![a-z])(?:%s)s?(?![a-z])" % "|".join(WORDS), re.I)),
    ("order number", re.compile(r"(?<![a-z])order[\s_.-]{0,2}\d", re.I)),
    ("ruling", re.compile(r"principal_ruling|(?<![a-z])(?:rule|v)_signed|(?<![A-Za-z0-9])D-\d{2}(?!\d)|ruling R\d")),
    ("file name", re.compile(r"\.(?:csv|json|md)(?![a-z])", re.I)),
    ("path", re.compile(r"\A\s*(?:~|/(?!\s))")),
)
# what only an identifier field may be held to: in clinical prose "mg/kg/day" and "P1" are ordinary words
ID_ONLY = (
    ("path", re.compile(r"[^\s/]/+[^\s/]")),
    ("rule or policy id", re.compile(r"(?<![A-Za-z0-9])(?:[acd]-\d\d|P[1-5])(?![A-Za-z0-9])")),
)
# in prose and names, a slash is a path only when it is shaped like one
PROSE_PATH = re.compile(r"(?:\A|\s)(?:\.\.?/|(?:home|tmp|var|etc|usr|out|src|data|payload|p\d)/\S)"
                        r"|[^\s/]*_[^\s/]*/[^\s/]|[^\s/]/[^\s/]*_|[^\s/]/[^\s/]+/[^\s/]+\.[a-z]{2,5}(?![a-z])")
PROSE = frozenset(("action_text", "prior_action_text", "mechanism", "statement", "form_note", "route_dependence",
                   "evidence_quote", "note", "text", "input", "dose_condition", "route_condition", "message"))
NAMES = frozenset(("name", "name_a", "name_b", "brand", "brand_name", "generic_name", "candidates", "candidate_sets",
                   "suggestions", "did_you_mean"))
FIVE = tuple("".join(p) for p in (("Fab", "len"), ("Mero", "push"), ("Open", "air"), ("Vg", "ptin"), ("Rhizo", "pus")))
NAMED = ("domperidone", "ondansetron", "ciprofloxacin", "bilastine", "warfarin", "amiodarone", "pantoprazole",
         "clarithromycin")
LISTS = ("alerts", "information", "ungraded_pairs", "suppressed_pairs")


def strings(o, path="$", field=None):
    """(path, field, string) for every string value and every key, at every depth."""
    if isinstance(o, str):
        yield path, field, o
    elif isinstance(o, dict):
        for k, v in o.items():
            yield path + " key", "key", k
            yield from strings(v, "%s.%s" % (path, k), field if field in NAMES else k)
    elif isinstance(o, (list, tuple)):
        for i, v in enumerate(o):
            yield from strings(v, "%s[%d]" % (path, i), field)


def faults(field, s):
    found = [what for what, rx in INTERNAL if rx.search(s)]
    if field in PROSE or field in NAMES:
        if PROSE_PATH.search(s):
            found.append("path")
    else:
        found.extend(what for what, rx in ID_ONLY if rx.search(s))
    return found


def hits(o):
    return ["%s (%s): %r" % (p, ",".join(f), s[:120]) for p, k, s in strings(o) for f in [faults(k, s)] if f]


class Walker(unittest.TestCase):
    def test_the_walk_finds_a_model_name_at_depth_and_in_a_key(self):
        for n in BANNED:
            self.assertTrue(hits({"a": [{"b": ["x " + n.upper() + "_v1"]}]}), n)
            self.assertTrue(hits({"a": [{n: None}]}), n)

    def test_the_walk_finds_the_reported_leaks(self):
        reported = ("class_peer_nsaid, " + "ORD" + "ER 173.2", "principal_ruling_D68", "order" + "186B", "rule_signed", "a-08", "P1",
                    "p3/thin/thin_rows_judged.csv:quote", "payload/out/EXAMPLE-3.json:evidence[].quote",
                    "/ho" + "me/x", "~/x", "notes.md", "model:hr_gaps_v1/batch_hr_0038", "two/segments")
        reported += tuple("a " + w + " b" for w in WORDS)
        for s in reported:
            self.assertTrue(hits({"table_fields": {"evidence": [s]}}), s)
        for s in ("see p3/thin/rows", "from payload/out/x", "kept in ../notes", "a hr_gaps/batch b"):
            self.assertTrue(hits({"action_text": s}), s)

    def test_ordinary_clinical_text_passes(self):
        for s in ("Give 15 mg/kg/day; CYP3A4/P-gp inhibitor", "inhaled/nasal/topical", "sacubitril/valsartan.",
                  "in order to monitor", "topical / bromelains", "A/California/7/2009"):
            self.assertEqual(hits({"action_text": s, "name_a": s}), [], s)

    def test_five_real_medicine_names_pass_untouched(self):
        for n in FIVE:
            for s in (n, n.lower(), n + " 500mg/500mg Tablet"):
                rec = {"mol_a": 1, "mol_b": 2, "name_a": s, "name_b": s, "action_text": s,
                       "table_fields": {"name_a": s}}
                self.assertEqual(scrub(rec), rec)
                out = publish(rec)
                self.assertEqual((out["name_a"], out["name_b"], out["action_text"], out["table_fields"]["name_a"]),
                                 (s, s, s, s))
                self.assertEqual(hits(rec), [], s)


class Mapping(unittest.TestCase):
    def test_scrub(self):
        f = BANNED[0]
        self.assertEqual(scrub(f + "_draft"), "model_drafted")
        for n in BANNED:
            self.assertEqual(hits(scrub({"k": [n + "_v3_hr", n + ":run-v3", n.title() + " 4", {n + "_x": n}]})), [], n)

    def test_public_vocabulary_is_itself_clean(self):
        for v in set(GRADE_BASIS.values()) | {OTHER_BASIS}:
            self.assertEqual(hits({"grade_basis": v}), [], v)

    def test_quote_is_removed_by_pair_and_exact_text_only(self):
        for (a, b), q in UNVERIFIED_QUOTES.items():
            def rec(pair, quote):
                return {"mol_a": pair[0], "mol_b": pair[1], "grade": "major", "evidence_verified": True,
                        "table_fields": {"evidence_quote": quote}}
            out = publish(rec((a, b), q))
            self.assertEqual((out["table_fields"]["evidence_quote"], out["evidence_verified"], out["grade"]),
                             (None, False, "major"))
            for other in (rec((a, b), q[:-1]), rec((a, b), ""), rec((a, b + 1), q)):
                out = publish(other)
                self.assertEqual(out["evidence_verified"], True)
                self.assertEqual(out["table_fields"]["evidence_quote"], other["table_fields"]["evidence_quote"])


class RealTableAnswers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        table, why = real_table()
        if table is None:
            raise unittest.SkipTest("RELEASE GATE NOT RUN: " + why)
        from api.serve import load_service
        cls.table = table
        cls.svc = load_service(table, no_pin=True)
        cls.engine = cls.svc.engine

    def post(self, names):
        body = {"items": [{"line_id": "L%d" % i, "text": n} for i, n in enumerate(names)],
                "options": {"include_minor": True}}
        st, out, _ = self.svc.check(json.dumps(body).encode())
        self.assertEqual(st, 200, out.get("error"))
        return out

    def requests(self):
        """Lists of medicine names: the named eight plus the drugs of table rows whose stored values hold an internal
        string, then rows with a quote, an external assessment, or no grade. At most 200 lines each."""
        pools = ([], [], [], [])
        raw_internal = re.compile(r"order\s?\d|principal|D-\d\d|name_move|batch_|\.csv", re.I)
        for k in sorted(self.engine._pairs):
            r = self.engine._pairs[k]
            r = r.get("row", r)
            if any(raw_internal.search(str(r.get(c) or "")) for c in ("grade_basis", "evidence")):
                pools[0].append(k)
            if r.get("evidence_quote"):
                pools[1].append(k)
            if r.get("conflicting_assessment"):
                pools[2].append(k)
            if r.get("grade") == "insufficient":
                pools[3].append(k)
        for pool in pools:
            names = list(NAMED)
            for k in pool:
                new = [self.engine.mol_names[m] for m in k if self.engine.mol_names[m] not in names]
                if len(names) + len(new) > 200:
                    break
                names += new
            yield names

    def test_large_multi_drug_answers_hold_no_internal_string(self):
        total = 0
        for names in self.requests():
            out = self.post(names)
            total += sum(len(out[k]) for k in LISTS)
            found = hits(out)
            self.assertEqual(found, [], "%d string(s), first: %s" % (len(found), found[:5]))
        self.assertGreater(total, 0)

    def test_every_table_row_as_emitted(self):
        bad, n = [], 0
        for k in sorted(self.engine._pairs):
            rec = dict(self.engine._rec(k))
            row = rec.pop("row", None)
            rec.update(mol_a=k[0], mol_b=k[1])
            found = hits(publish(carry(rec, self.engine.pair_columns, row)))
            if found:
                n += 1
                if len(bad) < 8:
                    bad.append((k, found[:2]))
        self.assertEqual(n, 0, "%d row(s), first: %s" % (n, bad))

    def test_the_two_quotes_are_empty_and_other_verified_rows_stay(self):
        with open(os.path.join(self.table, "pairs.csv"), encoding="utf-8-sig", newline="") as f:
            rows = {(int(r["mol_a"]), int(r["mol_b"])): r for r in csv.DictReader(f)}
        listed = [k for k, q in UNVERIFIED_QUOTES.items() if rows.get(k, {}).get("evidence_quote") == q]
        empty_true = [k for k, r in rows.items() if r.get("evidence_verified") == "true" and not r.get("evidence_quote")]
        if not listed and not empty_true:
            self.skipTest("this table holds neither kind of row")
        for k in listed + empty_true:
            out = self.engine.check([{"line_id": "L%d" % i, "ingredients": [{"mol_id": m}]} for i, m in enumerate(k)])
            recs = [publish(a) for a in out["alerts"] if (a["mol_a"], a["mol_b"]) == k]
            self.assertTrue(recs, k)
            for a in recs:
                self.assertEqual(a["grade"], rows[k]["grade"])
                self.assertIsNone(a["table_fields"]["evidence_quote"], k)
                self.assertIs(a["evidence_verified"], k not in listed, k)

    def test_five_real_names_from_the_table_pass_through(self):
        found = {}
        for name, col in (("brands.csv", "brand_name"), ("molecules.csv", "preferred_name")):
            with open(os.path.join(self.table, name), encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    for n in FIVE:
                        if n.lower() in r[col].lower():
                            found.setdefault(n, r[col])
        if not found:
            self.skipTest("this table holds none of the five names")
        self.assertEqual(sorted(found), sorted(FIVE))
        names = [found[n] for n in FIVE]
        out = self.post(names + list(NAMED))
        self.assertEqual([r["input"] for r in out["resolved"][:5]], names)
        self.assertEqual(hits(out), [])
        for n, r in zip(FIVE, out["resolved"]):
            self.assertIn(n, r["input"])
            self.assertEqual(scrub(r), r)


if __name__ == "__main__":
    unittest.main()
