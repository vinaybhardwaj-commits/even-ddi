"""V4 layers: geriatric criteria, allergy cross-reactivity, and pregnancy / lactation / age statements.

Additive and separate from interaction checking: nothing here reads or changes a grade or an interaction record.
The data come from a separate signed data pack (ddipack/v4data.py), given at start. Nothing here calls another system.
An input that is missing is answered with "needs <input>"; text that cannot be read is named, never dropped.
"""
import itertools
import re
from datetime import date

from . import geri
from .dosing import _date_ok, _number, parse_context

ADULT_AGE, OLDER_AGE = 18, 65
ALLERGIES_MAX, ALLERGY_TEXT_MAX = 100, 200
LINE_CHOICES_MAX = 64
_NUMERIC = {"calcium_corrected_mmol_l": (0.5, 6), "qtc_ms": (150, 900), "bmi": (5, 150), "nyha_class": (1, 4),
            "post_void_residual_ml": (0, 5000), "pao2_kpa": (1, 100), "paco2_kpa": (1, 40),
            "urine_albumin_mg_24h": (0, 100000), "fev1_percent_predicted": (1, 200), "bmd_t_score": (-10, 10),
            "vitamin_d_25oh_nmol_l": (0, 2000)}
RELEASES = ("immediate", "extended")
ITEM_FIELDS = ("prn", "release", "daily_dose", "dose_unit")
# context fields that exist only for these layers; they are read only when options.v4 is true
CONTEXT_FIELDS = ("allergies", "trimester", "flags", "as_of", "calcium_corrected_mmol_l", "qtc_ms", "bmi",
                  "nyha_class", "post_void_residual_ml", "pao2_kpa", "paco2_kpa", "urine_albumin_mg_24h",
                  "fev1_percent_predicted", "bmd_t_score", "vitamin_d_25oh_nmol_l")
DOSE_UNITS = {"mg": "mg", "microgram": "microgram", "micrograms": "microgram", "mcg": "microgram",
              "ug": "microgram", "µg": "microgram", "μg": "microgram"}
# route words the rules name; a local kind or an interface route of the engine is turned into one of them
RULE_ROUTES = frozenset(("oral", "transdermal", "topical", "topical_patch", "ophthalmic", "nasal", "inhaled",
                          "intravaginal"))
_ROUTE_WORD = {"skin": "topical", "wound": "topical", "eye": "ophthalmic", "nose": "nasal", "vaginal": "intravaginal",
               "mouth_throat": "mouth_throat", "ear": "otic"}

# ---- allergy names
CLASS_ALIASES = {
    "sulfonamide derived": "sulfonamide", "sulpha": "sulfonamide", "sulfur": "sulfonamide sulfur",
    "platinum antineoplastic": "platinum", "platinum therapy": "platinum", "cephalosporine": "cephalosporin",
    "penicilin": "penicillin", "pencillin": "penicillin", "penicillin group": "penicillin",
    "fluoro quinolone": "fluoroquinolone", "non steroidal anti inflammatory": "nsaid",
    "proton pump inhibitor": "substituted benzimidazole", "ppi": "substituted benzimidazole",
    "carbapenem group": "carbapenem", "opiate": "opioid", "tricyclic antidepressant": "tricyclic",
    "acei": "ace inhibitor", "iodinated contrast media": "iodinated contrast", "statin group": "statin",
}
# narrower class -> broader classes
PARENTS = {"penicillin": ("betalactam",), "cephalosporin": ("betalactam",), "carbapenem": ("betalactam",),
           "fluoroquinolone": ("quinolone",)}
_NONE_WORDS = frozenset(("none", "nil", "nka", "nkda", "no known allergies", "no known allergy",
                         "no known drug allergies", "no known drug allergy"))
_ALLERGY_FILLER = re.compile(r"\b(?:allergy|allergies|allergic to|hypersensitivity to|hypersensitivity)\b")
GRADE_RANK = {"contraindicated": 0, "caution": 1}
# allergies[].reaction values that count as an anaphylactic or immediate reaction; any other text does not
IMMEDIATE_REACTIONS = frozenset(("anaphylaxis", "anaphylactic", "anaphylactic reaction", "anaphylactic shock",
                                 "immediate", "immediate reaction", "immediate hypersensitivity",
                                 "immediate hypersensitivity reaction"))
NOTE_CLASS = "caution: same class (code basis), check label"
NOTE_LISTED = "caution: the listed medicine itself (no label sentence held), check label"
NOTE_UNKNOWN = ("caution: the label contraindicates after anaphylaxis or an immediate reaction; the reaction type is "
                "unknown, check it")
NOTE_OTHER = ("caution: the label contraindicates after anaphylaxis or an immediate reaction; the reaction given is "
              "neither")


def dose_notes(notes):
    """The dose advice notes of an answer that does hold the layers."""
    return [n for n in notes if not n.startswith(("Pregnancy and lactation are not", "Lactation is not",
                                                  "Accepted and not used"))]


def tnorm(t):
    """A drug or class name as written -> comparison key."""
    t = t.lower().replace("β", "beta")
    t = re.sub(r"\([^)]*\)", " ", t)
    t = re.sub(r"non[- ]?steroidal anti[- ]?inflammatory( drugs?| agents?)?|\bnsaids?\b", " nsaid ", t)
    t = re.sub(r"angiotensin[- ]converting[- ]enzyme( \w*inhibitors?)?|\bace[- ]inhibitors?", " ace inhibitor ", t)
    t = re.sub(r"beta[- ]?lactams?", " betalactam ", t)
    t = re.sub(r"sulfonamides?|sulphonamides?|sulfa\b", " sulfonamide ", t)
    w = re.findall(r"[a-z0-9]+", t)
    drop = set("other others any the a an of or and to class classes drug drugs agent agents antibiotic antibiotics "
               "antibacterial antibacterials antimicrobial antimicrobials medication medications medicines product "
               "products containing type compounds compound derivative derivatives based related".split())
    w = [x[:-1] if len(x) > 3 and x.endswith("s") and not x.endswith("ss") else x for x in w if x not in drop]
    return " ".join(w)


def class_key(text):
    """The class a free-text allergy names, as a key; "" when the text is not read as a class name. Text with
    brackets, lists or a negation is never read as a class: part of it would be dropped."""
    low = text.strip().lower()
    if re.search(r"[()\[\],;/+&]|\b(?:and|or|not|no|except|but)\b", low):
        return ""
    k = tnorm(_ALLERGY_FILLER.sub(" ", low))
    return CLASS_ALIASES.get(k, k)


# ---- qualifiers of population statements
_UNIT = {"year": 1.0, "years": 1.0, "month": 1 / 12.0, "months": 1 / 12.0, "week": 1 / 52.18, "weeks": 1 / 52.18}
_N = r"(\d+(?:\.\d+)?)"
_U = r"(years?|months?|weeks?)"
_TAIL = r"(?: of age| old)?"
_AGE = (
    ("ge", re.compile(r"%s(?: %s)?%s (?:and|or) (?:older|over|above)" % (_N, _U, _TAIL))),
    ("ge", re.compile(r"(?:>= ?|at least |greater than or equal to )%s ?%s%s(?: and older)?" % (_N, _U, _TAIL))),
    ("gt", re.compile(r"(?:> ?|over |greater than |older than )%s ?%s%s" % (_N, _U, _TAIL))),
    ("lt", re.compile(r"(?:< ?|less than |younger than |under |below (?:of )?)%s ?%s%s" % (_N, _U, _TAIL))),
    ("range_lt", re.compile(r"%s(?: %s)? to (?:less than |< ?)%s %s%s" % (_N, _U, _N, _U, _TAIL))),
    ("range", re.compile(r"%s(?: %s)? (?:to|through) %s %s%s" % (_N, _U, _N, _U, _TAIL))),
)


def age_matches(qualifier, age):
    """-> True / False when the age words of a statement can be tested, None when they cannot."""
    q = qualifier.strip().lower()
    for kind, rx in _AGE:
        m = rx.fullmatch(q)
        if not m:
            continue
        g = m.groups()
        if kind in ("ge", "gt", "lt"):
            unit = g[1] or "year"
            x = float(g[0]) * _UNIT[unit]
            return age >= x if kind == "ge" else age > x if kind == "gt" else age < x
        a, ua, b, ub = g
        lo, hi = float(a) * _UNIT[ua or ub], float(b) * _UNIT[ub]
        if kind == "range_lt":
            return lo <= age < hi
        return lo <= age < hi + _UNIT[ub]  # "to 16 years" includes the sixteenth year
    return None


def trimesters(qualifier):
    """-> the set of trimesters a statement names, or None when its words are not plain trimester numbers."""
    q = qualifier.strip().lower()
    if re.fullmatch(r"[123](?:(?: and | or |, ?)[123])*", q):
        return {int(x) for x in re.findall(r"[123]", q)}
    return None


def not_loaded():
    """The "v4" object of an answer when the service started without the V4 data pack: nothing was checked."""
    absent = "layer_not_present"
    return {"geriatric": {"status": absent, "warnings": [], "consider": [], "needs": [],
                          "anticholinergic_burden": None, "diagnoses_not_checked": []},
            "allergy": {"status": absent, "alerts": [], "read": [], "not_checked": [], "needs": [], "notes": []},
            "population": {"status": absent, "alerts": [], "advice": [], "needs": [], "not_held": [],
                           "not_checked": []},
            "notes": ["The V4 data pack is not loaded: no geriatric, allergy or population check was made."]}


class Layers:
    def __init__(self, data, merged=None):
        """data: {"geri", "allergy", "population" (may be None)} as ddipack.v4data reads them.
        merged: the table's {old mol id: id it was merged into}, as the dose advice uses it."""
        self._merged = {int(k): int(v) for k, v in (merged or {}).items()}
        g, a, pop = data["geri"], data["allergy"], data.get("population")
        self.rules = g["rules"]
        self.concepts = g["concepts"]
        self._always, self._by_drug = [], {}
        for n, r in enumerate(self.rules):
            if r["trigger"] in ("omission", "any_drug"):
                self._always.append(n)
            for x in r["drugs"]:
                if r["trigger"] != "omission":
                    self._by_drug.setdefault(x["mol_id"], []).append(n)
        self.table_id, self.content_sha256 = data.get("table_id"), data.get("content_sha256")
        self.members = {k: {self._m(i) for i in v} for k, v in a["members"].items()}
        # (class, medicine) pairs a reviewer held: the medicine is not in the class and that allergy is "not checked"
        self.held, self._was = {}, {}
        for h in a.get("held") or ():
            m = self._m(h["mol_id"])
            self.held.setdefault(m, []).append(h)
            if h["was_member"]:
                self._was.setdefault(m, set()).add(h["class"])
        self.facts = self._remap(a["facts"])
        for k, fs in self.facts.items():
            self.facts[k] = [dict(f, target_mols=[self._m(i) for i in f["target_mols"]]) for f in fs]
        self.names = {int(k): v for k, v in a["names"].items()}
        self.class_keys = set(self.members) | {f["target"] for fs in self.facts.values() for f in fs
                                               if f["target_type"] != "drug"}
        self.class_keys |= {h["class"] for hs in self.held.values() for h in hs}
        self.class_keys -= {"same", "similar chemical structure"}
        self.population = None if pop is None else self._remap(pop["statements"])

    def _m(self, mol):
        return self._merged.get(int(mol), int(mol))

    def _remap(self, by_mol):
        out = {}
        for k in sorted(by_mol, key=int):
            out.setdefault(self._m(k), []).extend(by_mol[k])
        return out

    # ---- request fields
    def patient(self, context):
        """-> (patient for the rules, parsed context, notes, unread diagnoses)"""
        p, _ = parse_context(context, layers=True)
        ctx = context if isinstance(context, dict) else {}
        notes, out = [], {}

        def bad(name):
            notes.append("context.%s could not be read or is out of range; it was not used." % name)

        for src, dst in (("age_years", "age"), ("sex", "sex"), ("egfr", "egfr_ml_min_1_73m2"), ("crcl", "crcl_ml_min"),
                         ("potassium", "potassium_mmol_l"), ("sodium", "sodium_mmol_l")):
            if src in p:
                out[dst] = p[src]
        for src, dst in (("systolic_bp", "sbp_mmhg"), ("diastolic_bp", "dbp_mmhg"), ("heart_rate", "heart_rate_bpm")):
            if src in (p.get("vitals") or {}):
                out[dst] = p["vitals"][src]
        for k, (lo, hi) in _NUMERIC.items():
            if ctx.get(k) is not None:
                n = _number(ctx[k])
                if n is None or not lo <= n <= hi:
                    bad(k)
                else:
                    out[k] = n
        flags = ctx.get("flags")
        if flags is not None:
            if not isinstance(flags, dict):
                bad("flags")
            else:
                out["flags"] = {k: v for k, v in flags.items() if isinstance(v, bool)}
                if any(v is not None and not isinstance(v, bool) for v in flags.values()):
                    notes.append("A context.flags value that is not true or false was not used.")
        unread = []
        if "diagnoses" in p:
            got = set()
            for d in p["diagnoses"]:
                found = self._concepts(d["code"], d["text"])
                if found:
                    got.update(found)
                else:
                    unread.append(d["text"] or d["code"])
            out["diagnoses"] = sorted(got)
            # an entry the context reader refused is as unread as one with no matching concept
            if unread or len(p["diagnoses"]) < len(ctx.get("diagnoses") or ()):
                out["diagnoses_unread"] = True
        t = ctx.get("trimester")
        if t is not None:
            if isinstance(t, int) and not isinstance(t, bool) and t in (1, 2, 3):
                p["trimester"] = t
            else:
                bad("trimester")
        as_of = ctx.get("as_of")
        if as_of is not None and not _date_ok(as_of):
            bad("as_of")
            as_of = None
        p["as_of"] = as_of[:10] if as_of else date.today().isoformat()
        return out, p, notes, unread

    def _concepts(self, code, text):
        text = (text or "").strip().lower()
        out = set()
        for cid, c in self.concepts.items():
            if text and (text == cid or any(text == t.lower() for t in c["terms"])):
                out.add(cid)
            if code and any(code.startswith(i) for i in c["icd10"]):
                out.add(cid)
        return out

    # ---- the request
    def check(self, lines, context=None, resolver=None, local_kinds=None, unread_lines=()):
        """lines: resolved lines [{line_id, ingredients, form, route, geri: {prn, release, daily_dose, dose_unit,
        start_date, route}}]. unread_lines: the text of every line, or part of a line, that could not be read.
        -> the "v4" object of an answer."""
        patient, p, notes, unread = self.patient(context)
        kinds = local_kinds or {}
        meds = {}  # mol -> [(line, ingredient name)]
        for ln in lines:
            for ing in ln.get("ingredients") or []:
                mol = self._m(ing["mol_id"])
                held = meds.setdefault(mol, [])
                if all(h[0] is not ln for h in held):
                    held.append((ln, ing.get("name") or self.names.get(mol, "")))
        out = {"as_of": p["as_of"],
               "geriatric": self._geriatric(meds, patient, p["as_of"], kinds, bool(unread_lines)),
               "allergy": self._allergy(meds, context, resolver, kinds),
               "population": self._population(meds, p, kinds),
               "notes": notes}
        if unread_lines:  # D-121 4: an unread line is named in both sections, and neither says plain "checked"
            for name in ("allergy", "population"):
                section = out[name]
                if section["status"] == "layer_not_present":
                    continue
                section["not_checked"] += ["not checked: %s" % t for t in unread_lines]
                if section["status"] == "checked":
                    section["status"] = "partly_checked" if meds else "not_checked"
        out["geriatric"]["diagnoses_not_checked"] = ["diagnosis not checked: %s" % x for x in unread]
        return out

    # ---- geriatric
    @staticmethod
    def _entry(line, mol, ingredients_on_line, kinds):
        g = line.get("geri") or {}
        route = g.get("route") or kinds.get(line["line_id"])
        if route is None:
            from .core import classify_form
            c = classify_form(line.get("form"), line.get("route"))["route"]
            route = None if c in (None, "unknown") else c
        route = _ROUTE_WORD.get(route, route)
        e = {"mol_id": str(mol), "route": route, "prn": g.get("prn"), "release": g.get("release"),
             "start_date": g.get("start_date")}
        if ingredients_on_line == 1:  # the dose of a combination line is nobody's
            e["daily_dose"], e["dose_unit"] = g.get("daily_dose"), g.get("dose_unit")
        return e

    def _choices(self, meds, kinds):
        """mol -> the distinct ways it is prescribed (one per line); a daily dose is the sum over its lines."""
        out = {}
        for mol, held in meds.items():
            es = [self._entry(ln, mol, len({self._m(i["mol_id"]) for i in ln["ingredients"]}), kinds)
                  for ln, _ in held]
            doses = [(e.get("daily_dose"), e.get("dose_unit")) for e in es]
            if len(es) > 1:
                same = all(d is not None for d, _ in doses) and len({u for _, u in doses}) == 1
                for e in es:
                    e["daily_dose"], e["dose_unit"] = (sum(d for d, _ in doses), doses[0][1]) if same else (None, None)
            distinct = []
            for e in es:
                if e not in distinct:
                    distinct.append(e)
            out[str(mol)] = distinct
        return out

    @staticmethod
    def _run(rule, choices, patient, as_of):
        """The rule over every way its drugs are prescribed; fires beats needs beats not met."""
        named = {d["mol_id"] for d in rule["drugs"]}
        vary = sorted(m for m, c in choices.items() if len(c) > 1 and (m in named or not named))
        base = {m: c[0] for m, c in choices.items()}
        got = []
        for n, combo in enumerate(itertools.product(*(choices[m] for m in vary))):
            if n >= LINE_CHOICES_MAX:
                got.append({"status": "needs", "needs": ["one line for each medicine (too many repeated lines)"]})
                break
            rx = dict(base, **dict(zip(vary, combo)))
            got.append(geri.evaluate(rule, {"as_of": as_of, "patient": patient, "prescription": list(rx.values())}))
        for r in got:
            if r["status"] == "fires":
                return r
        need = [r for r in got if r["status"] == "needs"]
        if need:
            return dict(need[0], needs=sorted({x for r in need for x in r["needs"]}))
        return got[0]

    def _geriatric(self, meds, patient, as_of, kinds, lines_not_checked):
        choices = self._choices(meds, kinds)
        todo = set(self._always)
        for m in choices:
            todo.update(self._by_drug.get(m, ()))
        warnings, consider, needs, acb = [], {}, {}, None
        for n in sorted(todo):
            r = self.rules[n]
            res = self._run(r, choices, patient, as_of)
            if r["kind"] == "score_sum" and "score_total_lower_bound" in res:
                age = patient.get("age")
                if age is None or age >= OLDER_AGE:
                    acb = {"total_lower_bound": res["score_total_lower_bound"], "threshold": r["threshold"],
                           "unscored": [{"mol_id": int(i), "name": self.names.get(int(i), "")}
                                        for i in res["unscored_molecules"]],
                           "note": "partial scale: an unscored medicine is unknown, not zero"}
            if res["status"] not in ("fires", "needs"):
                continue
            start = r["trigger"] == "omission"
            if r["kind"] == "score_sum":
                mols = sorted(int(i) for i in choices if r["scores"].get(i, 0) > 0)
            else:
                mols = sorted(int(d["mol_id"]) for d in r["drugs"] if d["mol_id"] in choices)
            base = {"criterion_id": r["criterion_id"], "source": r["source"], "version": r["version"],
                    "kind": r["kind"], "verbatim_text": r["verbatim_text"] or None,
                    "line_ids": sorted({ln["line_id"] for m in mols for ln, _ in meds.get(m, ())}),
                    "mol_ids": mols, "names": [meds[m][0][1] for m in mols if m in meds]}
            local = {i: kinds[i] for i in base["line_ids"] if i in kinds}
            if local:
                base["local_lines"] = local
            for k in ("held", "caveat"):
                if r.get(k):
                    base[k] = r[k]
            candidates = [{"mol_id": int(d["mol_id"]), "name": d["molecule"]} for d in r["drugs"]] if start else None
            group = r.get("alert_group") or r["id"]
            if res["status"] == "needs":
                key = (group, tuple(res["needs"]))
                e = needs.get(key)
                if e is None:
                    e = needs[key] = dict(base, rule_ids=[], needs=["needs " + x for x in res["needs"]],
                                          start_criterion=start)
                    if res.get("note"):
                        e["note"] = res["note"]
                e["rule_ids"].append(r["id"])
            elif start:
                e = consider.get(group)
                if e is None:
                    e = consider[group] = dict(base, rule_ids=[], recommendation="consider", candidates=[])
                    if lines_not_checked:
                        e["lines_not_checked"] = "some lines were not checked; one of them may already give this"
                e["rule_ids"].append(r["id"])
                e["candidates"] += [c for c in candidates if c not in e["candidates"]]
            else:
                w = dict(base, rule_id=r["id"], recommendation=res["recommendation"],
                         recommendation_verbatim=r.get("recommendation_verbatim") or None)
                if r["kind"] == "score_sum":
                    w["score_total_lower_bound"] = res["score_total_lower_bound"]
                warnings.append(w)
        return {"warnings": warnings, "consider": list(consider.values()), "needs": list(needs.values()),
                "anticholinergic_burden": acb}

    # ---- allergy
    def _read_allergy(self, text, resolver):
        """-> (dict(text, mols, classes, read_as) or None, [parts not read])"""
        key = class_key(text)
        if key in self.class_keys:
            return {"text": text, "mols": [], "classes": [key]}, []
        if resolver is None:
            return None, [text]
        name = text.strip()
        r = resolver.resolve(name, code=None, form=None, route=None)
        if r.get("status") != "resolved" or not r.get("ingredients"):
            return None, [text]
        got = {"text": text, "mols": sorted({self._m(i["mol_id"]) for i in r["ingredients"]}), "classes": []}
        got["read_as"] = [i.get("name") for i in r["ingredients"]]
        if r.get("spelling_assumed"):
            got["spelling_assumed"] = r["spelling_assumed"]
        return got, [x.get("text") or text for x in r.get("unchecked_parts") or ()]

    def _allergy(self, meds, context, resolver, kinds):
        ctx = context if isinstance(context, dict) else {}
        given = ctx.get("allergies")
        out = {"status": "checked", "alerts": [], "read": [], "not_checked": [], "needs": [], "notes": []}
        if given is None:
            out["status"], out["needs"] = "needs", ["needs allergies"]
            return out
        if not isinstance(given, list):
            out["status"], out["needs"] = "needs", ["needs allergies"]
            out["not_checked"] = ["allergy not checked: the allergy list is not a list"]
            return out
        read = []
        for n, entry in enumerate(given):
            text, reaction = entry, None
            if isinstance(entry, dict):
                text = entry.get("text") or entry.get("substance") or entry.get("name")
                reaction = entry.get("reaction")
                reaction = reaction.strip()[:ALLERGY_TEXT_MAX] if isinstance(reaction, str) else None
            if not isinstance(text, str) or not text.strip():
                out["not_checked"].append("allergy not checked: entry %d is not a name" % (n + 1))
                continue
            if n >= ALLERGIES_MAX or len(text) > ALLERGY_TEXT_MAX:
                out["not_checked"].append("allergy not checked: %s" % text[:ALLERGY_TEXT_MAX])
                continue
            if text.strip().lower() in _NONE_WORDS and not reaction:  # "none" with a reaction is reported
                continue
            got, unread = self._read_allergy(text, resolver)
            out["not_checked"] += ["allergy not checked: %s" % x for x in unread]
            if got:
                if reaction:
                    got["reaction"] = reaction
                read.append(got)
        for a in read:
            mapped = all(k in self.members for k in a["classes"])
            out["read"].append({k: v for k, v in dict(
                a, mol_ids=a["mols"], mols=None, class_members_mapped=mapped if a["classes"] else None).items()
                if v is not None})
            if not mapped:
                out["notes"].append("%s: the members of this class are not mapped; only label statements that name "
                                    "it were matched." % a["text"])
        for mol in sorted(meds):
            for a in read:
                self._match(mol, meds[mol], a, kinds, out)
        out["alerts"].sort(key=lambda x: (GRADE_RANK[x["grade"]], x["mol_id"], x["line_id"], x["allergy"]))
        return out

    def _classes_of(self, mol):
        return {k for k, v in self.members.items() if mol in v}

    def _stands_in(self, a):
        """The classes an allergy entry stands in, with the broader ones: for a listed drug, its classes."""
        got = set(a["classes"])
        for m in a["mols"]:
            got |= self._classes_of(m) | self._was.get(m, set())
        for k in list(got):
            got.update(PARENTS.get(k, ()))
        return got

    def _match(self, mol, held, a, kinds, out):
        listed_mols, listed = set(a["mols"]), set(a["classes"])
        # classes a listed name stands in: its own, those above it, and those of a listed drug
        family = set(listed)
        for k in listed:
            family.update(PARENTS.get(k, ()))
            family.update(c for c, up in PARENTS.items() if k in up)
        for m in listed_mols:
            family |= self._classes_of(m) | self._was.get(m, set())
        stands = self._stands_in(a)
        held = list(held)
        triggered = [h for h in self.held.get(mol, ()) if stands.intersection(h["triggers"])]
        suppressed = {k for h in triggered for k in h["suppress"]}
        lost = set()  # held classes a match was dropped for
        found, negated = [], []  # (grade, basis, fact or None)
        reaction = " ".join((a.get("reaction") or "").lower().split())
        immediate = reaction in IMMEDIATE_REACTIONS
        gated = False  # a contraindication was shown as caution for want of an anaphylactic or immediate reaction
        # without a label sentence a match is never more than caution
        if mol in listed_mols:
            found.append(("caution", "listed_drug", None))
        for k in sorted(listed):
            if k in self._was.get(mol, ()):
                lost.add(k)
            if mol in self.members.get(k, ()):
                found.append(("caution", "member_of_listed_class", None))
        for f in self.facts.get(mol, ()):
            if f["target"] in family or listed_mols.intersection(f["target_mols"]):
                if f["target"] in suppressed and not listed_mols.intersection(f["target_mols"]):
                    lost.add(f["target"])
                    continue
                grade = f["strength"]
                if f.get("immediate_only") and grade == "contraindicated" and not immediate:
                    grade, gated = "caution", True
                (negated if f["negated"] else found).append((grade, "statement_of_prescribed_drug", f))
        for m in sorted(listed_mols - {mol}):  # the listed drug's own label names the prescribed drug or its class
            for f in self.facts.get(m, ()):
                if f["negated"]:
                    continue
                if mol in f["target_mols"]:
                    found.append(("caution", "statement_of_listed_drug", f))
                elif f["target"] in suppressed or f["target"] in self._was.get(mol, ()):
                    lost.add(f["target"])
                elif mol in self.members.get(f["target"], ()):
                    found.append(("caution", "statement_of_listed_drug", f))
        if mol not in listed_mols and (lost or triggered):  # said even when a label sentence also alerts
            classes = sorted(lost | {h["class"] for h in triggered})
            for ln, name in held:
                out["not_checked"].append("allergy not checked for this class: %s and %s on line %s (%s)"
                                          % (a["text"], name, ln["line_id"], ", ".join(classes)))
        if not found:
            shared = sorted(k for m in listed_mols for k in self._classes_of(m) & self._classes_of(mol)
                            if k not in suppressed)
            for ln, name in held:
                if shared:
                    out["notes"].append("line %s, %s: same class (%s) as the listed %s; no consensus statement, so "
                                        "no alert." % (ln["line_id"], name, ", ".join(sorted(set(shared))), a["text"]))
                for _, _, f in negated:
                    out["notes"].append("line %s, %s and %s: a label states no cross-sensitivity: %s"
                                        % (ln["line_id"], name, a["text"], f["sentence"]))
            return
        found.sort(key=lambda x: (GRADE_RANK[x[0]], x[2] is None))
        statements = []
        for grade, basis, f in found:
            if f is not None:
                s = {"grade": grade, "basis": basis, "cross_reactive_with": f["as_written"],
                     "sentence": f["sentence"], "section": f["section"], "doc_id": f["doc_id"], "url": f["url"],
                     "effective_date": f["effective_date"]}
                if s not in statements:
                    statements.append(s)
        best = next((s for s in statements if s["grade"] == found[0][0]), statements[0] if statements else None)
        for ln, name in held:
            alert = {"line_id": ln["line_id"], "mol_id": mol, "name": name, "allergy": a["text"],
                     "grade": found[0][0], "basis": sorted({b for _, b, _ in found}),
                     "sentence": best["sentence"] if best else None, "statements": statements}
            if gated and alert["grade"] == "caution":
                alert["note"] = NOTE_OTHER if reaction else NOTE_UNKNOWN
            if "reaction" in a:
                alert["reaction"] = a["reaction"]
            if alert["sentence"] is None:  # no label sentence is held: say what the match rests on
                alert["note"] = NOTE_LISTED if "listed_drug" in alert["basis"] else NOTE_CLASS
                alert["class_basis"] = {
                    "rests_on": "the medicine itself is listed" if "listed_drug" in alert["basis"]
                    else "class membership held in the V4 data pack; no label sentence",
                    "classes": sorted(k for k in listed if mol in self.members.get(k, ())),
                    "data_pack": self.table_id, "content_sha256": self.content_sha256}
            if negated:
                alert["no_cross_sensitivity_statements"] = [f["sentence"] for _, _, f in negated]
            if ln["line_id"] in kinds:
                alert["local_kind"] = kinds[ln["line_id"]]
            out["alerts"].append(alert)

    # ---- pregnancy, lactation, paediatric, geriatric statements
    def _population(self, meds, p, kinds):
        out = {"status": "checked", "alerts": [], "advice": [], "needs": [], "not_held": [], "not_checked": []}
        if self.population is None:
            out["status"] = "layer_not_present"
            return out
        age, male = p.get("age_years"), p.get("sex") == "male"
        for mol in sorted(meds):
            sts = self.population.get(mol, ())
            asked = [pop for pop, yes in (("pregnancy", p.get("pregnant") is True),
                                          ("lactation", p.get("lactating") is True),
                                          ("paediatric", age is not None and age < ADULT_AGE),
                                          ("geriatric", age is not None and age >= OLDER_AGE)) if yes]
            for ln, name in meds[mol]:
                said = set()  # populations this line got a statement or a "needs" for
                waiting = {}
                for s in sts:
                    pop, q = s["population"], s["qualifier"]
                    need, how = None, "applies"
                    if pop in ("pregnancy", "lactation"):
                        field = "pregnant" if pop == "pregnancy" else "lactating"
                        v = p.get(field)
                        if v is False or (v is None and male):
                            continue
                        if v is None:
                            need = field
                        elif q:
                            t = trimesters(q) if pop == "pregnancy" else None
                            if t is None:
                                how = "check_sentence"
                            elif p.get("trimester") is None:
                                how = "needs_trimester"
                            elif p["trimester"] not in t:
                                continue
                    else:
                        if age is None:
                            need = "age"
                        elif (age >= ADULT_AGE) if pop == "paediatric" else (age < OLDER_AGE):
                            continue
                        elif q:
                            m = age_matches(q, age)
                            if m is False:
                                continue
                            if m is None:
                                how = "check_sentence"
                    said.add(pop)
                    if s["statement"] == "check_sentence" and how == "applies":
                        how = "check_sentence"  # a conditional contraindication: the condition is not tested
                    if need:
                        waiting.setdefault((pop, need), []).append(s)
                        continue
                    e = {"line_id": ln["line_id"], "mol_id": mol, "name": name, "applicability": how}
                    e.update({k: v for k, v in s.items() if k != "qualifier"})
                    if how == "needs_trimester":
                        e["needs"] = ["needs trimester"]
                        out["needs"].append({"line_id": ln["line_id"], "mol_id": mol, "name": name,
                                             "population": pop, "needs": ["needs trimester"],
                                             "fact_ids": [s["fact_id"]]})
                    if ln["line_id"] in kinds:
                        e["local_kind"] = kinds[ln["line_id"]]
                    out["alerts" if s["statement"] in ("contraindicated", "check_sentence") else "advice"].append(e)
                for (pop, need), held in sorted(waiting.items()):
                    out["needs"].append({
                        "line_id": ln["line_id"], "mol_id": mol, "name": name, "population": pop,
                        "needs": ["needs " + need], "statements": len(held),
                        "fact_ids": [s["fact_id"] for s in held],
                        "contraindicated_sentences": [s["sentence"] for s in held
                                                      if s["statement"] in ("contraindicated", "check_sentence")]})
                for pop in asked:  # nothing silent: asked about, and no statement held that applies
                    if pop not in said:
                        out["not_held"].append({"line_id": ln["line_id"], "mol_id": mol, "name": name,
                                                "population": pop, "note": "no statement held: %s" % name})
        return out
