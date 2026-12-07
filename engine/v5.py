"""V5 layer: supplement, herbal, homoeopathic, cosmetic, device and listed-composition product lines.

Additive: the interaction lists of the answer are not changed or removed. Everything here is a lookup in the V5 data
pack (ddipack/v5data.py) and in the loaded table. A line this layer cannot read is named as not checked.

Grades of facts held in the pack:
  label or regulator monograph   the grade the quoted statement supports
  clinical study                 moderate or major, as the quote supports
  case report                    at most moderate, action monitor
  laboratory, animal, traditional or computer prediction
                                 at most minor; moderate only with a narrow-margin partner; marked predicted
  no evidence                    never graded
"""
import re
import unicodedata

from . import caps
from . import v5_rules as R
from .core import line_excluded, methotrexate_low_dose, _DDCI_WORDS

GRADE_RANK = {"contraindicated": 0, "major": 1, "moderate": 2, "minor": 3}
WEAK = ("in_vitro_or_animal", "in_silico", "traditional_text")
PREDICTED_TEXT = "predicted, weak evidence"
EVIDENCE_MAX = 4
CHOICES_MAX = 12

A1 = "read: no pharmacological interaction expected: diluted beyond molecular presence"
A2 = "read: check the source substance as herb or mineral"
A3 = "unknown: potency or composition not stated"
ASSUMES = "assumes the stated potency is accurate"
# must equal the lists used when the pack is built (tools/mkpack.py)
_LOOSE_STRENGTH = re.compile(r"\d+(?:mg|mcg|gm|g|ml|iu|k|%)|x|\d+x\d+|1|2|3")
LOOSE_FORM_WORDS = {"tablet", "tablets", "tab", "tabs", "capsule", "capsules", "cap", "caps", "softgel", "soft", "gel", "syrup",
                    "drops", "oil", "sachet", "powder", "suspension", "liquid", "ds", "forte", "plus"}
LOOSE_MAKER_WORDS = {"himalaya", "dabur", "zandu", "baidyanath", "patanjali", "charak", "organic", "india", "kerala",
                     "ayurveda", "sri", "vicco", "hamdard", "dr", "sbl", "mankind", "cipla", "sun", "lupin", "abbott",
                     "alkem", "intas", "torrent", "zydus", "usv", "mylan", "ipca", "emcure", "glenmark", "micro", "labs",
                     "pharma", "healthcare"}
VARIANT_WORDS = frozenset("plus forte ds sp mr sr er xr xl cv mf trio triple max d dx dm dsr lc fort extra".split())
NOT_PATTERN_KEYS = {"calcium", "calcium_carbonate", "iron", "magnesium", "magnesium_antacid", "zinc", "selenium", "iodine",
                    "potassium", "chromium", "biotin", "vitamin_a", "beta_carotene", "vitamin_b6", "vitamin_c",
                    "vitamin_d", "calcitriol", "vitamin_e", "vitamin_k", "folate"}
NO_FINDING = "No finding means no interaction recorded, never safe."
# this text travels with every answer to whoever shows it to a clinician
CAVEAT = ("Product compositions come from retailer or manufacturer listings, which are not labels: check the pack. "
          "\"Not a medicine\" (N) and \"no pharmacological interaction expected\" (A1) are not a statement of safety. "
          "No finding is not a statement of safety. Not covered: additive duplicates across lines (vitamin D, vitamin A, iron, "
          "potassium, calcium), biotin laboratory interference beyond the listed fact, vaccines and biologics, the dose "
          "of a herb or supplement when it is not written.")
DRUG_ATC = ("D01", "D06", "D07", "D08AG", "D10AD", "M01", "M02", "C05B", "G03", "N07BA", "P03", "R01A", "R03", "N01B",
            "J01", "J02")


def not_loaded():
    """The "v5" object of an answer when the service started without the V5 data pack: nothing was checked."""
    return {"status": "layer_not_present", "lines": [], "alerts": [], "information": [], "warnings": [],
            "alcohol": [], "conditional": [], "suppressed": [], "table_alerts": [], "allergy_restored": [],
            "not_checked": [], "merged_with_base": [],
            "caveat": CAVEAT,
            "notes": ["The V5 data pack is not loaded: no product, herbal or homoeopathy check was made."]}


_ALCOHOL = re.compile(r"(alcohol|ethanol|ethyl alcohol|rectified spirit|alcohol \(.*\)|alcohol (in|content).*)")


_ZINC_CALX = frozenset(("yashada", "yasad", "jasad", "bhasma", "bhasm"))
_IMIDAZOLE_LOCAL = re.compile(r"\b(gel|cream|ointment|lotion|vaginal|ovules?|pessar\w+|pv|\d(?:\.\d+)? ?%)\b")


_NONSOLID_WORDS = re.compile(r"\b(ors|oral rehydration|rehydration|powder for (?:oral )?solution|sachets?|syrup|oral solution|"
                             r"solution|suspension|drops?|liquid|elixir|mixture)\b")
_INJ_WORDS = re.compile(r"\b(inj\w*|infusion|iv|i v|intravenous|saline|dextrose|ringer\w*|ns|dns|rl)\b")


def written_form(texts):
    """A form read from the words of the request line itself (not from a product match): "oral solution" for ORS,
    powders and sachets (taken as solutions), syrups, solutions, suspensions, drops; "injection" for IV fluids. Else None."""
    t = " ".join(re.sub(r"[^a-z0-9]+", " ", (x or "").lower()) for x in texts)
    t = " ".join(t.split())
    if _INJ_WORDS.search(t):
        return "injection"
    if _NONSOLID_WORDS.search(t):
        return "oral solution"
    return None


def _summary_for(summary, group, partner):
    """a fact written about warfarin that reaches another oral anticoagulant by group membership says the
    partner's own name in its summary (the quote stays the warfarin quote)."""
    if group == "oral vka" and partner and partner.lower() != "warfarin":
        return re.sub(r"\bwarfarin\b", partner, summary, flags=re.I)
    return summary


def _tidy(name):
    return " ".join((name or "").split())


class Layer:
    def __init__(self, data, resolver, engine):
        self.table_id, self.content_sha256 = data.get("table_id"), data.get("content_sha256")
        self.resolver, self.engine = resolver, engine
        self.products, self.aliases, self.triage = data["products"], data["aliases"], data["triage"]
        self.substances = [(k, [re.compile(p) for p in v]) for k, v in sorted(data["substances"].items())]
        self._free = [(k, [re.compile(r"(?<![a-z0-9])(?:%s)(?![a-z0-9])" % re.sub(r"^\^|\$$", "", p)) for p in v])
                      for k, v in sorted(data["substances"].items())]
        self.remedies, self.homeo_products = data["remedies"], data["homeo_products"]
        self.tinctures, self.homeo_quotes = data["tinctures"], data["homeo_quotes"]
        self.predicted = data["predicted"]
        self.cautions = data["cautions"]
        self.warn_names = [(w["kind"], R.name_regex(w["name"]), {k: w[k] for k in ("quote", "url", "date_fetched",
                           "evidence_level", "basis") if k in w}) for _, w in sorted(data["warn_names"].items())]
        self.loose = data["loose_aliases"]
        self._restores = data["allergy_restores"]
        self._names = {}  # ingredient name -> resolution; only names held in the pack are ever cached
        self._atc = getattr(engine, "mol_atc", {})
        molname = {int(m): (n or "").lower() for m, n in engine.mol_names.items()}
        by_name = {}
        for m, n in molname.items():
            by_name.setdefault(n, set()).add(m)
        self.unmatched_partners = []

        def named(n):
            hit = set(by_name.get(n, ()))
            r = self._lookup(n)
            if r and len(r) == 1:
                hit.add(r[0][0])
            return hit

        def spec(prefixes, names, exclude=()):
            hit = {m for m, codes in self._atc.items() if any(c.startswith(p) for c in codes for p in prefixes)}
            for n in names:
                hit |= named(n)
            for n in exclude:  # a member by ATC code that is not a member of the group (glucosamine is not an NSAID)
                hit -= named(n)
            return hit

        groups = {g: spec(v["atc"], v["names"], v.get("exclude") or ()) for g, v in data["groups"].items()}
        # a fact that names warfarin also covers acenocoumarol (group oral_vka, membership INFERRED)
        name_groups = {v["for_name"]: g for g, v in data["groups"].items() if v.get("for_name")}
        self.narrow = spec(data["narrow"]["atc"], data["narrow"]["names"])
        self.group_mols = groups
        self.facts = {}
        for f in data["facts"]:
            partners = {}
            for p in f["partners"]:
                if p.startswith("group:"):
                    for m in groups[p[6:]]:
                        partners.setdefault(m, p[6:].replace("_", " "))
                else:
                    hit = named(p)
                    if not hit:
                        self.unmatched_partners.append(p)
                    for m in hit:
                        partners.setdefault(m, None)
                    if p in name_groups:
                        for m in groups[name_groups[p]]:
                            partners.setdefault(m, name_groups[p].replace("_", " "))
            if not partners:
                continue
            unless = set()
            for p in f.get("unless") or ():
                unless |= named(p)
            g = dict(f, partner_mols=partners, unless_mols=unless, cond_partner=f.get("cond_partner"))
            for s in f["substances"]:
                self.facts.setdefault(s, []).append(g)
        self._disulfiram = named("disulfiram")
        self._metronidazole, self._tinidazole = named("metronidazole"), named("tinidazole")
        self._other_imidazole = named("ornidazole") | named("secnidazole")
        self._diazepam = named("diazepam")
        self._aspirin = named("aspirin") | named("acetylsalicylic acid")
        self._mol_by_name = by_name
        self._restore_mols = []
        for r in self._restores:
            self._restore_mols.append(named(r["medicine"]))
        self._cns = groups.get("cns_depressant", set()) | self._diazepam  # list lives in the pack groups

    # ---- names
    def _lookup(self, name):
        """A name -> [(mol_id, name, has_pairs)] only when the table's resolver reads the whole of it without any
        assumption; else None."""
        r = self.resolver.resolve(name, code=None, form=None, route=None)
        if r.get("status") != "resolved" or r.get("spelling_assumed") or r.get("unchecked_parts"):
            return None
        ings = r.get("ingredients") or []
        if not ings or len(ings) > 3:
            return None
        return [(int(i["mol_id"]), i.get("name"), i.get("has_pairs") is not False) for i in ings]

    @staticmethod
    def _b3(name):
        """Names for vitamin B3: "vitamin B3", nicotinamide, niacinamide -> nicotinamide; only niacin / nicotinic acid -> niacin;
        both named, or neither said clearly -> None (not mapped, read in part with a note)."""
        low = name.lower()
        amide = re.search(r"nicotinamide|niacinamide|vitamin b[- ]?3\b", low)
        acid = re.search(r"\bniacin\b(?!amide)|nicotinic acid", low)
        if amide and acid:
            return "both"
        if re.search(r"vitamin b[- ]?3\b", low) and not re.search(r"nicotin|niacin", low):
            return "nicotinamide"
        if amide:
            return "nicotinamide"
        if acid:
            return "niacin"
        return None

    def resolve_name(self, name):
        b3 = self._b3(name)
        if b3 == "both":
            return None  # niacin and niacinamide are different medicines: a name that says both is not mapped
        if b3:
            if name not in self._names:
                self._names[name] = self._lookup(b3)
            return self._names[name]
        if name not in self._names:
            tries = [name, re.sub(r"\([^)]*\)", " ", name)]
            tries += re.findall(r"\(([^()]{3,})\)", name)
            tries += [re.sub(r"(?i)\b(i\.?p\.?|b\.?p\.?|u\.?s\.?p\.?|monohydrate|dihydrate|heptahydrate|anhydrous|"
                             r"extract|powder|dry)(?![a-z])", " ", tries[1])]
            tries += [tries[-1].replace("sulphate", "sulfate").replace("Sulphate", "Sulfate")]
            got = None
            for t in tries:
                t = _tidy(t).strip(" ,.-")
                if len(t) >= 3:
                    got = self._lookup(t)
                    if got:
                        break
            self._names[name] = got
        return self._names[name]

    _FORM_PACK_WORDS = frozenset(
        "prefilled pre filled pfs syringe syringes patch patches transdermal tts syrup syrups solution oral ointment "
        "injection injectable inj suspension drops drop cream gel lotion tablet tablets tab tabs capsule capsules cap caps "
        "eye ear nasal spray pen cartridge vial ampoule ampule sachet powder shampoo soap lotion paint".split())
    # a skin product whose only table molecule has no interaction data (an emollient, a herbal extract) is a cosmetic line
    _SKIN_FORM_WORDS = frozenset("cream gel lotion ointment shampoo soap paint".split())
    _STRENGTH_WORD = re.compile(r"\d[\d.,]*(?:mg|mcg|ug|g|gm|ml|iu|units?|%|mcg/hr|/hr|/h)?|mcg|mg|iu|hr|h|ml|per")

    def drug_by_words(self, text):
        """a line the table did not resolve that still names a drug the table reads once form, pack and
        strength words are removed ("Enoxaparin 40mg Prefilled Syringe", "Fentanyl patch 25 mcg", "Cremaffin Liquid
        Paraffin Syrup"). -> (name, got) or None. Only a pharmaceutical form or pack word in the line allows the
        shorter-phrase search (so a cosmetic name is never cut into a drug)."""
        words = re.sub(r"[^a-z0-9/%.]+", " ", unicodedata.normalize("NFKC", text or "").casefold()).split()
        words = self._drop_negated(words)
        has_form = any(w in self._FORM_PACK_WORDS for w in words)
        core = [w for w in words if w not in self._FORM_PACK_WORDS and not self._STRENGTH_WORD.fullmatch(w)]
        if not core or not has_form:
            return None
        whole = " ".join(core)
        got = self._lookup(whole)
        if got:
            return whole, got
        for n in range(min(3, len(core) - 1), 0, -1):
            for i in range(len(core) - n + 1):
                part = " ".join(core[i:i + n])
                if len(part.replace(" ", "")) >= 6:
                    got = self._lookup(part)
                    if got:
                        return part, got
        return None

    _SAYS_LOCAL = re.compile(r"\b(?:topical|solution for (?:the )?skin|skin solution|lotion|gel|cream|ointment|spray|"
                             r"patch(?:es)?)\b")
    _SAYS_SKIN = re.compile(r"\b(?:topical|skin|lotion|cream|ointment)\b")

    def _word_path_local(self, shown, mol_ids):
        """is a word-path line a local product by what it says? The base cap's own test is used on the
        line's own words, without a form guessed from a word like "solution". A brand written without a form word
        ("Dynapar QPS solution") is local when every formulary item that starts with the brand words is a topical one."""
        t = " ".join(re.sub(r"[^a-z0-9]+", " ", shown.casefold()).split())
        if self._SAYS_LOCAL.search(t):
            return caps.topical_line([t], "topical" if self._SAYS_SKIN.search(t) else None, mol_ids)
        core = [w for w in t.split() if w not in self._FORM_PACK_WORDS and not self._STRENGTH_WORD.fullmatch(w)
                and not w.isdigit()]
        if len(core) < 2:
            return False
        key = " ".join(core)
        items = [it for k, v in self.resolver.item_text.items() if k == key or k.startswith(key + " ") for it in v]
        if not items or any(it.route != "topical" for it in items):
            return False
        return caps.topical_line([t], "topical", mol_ids)

    def substance_keys(self, *names):
        out = set()
        for n in names:
            low = _tidy(n).lower()
            if low:
                out.update(k for k, rxs in self.substances if any(rx.search(low) for rx in rxs))
        return out

    # only "<herb> free", "no <herb>", "non-<herb>" and "without <herb>", next to the herb itself, negate it;
    # "alcohol free St John's wort", "sugar free ...", "non-GMO garlic", "non drowsy ginger" still name the herb
    _NEG_BEFORE = re.compile(r"(?<![a-z0-9'])(?:no|non|without)[\s-]+$")
    _NEG_AFTER = re.compile(r"^[\s-]*free\b")
    _NEG_WORDS = frozenset(("no", "non", "without"))
    _DGL = re.compile(r"deglycyrrhiz\w*|(?<![a-z0-9])dgl(?![a-z0-9])")
    _LICORICE_WORD = re.compile(r"^(?:glycyrrhiz\w*|li(?:c|qu)orice|mulethi|mulhatti|yashtimadhu|jethimadh)$")

    def _drop_negated(self, words):
        """on the drug-by-words path: the word before "free" ("licorice free", "alcohol free") and the word after
        "no", "non" or "without" are not read as a drug; with DGL (deglycyrrhizinated) the licorice words are not read."""
        out, skip = [], set()
        for i, w in enumerate(words):
            if w == "free" and i > 0:
                skip |= {i - 1, i}
            elif w in self._NEG_WORDS and i + 1 < len(words):
                skip |= {i, i + 1}
            elif w.startswith("non-") and len(w) > 4:
                skip.add(i)
        dgl = any(self._DGL.search(w) for w in words)
        return [w for i, w in enumerate(words) if i not in skip and not (dgl and (self._LICORICE_WORD.match(w)
                                                                                    or self._DGL.search(w)))]

    def _free_keys(self, text):
        """Substance keys read from the words of a line: herbs and supplements the table does not read.
        Minerals and vitamins are left to the table's own reading. Also "licorice free", "no St John's wort" and
        deglycyrrhizinated licorice (DGL) do not name the substance."""
        low = unicodedata.normalize("NFKC", text or "").casefold()
        low = re.sub(r"[^a-z0-9'’. ]+", " ", low).replace("’", "'")
        out = set()
        b3 = self._b3(text or "")
        if b3 in ("niacin", "nicotinamide"):
            out.add(b3)
        for k, pats in self._free:
            if k in NOT_PATTERN_KEYS or k in ("niacin", "nicotinamide"):
                continue
            if k == "licorice" and self._DGL.search(low):
                continue
            for rx in pats:
                if any(not (self._NEG_BEFORE.search(low[:m.start()]) or self._NEG_AFTER.match(low[m.end():]))
                       for m in rx.finditer(low)):  # negated only by the herb's own "free" / "no" / "non" / "without"
                    out.add(k)
                    break
        return out

    def find_product(self, texts):
        """-> (record, strength words written after the product name, how) or (None, "", None).
        how: "exact" (the listed string or its brand part) or "inferred" (matched on spacing, maker, dosage-form or
        strength words; a unique listed brand only, never one of several)."""
        for text in texts:
            if not text:
                continue
            for k, dropped in R.key_choices(text):
                k = self.aliases.get(k, k)
                if k in self.products:
                    return self.products[k], dropped, "exact"
        for text in texts:
            forms = self._loose_forms(text)
            words = set(R.key(re.sub(r"\([^)]*\)", " ", (text or "").split(" | ", 1)[0])).split())
            for form in forms:
                hit = self.loose.get(form)
                if hit not in self.products:
                    continue
                # a loose key never adds an ingredient the line does not name. A listed product with a variant
                # word the line does not carry (Plus, Forte, DS, SP, MR ...) is never picked for a line without it.
                extra = set(R.key(self.products[hit]["products"][0]["name"]).split()) - words
                if extra & VARIANT_WORDS:
                    continue
                # the iron brands read from a quoted page: a line that says tablet never takes the composition quoted for a capsule (and the reverse)
                if self._IRON_FAMILY.match(self.products[hit]["products"][0]["name"]) and \
                        self._solid_form_conflict(text, self.products[hit]["products"][0]["name"]):
                    continue
                # the line is the whole brand name of a branded multi-ingredient product of the brand table
                # (spacing, maker and dosage-form words aside: "Gasex", "Septilin", "Himalaya Gasex Tablet"): an exact
                # brand match. A line of one core word that matches no such brand row ("Dura", "Gaba", "Cinn",
                # "Candid") is never picked.
                if self._whole_brand(text, self.products[hit]):
                    return self.products[hit], "", "exact"
                if len([w for w in words if w not in LOOSE_FORM_WORDS and not _LOOSE_STRENGTH.fullmatch(w)]) < 2:
                    continue
                return self.products[hit], "", "inferred"
        return None, "", None

    _IRON_FAMILY = re.compile(r"(?:dexorange|haem ?up|ferium|livogen)\b", re.I)

    @staticmethod
    def _solid_form_conflict(text, name):
        """True when the line names one solid oral form (tablet or capsule) and the listed product the other."""
        def forms(x):
            ws = set(re.sub(r"[^a-z0-9 ]+", " ", (x or "").lower()).split())
            return ({"tablet"} if ws & {"tab", "tabs", "tablet", "tablets"} else set()) | \
                   ({"capsule"} if ws & {"cap", "caps", "capsule", "capsules"} else set())
        a, b = forms(text), forms(name)
        return bool(a) and bool(b) and not a & b

    @classmethod
    def _whole_brand(cls, text, rec, by_string=True):
        """True when the line's core words (maker, dosage-form and strength words dropped) are the core words of the
        record's own brand string (by_string) or of the name of the product it maps to, and the record is one unambiguous
        product of two or more ingredients."""
        prods = rec.get("products") or ()
        if rec.get("ambiguous") != "no" or len(prods) != 1 or len(prods[0].get("ingredients") or ()) < 2:
            return False

        def core(x):
            base = re.sub(r"\([^)]*\)", " ", (x or "").split(" | ", 1)[0])
            ws = re.sub(r"[^a-z0-9 ]+", " ", R.key(base)).split()
            # a variant word (Plus, Forte, DS ...) is part of the brand name here, never dropped
            return [w for w in ws if (w not in LOOSE_FORM_WORDS or w in VARIANT_WORDS) and w not in LOOSE_MAKER_WORDS
                    and not _LOOSE_STRENGTH.fullmatch(w)]
        mine = core(text)
        return bool(mine) and mine == core(rec.get("string") if by_string else prods[0].get("name"))

    @staticmethod
    def _loose_forms(text):
        """Spacing, maker, dosage-form and strength words dropped; must equal the build's loose_forms()."""
        base = re.sub(r"\([^)]*\)", " ", (text or "").split(" | ", 1)[0])
        words = re.sub(r"[^a-z0-9 ]+", " ", R.key(base)).split()
        core = [t for t in words if t not in LOOSE_FORM_WORDS and not _LOOSE_STRENGTH.fullmatch(t)]
        out = []
        for ws in (core, [t for t in core if t not in LOOSE_MAKER_WORDS]):
            if ws:
                out += [" ".join(ws), "".join(ws)]
        return [o for o in dict.fromkeys(out) if len(o.replace(" ", "")) >= 4]

    def _triage(self, texts):
        for text in texts:
            if text:
                for k, _ in R.key_choices(text):
                    if k in self.triage:
                        return self.triage[k]
        return {}

    # ---- one line
    def _ingredient(self, name, botanical=None, strength=None, unit=None, source=None):
        if _ALCOHOL.fullmatch(_tidy(name).lower()):  # alcohol listed in a product is a flag, never a pair of the table
            d = {"name": name, "mols": [], "substances": [], "coverage": "alcohol_flagged", "alcohol": True}
            if strength:
                d["strength"], d["unit"] = strength, unit
            if source:
                d["source"] = source
            return d
        got = self.resolve_name(name)
        if not got and botanical:
            got = self.resolve_name(botanical)
        keys = self.substance_keys(name, botanical or "", *[g[1] or "" for g in got or ()])
        if got and any(g[2] for g in got):
            coverage = "checked"
        elif keys & set(self.facts):
            coverage = "checked_facts_only"
        elif got:
            coverage = "no_interaction_data"
        else:
            coverage = "not_covered"
        d = {"name": name, "mols": [{"mol_id": m, "name": n} for m, n, _ in got or ()], "substances": sorted(keys),
             "coverage": coverage}
        if self._b3(name) == "both":
            d["note"] = "niacin or niacinamide not stated: not mapped"
        if botanical:
            d["botanical"] = botanical
        if strength:
            d["strength"], d["unit"] = strength, unit
        if source:
            d["source"] = source
        return d

    def _read_product(self, rec, dropped, how="exact", whole=False):
        """-> (line fields, ingredients). Ingredients of an ambiguous product that are not in every listed product carry
        `only_if`: the names of the products that hold them."""
        products = rec["products"]
        seen, order = {}, []
        for n, p in enumerate(products):
            inferred = p["confidence"] in ("inferred", "from_string") or how == "inferred"
            for i in p["ingredients"]:
                show = p["confidence"] in ("exact_product", "listed_product") and rec["ambiguous"] == "no" \
                    and not dropped
                x = self._ingredient(i["name"], i.get("botanical"), i.get("strength") if show else None,
                                     i.get("unit") if show else None,
                                     {k: i[k] for k in ("quote", "url", "date", "level") if i.get(k)})
                ident = tuple(sorted(m["mol_id"] for m in x["mols"])) or (R.key(i["name"]),)
                if ident not in seen:
                    seen[ident] = (x, {})
                    order.append(ident)
                seen[ident][1][n] = inferred
        ings = []
        for ident in order:
            x, where = seen[ident]
            if rec["ambiguous"] == "ingredients" and len(where) < len(products):
                x["only_if"] = sorted({products[n]["name"] for n in where})[:CHOICES_MAX]
            if all(where.values()):
                x["inferred"] = True
            ings.append(x)
        conf = sorted({p["confidence"] for p in products})
        caveats = []
        if rec["ambiguous"] == "ingredients":
            caveats.append("ambiguous: several products; none is picked")
        elif rec["ambiguous"] == "strength":
            caveats.append("several strengths listed; no strength is asserted")
        if "same_brand_other_strength" in conf:
            caveats.append("listing is the same brand at another strength; strength not asserted")
        if "from_string" in conf or ("inferred" in conf and not (whole and how == "exact")):
            # a line that is the whole brand name of an unambiguous listed product is an exact brand match
            caveats.append("product match inferred, not exact")
        if how == "inferred":
            caveats.append("product name matched on spacing, maker, dosage-form or strength words: inferred, not exact")
        if any(p.get("partial") for p in products):
            caveats.append("composition is partial: ingredients not listed here were not checked")
        caveats += rec.get("notes") or []
        names = [p["name"] for p in products]
        line = {"source": "product listing", "confidence": conf, "ambiguous": rec["ambiguous"],
                "products": names[:CHOICES_MAX], "products_total": len(names), "caveats": caveats,
                "form": products[0].get("form") or None}
        forms = {p.get("form") or "" for p in products}
        if len(forms) != 1:
            line["form"] = None
        return line, ings

    # ---- homoeopathy
    def _alcohol(self, h, line_id, product_pct):
        pot_q = any(p == "Q" for p, _ in h.get("potencies") or ())
        if h.get("alcohol_free") or h.get("topical") or (h.get("solid") and not h.get("product")):
            return None
        if not (product_pct or pot_q or h.get("liquid") or h.get("product")
                or (R.MAKERS.search(h["text"]) and h.get("potencies") and not h.get("topical"))):
            return None
        if product_pct:
            pct, basis = product_pct["value"], "manufacturer product page"
        else:
            pct, basis = None, None
            if pot_q and len(h["remedies"]) == 1:
                t = self.tinctures.get(h["remedies"][0]["name"])
                if t:
                    pct, basis = "%s-%s%% v/v" % (t["low"], t["high"]), "textbook transcription of HPI, unverified"
        return {"line_id": line_id, "contains_alcohol": True,
                "percentage": pct or "contains alcohol, percentage not recorded", "basis": basis, "co_medication": []}

    def _homeo_line(self, h, line_id):
        p = h.get("product")
        line = {"class": "homoeopathic"}
        ings, alcohol_pct = [], None
        if p:
            alcohol_pct = p.get("alcohol")
            line["source"] = "manufacturer or retailer page"
            line["evidence"] = p["evidence"]
            line["caveats"] = ["composition is partial or not on file: only the substances listed here were checked"]
            if p["answer"] == "A2":
                answer = "A2"
                ings = [self._ingredient(s) for s in p["substances"]]
            else:
                answer = "A3"
        elif h.get("formula") and not h["remedies"]:
            answer = "A3"
        elif h.get("formula") and re.search(r"\b(five phos|bio ?combination)\b", h["text"]):
            answer = "A3"
        elif not h["potencies"] or (not h["remedies"] and not h.get("table_read")):
            answer = "A3"
        elif all(c == "ultra" for _, c in h["potencies"]):
            answer = "A1"
        else:
            answer = "A2"
            for r in h["remedies"]:
                x = self._ingredient(r["substance"])
                x["remedy"] = r["name"]
                if r.get("toxic"):
                    x["toxic_source"] = True
                if r.get("note"):
                    x["note"] = r["note"]
                if x["coverage"] == "not_covered":
                    x["note"] = "unknown: source substance not covered"
                ings.append(x)
        line["answer"] = answer
        line["message"] = {"A1": A1, "A2": A2, "A3": A3}[answer]
        notes = []
        if answer == "A1":
            notes.append(ASSUMES)
        if answer == "A2":
            notes.append(NO_FINDING)
            if h.get("topical"):
                notes.append("topical; systemic exposure not assessed")
            if any(x.get("toxic_source") for x in ings):
                notes.append("toxic source substance")
        line["potencies"] = [t for t, _ in h.get("potencies") or ()]
        line["notes"] = notes
        line["remedies"] = [r["name"] for r in h["remedies"]]
        return line, ings, self._alcohol(h, line_id, alcohol_pct)

    def _co_medication(self, alc, others):
        """others: [(line_id, mol_id, name, local)]"""
        q = self.homeo_quotes

        def add(lid, name, grade, text, ids, inferred=False):
            x = {"with_line": lid, "with": name, "grade": grade, "action": "avoid", "text": text,
                 "evidence": [q[i] for i in ids if i in q]}
            if inferred:
                x["inferred"] = "extension of the quoted statement to this medicine is inferred"
            if x not in alc["co_medication"]:
                alc["co_medication"].append(x)

        known_volume = bool(alc.get("volume_known"))
        for lid, m, name, local, imi_local in others:
            if m in self._disulfiram:
                add(lid, name, "major", "ALCOHOL WARNING: product contains alcohol; disulfiram reaction possible "
                    "(also if disulfiram was stopped within 14 days)", ("A1", "A2", "A3"))
            elif m in self._metronidazole | self._tinidazole | self._other_imidazole:
                # topical or vaginal metronidazole (or another imidazole not sourced here) is review, not major
                if local or imi_local or m in self._other_imidazole:
                    x = {"with_line": lid, "with": name, "grade": None, "action": "review",
                         "text": "alcohol with this medicine in this form: not sourced here, not cleared",
                         "evidence": []}
                    alc["co_medication"].append(x)
                elif m in self._metronidazole:
                    add(lid, name, "major", "avoid alcohol during metronidazole and for 3 days after", ("A4",))
                else:
                    add(lid, name, "major", "avoid alcohol during tinidazole and for 3 days after", ("A6",))
            elif m in self._cns and not local:
                # sedatives (diazepam too) are information unless an alcohol volume is known
                if known_volume:
                    add(lid, name, "moderate", "alcohol adds to sedation", ("A7",), True)
                else:
                    x = {"with_line": lid, "with": name, "grade": "information", "action": "note",
                         "text": "alcohol adds to sedation; the amount of alcohol taken with this product is not known "
                                 "(a few drops of a tincture are a small amount)",
                         "evidence": [q[i] for i in ("A7",) if i in q],
                         "inferred": "extension of the quoted statement to this medicine is inferred"}
                    if x not in alc["co_medication"]:
                        alc["co_medication"].append(x)

    # ---- the whole request
    def _allergy_restored(self, layers, context, held, v4):
        """gold4 restores (class membership / cross-reactivity statements, label quotes) as alerts for the lines of this
        request, only for allergies the V4 layer reads and only where V4 gave no alert for the same line and allergy.
        layers: the V4 Layers object; v4: the V4 answer."""
        given = context.get("allergies") if isinstance(context, dict) else None
        if layers is None or not isinstance(given, list):
            return []
        have = {(a.get("line_id"), a.get("mol_id"), a.get("allergy")) for a in
                ((v4 or {}).get("allergy") or {}).get("alerts") or ()}
        out = []
        for entry in given[:100]:
            text = entry.get("text") or entry.get("substance") or entry.get("name") if isinstance(entry, dict) else entry
            if not isinstance(text, str) or not text.strip() or len(text) > 200:
                continue
            got, _ = layers._read_allergy(text, self.resolver)
            if not got:
                continue
            stands = layers._stands_in(got)
            listed = set(got["mols"])
            for r, mols in zip(self._restores, self._restore_mols):
                if r["requires_listed"]:
                    if not any(m in self._mol_by_name.get(n, ()) for n in r["requires_listed"] for m in listed):
                        continue
                elif r["class"] not in stands:
                    continue
                for lid, h in sorted(held.items()):
                    for m in sorted(set(h["mols"]) & mols):
                        name = h["mols"][m][0]
                        if (lid, m, text) in have or m in listed:
                            continue
                        e = r["evidence"]
                        out.append({"line_id": lid, "mol_id": m, "name": name, "allergy": text, "grade": r["grade"],
                                    "class": r["class"], "member": r["member"], "source_layer": "v5_allergy_restore",
                                    "sentence": e["quote"], "url": e["url"], "date_fetched": e["date_fetched"],
                                    "evidence_level": e["evidence_level"],
                                    "basis": "class membership or cross-reactivity statement from a label, held back in "
                                             "V4 and restored in V5; grade is the reviewer's reading of the quote "
                                             "(INFERRED)"})
        out.sort(key=lambda x: (GRADE_RANK.get(x["grade"], 5), x["line_id"], x["mol_id"], x["allergy"]))
        return out

    def check(self, items, resolved, lines, context=None, local_kinds=None, allergy_layers=None, v4=None, base_alerts=None):
        """items: the parsed request lines; resolved: the resolver's answers, same order; lines: the engine lines of
        the resolved ones. -> the "v5" object. Nothing given is changed."""
        base = {ln["line_id"]: ln for ln in lines}
        pregnant = isinstance(context, dict) and context.get("pregnant") is True
        pregnancy_known = isinstance(context, dict) and context.get("pregnant") in (True, False)
        preg_cond = []
        out_lines, warnings, alcohol, aug, held = [], [], [], [], {}
        v5_local = set()
        for it, r in zip(items, resolved):
            lid = it["line_id"]
            texts = [it.get("text") or "", (it.get("brand_name") or "").strip(),
                     (it.get("generic_name") or "").strip()]
            shown = next((x for x in texts if x), (it.get("code") or ""))
            b = base.get(lid)
            base_mols = {int(i["mol_id"]): i.get("name") for i in (b or {}).get("ingredients") or ()}
            full = r.get("status") == "resolved" and not r.get("unchecked_parts")
            rec, dropped, how = self.find_product(texts)
            tri = self._triage(texts)
            h = None
            for x in texts:
                if x and rec is None:
                    hh = R.homeo_explicit(x, self.remedies, self.homeo_products) if base_mols \
                        else R.homeo(x, self.remedies, self.homeo_products)
                    # a table-resolved line is not classed homoeopathic on a guess; with an explicit
                    # potency of 12C or more written with its scale ("Hypericum 30C") it goes to the homoeopathy path
                    if hh and (not base_mols or (hh["potencies"] and all(c == "ultra" for _, c in hh["potencies"]))):
                        h = dict(hh, table_read=True) if base_mols else hh
                        break
            out = {"line_id": lid, "text": shown}
            ings, form, alc = [], None, None
            drugged = any(c.startswith(DRUG_ATC) for m in base_mols for c in self._atc.get(m, ()))
            wd = self.drug_by_words(shown) if (not base_mols and rec is None and not h and not full) else None
            if wd and any(w in self._SKIN_FORM_WORDS for w in re.findall(r"[a-z]+", shown.casefold())) and \
                    self._ingredient(wd[0])["coverage"] not in ("checked", "checked_facts_only"):
                wd = None  # a skin product whose only table molecule has no interaction data: the cosmetic branch decides
            # any table-resolved ingredient: never "not a medicine"; the cosmetic branch runs after table resolution fails
            cos = None if (h or base_mols or wd) else R.cosmetic(shown, drugged, bool(tri.get("borderline")) or R.remedy_on_cosmetic(shown, self.remedies),
                                           tri.get("class"))
            pat_keys = set()
            if rec is None and not h and not full and cos is None:
                pat_keys = self._free_keys(shown)
            if h:
                fields, ings, alc = self._homeo_line(h, lid)
                out.update(fields)
                out["match"] = "inferred" if any("inferred" in t for t in fields.get("potencies") or ()) else "exact"
                if h.get("topical"):
                    form = "cream"
                elif h.get("solid"):
                    form = "tablet"
            elif rec is not None:
                whole = how == "exact" and any(self._whole_brand(x, rec, False) for x in texts if x)
                fields, ings = self._read_product(rec, dropped, how, whole)
                form = fields.pop("form")
                if how != "exact" or fields.get("ambiguous") != "no" or set(fields.get("confidence") or ()) - {
                        "exact_product", "listed_product"}:
                    form = None  # no form is passed on for inferred, from_string or ambiguous matches
                out["class"] = rec.get("class") or "product"
                out["match"] = how
                out.update(fields)
                if cos == "U" or tri.get("borderline"):
                    out["cosmetic_answer"] = R.UNKNOWN_MED
            elif wd:
                out["class"] = "medicine"
                out["match"] = "inferred"
                out["source"] = "drug name read after removing form and pack words"
                out["caveats"] = ["the drug name was read from the line after removing form, pack and strength words: "
                                  "inferred; dose and form are not used (INFERRED)"]
                x = self._ingredient(wd[0])
                ings = [dict(x, inferred=True, substances=sorted(set(x["substances"]) | pat_keys))]
            elif pat_keys:
                out["class"] = "herbal_or_supplement"
                out["match"] = "inferred"
                out["source"] = "name pattern"
                out["caveats"] = ["read from the words of the line by pattern, not from a listed product: dose and any "
                                  "other ingredient unknown (INFERRED)"]
                ings = [{"name": shown, "mols": [], "substances": sorted(pat_keys), "inferred": True,
                         "coverage": "checked_facts_only" if pat_keys & set(self.facts) else "no_interaction_data"}]
            elif cos in ("N", "U") or (cos == "M" and not full):
                out["class"] = "cosmetic_or_device"
                out["answer"] = cos
                out["message"] = {"N": R.NOT_MEDICINE, "U": R.UNKNOWN_MED, "M": R.NOT_READ_MED}[cos]
            elif full:
                out["class"] = "medicine"
                if cos:
                    out["answer"], out["message"] = cos, R.AS_MEDICINE
            else:
                out["class"] = tri.get("class") or "not_identified"
                if out["class"] == "vaccine_biologic":
                    out["message"] = "not checked: vaccine or biologic; no interaction data held"
                elif out["class"] == "food_or_formula":
                    out["message"] = "not checked: food or formula; no interaction data held"
                if tri.get("prose"):
                    out["caveats"] = ["only unstructured composition text is held for this product: not checked"]
            # what the line holds: the table's own read plus this layer's
            mine = {}
            for x in ings:
                for m in x["mols"]:
                    if m["mol_id"] not in base_mols:
                        mine.setdefault(m["mol_id"], (m["name"], x))
            out["ingredients"] = ings
            status = self._status(out, ings, r, full)
            out["read_status"] = status
            out["read_class"] = self._read_class(out, status, ings, full)
            out_lines.append(out)
            subs = {}  # substance key -> the ingredient that carries it (None: read by the table itself)
            for m, n in base_mols.items():
                for s in self.substance_keys(n or ""):
                    subs.setdefault(s, (m, n, None))
            for x in ings:
                for s in x["substances"]:
                    first = x["mols"][0] if x["mols"] else {}
                    if s not in subs:
                        subs[s] = (first.get("mol_id"), first.get("name") or x["name"], x)
            if not h and not R.is_topical(" ".join(out.get("products") or []) + " " + shown, form or it.get("form"),
                                          it.get("route")):
                for x in ings:
                    if x.get("alcohol"):
                        pct = ("%s %s (as listed)" % (x["strength"], x["unit"]) if x.get("strength")
                               else "contains alcohol, percentage not recorded")
                        alc = {"line_id": lid, "contains_alcohol": True, "percentage": pct,
                               "basis": "product listing", "co_medication": []}
                        if x.get("strength") and str(x.get("unit") or "").lower() == "ml":
                            alc["volume_known"] = True
            if h and out.get("answer") != "A2":
                subs = {}
            mols = {m: (n, None) for m, n in base_mols.items()}
            mols.update(mine)
            if h and out.get("answer") == "A1":
                mols = {}
            local_form = (b or {}).get("form") or it.get("form") or form
            wf = written_form(texts)  # ORS, powders and sachets are taken as solutions; IV fluids are injections
            if wf and (not local_form or re.search(r"powder|sachet|granul", str(local_form).lower())):
                local_form = wf
            fsrc = ("request" if (it.get("form") or it.get("route")) else "formulary_exact" if form else "none")
            aug.append((lid, mols, mine, b, it, local_form, shown, bool(h), fsrc))
            # a skin or local product by the words of the line, its listed product name or its form ("Volitra-APS
            # Topical Solution", "Anobliss Cream") is local for this layer as it is for the base caps; a product made to
            # act through the skin on the whole body (patches and gels of fentanyl, estradiol, nicotine ...) is not
            ltexts = [shown, local_form or "", it.get("form") or ""] + list(out.get("products") or ())
            if mols and (caps.topical_line(ltexts, it.get("route"), list(mols)) or (
                    R.is_topical(" ".join(ltexts), local_form, it.get("route"))
                    and caps.topical_line(ltexts, "topical", list(mols)))):
                v5_local.add(lid)
            elif wd and mols and self._word_path_local(shown, list(mols)):
                # a line only the word path reads, whose own words say topical, skin solution, lotion, gel,
                # cream, ointment, spray or patch (or whose brand words only match topical formulary items), is local
                v5_local.add(lid)
            ors = line_excluded([("ors", 630)], {int(m) for m in mols}, [shown, local_form] + list(out.get("products") or ()))
            held[lid] = {"subs": subs, "mols": mols, "form": (local_form or "").lower(), "ings": ings, "ors": ors,
                         "text": " ".join([shown, local_form or ""] + list(out.get("products") or ()))}
            if not (h and out.get("answer") == "A1"):
                names = [x["name"] for x in ings] + [x.get("remedy") or "" for x in ings]
                wl = R.warnings([shown] + names + [n or "" for n in base_mols.values()], self.warn_names)
                hm = R.homeo_metal_words(shown)
                if hm and not any(k == "metal_containing" for k, _, _, _ in wl):
                    wl = [x for x in wl if x[0] != "rasa_name"] + [("metal_containing", R.METAL_TEXT, hm, [])]
                topical_line = R.is_topical(" ".join(out.get("products") or []) + " " + shown, form or it.get("form"),
                                            it.get("route"))
                for kind, msg, hit, basis in wl:
                    if kind == "metal_containing" and topical_line and set(hit) <= _ZINC_CALX:
                        continue  # zinc calx (yashada bhasma) in a skin cream is not a metal warning
                    note = kind in ("mineral_note", "aconite_low_toxicity")
                    inferred = kind in ("rasa_name", "metal_note")
                    w = {"line_id": lid, "type": kind, "grade": None if note else "moderate" if inferred else "major",
                         "action": "note" if note else "review", "message": msg, "matched": hit}
                    if inferred:
                        w["basis"] = R.RASA_BASIS if kind == "rasa_name" else R.METAL_NOTE_BASIS
                    if basis:
                        w["name_basis"] = basis[:EVIDENCE_MAX]
                    warnings.append(w)
            cautions = []
            for c in self.cautions:
                if c["substance"] not in subs:
                    continue
                if c["when"] is None or (c["when"] == "pregnant" and pregnant):
                    cautions.append({k: c[k] for k in ("substance", "when", "grade", "evidence")})
                elif c["when"] == "pregnant" and not pregnancy_known:  # unknown pregnancy -> "if pregnant"
                    preg_cond.append({"line_a": lid, "line_b": None, "substance": c["substance"], "grade": c["grade"],
                                      "type": "pregnancy_caution", "condition": "if pregnant", "evidence": [c["evidence"]],
                                      "name_a": subs[c["substance"]][1], "mol_a": subs[c["substance"]][0],
                                      "mol_b": None, "name_b": None})
            if cautions:
                out["cautions"] = cautions
            pred = [dict(self.predicted[x["botanical"].lower()], botanical=x["botanical"]) for x in ings
                    if x.get("botanical") and x["botanical"].lower() in self.predicted]
            if pred:
                out["predicted"] = {"text": PREDICTED_TEXT, "grade": "minor", "from": pred}
            if alc:
                alcohol.append(alc)
        table_alerts, local = self._table_check(aug, local_kinds or {}, v5_local)
        local = local | v5_local
        for alc in alcohol:
            self._co_medication(alc, [(lid, m, n, lid in local or R.is_topical(h["text"]),
                                      bool(_IMIDAZOLE_LOCAL.search(h["text"].lower())))
                                      for lid, h in held.items() if lid != alc["line_id"]
                                      for m, (n, _) in h["mols"].items()])
        alerts, information, conditional, suppressed, under_review = self._fact_check(held, local)
        conditional = conditional + preg_cond
        restored = self._allergy_restored(allergy_layers, context, held, v4)
        not_checked = []
        for ln in out_lines:
            if ln["read_status"] in ("not_checked", "composition_read_not_checked"):
                gaps = [x["name"] for x in ln["ingredients"] if x["coverage"] == "not_covered"]
                why = ln.get("message") or "not checked"
                if ln["class"] == "homoeopathic" and ln.get("answer") == "A2" and gaps:
                    why = "unknown: source substance not covered (%s)" % ", ".join(gaps)
                elif ln["ingredients"] and gaps:
                    why = "composition read, but no ingredient could be checked: " + ", ".join(gaps[:CHOICES_MAX])
                not_checked.append({"line_id": ln["line_id"], "text": ln["text"], "reason": why})
            else:
                for x in ln["ingredients"]:
                    if x["coverage"] in ("not_covered", "no_interaction_data"):
                        not_checked.append({"line_id": ln["line_id"], "text": x["name"], "part_of_line": True,
                                            "reason": "ingredient not checked: not covered"
                                            if x["coverage"] == "not_covered" else "no interaction data"})
        res = {"status": "checked", "data": {"table_id": self.table_id, "content_sha256": self.content_sha256},
               "lines": out_lines, "alerts": alerts, "information": information, "warnings": warnings,
               "alcohol": alcohol, "conditional": conditional, "under_review": under_review, "suppressed": suppressed,
               "table_alerts": table_alerts, "allergy_restored": restored, "not_checked": not_checked,
               "merged_with_base": [], "caveat": CAVEAT,
               "notes": [NO_FINDING, "These lists add to the interaction lists above; they never remove from them."]}
        _one_per_pair(res, base_alerts or [])
        return res

    @staticmethod
    def _status(out, ings, r, full):
        answer = out.get("answer")
        if out["class"] == "homoeopathic":
            if answer == "A1":
                return "homoeopathic_no_interaction_expected"
            if answer == "A2" and any(x["coverage"] != "not_covered" for x in ings):
                return "homoeopathic_source_checked"
            return "not_checked"
        if ings:
            if all(x["coverage"] == "not_covered" for x in ings):
                return "read_by_table" if full else "composition_read_not_checked"
            exact = (out.get("ambiguous") == "no" and not out.get("caveats")
                     and all(x["coverage"] != "not_covered" for x in ings) and "cosmetic_answer" not in out)
            return "read" if exact else "read_with_caveats"
        if answer == "N":
            return "not_a_medicine"
        if full:
            return "read_by_table"
        if answer:
            out.setdefault("message", "not checked")
        else:
            out["message"] = "not checked"
        return "read_by_table_in_part" if r.get("status") == "resolved" else "not_checked"

    @staticmethod
    def _read_class(out, status, ings, full):
        """exact | caveated | not_a_medicine | no_data | not_read. Only "exact" is a full, plain reading."""
        if status == "not_a_medicine":
            return "not_a_medicine"
        if status == "not_checked":
            return "not_read"
        if full and not ings:
            return "exact"
        if status == "read":
            return "exact" if any(x["coverage"] in ("checked", "checked_facts_only") for x in ings) else "no_data"
        if status in ("composition_read_not_checked",):
            return "no_data"
        if ings and not any(x["coverage"] in ("checked", "checked_facts_only") for x in ings) \
                and status == "read_with_caveats":
            return "no_data"
        return "caveated"

    def _table_check(self, aug, local_kinds, v5_local=frozenset()):
        """The table's own pairs for the ingredients this layer added -> (those alerts, the lines that are local).
        The local-product cap of the base (engine caps: a whole-body risk with a local product is at most minor)
        is applied to these alerts for the lines this layer reads as local."""
        lines = []
        for lid, mols, mine, b, it, form, shown, is_homeo, fsrc in aug:
            if not mols:
                continue
            ings = [{"mol_id": m, "name": n} for m, (n, _) in sorted(mols.items())]
            if b is not None and not (is_homeo and not mine):
                lines.append(dict(b, ingredients=ings, dose=None if mine else b.get("dose"),
                                  **({"form": form} if mine and form else {})))
            else:
                lines.append({"line_id": lid, "ingredients": ings, "form": form, "route": it.get("route"),
                              "form_source": fsrc,
                              "written": [shown, it.get("form")], "dose": None})
        res = self.engine.check(lines)
        local = {d.get("line_id") for d in res.get("lines") or () if d.get("local_kind")}
        local |= {k for k, v in local_kinds.items() if v}
        added = {lid: mine for lid, _, mine, _, _, _, _, _, _ in aug}
        out = []
        for a in res.get("alerts") or []:
            via, conds, inferred = [], [], False
            for side in ("a", "b"):
                lid, m = a.get("line_" + side), a.get("mol_" + side)
                hit = added.get(lid, {}).get(m)
                if hit:
                    via.append(lid)
                    x = hit[1]
                    if x.get("only_if"):
                        conds.append({"line_id": lid, "only_if_product": x["only_if"]})
                    inferred = inferred or bool(x.get("inferred"))
            if via:
                a = self._local_cap(a, v5_local)
                a = dict(a, v5_read_lines=via)
                if conds:
                    a["conditional_on_product"] = conds
                if inferred:
                    a["inferred_product_match"] = True
                out.append(a)
        out.sort(key=lambda a: (GRADE_RANK.get(a.get("grade"), 9), a.get("mol_a"), a.get("mol_b"),
                                str(a.get("line_a")), str(a.get("line_b"))))
        return out, local

    # the whole-body risk of a pair with an antiarrhythmic or digitalis partner (lidocaine is also an antiarrhythmic)
    _RHYTHM_ATC = ("C01B", "C01AA")

    def _local_cap(self, a, v5_local):
        if a.get("grade") not in caps.ABOVE_MINOR or a.get("cap") or not ({a.get("line_a"), a.get("line_b")} & v5_local):
            return a
        x, y = a.get("mol_a"), a.get("mol_b")
        exc = getattr(self.engine, "_exception_pair", None)
        if exc is not None and exc(x, y):
            return a
        ca, cb = self._atc.get(x, ()), self._atc.get(y, ())
        risk = caps.systemic_risk(a, ca, cb)
        if risk is None and any(c.startswith(self._RHYTHM_ATC) for c in tuple(ca) + tuple(cb)):
            risk = "arrhythmia"
        return a if risk is None else caps.apply(a, "topical", risk)

    def _grade(self, f, mol, partner_text=""):
        grade, action, level = f["grade"], f["action"], f["level"]
        assert level != "none", "evidence level none is never graded"
        if level == "clinical_study" and grade == "contraindicated":
            grade = "major"  # a clinical study supports moderate or major, never contraindicated
        if level == "case_report":
            if GRADE_RANK[grade] < GRADE_RANK["moderate"]:
                grade = "moderate"
            action = "monitor"
        elif level in WEAK:
            narrow = mol in self.narrow
            if narrow and mol in self._aspirin:
                mg = _partner_mg(partner_text)  # low-dose aspirin (150 mg or less, or no dose written) is not narrow
                narrow = mg is not None and mg > 150
            cap = "moderate" if narrow else "minor"
            if GRADE_RANK[grade] < GRADE_RANK[cap]:
                grade = cap
            action = "monitor"
        return grade, action

    def _fact_check(self, held, local):
        found, conditional, suppressed, review = {}, {}, {}, {}
        for la, a in held.items():
            for sub, (mol_a, name_a, ing) in sorted(a["subs"].items()):
                for f in self.facts.get(sub, ()):
                    for lb, b in held.items():
                        if lb == la or f["unless_mols"] & set(b["mols"]):
                            continue
                        if "benserazide" in (f.get("unless") or ()) and _DDCI_WORDS.search(b["text"]):
                            continue  # benserazide is not a molecule of the table: read from the written line
                        for m, (name_b, other) in sorted(b["mols"].items()):
                            if m not in f["partner_mols"] or m == mol_a or sub in self.substance_keys(name_b or ""):
                                continue
                            ident = (la, lb, sub, m)
                            rec = {"line_a": la, "line_b": lb, "mol_a": mol_a, "mol_b": m, "name_a": name_a,
                                   "name_b": name_b, "substance": sub}
                            why = None
                            if sub == "potassium" and a.get("ors"):
                                why = "oral rehydration salt: its potassium is not counted as a potassium supplement"
                            elif la in local or lb in local:
                                why = "a local (topical) product"
                            elif f.get("absorption") and re.search(r"\binj", a["form"]):
                                why = "an injection: the statement is about absorption by mouth"
                            if why:
                                suppressed.setdefault(ident, dict(rec, reason=why))
                                continue
                            if f.get("under_review"):
                                # builder and both readers do not agree on a moderate-or-higher fact: shown, not graded
                                rec.update(status="under review", grade=None, action="review", source_layer="v5_fact",
                                           evidence_level=f["level"], summary=f["summary"], evidence=[f["evidence"]],
                                           under_review_reason=f["under_review"])
                                review.setdefault(ident, rec)
                                continue
                            grade, action = self._grade(f, m, b["text"])
                            rec.update(grade=grade, action=action, source_layer="v5_fact",
                                       evidence_level=f["level"], summary=_summary_for(f["summary"], f["partner_mols"][m], name_b),
                                       summary_basis="inferred reading of the quote",
                                       evidence=[f["evidence"]])
                            if f["level"] in WEAK:
                                rec["label"] = PREDICTED_TEXT
                            if f["partner_mols"][m]:
                                rec["partner_group"] = f["partner_mols"][m]
                                rec["partner_group_basis"] = "inferred group membership"
                            if ing is not None:
                                if ing.get("only_if"):
                                    rec["conditional_on_product"] = [{"line_id": la, "only_if_product": ing["only_if"]}]
                                if ing.get("inferred"):
                                    rec["inferred_product_match"] = True
                            if other is not None:
                                if other.get("only_if"):
                                    rec.setdefault("conditional_on_product", []).append(
                                        {"line_id": lb, "only_if_product": other["only_if"]})
                                if other.get("inferred"):
                                    rec["inferred_product_match"] = True
                            cp = f.get("cond_partner")
                            if cp and methotrexate_low_dose(b["text"]):
                                # folic acid with low-dose methotrexate is standard care: no alert
                                suppressed.setdefault(ident, dict(rec, reason="low-dose methotrexate (30 mg a week or "
                                                                  "less, weekly dosing or a 2.5 mg tablet): folic acid is "
                                                                  "standard co-therapy"))
                                continue
                            if cp:
                                have = _partner_mg(b["text"])
                                if have is not None and have < cp[1]:
                                    suppressed.setdefault(ident, dict(rec, reason="partner dose condition not met "
                                                                      "(%s); folic acid is standard co-therapy with "
                                                                      "low-dose methotrexate" % cp[0]))
                                    continue
                                if have is None:
                                    rec["condition"] = cp[0]
                                    _merge(conditional, ident, rec)
                                    continue
                            cond = f.get("cond")
                            if cond:
                                have = _milligrams(ing)
                                if cond[1] is not None and have is not None and have < cond[1]:
                                    suppressed.setdefault(ident, dict(rec, reason="dose condition not met: " + cond[0]))
                                    continue
                                if cond[1] is None or have is None:
                                    rec["condition"] = cond[0]
                                    _merge(conditional, ident, rec)
                                    continue
                            _merge(found, ident, rec)

        def order(d):
            return sorted(d.values(), key=lambda x: (GRADE_RANK.get(x.get("grade"), 9), str(x["line_a"]),
                                                     str(x["line_b"]), x["substance"], x["mol_b"]))
        every = order(found)
        return ([x for x in every if x["grade"] != "minor"], [x for x in every if x["grade"] == "minor"],
                order(conditional), order({k: v for k, v in suppressed.items() if k not in found}),
                sorted((v for k, v in review.items() if k not in found), key=lambda x: (str(x["line_a"]), str(x["line_b"]),
                                                                                       x["substance"], x["mol_b"])))


def _pair_key(a):
    if a.get("mol_a") is None or a.get("mol_b") is None or a.get("line_a") is None or a.get("line_b") is None:
        return None
    return frozenset(((a["line_a"], a["mol_a"]), (a["line_b"], a["mol_b"])))


def _sources(a):
    out = []
    for e in a.get("evidence") or ():
        out.append(e if isinstance(e, str) else (e.get("url") or e.get("record") or "v5 evidence"))
    return out


def _one_per_pair(res, base_alerts):
    """one pair is shown once. The base answer (untouched) wins ties; the higher grade speaks; every source is
    kept. A v5 record of a pair the base list already holds at the same or a higher grade moves to `merged_with_base`
    (its quote stays); a v5 record of a higher grade stays and says that the base list holds the pair at a lower one.
    Inside the v5 object a table alert and a fact on one pair are merged the same way (the higher grade speaks)."""
    base = {}
    for a in base_alerts:
        k = _pair_key(a)
        if k is not None:
            base.setdefault(k, a)
    merged = res["merged_with_base"]
    for name in ("table_alerts", "alerts", "information", "conditional"):
        keep = []
        for a in res[name]:
            k = _pair_key(a)
            b = base.get(k) if k is not None else None
            if b is None or a.get("grade") not in GRADE_RANK:
                keep.append(a)
            elif GRADE_RANK.get(b.get("grade"), 9) <= GRADE_RANK[a["grade"]]:
                merged.append({"line_a": a["line_a"], "line_b": a["line_b"], "name_a": a.get("name_a"),
                               "name_b": a.get("name_b"), "shown": "base answer", "grade_shown": b.get("grade"),
                               "v5_grade": a["grade"], "v5_action": a.get("action"),
                               "sources": sorted(set(_sources(b) + _sources(a))), "v5": a})
            else:
                keep.append(dict(a, also_in_base={"grade": b.get("grade"), "id": b.get("id"),
                                                  "note": "the base list holds this pair at a lower grade; this is the one to read"}))
        res[name] = keep
    # a table alert and a fact on the same pair inside v5
    shown = {}
    for name in ("table_alerts", "alerts", "information", "conditional"):
        keep = []
        for a in res[name]:
            k = _pair_key(a)
            if k is None or a.get("grade") not in GRADE_RANK:
                keep.append(a)
                continue
            first = shown.get(k)
            if first is None:
                shown[k] = a
                keep.append(a)
            elif GRADE_RANK[a["grade"]] < GRADE_RANK[first["grade"]]:
                merged.append({"line_a": first["line_a"], "line_b": first["line_b"], "name_a": first.get("name_a"),
                               "name_b": first.get("name_b"), "shown": "the higher grade of this answer",
                               "grade_shown": a["grade"], "v5_grade": first["grade"], "v5_action": first.get("action"),
                               "sources": sorted(set(_sources(a) + _sources(first))), "v5": first})
                for lst in ("table_alerts", "alerts", "information", "conditional"):
                    res[lst] = [x for x in res[lst] if x is not first]
                keep = [x for x in keep if x is not first]
                shown[k] = a
                keep.append(a)
            else:
                merged.append({"line_a": a["line_a"], "line_b": a["line_b"], "name_a": a.get("name_a"),
                               "name_b": a.get("name_b"), "shown": "the higher grade of this answer",
                               "grade_shown": first["grade"], "v5_grade": a["grade"], "v5_action": a.get("action"),
                               "sources": sorted(set(_sources(first) + _sources(a))), "v5": a})
        res[name] = keep


def _merge(into, ident, rec):
    """One record per pair and substance: the highest grade speaks, the other quotes are kept beside it."""
    old = into.get(ident)
    if old is None:
        into[ident] = rec
        return
    best, other = (rec, old) if GRADE_RANK[rec["grade"]] < GRADE_RANK[old["grade"]] else (old, rec)
    ev = list(best["evidence"])
    for e in other["evidence"]:
        if e not in ev and len(ev) < EVIDENCE_MAX:
            ev.append(e)
    into[ident] = dict(best, evidence=ev)


def _partner_mg(text):
    """The first strength written in a line's text, in mg; an injection or infusion of unknown strength is not 'unknown'
    for the oral-tablet case but is left unknown here."""
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(mg|g|gm|mcg|µg)\b", (text or "").lower())
    if not m:
        return None
    v = float(m.group(1).replace(",", "."))
    return v * (1000 if m.group(2) in ("g", "gm") else 0.001 if m.group(2) in ("mcg", "µg") else 1)


def _milligrams(ing):
    if not ing or not ing.get("strength"):
        return None
    try:
        v = float(str(ing["strength"]).replace(",", ""))
    except ValueError:
        return None
    unit = (ing.get("unit") or "").lower()
    return v if unit == "mg" else v * 1000 if unit in ("g", "gm") else v / 1000 if unit in ("mcg", "µg") else None
