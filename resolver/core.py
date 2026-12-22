"""Drug-line resolver: reads ONE table folder (DDI-TABLE-SCHEMA-v1) and resolves text to molecules.

Pure stdlib, no network, no model.  Output is deterministic (ingredients sorted by mol_id).
"""
import csv
import gc
import io
import json
import logging
import os
import threading
import re
from bisect import bisect_left, bisect_right
from pathlib import Path

from . import normalise as N
from . import v6n
from .brandform import BrandForm
from .fuzzy import FuzzyIndex, bounded_lev, stem

TIERS = ("formulary_code", "exact_alias", "brand", "confirmed_fix", "interaction_link",
         "combination", "token_longest", "fuzzy")
_SEP = re.compile(r"\s*(?:\+|&|,|(?<!\d)/|/(?!\d)|;|\s+and\s+)\s*")   # "30/70" is not a split
_PAREN = re.compile(r"\([^()]*\)")
# Names of an excipient or solvent that the table's alias list maps to an active molecule. They are not aliases of it: the
# line is read as a non-drug word, never as the active ("dimethyl isosorbide" is a solvent, not isosorbide).
EXCIPIENT_ALIASES = frozenset({"dimethyl isosorbide"})
_PLUS = re.compile(r"\s+plus\s+", re.I)
_SV_BRAND = re.compile(r"(?<![a-z0-9])(?:entresto|sacurise|valentas)(?![a-z0-9])", re.I)   # sacubitril + valsartan brands the table lacks
_ABBR = re.compile(r"^([tc])\.\s*(?=[a-z])", re.I)   # "T. Warfarin" / "C. Amoxicillin": tablet / capsule
# fix3: what may stand beside the brand without making it another product: strength, form, sig and frequency words
_SV_FILLER = re.compile(r"(?<![a-z])(?:mg|mcg|tablets?|tabs?|film|coated|bd|bid|od|qd|qid|tds|tid|hs|sos|prn|once|twice|thrice|daily|day|days|"
                        r"morning|night|evening|nocte|mane|am|pm|after|before|food|meals|per|oral|po|orally|a|the|for|x|dose|weekly)(?![a-z])")
_SV_TAILFORM = re.compile(r"[\s,]+(?:tablets?|tabs?)\.?\s*$", re.I)
_MED_SEP = re.compile(r"\s*(?:\+|&|,|;|\||\s+and\s+|\s+with\s+)\s*", re.I)   # "/" is a separator only between two names that each resolve (_WEAK_SEP)
# fix3 (B2): separators that split only when every side resolves to a medicine of its own: " / " and "/" before a letter
# (never 49/51, 30/70), " - " with spaces on both sides, a newline
_TIME_WORDS = frozenset({"day", "days", "week", "weeks", "month", "months", "year", "years", "hour", "hours", "hr", "hrs", "night",
                         "nights", "alternate", "alt", "once", "twice", "dose", "doses", "kg", "min", "minute", "minutes"})
_WEAK_SEP = re.compile(r"\s*(?:/(?=\s*[a-z])|\s-\s|[\r\n]+)\s*", re.I)
# a form word that leads a part and is written again later in the line, with no separator: "Tab Warfarin 5mg Tab Aspirin 75mg"
_FORM_LEAD_WORD = r"(?:tab|tabs|tablet|cap|caps|capsule|inj|injection|syp|syrup|susp|[tc]\.)"
_FORM_AGAIN = re.compile(r"(?<=[a-z0-9)%])\s+(?=" + _FORM_LEAD_WORD + r"\s*[a-z])", re.I)
_FORM_STARTS = re.compile(r"\s*" + _FORM_LEAD_WORD + r"\s*[a-z]", re.I)
_FULLWIDTH = str.maketrans({"\uff0b": "+", "\uff5c": "|", "\uff06": "&", "\uff0c": ",", "\uff1b": ";", "\uff0f": "/"})
_MASK = {"+": "\x01", "&": "\x02", ",": "\x00", ";": "\x03", "|": "\x04", "/": "\x05", "\n": "\x06", "\r": "\x07", "-": "\x08"}
_UNMASK = {v: k for k, v in _MASK.items()}
SALT_WORDS = frozenset({
    "sodium", "potassium", "calcium", "magnesium", "hydrochloride", "dihydrochloride", "hcl", "hydrobromide",
    "mesylate", "mesilate", "sulfate", "sulphate", "phosphate", "maleate", "tartrate", "bitartrate", "citrate",
    "acetate", "succinate", "besylate", "besilate", "tosylate", "oxalate", "fumarate", "nitrate", "lactate",
    "gluconate", "diethylamine", "dihydrate", "trihydrate", "monohydrate", "anhydrous"})
# r15h (R1): words that turn one substance into another table id of it: salt / ion words, then hydrate / physical-form words
_SUB_SALT = SALT_WORDS | frozenset("""hydroxide oxide carbonate bicarbonate chloride bromide iodide silicate trisilicate
    aluminometasilicate disodium dipotassium monosodium dibasic monobasic acefyllinate silver ammonium choline lysine
    arginine meglumine tromethamine olamine epolamine ethanolamine diolamine propionate dipropionate furoate valerate
    butyrate benzoate stearate palmitate estolate ethylsuccinate pamoate embonate malate ascorbate salicylate glycinate
    aspartate orotate pidolate""".split())
_SUB_HYDRATE = frozenset("""hydrate hydrated hemihydrate sesquihydrate monohydrate dihydrate trihydrate tetrahydrate
    pentahydrate heptahydrate anhydrous dried micronised micronized colloidal light heavy liposomal dispersible""".split())
_SPELL = {"aluminium": "aluminum", "sulphate": "sulfate", "ferrous": "iron", "ferric": "iron", "tricholine": "choline"}
_IRON_NAME = re.compile(r"(?:iron(?! oxide)|ferrous (?!oxide|cation)|ferric (?!oxide|ammonium ferrocyanide|chloride|sulfate|subsulfate|cation))")
_FOLATE_NAMES = frozenset({"folic acid", "levomefolate", "5-methyltetrahydrofolic acid"})
_ION_BASE = {"calcium", "magnesium"}   # two salts of one of these are the ion twice ("calcium carbonate" / "calcium citrate")
ANTACID_TERMS = ("aluminium hydroxide", "aluminum hydroxide", "magnesium hydroxide", "magaldrate", "oxetacaine",
                 "oxethazaine", "simethicone", "sucralfate")
LOCAL_ROUTES = {"topical", "ophthalmic", "otic", "nasal", "vaginal"}
LOCAL_FORMS = {"topical", "ophthalmic", "otic", "nasal", "vaginal", "cream", "ointment", "lotion", "paste", "liniment"}


def _osa(a, b, limit):
    """True when the edit distance (insert, delete, replace, swap of neighbours) of a and b is <= limit."""
    if abs(len(a) - len(b)) > limit:
        return False
    two, prev = None, list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] != b[j - 1]))
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], two[j - 2] + 1)
        two, prev = prev, cur
    return prev[-1] <= limit


def _is_local(form, route):
    if route in LOCAL_ROUTES or form in LOCAL_FORMS:
        return True
    return bool(form) and form.split()[0] in ("eye", "ear", "nasal", "vaginal") and len(form.split()) > 1


_AMBIG = "ambiguous"
_HELD = "line_held"                     # alias kinds that rule on a whole line only
_DOSED = "line_ruling_dosed"           # a name with a dosed reading (the ruled molecule) and a solution reading (its own)
_RULED = ("line_ruling", _HELD, _DOSED)
_PERCENT = re.compile(r"%|(?<![a-z])percent(?![a-z])")
_ANAESTHETIC = frozenset(("anaesthetic", "anesthetic", "anaesthesia", "anesthesia", "local"))


_CONCENTRATION = re.compile(r"(?<![a-z])(?:mg|mcg|g|gm|gms)\s*(?:/|per(?![a-z]))\s*(?:\d+(?:\.\d+)?\s*)?ml(?![a-z])")
_UNITS = re.compile(r"(?<![a-z])(?:units?|iu|i\.u\.?|lakhs?|lacs?|million|mu)(?![a-z])|(?<=\d)\s*u(?![a-z])")
_PENICILLIN = re.compile(r"penicillin|(?<![a-z])ppf(?![a-z])")
# words a line may carry beside the name and still be nothing but that name with its strength and presentation
_DOSED_FILLER = _ANAESTHETIC | frozenset("""percent mg mcg g gm gms ml per w v unit units u iu i lakh lakhs lac lacs
    million mu penicillin benzylpenicillin benzyl ppf fortified for""".split())

_PACK_VOLUME = re.compile(r"(?<![a-z0-9])\d+\s*ml(?![a-z0-9])")

# a generic name shorter than this has too many two-edit neighbours to say anything
_NEAR_MIN, _NEAR_MAX = 4, 40
# a one-edit typo is resolved only from this many typed characters on (the floor of the spelling index)
_ASSUME_MIN = 6
# a held name of another drug within two edits that starts with the same characters is a rival reading
_RIVAL_PREFIX = 5
_LETTERS = "abcdefghijklmnopqrstuvwxyz0123456789 "
_VOWELS = frozenset("aeiou")
_PHARMACOPOEIA = frozenset(("ip", "bp", "usp"))
_ASSUMED = "spelling_assumed"
_NAME_TIERS = frozenset(("brand", "token_longest", "formulary_code", "exact_alias", "confirmed_fix"))   # a reading from a product's own name
# names the table holds as molecules that no prescriber means when a brand name sits near them: gases, solvents,
# excipients, bare salts / elements and consumer products
_NOT_MEANT = frozenset(("water", "nitrogen", "helium", "zinc", "agar", "acetone", "soap", "facewash", "rosin", "nerol",
                        "neral", "cedrol", "camphor", "boric acid", "1 propanol", "ethyl ether", "eosine yellowish", "pectin"))
_NOT_MEANT_START = ("camphor ", "polyethylene oxide")
# words of a brand's name that a written line leaves off without naming something else: a stray "s", a unit word, the
# "mouth" of "mouth wash"
_BRAND_TAIL = frozenset(("s", "unit", "units", "lakh", "lakhs", "lac", "mouth"))
_NOT_MEANT_ATC = ("V03AN", "V07")          # medical gases, non-therapeutic products
_STRENGTH_TOKEN = re.compile(r"\d+(?:mg|mcg|g|gm|gms|ml|iu|u|l|kg|meq|mmol)?\Z|(?:mg|mcg|g|gm|gms|ml|iu|u|meq|mmol)\Z")
# words a brand name or line carries for a product put on the skin
_LOCAL_WORDS = frozenset(("liniment", "gel", "emulgel", "cream", "ointment", "lotion", "spray"))
# fix 20: the one vocabulary that says a written line is for the skin (the fix-19 gate).  Built on _LOCAL_WORDS so the two cannot
# disagree.  drops, mouth, dusting and powder are NOT here: mouth, ear, eye or oral forms (_NOT_SKIN).
_SKIN_LINE_WORDS = _LOCAL_WORDS | frozenset(("oint", "paint", "serum", "soap", "wash", "bodywash", "facewash", "handwash", "shampoo",
                                             "topical", "external", "body", "face", "hand"))
# words that put the line anywhere else: such a line keeps the reading it had
_NOT_SKIN = frozenset("""tab tabs tablet tablets cap caps capsule capsules softgel inj injection infusion vial amp
    ampoule syp syr syrup susp suspension solution drops drop sachet granules powder oral po sublingual buccal mouth
    throat gargle inhaler inhalation inhaled nasal nose eye ophthalmic ear otic vaginal vag rectal iv im sc dental tooth
    teeth toothpaste gum gums ulcer lozenge""".split())
_ORAL_FORMS = frozenset(("tablet", "capsule", "caplet", "syrup", "suspension", "injection", "sachet", "granules",
                         "powder", "solution", "drops", "oral gel", "dispersible", "chewable"))
_NSAID_GEL_MOLS = frozenset(("diclofenac", "ketoprofen", "piroxicam", "aceclofenac", "etofenamate", "ibuprofen", "naproxen"))
_SKIN_FORM = "for external use"           # the line-word form the local-route rules already know as skin
_NITRATE_ATC = "C01DA"                     # fix 21: organic nitrates. Their sprays go under the tongue, and nitrate + PDE5 inhibitor is contraindicated
_SPRAY_PAIN_ATC = ("M01A", "M02A", "M03", "N02BE")    # fix 21: painkiller / muscle-relaxant families, whose same-named spray is a rubbing spray
# fix 22: the ATC families a swallowed-only constituent of a rubbing spray may carry without keeping the spray off the skin.  Measured on the
# gate-emptied spray lines: A06 is linseed oil (Raligesic, Decovil, Jusgo, Wilcoxia).  Any other family on a drug with no D / M02A code blocks.
_SPRAY_BENIGN_ATC = ("A06",)
# fix 23: a gate-emptied line is marked a skin line only on DR's own evidence (_dr_is_skin_product)
_DR_SKIN_FORMS = frozenset(("gel", "spray", "cream", "ointment", "lotion", "liniment", "emulgel"))
_DR_NOT_SKIN_ATC = ("L", "G03", "N02A", _NITRATE_ATC)
_DR_TOPICAL_TAIL = re.compile(r"\s+topical(?![a-z]).*$")      # DR's text of an unmapped constituent: "diclofenac sodium topical 1 w w"
# fix 24: the form words of a skin line, and the way-in words that beat them
_SKIN_FORM_WORD = re.compile(r"(?<![a-z])(?:gel|emulgel|cream|ointment|lotion|liniment|spray|solution|powder|for external use)(?![a-z])")
_SKIN_NOT_FORM = re.compile(r"(?<![a-z])(?:vaginal|vagina|rectal|oral|orally|dental|nasal|nose|eye|ocular|ophthalmic|ear|otic|mouth|buccal|gingival|"
                            r"sublingual|inhal\w*|intravenous|injection|iv|im|sc)(?![a-z])")
_SKIN_TEXT_NOT = (_NOT_SKIN - {"solution", "powder", "suspension"}) | {"expectorant", "syrup", "linctus"}
_AMOUNT = re.compile(r"^\s*\d[\d.,]*\s*(.*)$")        # a DR / catalogue amount: "50mg", "1% w/w", "20 mg/g" -> the unit part
_PACK_SIZE = re.compile(r"(?<![a-z0-9.])\d+(?:\.\d+)?\s*(?:g|gm|gms|ml)(?![a-z0-9])")


_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


# fix 14 (A): a strength written after an ingredient name ("sodium chloride ip 0 65 w v", "... 0.9% w/v") is not part of the name
_CONC_TAIL = re.compile(r"\s+(?:i\.?\s?p\.?\s+)?\d+(?:[ .]\d+)?\s*%?\s*(?:w\s*/?\s*v|w\s*/?\s*w|v\s*/?\s*v)\s*$", re.I)


# fix 16 (C7): a number or an injection form word next to a food / herb word says the line is a brand ("Mace 25", "Corn Injection")
_STRENGTH_OR_INJ = re.compile(r"\d|(?<![a-z])(?:inj|injection|injectable|ampoule|vial)s?(?![a-z])", re.I)
_VOLUME = re.compile(r"(?<![a-z\d.])\d+(?:\.\d+)?\s*(?:ml|mls|l|ltr|litre|liter)(?![a-z])", re.I)   # fix 17 (D7b): a volume never unblocks a food word


def _brandish(text):
    return bool(_STRENGTH_OR_INJ.search(_VOLUME.sub(" ", text or "")))


def _tsv(name):
    """Rows (lists of cells, header dropped) of a generated data file of resolver/data; [] when the file is absent."""
    try:
        with open(os.path.join(_DATA_DIR, name), encoding="utf-8") as f:
            next(f, None)
            return [ln.rstrip("\n").split("\t") for ln in f if ln.strip()]
    except OSError:
        return []


# 6.0.1 fix3 (B1): a word of the line that makes it an oral or other systemic product, so the word "gel" in it is a capsule's
# gel (ibuprofen gel caps, naproxen gel tab, liqui-gel), never a skin gel.  The core is hand-written; the words of every DR
# Product Form of the classes oral / injection / inhaled / rectal that no topical form also uses are added (dr_forms.tsv).
_ORAL_CORE = frozenset("""tab tabs tablet tablets cap caps capsule capsules caplet caplets softgel softgels gelcap gelcaps gelatin
    liquigel liquigels liqui oral po syp syrup susp suspension inj injection injections infusion iv im sc sublingual chewable
    dispersible sachet granules lozenge suppository""".split())


def _oral_words():
    rows = _tsv("dr_forms.tsv")
    oral, other = set(), set()
    for r in rows:
        if len(r) < 2:
            continue
        ws = set(re.findall(r"[a-z]+", r[0]))
        (oral if r[1] in ("oral", "injection", "inhaled", "rectal") else other).update(ws)
    generic = {"gel", "cream", "for", "dry", "soft", "filled", "pre", "prefilled", "disposable", "combo", "ops", "coated", "liquid", "strip",
               "kit", "grain", "particle", "husk", "pellet", "chewing", "vaccine", "pen", "solvent", "fc", "ec"}      # words of other uses
    return frozenset(_ORAL_CORE | (oral - other - generic))


_ORAL_WORDS = _oral_words()
_GEL_CAP = re.compile(r"(?<![a-z0-9])gel[\s-]*(?:caps?|capsules?|tabs?|tablets?)(?![a-z])")
_INHALED_ATC = ("R01", "R03")              # a spray of these with no site word is not taken to be a skin spray
_LISTING = "public product listing"
_COUNTED = re.compile(r"\d+(?:units?|lakhs?|lacs?|k)\Z")     # "20units", "1k": a strength written as one word


def _one_edits(q):
    """Every string one edit from q (delete, swap of neighbours, replace, insert)."""
    letters = set(_LETTERS) | set(q)
    out = set()
    for i in range(len(q) + 1):
        a, b = q[:i], q[i:]
        out.update(a + c + b for c in letters)
        if b:
            out.add(a + b[1:])
            out.update(a + c + b[1:] for c in letters)
        if len(b) > 1:
            out.add(a + b[1] + b[0] + b[2:])
    out = {" ".join(x.split()) for x in out}
    out.discard(q)
    out.discard("")
    return out


def _dropped_letter(q, name):
    """True when q is `name` with its LAST letter dropped, or with one vowel inside it dropped.  The word that lost the
    letter must still be a word of at least five letters: a short suffix ("... alfa 2b") is part of a name, not a typo."""
    if len(name) != len(q) + 1:
        return False
    last = q.split()[-1]
    if name[:-1] == q:
        return name[-1].isalpha() and len(last) >= 5 and last.isalpha()
    for i in range(1, len(name) - 1):
        if name[i] in _VOWELS and name[i - 1] != " " and name[i + 1] != " " and name[:i] + name[i + 1:] == q:
            return True
    return False


def _deletes(w):
    """w and every string made from it by deleting one or two characters."""
    one = {w[:i] + w[i + 1:] for i in range(len(w))}
    return {w} | one | {x[:i] + x[i + 1:] for x in one for i in range(len(x))}
_EARLIER = "earlier_item_text"        # alias kind: the text an item carried before it was corrected
_NOT_ALL = "not_in_every_product"   # r15h (R2): an ingredient left out of a shared read
_DISAGREE = "sources_disagree"   # r15d: code and text name different drugs
_PREFIX_CAP = 2000
_FUZZY_MAX_KEY = 48
_BRAND_ROW = re.compile(
    r'^(\d+),(?:"(?:[^"]|"")*"|[^,"\n]*),([^,"\n]*),([^,"\n]*,[^,"\n]*)$', re.M)
_PAIR_ROW = re.compile(r'^(\d+),(\d+),[^\n]*$', re.M)
# Name-only molecules whose pair rows must not turn the name into a reading of its own: "potassium citrate and citric
# acid oral" (6337, rows added by) stays read as its two medicines, which hold far more rows.
_ROWS_NOT_READ = frozenset((6337,))
_ING_ROW = re.compile(r'^(\d+),(\d+),[^\n]*$', re.M)


# ---------------------------------------------------------------- file reading
def _quoted_lines(body):
    """Lines of body that contain a double quote (found with str.find, no regex scan)."""
    out, pos = [], body.find('"')
    while pos != -1:
        s = body.rfind("\n", 0, pos) + 1
        e = body.find("\n", pos)
        e = len(body) if e == -1 else e
        out.append(body[s:e])
        pos = body.find('"', e)
    return out


def _open_rows(path, required):
    """-> (header list, rows as tuples/lists of str).

    Fast path: one regex pass over quote-free lines (C speed), csv for the few lines with quotes.
    Any irregularity (CR, blank or short lines, quoted fields spanning lines) -> whole file via csv.
    """
    p = Path(path)
    if not p.exists():
        if required:
            raise ValueError("table incomplete, missing %s" % p.name)
        return [], []
    text = p.read_text(encoding="utf-8-sig")
    if not text.strip():
        return [], []
    head, _, body = text.partition("\n")
    header = [h.strip() for h in next(csv.reader([head.rstrip("\r")]))]
    n = len(header)
    expect = body.count("\n") + (1 if body and not body.endswith("\n") else 0)
    if "\r" not in body and body:
        pat = re.compile("^" + ",".join(['([^,"\\n]*)'] * n) + "$", re.M)
        rows = pat.findall(body)
        if n == 1:
            rows = [(x,) for x in rows]
        qlines = _quoted_lines(body)
        if all(l.count('"') % 2 == 0 for l in qlines):
            rows.extend(r + [""] * (n - len(r)) if len(r) < n else r
                        for r in (next(csv.reader([l]), []) for l in qlines))
            if len(rows) == expect:
                return header, rows
    rows = [r for r in csv.reader(io.StringIO(body)) if r]
    return header, [r + [""] * (n - len(r)) if len(r) < n else r for r in rows]


def _dicts(path, required):
    header, rows = _open_rows(path, required)
    return [{h: r[i].strip() for i, h in enumerate(header)} for r in rows]


def _pointer(path):
    """STAGING / CURRENT pointer file (one line: a table_id) -> sibling table folder."""
    return path.parent / path.read_text(encoding="utf-8").strip().splitlines()[0].strip()


def _mols(cell):
    return tuple(sorted({int(x) for x in cell.replace(",", ";").split(";") if x.strip()}))


def _note(st, sets):
    """Candidate sets from a source v1.0.0 had: kept for `candidate_sets` and, apart, for the v1.0.0 `candidates`."""
    st.setdefault("candidates", []).extend(sets)
    st.setdefault("v1", []).extend(sets)


class _Item:
    __slots__ = ("code", "text", "form", "route", "mols", "reason", "generic", "pc")


class _Hit:
    __slots__ = ("mols", "tier", "item", "brand", "extras", "full")

    def __init__(self, mols, tier, item=None, brand=None, extras=None):
        self.mols, self.tier, self.item, self.brand, self.extras = mols, tier, item, brand, extras or {}
        self.full = False


_COMBO_SEP = re.compile(r"\+|&|,|\band\b")


class Resolver(BrandForm):
    def __init__(self):
        self.table_id = None
        self.release = {}
        self.names = {}
        self.alias = {}       # key -> (mols tuple | None if ambiguous, tier)
        self._ruled = {}      # key -> (alias kind, mols): a ruling on the line that is exactly this name
        self.link = {}        # key -> mols tuple | None
        self._word_order = None
        self.item_code = {}   # casefolded code -> _Item
        self.item_text = {}   # key -> [_Item]
        self.nondrug = set()
        self.status = {}
        self.atc = {}
        self.systemic = set()
        self._src = None      # ddipack source when the table is a .ddipack
        self._dir = None
        self._brands_ready = False
        self._pair_mols = None
        self._pairs_ready = False
        self._fzp = None
        self._antacid = None
        self._istripped = None
        self._bkey = []       # brand rows, parallel lists
        self._bpid = []
        self._bform = []
        self._brand_idx = {}  # key -> row index of the first row with that key
        self.brand_dup = {}   # key -> [row indexes] when the key occurs more than once
        self._ing_loaded = False
        self._combos = None
        self._ing_pid = []    # brand_ingredients, sorted by product_id
        self._ing_mol = []
        self._tl = None
        self._max_ngram = 1
        self._fz = None
        self._sorted_brand = None

    # ------------------------------------------------------------------ build
    # ------------------------------------------------------------------ table access
    def _table(self, name, required=False):
        """-> (header, rows) of one table file, from the folder or from the .ddipack."""
        if self._src is not None:
            cols = self._src.columns(name + ".csv") if name + ".csv" in self._src.names() or name in self._src.names() \
                else None
            if cols is None:
                if required:
                    raise ValueError("table incomplete, missing %s" % name)
                return [], []
            return list(cols), [tuple(str(r[c]) for c in cols) for r in self._src.rows(name)]
        return _open_rows(self._dir / (name + ".csv"), required)

    def _dicts_of(self, name, required=False):
        header, rows = self._table(name, required)
        return [{h: r[i].strip() for i, h in enumerate(header)} for r in rows]

    def _build(self, d):
        p = Path(d)
        if p.is_file() and p.suffix != ".ddipack":
            p = _pointer(p)
        if p.is_file():
            import ddipack                    # pack-v1: one indexed file instead of a folder
            self._src = ddipack.source(str(p), verify=False)
            if hasattr(self._src, "verify"):
                self._src.verify(full=False)  # file sha vs sidecar: cheap corruption check
            rel = self._src.release
        else:
            self._dir = p
            relp = p / "RELEASE.json"
            if not relp.exists():
                raise ValueError("table incomplete: RELEASE.json missing in %s" % p)
            rel = json.loads(relp.read_text(encoding="utf-8"))
        self.release = rel
        self.table_id = rel.get("table_id") or p.name
        for r in self._dicts_of("molecules", True):
            m = int(r["mol_id"])
            self.names[m] = r.get("preferred_name", "")
            self.status[m] = r.get("status", "")
            self.atc[m] = tuple(c for c in r.get("atc_codes", "").split(";") if c)
            if r.get("systemic_on_formulary") == "true":
                self.systemic.add(m)
        self._build_aliases()
        self._code_aliases()
        self._extra_aliases()
        lk = {}
        for r in self._dicts_of("interaction_links"):
            lk.setdefault(N.light(r["from_name_light"]), set()).add(int(r["to_mol_id"]))
        for key, s in lk.items():
            self.link[key] = tuple(sorted(s)) if len(s) == 1 else None
        self.nondrug = ({N.light(r["term_light"]) for r in self._dicts_of("non_drug_terms")} - {""}) | EXCIPIENT_ALIASES
        self._build_items()
        self._load_dr()

    # 6.0.1 fix3 (B3): the table pack is frozen, so a name that the table reads as a different molecule from the one a
    # prescriber means is re-pointed here, in code.  "lithium" (bare) is lithium carbonate: the table's own molecule "lithium"
    # has none of the lithium carbonate rows, so "lithium" + diclofenac gave no alert while "lithium carbonate" + diclofenac did.
    # fix4: the lithium salts and spellings the same way (lithium citrate is its own molecule with no rows, orotate read as the old
    # "lithium", "Li2CO3" and "lithum" read as nothing or as a guess): all are the lithium carbonate molecule.
    CODE_ALIASES = {"lithium": "lithium carbonate", "lithium citrate": "lithium carbonate", "lithium orotate": "lithium carbonate",
                    "li2co3": "lithium carbonate", "lithum": "lithium carbonate", "lithum carbonate": "lithium carbonate",
                    "lithum citrate": "lithium carbonate", "lithum orotate": "lithium carbonate",   # else the bare "lithum" alias makes these ambiguous
                    # fix4 (item 3): DR names a different product "Toradol" (etodolac ER 600); in India and in the table's own class the
                    # brand is ketorolac, so the checker reading stands (listed in out/dr_toradol_conflict.md).
                    "toradol": "ketorolac",
                    "sintrom": "acenocoumarol",           # fix4 (D-220): the Novartis brand of acenocoumarol, unread by the table
                    # fix4 (item 3, class: a table alias whose set holds more than the generic words in its key): the table's alias
                    # "omeprazole domperidone" adds clobetasol and salicylic acid; the key says omeprazole + domperidone.
                    "omeprazole domperidone": ("omeprazole", "domperidone"),
                    # 7.0.2 (change 7): oral iron salts the table holds under no name of their own are read as iron (their rows are iron's);
                    # the two it holds under another name are pointed at it. ("iron polymaltose" was read as the brand "teferrol".)
                    "iron polymaltose complex": "iron", "iron polymaltose": "iron", "ferric hydroxide polymaltose": "iron",
                    "ferric hydroxide polymaltose complex": "iron", "iron hydroxide polymaltose complex": "iron",
                    "iron iii hydroxide polymaltose complex": "iron", "ferrous succinate": "iron",
                    "iron protein succinylate": "iron succinyl milk protein complex", "heme iron polypeptide": "Fe heme polypeptide",
                    "haem iron polypeptide": "Fe heme polypeptide",
                    # FDA cross-check (Veda E2): the bare INN "doxepin" and a doxepin capsule line are the tricyclic. The brand
                    # "Doxepin Tablet" (doxylamine + vitamin B6, S-5) keeps its own reading, and "doxepin tab" stays could-not-check.
                    "doxepin": "doxepin",
                    # Veda E3: the table holds no lymecycline; it is a tetracycline-lysine prodrug, so its rows are tetracycline's
                    # (isotretinoin / acitretin + lymecycline gave no alert).
                    "lymecycline": "tetracycline"}

    def _code_aliases(self):
        by_name = {N.light(n): m for m, n in self.names.items()}
        for key, target in self.CODE_ALIASES.items():
            ms = tuple(by_name.get(N.light(t)) for t in ((target,) if isinstance(target, str) else target))
            if None not in ms:
                self.alias[key] = (tuple(sorted(ms)), "exact_alias")
                self.alias_amb.pop(key, None)
                if key in self._inn_mols:
                    self._inn_mols[key] = set(ms)

    def _extra_aliases(self):
        """fix 14 (A): spellings read as an EXISTING molecule (resolver/data/alias_extra.tsv); the table is not changed."""
        self.mol_redirect = {}
        self._conflicts = None
        for r in _tsv("mol_redirect.tsv"):
            try:
                a, b = int(r[0]), int(r[1])
            except (IndexError, ValueError):
                continue
            if a in self.names and b in self.names:
                self.mol_redirect[a] = b
        for r in _tsv("alias_extra.tsv"):
            try:
                m = int(r[1])
            except (IndexError, ValueError):
                continue
            k = N.light(r[0])
            if k and m in self.names:
                self.alias[k] = ((m,), "exact_alias")
                self.alias_amb.pop(k, None)

    def uid_brand_trust(self, text):
        """fix 14 (A1): True when the line's first word is a brand whose table reading is the real product (resolver/data/uid_brand_trust.tsv)."""
        if getattr(self, "_uid_trust", None) is None:
            self._uid_trust = {N.light(r[0]) for r in _tsv("uid_brand_trust.tsv") if r and r[0]}
        toks = N.light(N.fold(text)).split() if isinstance(text, str) else []
        return bool(toks) and toks[0] in self._uid_trust

    def brand_conflict(self, text, r):
        """fix 14 (B, D-232): -> a `brand_conflict` dict when the line resolved through a brand whose table reading and Data Requisite
        composition disagree (resolver/data/brand_conflicts.tsv), else None. Information only: it never changes a reading, an alert or a status."""
        try:
            if not isinstance(r, dict) or r.get("status") != "resolved" or not isinstance(text, str) or not text.strip():
                return None
            if self._conflicts is None:
                self._conflicts = {"first_word": {}, "name": {}}
                for row in _tsv("brand_conflicts.tsv"):
                    if len(row) >= 5:
                        self._conflicts[row[1]][N.light(row[0])] = row
            if not self._conflicts["first_word"] and not self._conflicts["name"]:
                return None
            ings = r.get("ingredients") or []
            if not ings and not r.get("dr"):
                return None
            folded = N.fold(text)
            row = None
            for v in N.variants(folded):
                row = self._conflicts["name"].get(v)
                if row:
                    break
            if row is None:
                toks = N.light(folded).split()
                row = self._conflicts["first_word"].get(toks[0]) if toks else None
            if row is None:
                return None
            table = [x.strip() for x in row[3].split(" + ") if x.strip()]
            dr = [x.strip() for x in row[4].split(" + ") if x.strip()]
            have = {str(i.get("name") or "").casefold() for i in ings}
            red = getattr(self, "mol_redirect", None) or {}
            tnames = set()
            for t in table:
                tnames.add(t.casefold())
                for m, n in self.names.items():
                    if n.casefold() == t.casefold() and m in red:
                        tnames.add(self.names[red[m]].casefold())
            used = "dr" if (r.get("dr") and not (tnames & have)) else "table"
            return {"brand": row[2], "table_reading": table, "dr_composition": dr, "reading_used": used,
                    "note": "the table reads this brand name as %s; Data Requisite lists %s for it. The reading is not changed; check which product the prescriber meant." % (
                        " + ".join(table), " + ".join(dr))}
        except Exception:
            return None

    def redirect_mols(self, r):
        """fix 14 (A): an ingredient the checker holds under a second name of a molecule that has the pair rows (vitamin K2 -> vitamin K,
        vitamin B6 -> pyridoxine, fish oils -> omega-3 fatty acids, D-biotin -> biotin ...) is that molecule; one molecule counts once."""
        red = getattr(self, "mol_redirect", None)
        ings = r.get("ingredients") if isinstance(r, dict) else None
        if not red or not ings or not any(int(i["mol_id"]) in red for i in ings):
            return r
        out, seen = [], set()
        for i in ings:
            m = red.get(int(i["mol_id"]), int(i["mol_id"]))
            if m != int(i["mol_id"]):
                i = dict(i, mol_id=m, name=self.names.get(m, i.get("name")), has_pairs=self.has_pairs(m), mol_status=self.status.get(m, ""))
            if m in seen:
                continue
            seen.add(m)
            out.append(i)
        return dict(r, ingredients=out)

    def _load_dr(self):
        """Generated data of the DR product lists (tools/gen_dr_lists.py, resolver/data/*.tsv), read into dicts at load:
        exact brand aliases (read only for a line nothing else read), the multi-ingredient product names (a line is one
        combination product only when its name is one of them AND its molecules are that product's), and the few brand
        readings DR corrects."""
        self._dr_alias, self._dr_combo, self._dr_fix = {}, {}, {}
        known = set(self.names)
        tuples, sets_ = {}, {}                      # one shared object for every repeated ingredient set
        for r in _tsv("dr_aliases.tsv"):
            try:
                mols = tuples.setdefault(r[2], tuple(int(x) for x in r[2].split(",")))
            except (IndexError, ValueError):
                continue
            if r and r[0] and known.issuperset(mols) and (" " in r[0] or len(r[0]) >= 4) and re.search(r"[a-z]", r[0]):   # a key of numbers only ("1 5") is a strength, never a name
                self._dr_alias[r[0]] = mols       # a bare 1-3 letter name is an abbreviation more often than a brand: never read
        for r in _tsv("dr_combinations.tsv"):
            try:
                fs = sets_.setdefault(r[1], frozenset(int(x) for x in r[1].split(",")))
            except (IndexError, ValueError):
                continue
            cur = self._dr_combo.get(r[0])
            self._dr_combo[r[0]] = fs if cur is None else (cur + (fs,) if isinstance(cur, tuple) else (cur, fs))
        self._gate_seen = threading.local()        # fix 21: did the fix-19 gate fire on the line being read
        self._plain_words = set()
        for r in _tsv("word_not_brand.tsv"):       # fix 13 (R-B): a food / herb word that is also the stem of a brand reads as nothing; the brand written whole still reads
            if r and r[0]:
                self._dr_fix[r[0]] = ()
                self._plain_words.add(r[0])
        for r in _tsv("dr_brand_fixes.tsv"):
            try:
                self._dr_fix[r[0]] = () if r[1].strip() == "-" else tuple(int(x) for x in r[1].split(","))   # "-": the brand word reads as nothing (7.0.3: the table's alias is wrong, DR's product reads the line)
            except (IndexError, ValueError):
                continue

    def _dr_fixed(self, text, code=None):
        """A brand the table reads wrongly and DR reads otherwise (Clopilet is clopidogrel alone; the table's bare "clopilet"
        is the aspirin + clopidogrel product): the brand word is replaced by the molecules' names, the rest of the line is kept."""
        if not self._dr_fix or not isinstance(text, str) or self._code_item(code) is not None:
            return text
        folded = N.fold(text)
        for key in self._dr_fix:                      # fix4: "Clopilet75" is "Clopilet 75" (a strength written against the brand)
            if key in folded:
                folded = re.sub(r"(?<![a-z0-9])(" + re.escape(key) + r")(?=\d)", r"\1 ", folded)
        vs = N.variants(folded)
        brandish = _brandish(text)     # fix 16 (C7): "Mace 25", "Cumin 200", "Corn Injection": a word-list entry never blocks a brand read
        for key, mols in self._dr_fix.items():
            if key in self._plain_words and brandish:
                continue
            if vs and key in vs and not any(v != key and v in self.brand_idx for v in vs):
                m = re.search(r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])", folded)
                if m:
                    return (folded[:m.start()] + " + ".join(self.names.get(x, "") for x in mols) + folded[m.end():]).strip()
        return text

    def _dr_read(self, text, r, code=None):
        """An unresolved line (nothing in the checker read it) whose normalised name is exactly a DR product name or stem
        resolves to that product's ingredients.  Never overrides a reading: the caller asks only for an unresolved line."""
        if not self._dr_alias or self._code_item(code) is not None or r.get("status") != "unresolved" or not isinstance(text, str):
            return r
        # "no_match": nothing read it.  "ambiguous" with no candidate reading at all (a known brand with an FDC letter it does not
        # list, "Valentas D"): nothing to keep either.  An ambiguity the table holds between readings is a ruling and stays.
        if r.get("unresolved_reason") != "no_match" and not (
                r.get("unresolved_reason") == _AMBIG and not r.get("candidate_sets") and not r.get("candidates")):
            return r
        mols = None
        for v in N.variants(N.fold(text)):
            mols = self._dr_alias.get(v)
            if mols:
                break
        if not mols:
            return r
        return {"input": text, "status": "resolved",
                "ingredients": [{"mol_id": m, "name": self.names.get(m, "mol:%d" % m), "match": "brand", "has_pairs": self.has_pairs(m),
                                 "mol_status": self.status.get(m, ""), "dr_alias": True} for m in mols],
                "form": r.get("form"), "route": r.get("route"), "form_source": r.get("form_source") or "none",
                "unresolved_reason": None}

    def _product_sets(self, text):
        """The ingredient sets of every known product whose own name is this text (formulary item, table brand, alias, DR
        combination name), by the normalised name with and without strength / form words."""
        out = set()
        for v in N.variants(N.fold(text)):
            for it in self.item_text.get(v, ()):
                if len(set(it.mols)) >= 2:
                    out.add(frozenset(it.mols))
            if v in self.brand_idx:
                rec = self._brand_rec(v)
                if rec and rec[0] and len(rec[0]) >= 2:
                    out.add(frozenset(rec[0]))
            a = self.alias.get(v)
            if a and a[0] and len(a[0]) >= 2:
                out.add(frozenset(a[0]))
            c = self._dr_combo.get(v)
            if c is not None:
                out.update(c if isinstance(c, tuple) else (c,))
            m = self._dr_alias.get(v)
            if m and len(m) >= 2:
                out.add(frozenset(m))
        return out

    def one_product(self, text, mols, known=None):
        """True when a line that read as `mols` is ONE product: a single molecule, a set the table / catalog names as a
        combination product, or the name of a known combination (table brand, formulary item, DR product) whose own
        ingredients are exactly `mols`.  Anything else with two or more molecules is several medicines."""
        mols = frozenset(mols)
        if len(mols) < 2:
            return True
        if mols in self.known_combinations() or (known and mols in known):
            return True
        return mols in self._product_sets(text) or mols == frozenset(self._dr_exact_mols(N.fold(text), unmapped=True))     # fix 21: the DR product itself

    @staticmethod
    def _keys_ok(keys):
        """True when the table's *_light keys already equal our LIGHT rule (sampled)."""
        return all(N.light(k) == k for k in keys[::499])

    def _build_aliases(self):
        header, rows = self._table("aliases", True)
        ia, im, ik = header.index("alias_light"), header.index("mol_id"), header.index("kind")
        keys = [r[ia] for r in rows]
        if not self._keys_ok(keys):
            keys = [N.light(k) for k in keys]
        single, multi = {}, {}
        self._inn = set()
        self._inn_mols = {}
        self.alias_amb = {}
        ruled = {}
        self._earlier = set()
        for key, r in zip(keys, rows):
            if r[ik].strip() in _RULED:
                ruled.setdefault((key, r[ik].strip()), set()).add(int(r[im]))
                continue                  # a whole-line ruling is no alias: it never answers for a word inside a line
            if key in EXCIPIENT_ALIASES:
                continue
            if not key or N.form_only(key):
                continue                  # res11c D1: a form word (cream, gel, tablet ...) is never an alias on its own
            if r[ik].strip() in ("preferred", "rxnorm"):
                self._inn.add(key)        # res11d (142.1): the molecule's own INN / RxNorm name, not an abbreviation / synonym
                self._inn_mols.setdefault(key, set()).add(int(r[im]))
            if r[ik].strip() == _EARLIER:
                self._earlier.add(key)
            e = (int(r[im]), r[ik].strip() in ("confirmed_fix", _EARLIER))
            first = single.get(key)
            if first is None:
                single[key] = e
            elif first != e:
                lst = multi.get(key)
                if lst is None:
                    multi[key] = [first, e]
                else:
                    lst.append(e)
        self._ruled = {k: (kind, tuple(sorted(m))) for (k, kind), m in ruled.items()}
        self.alias = {k: ((m,), "confirmed_fix" if fix else "exact_alias") for k, (m, fix) in single.items()}
        for key, lst in multi.items():
            allm = {m for m, _ in lst}
            fix = {m for m, f in lst if f}
            if fix:
                self.alias[key] = (tuple(sorted(fix)), "confirmed_fix")
            elif len(allm) == 1:
                self.alias[key] = ((next(iter(allm)),), "exact_alias")
            else:
                self.alias[key] = (None, "exact_alias")
                self.alias_amb[key] = tuple(sorted(allm))

    def _build_items(self):
        for r in self._dicts_of("formulary_items"):
            it = _Item()
            it.code = r.get("item_code", "")
            it.text = r.get("item_text", "")
            it.form = N.canonical_form(r.get("form"))
            it.route = N.canonical_route(r.get("route"))
            it.mols = _mols(r.get("mol_ids", ""))
            it.reason = r.get("unresolved_reason", "")
            it.generic = r.get("generic_text", "")
            it.pc = None
            if it.code:
                self.item_code.setdefault(it.code.casefold(), it)
            key = N.light(r.get("item_light") or it.text)
            if key:
                self.item_text.setdefault(key, []).append(it)

    def _fast_text(self, name):
        """Folder tables only: (header, body) of a big csv for the regex fast paths, else None."""
        if self._src is not None:
            return None
        path = self._dir / (name + ".csv")
        if not path.exists():
            return None
        text = path.read_text(encoding="utf-8-sig")
        head, _, body = text.partition("\n")
        if "\r" in body:
            return None
        return [h.strip() for h in next(csv.reader([head]))], body

    @staticmethod
    def _complete(rows, body):
        return len(rows) == body.count("\n") + (1 if body and not body.endswith("\n") else 0)

    def _ensure_brands(self):
        if self._brands_ready:
            return
        self._brands_ready = True
        keys = pids = forms = None
        ft = self._fast_text("brands")
        if ft and ft[0][:5] == ["product_id", "brand_name", "brand_light", "form", "route"]:
            rows = _BRAND_ROW.findall(ft[1])    # one C-speed pass; brand_name may be quoted
            if self._complete(rows, ft[1]):
                if rows:
                    pid_col, key_col, forms = zip(*rows)
                    keys, pids = list(key_col), list(map(int, pid_col))
                else:
                    keys, pids, forms = [], [], []
        if keys is None:                          # generic path (pack, odd layout)
            h2, rows2 = self._table("brands")
            if not rows2:
                return
            cols = list(zip(*rows2))
            keys = list(cols[h2.index("brand_light")])
            pids = list(map(int, cols[h2.index("product_id")]))
            fcol = list(cols[h2.index("form")]) if "form" in h2 else [""] * len(keys)
            rcol = list(cols[h2.index("route")]) if "route" in h2 else [""] * len(keys)
            forms = [f + "," + r for f, r in zip(fcol, rcol)]
        if not self._keys_ok(keys):
            keys = [N.light(k) for k in keys]
        n = len(keys)
        self._bkey, self._bpid, self._bform = keys, pids, forms
        idx = dict(zip(keys, range(n)))                  # last occurrence wins here ...
        if len(idx) != n:                                # ... so find duplicates explicitly
            dup = {}
            for i, k in enumerate(keys):
                if idx[k] != i or k in dup:
                    dup.setdefault(k, []).append(i)
            for k, lst in dup.items():
                idx[k] = lst[0]
            self.brand_dup = dup
        self._brand_idx = idx

    @property
    def brand_idx(self):
        self._ensure_brands()
        return self._brand_idx

    def _load_ingredients(self):
        """brand_ingredients -> two sorted parallel lists (lazy: first brand hit or warm())."""
        self._ing_loaded = True
        rows = None
        ft = self._fast_text("brand_ingredients")
        if ft and ft[0][:2] == ["product_id", "mol_id"]:
            rows = _ING_ROW.findall(ft[1])
            if not self._complete(rows, ft[1]):
                rows = None
        if rows is None:
            ih, irows = self._table("brand_ingredients")
            if not irows:
                return
            rows = [(r[ih.index("product_id")], r[ih.index("mol_id")]) for r in irows]
        pids = list(map(int, [r[0] for r in rows]))
        mols = list(map(int, [r[1] for r in rows]))
        if pids != sorted(pids):
            order = sorted(range(len(pids)), key=lambda i: (pids[i], mols[i]))
            pids, mols = [pids[i] for i in order], [mols[i] for i in order]
        self._ing_pid, self._ing_mol = pids, mols

    def _ensure_pairs(self):
        """Set of molecule ids that appear in pairs.csv (None when the table has no pairs file)."""
        if self._pairs_ready:
            return
        self._pairs_ready = True
        rows = None
        ft = self._fast_text("pairs")
        if ft and ft[0][:2] == ["mol_a", "mol_b"]:
            rows = _PAIR_ROW.findall(ft[1])
            if not self._complete(rows, ft[1]):
                rows = None
        if rows is None:
            ph, prows = self._table("pairs")
            if not ph:
                return                      # no pairs table: has_pairs is True for everything
            rows = [(r[ph.index("mol_a")], r[ph.index("mol_b")]) for r in prows]
        s = set()
        for a, b in rows:
            s.add(int(a))
            s.add(int(b))
        self._pair_mols = s - _ROWS_NOT_READ

    def has_pairs(self, mol):
        self._ensure_pairs()
        return True if self._pair_mols is None else mol in self._pair_mols

    def _brand_mols(self, i):
        if not self._ing_loaded:
            self._load_ingredients()
        pid = self._bpid[i]
        lo = bisect_left(self._ing_pid, pid)
        hi = bisect_right(self._ing_pid, pid)
        return tuple(sorted(set(self._ing_mol[lo:hi])))

    def _brand_rec(self, key):
        """-> (mols|None if ambiguous, form, route) or None if the key is not a brand / has no ingredients."""
        i = self.brand_idx.get(key)
        if i is None:
            return None
        rows = self.brand_dup.get(key, (i,))
        sets = {self._brand_mols(j) for j in rows}
        sets.discard(())
        if not sets:
            return None
        fr = [self._bform[j].partition(",") for j in rows]
        forms = {N.canonical_form(x[0]) for x in fr}
        routes = {N.canonical_route(x[2]) for x in fr}
        return (next(iter(sets)) if len(sets) == 1 else None,
                next(iter(forms)) if len(forms) == 1 else None,
                next(iter(routes)) if len(routes) == 1 else None)

    def warm(self):
        """Build the lazy indexes now (ingredients, fuzzy, brand-prefix, token keys); else built on first use."""
        was = gc.isenabled()
        gc.disable()
        try:
            return self._warm()
        finally:
            if was:
                gc.enable()
            gc.freeze()

    def _warm(self):
        self._ensure_brands()
        self._ensure_pairs()
        if not self._ing_loaded:
            self._load_ingredients()
        if self._fz is None:
            smap = {}
            for k in set(self.alias) | set(self.brand_idx) | self.nondrug:
                if len(k) <= _FUZZY_MAX_KEY:           # long chemical names are never typed with typos
                    smap.setdefault(stem(k) or k, []).append(k)
            self._stem_keys = smap
            self._fz = FuzzyIndex(smap)
            self._fz.build_all()
        if self._sorted_brand is None:
            self._sorted_brand = sorted(self.brand_idx)
        self._tl_keys()
        self._generics()
        self._damage_index()
        self._listings()
        self._bf_index()
        return self

    # ------------------------------------------------------------------ lookups
    def _ingredient_word(self, w):
        a = self.alias.get(w)
        return bool(a and a[0] and any(self.has_pairs(m) for m in a[0]))

    def _salt_words(self):
        """The hand list minus every word that is itself an ingredient of this table (an alias key of a
        molecule: calcium, magnesium, potassium, zinc ...).  Checked against the molecules at load, not by a list."""
        if getattr(self, "_sw", None) is None:
            self._sw = frozenset(w for w in SALT_WORDS if not self._ingredient_word(w))
        return self._sw

    def _salt_parent(self, v):
        """Key without leading/trailing salt words ("cefoperazone sodium" -> "cefoperazone"), else None."""
        toks = v.split()
        sw = self._salt_words()
        i, j = 0, len(toks)
        while i < j and toks[i] in sw:
            i += 1
        while j > i and toks[j - 1] in sw:
            j -= 1
        if (i == 0 and j == len(toks)) or i >= j:
            return None
        parent = " ".join(toks[i:j])
        if N.form_only(parent):
            return None                   # res11c D1: nothing but salt + form words remain: never a molecule
        return parent if len(parent) >= 4 else None

    def _written_salt(self, v, parent, pmols):
        """The longest part of v around `parent` that is itself a molecule with pair rows other than the parent's."""
        toks, p = v.split(), parent.split()
        at = next((i for i in range(len(toks) - len(p) + 1) if toks[i:i + len(p)] == p), None)
        if at is None:
            return None
        for n in range(len(toks) - 1, len(p), -1):
            for i in range(max(0, at + len(p) - n), min(at, len(toks) - n) + 1):
                a = self.alias.get(" ".join(toks[i:i + n]))
                if a and a[0] is not None and a[0] != pmols and any(self.has_pairs(m) for m in a[0]):
                    return tuple(a[0])
        return None

    def _first_written_salt(self, v):
        """v is no name of the table, but a leading part of it that ENDS in a salt / ion word is a molecule with pair rows,
        and exactly one more salt name follows (hydrate words aside):
        two salt names run together at entry -> that molecule (the salt written first).
        A real salt ("thiopental sodium") is a name of the table as a whole, so it never gets here."""
        if v in self.alias or v in self.link or v in self.brand_idx or v in self.item_text:
            return None
        toks = v.split()
        n0, found = 0, None
        for n in range(2, len(toks)):
            if toks[n - 1] in _SUB_SALT or toks[n - 1] == "hcl":
                head = " ".join(toks[:n])
                a = self.alias.get(head) or self.alias.get(head.replace("sulphate", "sulfate"))
                # a longer head that reads as the same molecule ("zinc sulfate sodium") is itself a run-together
                if a and a[0] is not None and any(self.has_pairs(m) for m in a[0]) and (not found or a[0] != found[0]):
                    n0, found = n, a
        if not found or any(t not in SALT_WORDS for t in toks[n0:]) \
                or sum(t not in _SUB_HYDRATE for t in toks[n0:]) != 1:
            return None       # not exactly one more salt name: left to the stray-salt-word rule
        return found

    def _ruled_name(self, folded):
        """-> (alias kind, mols) when the line is exactly a ruled name, strength and form words aside; else None.  A
        longer brand name or formulary text written in full keeps its own reading, and two or more bare numbers
        ("30/70") name a preparation: no ruling."""
        v2 = N.stripped(folded)
        words = v2.split()
        keys = [v2]
        if sum(w.isdigit() for w in words) == 1:
            keys.append(" ".join(w for w in words if not w.isdigit()))
        for k in keys:
            if k in self._ruled:
                if self._ruled[k][0] == _DOSED:
                    return None                 # read by _dosed_read
                line = N.light(folded)
                if line != k and (line in self.item_text or self._brand_sets(line)):
                    return None
                return self._ruled[k]
        return None

    def _dosed_read(self, folded):
        """A line that is nothing but a name with two readings (procaine), with its strength, presentation and the words
        that tell them apart -> (mols, flagged) or None.  A concentration or an anaesthetic word: the molecule whose own
        name it is.  Units or a penicillin word: the ruled (dosed) molecule.  Anything else, or both signs: BOTH are
        checked and the line is flagged; neither is ever dropped on a guess."""
        words = N.light(N.strip_text(folded)).split()
        for key, (kind, ruled) in self._ruled.items():
            if kind != _DOSED or key not in N.light(folded).split():
                continue
            rest = [w for w in words if w != key and not any(c.isdigit() for c in w) and w not in _DOSED_FILLER
                    and w not in N.STRIP_TOKENS]
            if rest or words.count(key) > 1:
                continue
            line = N.light(folded)
            if line != key and not line.startswith(key + " injection") and (line in self.item_text or self._brand_sets(line)):
                continue                      # a product name or item text written in full keeps its own reading
            own = tuple(sorted(self._inn_mols.get(key, set()) - set(ruled)))
            if not own:
                continue
            solution = bool(_PERCENT.search(folded) or _CONCENTRATION.search(folded)
                            or _ANAESTHETIC.intersection(N.light(folded).split()))
            dosed = bool(_UNITS.search(folded) or _PENICILLIN.search(folded))
            if solution != dosed:
                return (own if solution else ruled), False
            return tuple(sorted(set(own) | set(ruled))), True
        return None

    def _salt_ok(self, full, parent):
        """Strip to the parent only when the full name is no alias, or its molecule(s) have no pairs while the parent has."""
        if full is None:
            return True
        if full[0] is None or full[0] == parent[0]:
            return False                  # ambiguous full name / same molecule: the exact tiers decide
        return (not any(self.has_pairs(m) for m in full[0])) and any(self.has_pairs(m) for m in parent[0])

    def _nearest_with_pairs(self, q):
        """The one molecule WITH pair rows whose alias is within the fuzzy thresholds of q, else None."""
        if self._fzp is None:
            keys = [k for k, (ms, _) in self.alias.items()
                    if ms is not None and len(ms) == 1 and len(k) <= _FUZZY_MAX_KEY and self.has_pairs(ms[0])]
            self._fzp = FuzzyIndex(keys)
        for cand in dict.fromkeys([q, N.stripped(q)]):
            if not cand:
                continue
            _, keys = self._fzp.nearest(cand)
            if keys:
                mols = {self.alias[k][0] for k in keys}
                return next(iter(mols))[0] if len(mols) == 1 else None
        return None

    def _upgrade(self, h, v):
        """Misspelled name landed on a molecule with no pair rows: prefer the one near candidate that has some."""
        if (h is None or len(h.mols) != 1 or h.tier not in ("formulary_code", "exact_alias")
                or self.has_pairs(h.mols[0]) or self.status.get(h.mols[0]) != "name_only"):
            return h                      # only local unanchored names (the misspelling case) are upgraded
        return h                          # a fuzzy neighbour is NEVER a molecule for checking

    def _item_bad(self, it):
        """Why a formulary item's molecule set must not be used as-is, else None:
        'name_only_no_pairs' (C3: every molecule is an unanchored label without pair rows) or
        'partial' (C2: the table itself says some components are unresolved)."""
        if not it.mols:
            return None
        if all(self.status.get(m) == "name_only" and not self.has_pairs(m) for m in it.mols):
            return "name_only_no_pairs"
        if it.reason == "combination_component_unresolved":
            return "partial" if self._item_pc(it)[0] else None
        return None

    def _item_pc(self, it):
        """-> (partial, dropped parts) for an item whose table reason is combination_component_unresolved.
        Parts of the generic text that are only formulation / salt / packaging / supplement words are dropped (listed);
        the item stays partial when any other part does not resolve to molecules of the item's own set."""
        if it.pc is None:
            it.pc = (True, [])                 # re-entrancy guard while the parts resolve
            dropped, partial = [], False
            parts = [x for x in self._split_parts(N.strip_text(N.fold(it.generic))) if N.light(x)]
            if not parts:
                partial = True
            for part in parts:
                ex = None
                if N.droppable(part):
                    h = self._exact_variants(N.variants(part), {})
                    if not h or (h.mols and all(self.status.get(m) == "name_only" and not self.has_pairs(m)
                                                for m in h.mols)):
                        dropped.append(part.strip())
                        continue
                m, why, _ = self._part(part, own=True)
                if why or not m or not set(m) <= set(it.mols):
                    partial = True
            it.pc = (partial, dropped)
        return it.pc

    # ------------------------------------------------------------------ sources that disagree
    def _brand_sets(self, key):
        """Distinct non-empty ingredient sets of the brand rows whose key is exactly `key`."""
        if key not in self.brand_idx:
            return []
        rows = self.brand_dup.get(key, (self.brand_idx[key],))
        return sorted({self._brand_mols(j) for j in rows} - {()})

    def _family_sets(self, key):
        """Ingredient sets of the brand rows for an item's own name (exact key, then the variant-word family,
        narrowed by the item's form word)."""
        self.warm()
        self._ensure_vindex()
        toks = key.split()
        rows = list(self.brand_dup.get(key, ())) or ([self.brand_idx[key]] if key in self.brand_idx else [])
        q = self._vtoks(toks)
        if q:
            rows = rows or (self._vidx.get(q, []) + self._vidx_bare.get(tuple(t for t in q if t not in N.RELEASE_MODIFIERS), []))
        sets, _ = self._fam_sets(rows, N.parse_form(list(toks)))
        return sorted(sets)

    def _shadow_union(self, st, mols):
        """A formulary item that matched the line but is not usable on its own (partial
        combination) names molecules the brand set lacks -> the sources disagree: the line checks the UNION of both
        and is flagged (sources_disagree).  -> union tuple, or None when they agree."""
        u = set(mols)
        for _kind, im in st.get("shadow", ()):
            if any(m not in mols for m in im):
                u.update(im)
        return tuple(sorted(u)) if u != set(mols) else None

    def _item_hit(self, it, st, v):
        """Usable formulary item matched by text or code -> _Hit.  when the same table's brand rows for
        that name carry molecules the item lacks, the item's set stays and the brand's extra molecules with pair rows
        are listed unchecked; an item set without any pair rows against a brand set with pair rows is ambiguous."""
        h = self._upgrade(_Hit(it.mols, "formulary_code", item=it), v)
        if h is None or not h.mols:
            return h
        extra = self._item_vs_brand(it)
        if extra is None:
            return h
        h.mols = tuple(sorted(set(h.mols) | set(extra)))       # union of item and brand sets, flagged
        h.extras = dict(h.extras, _disagree=True)
        return h

    def _item_vs_brand(self, it):
        """Molecules the same table's brand rows for the item's name carry and the item lacks (None when they agree;
        () when an insulin item only lists MORE than its brand rows: nothing to add, still a disagreement)."""
        key = N.light(it.text)
        if not key:
            return None
        sets = self._family_sets(key)
        if not sets:
            return self._insulin_brand_part(it)
        if it.mols in sets:
            return None                     # some brand row of that name agrees with the item
        extra = sorted({m for s_ in sets for m in s_ if m not in it.mols})
        if not extra:
            return None
        return tuple(extra)

    def _insulin_brand_part(self, it):
        """v101t: a "<generic>-<BRAND>" item text with no brand rows of its own: where the brand rows of the BRAND part
        (or of its first word) hold another insulin than the insulin(s) the item lists ('insulin -NOVORAPID FLEXPEN': regular vs aspart),
        those are the extra molecules; () when the item lists them all plus another the brand rows lack.  Insulins only: brand parts of other items are too loose a key."""
        def insulins(ms):
            return bool(ms) and all("insulin" in self.names.get(m, "").lower() for m in ms)
        generic = N.light(it.generic)
        if not generic or not insulins(it.mols):
            return None
        for i, c in enumerate(it.text):
            if c == "-" and N.light(it.text[:i]) == generic:
                brand = N.light(it.text[i + 1:])
                if not brand:
                    return None
                # the brand part, else its first word ('NOVORAPID PENFIL': no brand row spells the device that way)
                sets = self._family_sets(brand) or self._family_sets(brand.split()[0])
                if not sets or it.mols in sets or not all(insulins(s_) for s_ in sets):
                    return None
                held = {m for s_ in sets for m in s_}
                extra = tuple(sorted(held - set(it.mols)))
                return extra if extra or set(it.mols) - held else None
        return None

    def _line_multi(self, folded):
        return len([x for x in self._split_parts(N.strip_text(folded)) if N.light(x)]) >= 2

    def _cover(self, folded, mols):
        """A multi-part line resolved through one source (token_longest) -> (mols plus any molecule a part
        resolves to that the source left out, [parts nothing resolved, each with its reason])."""
        out, unchecked = set(mols), []
        for part in self._split_parts(N.strip_text(folded)):
            if not N.light(part):
                continue
            m, why, ex = self._part(part)
            if why:
                unchecked.append({"text": part.strip(), "reason": why})
            elif m:
                out.update(m)
                unchecked.extend(ex.get("_unchecked", ()))
        return tuple(sorted(out)), unchecked

    def _exact(self, v, st):
        """Exact tiers for one key: formulary text, salt parent, alias, interaction link, brand."""
        items = self.item_text.get(v)
        shared_amb = False
        if items:
            sets = {i.mols for i in items if i.mols}
            line = st.get("line")
            shared = line is not None and v != line and len(self._item_stripped().get(v, ())) > 1
            if shared:                       # a short key shared by different products (PREDMET eye / tab): not an item match
                sets = set()
                shared_amb = True
            if len(sets) == 1:
                it = next(i for i in items if i.mols)
                bad = self._item_bad(it)
                if bad is None:
                    return self._item_hit(it, st, v)
                st.setdefault("shadow", []).append((bad, it.mols))      # not a usable resolution
                if st.get("item") is None:
                    st["item"] = it
            if len(sets) > 1:               # the formulary itself disagrees: terminal, never fall through
                return _Hit(None, "ambiguous")
            elif st.get("item") is None:
                st["item"] = items[0]
        a = self.alias.get(v)
        if not st.get("multi"):
            first = self._first_written_salt(v)
            if first:
                return _Hit(first[0], first[1], extras={m: {"salt_stripped": True} for m in first[0]})
        parent = self._salt_parent(v)
        if parent is not None and v not in self.link and not st.get("multi"):
            # the salt strip is for ONE component; a multi-part line is split first (_combination)
            # salt words stripped: the parent molecule is looked up FIRST
            pa = self.alias.get(parent)
            if pa and pa[0] is not None and self._salt_ok(a, pa):
                written = self._written_salt(v, parent, pa[0])
                if written:
                    # r15b: stray salt words around a written salt: could-not-check, never the bare ion
                    st["ambiguous"] = True
                    st.setdefault("candidates", []).extend([written, tuple(pa[0])])
                    return _Hit(None, "ambiguous")
                h = _Hit(pa[0], pa[1], extras={m: {"salt_stripped": True} for m in pa[0]})
                return self._upgrade(h, parent) if pa[1] == "exact_alias" else h
        if a:
            if a[0] is None:
                st["ambiguous"] = True
            else:
                return self._upgrade(_Hit(a[0], a[1]), v)
        l = self.link.get(v, 0)
        if l != 0:
            if l is None:
                st["ambiguous"] = True
            else:
                return _Hit(l, "interaction_link")
        b = self._brand_rec(v) if v in self.brand_idx else None
        if b is None and v in self.brand_idx:
            st["brand_no_ing"] = True            # the brand row exists but the table lists no ingredients
        if b:
            if b[0] is None:
                st["ambiguous"] = True
                st.setdefault("amb_sets", []).extend(self._brand_sets(v))    # kept for later variants
            else:
                # the same table's formulary item(s) with this brand stem disagree with the brand rows
                # on the ingredient set -> ambiguous, unless the line is that item's exact text / code (handled above).
                isets = self._item_good().get(v, ())
                if isets and any(m != b[0] for m in isets):
                    # brand rows vs the formulary item disagree -> check the union, flag the line
                    return _Hit(tuple(sorted(set(b[0]).union(*isets))), "brand", brand=b, extras={"_disagree": True})
                un = self._shadow_union(st, b[0])
                if un:
                    return _Hit(un, "brand", brand=b, extras={"_disagree": True})
                return _Hit(b[0], "brand", brand=b)
        if shared_amb:
            return _Hit(None, "ambiguous")
        return None

    def _named_missing(self, folded, mols):
        """res11c D2: molecules the line text names exactly (word-bounded, one molecule, with pair rows, not a form word)
        that the chosen brand's ingredient set lacks.  The line and the brand disagree: the caller adds them and flags."""
        toks = N.light(N.strip_text(folded)).split()
        out = set()
        n = len(toks)
        for i in range(n):
            for j in range(min(n, i + 4), i, -1):
                key = " ".join(toks[i:j])
                if N.form_only(key):
                    continue
                a = self.alias.get(key)
                if a and a[0] is not None:
                    said = a[0] if len(a[0]) == 1 else ()
                else:
                    # v101t: an INN the table marks ambiguous ('doxepin') still names its own molecule(s) in a brand line
                    said = self._inn_mols.get(key, set()) if a else set()
                    said = () if said & set(mols) else said
                out.update(m for m in said if m not in mols and self.has_pairs(m))
        return out

    def _exact_line(self, line):
        """res11d (i): the whole line is a formulary item's exact text or an exact brand name: it is never
        second-guessed by the stripped-variant / short-abbreviation rules (those are for stripped, shortened or partial text).
        v101: a brand name whose rows list NO ingredients has no set of its own that could win, so it gets no exemption:
        a molecule that only shares one of its words ('Elm 0.5mg Tablet' -> elm extract) is judged like any stripped hit."""
        return line in self.item_text or bool(self._brand_sets(line))

    def _exact_variants(self, vs, st):
        line = st.get("line")
        whole = line if line is not None else vs[0]
        wholes = {whole, vs[0]} | ({vs[1]} if len(vs) > 1 and vs[1].replace(" ", "") == vs[0].replace(" ", "") else set())
        for v in vs:
            h = self._exact(v, st)
            if h:
                h.full = (v == line)          # the matched key IS the whole line: only then may it supply a form
                if h.mols and not st.get("own") and not self._exact_line(whole) and h.tier in (
                        "exact_alias", "interaction_link", "formulary_code", "brand") and (
                        v not in wholes or (h.tier == "exact_alias" and v not in self._inn)):
                    # res11d (A/B/C): a stripped variant must not silently become another molecule / product
                    cf = self._stripped_conflict(whole, v, h, st.get("strip"), v not in wholes)
                    if cf:
                        _note(st, cf)
                        return _Hit(None, "ambiguous")
                if h.mols and h.tier == "confirmed_fix" and v not in wholes and not st.get("own") \
                        and not self._exact_line(whole):
                    cf = self._own_name_conflict(v, h, st.get("strip") or whole)
                    if cf:
                        _note(st, cf)
                        return _Hit(None, "ambiguous")
                if h.mols and h.tier == "exact_alias" and v != whole and v not in self._inn and (
                        (whole in self.brand_idx and not self._brand_sets(whole))
                        or self._written_bare_brand(st.get("strip") or whole)):
                    # v101t: the line is a brand listed WITHOUT ingredients, and only a word of it is a synonym of a
                    # molecule ('Match 150mg Injection', 'match' -> lufenuron): could-not-check, the reading listed.
                    # v101f4: the same brand written with a strength and / or short form words ('Inj Match 150mg')
                    _note(st, [tuple(h.mols)])
                    return _Hit(None, "ambiguous")
                if h.mols and st.get("ambiguous") and h.tier != "ambiguous":
                    # a longer variant of the line was ambiguous (brand rows / alias disagree) and a shorter
                    # variant now resolves: the sources disagree, so the line is ambiguous, never the shorter key's set
                    prior = [s_ for s_ in st.get("amb_sets", ()) if s_ != h.mols]
                    _note(st, [tuple(h.mols)] + prior[:5])
                    return _Hit(None, "ambiguous")
                return h
        return None

    def _written_bare_brand(self, strip):
        """v101f4: the name words of the line (strength, numbers, form / route / frequency words out, variant words
        kept) are exactly those of some brand, and NO brand with those words lists any ingredient."""
        self.warm()
        self._ensure_vindex()
        rows = self._vidx.get(self._vtoks(strip.split()))
        return bool(rows) and not any(self._brand_mols(j) for j in rows)

    def _own_name_conflict(self, v, h, strip):
        """v101t: a confirmed name fix answers for its own key `v`.  Where the line has MORE name words than the key
        ('Myo MR 150', fix of 'myo') and brand rows carry exactly those words with sets lacking the fix's molecule(s),
        -> the candidate sets, else None."""
        self.warm()
        self._ensure_vindex()
        q = self._vtoks(strip.split())
        if q == self._vtoks(v.split()):
            return None
        sets, _ = self._fam_sets(self._vidx.get(q, []))
        bad = sorted(s_ for s_ in sets if not set(h.mols) <= set(s_))
        return [tuple(sorted(h.mols))] + bad[:5] if bad else None

    # ------------------------------------------------------------------ brand families (C2)
    _NUMTOK = re.compile(r"^\d+(?:mg|mcg|g|ml|iu|u|l|kg|gm|gms|meq|mmol)?$|^(?:mg|mcg|g|ml|iu|u|l|kg|gm|gms|meq|mmol)$")
    _DROP = frozenset(N.FORM_TOKENS) | frozenset(N.ROUTE_TOKENS) | frozenset(N.FREQ_TOKENS) | N._EYE | N._EAR

    def _vtoks(self, toks):
        """Brand-family key tokens: strengths, numbers, form / route / frequency words dropped; variant words
        (mr, cv, ct, h, s, d, p, plus, forte, gold, spas, ...) KEPT."""
        out = []
        for i, t in enumerate(toks):
            if t in self._DROP or t.isdigit():
                continue
            if self._NUMTOK.match(t):
                if t in ("g", "l", "u") and not (i and any(c.isdigit() for c in toks[i - 1])):
                    pass                    # res11d (C): a bare 'G' / 'L' / 'U' is a variant word of the name, not a unit
                else:
                    continue
            out.append(t)
        return tuple(out)

    def _ensure_vindex(self):
        if getattr(self, "_vidx", None) is not None:
            return
        self._ing_loaded or self._load_ingredients()
        full, bare = {}, {}
        mods = N.RELEASE_MODIFIERS
        for i, k in enumerate(self._bkey):
            q = self._vtoks(k.split())
            if not q:
                continue
            full.setdefault(q, []).append(i)
            qb = tuple(t for t in q if t not in mods)
            if qb and qb != q:
                bare.setdefault(qb, []).append(i)
        self._vidx, self._vidx_bare = full, bare

    _NUM = re.compile(r"\d+(?:\.\d+)?")

    def _fam_sets(self, rows, pf=None, nums=None):
        """rows -> (list of distinct non-empty ingredient sets, rows used).  A form word in the line narrows the
        rows when at least one row has that form.  (`nums` is accepted and ignored: see below.)"""
        # res11d (iii)/(iv): a number in the line NEVER narrows the family to one sibling (the strength can
        # match more than one product, and a number pick dropped a sibling's ingredient: 'VOGLISTAR GM 1 TAB 1g').
        if pf:
            keep = [j for j in rows if N.canonical_form(self._bform[j].partition(",")[0]) == pf]
            if keep:
                rows = keep
        sets = {}
        for j in rows:
            m = self._brand_mols(j)
            if m:
                sets.setdefault(m, j)
        return sets, rows

    def _v1_family(self, rows, st, nums, guard):
        """The v1.0.0 `candidates` of one family answer.  v1.0.0 listed them after narrowing by the line's numbers;
        this list is output only and picks nothing."""
        pf, full = st.get("pf_v1"), rows
        if nums:
            rows = [j for j in rows if nums <= set(self._NUM.findall(self._bkey[j]))] or rows
        sets = self._fam_sets(rows, pf)[0]
        if guard and len(sets) == 1:
            sets = {m for m in (self._brand_mols(j) for j in full) if m} if len(
                {self._brand_mols(j) for j in full}) > 1 else ()
        elif len(sets) < 2:
            sets = ()
        if sets:
            st.setdefault("v1", []).extend(sorted(sets)[:6])

    def _fam_hit(self, rows, st, pf=None, key=None, nums=None, guard=False):
        self._v1_family(rows, st, nums, guard)
        rows0 = rows
        sets, rows = self._fam_sets(rows, pf, nums)
        if not sets:
            return None
        if guard and len(sets) == 1:       # r11d guard: a family that holds siblings with different ingredient sets is never narrowed to one
            full = {self._brand_mols(j) for j in rows0}          # an ingredient-less sibling row counts as a different set
            if len(full) > 1:
                st.setdefault("candidates", []).extend(sorted(m for m in full if m)[:6])
                return _Hit(None, "ambiguous")
        if self._family_form_contradicts(rows, st, rows0):      # the line's oral solid is no product of this family: could not check
            return _Hit(None, "ambiguous")
        if len(sets) == 1:
            core = next(iter(sets))
            isets = self._item_good().get(key, ()) if key else ()
            if isets and any(m != core for m in isets):       # union of both, flagged
                return _Hit(tuple(sorted(set(core).union(*isets))), "brand",
                            brand=(core, None, None), extras={"_disagree": True})
            fr = [self._bform[j].partition(",") for j in rows]
            forms = {N.canonical_form(x[0]) for x in fr}
            routes = {N.canonical_route(x[2]) for x in fr}
            return _Hit(core, "brand", brand=(core, next(iter(forms)) if len(forms) == 1 else None,
                                              next(iter(routes)) if len(routes) == 1 else None))
        st.setdefault("candidates", []).extend(sorted(sets)[:6])
        return _Hit(None, "ambiguous")

    _ORAL_SOLID_WORDS = frozenset({"tablet", "tablets", "tab", "tabs", "capsule", "capsules", "cap", "caps"})
    _NON_ORAL_FORMS = frozenset({"cream", "ointment", "gel", "lotion", "shampoo", "soap", "injection", "infusion", "eye drops",
                                 "ear drops", "nasal spray", "nasal drops", "topical", "ophthalmic", "otic", "pessary"})
    _NON_ORAL_ROUTES = frozenset({"topical", "skin", "ophthalmic", "otic", "nasal", "vaginal", "intravenous", "intramuscular",
                                  "subcutaneous", "injection"})

    def _family_form_contradicts(self, rows, st, rows_all=None):
        """A brand family whose every product is a cream, injection or other non-oral form, read for a line that writes an
        oral solid ('Fluo 20mg Tablet' is not the fluorouracil cream 'Fluo Cream'): the family is no reading of that line."""
        line = (st.get("orig_line") or st.get("line") or "")
        toks = set(line.split())
        if rows and not (toks & self._ORAL_SOLID_WORDS):
            emptied = self._family_all_oral_for_local_line(rows_all or rows, line)    # the whole brand family, not the narrowed rows: 7.0.3 fix 19 (O9 / Addendum D): the reverse direction
            if emptied:
                self._gate_seen.hit = True      # fix 21: _dr_instead looks for the product itself
            return emptied
        if not (toks & self._ORAL_SOLID_WORDS) or not rows:
            return False
        for j in rows:
            f, _, r = self._bform[j].partition(",")
            if not (N.canonical_form(f) in self._NON_ORAL_FORMS or (N.canonical_route(r) or r) in self._NON_ORAL_ROUTES):
                return False
        return True

    _STEM_STRIP_WORDS = _SKIN_LINE_WORDS | frozenset(("drops", "mouth", "dusting", "powder"))     # words that are not the brand stem
    _ORAL_FORMS = frozenset({"tablet", "tablets", "capsule", "capsules", "syrup", "suspension", "oral solution", "oral suspension", "oral drops",
                             "powder", "granules", "sachet", "chewable tablet", "dispersible tablet", "extended release tablet",
                             "film coated tablet", "oral liquid", "solution"})

    def _family_all_oral_for_local_line(self, rows, line):
        """fix 19 (Addendum D) / fix 20: the line names a local form word (gel, emulgel, cream, soap, spray, liniment ...) and every product of the brand
        family is taken by mouth: 'Rexol Gel' is not the paracetamol tablet 'Rexol'. The family is no reading of that line."""
        # fix 21 (D1): a family holding a nitrate is never emptied; this outranks every condition below
        fam = {m for j in rows for m in (self._brand_mols(j) or ())}
        if any(c.startswith(_NITRATE_ATC) for m in fam for c in self.atc.get(m, ())):
            return False
        toks = line.split()
        lw = N.line_word_form(toks)
        said = set(toks) & _SKIN_LINE_WORDS
        # only a skin line: a gargle, mouth wash, eye / ear drops, dental gel or oral powder keeps its own reading (_NOT_SKIN).
        # "none" = normalise's list has no phrase for the word (emulgel, liniment, spray, oint, topical)
        if lw[0] == "ambiguous" or not (said or (lw[0] == "ok" and N._phrase_kind(lw[1]) == "skin")) or set(toks) & _NOT_SKIN:
            return False
        # fix 21 (D1): "spray" alone is no proof of a skin line (nasal and under-the-tongue sprays): only a painkiller family is
        # emptied, or one where DR knows this very spray's composition, which is then read instead (_dr_instead)
        if said == {"spray"} and not (lw[0] == "ok" and N._phrase_kind(lw[1]) == "skin") and not any(
                c.startswith(_SPRAY_PAIN_ATC) for m in fam for c in self.atc.get(m, ())) and not self._dr_exact_mols(line):
            return False
        for j in rows:
            f, _, r = self._bform[j].partition(",")
            cf = N.canonical_form(f)
            if (lw[1] and (cf == lw[1] or lw[1] in (f or ""))) or said & set((f or "").split()):      # the family has the very form the line names
                return False
            if not ((N.canonical_route(r) or r) == "oral" or cf in self._ORAL_FORMS):
                return False
            if cf in self._NON_ORAL_FORMS or N._local_result(cf) or (N.canonical_route(r) or r) in self._NON_ORAL_ROUTES:
                return False
        for j in rows:                           # an antacid gel is swallowed (the grading v2 'oral gel' rule above): no contradiction for the A02 class
            if any(c.startswith("A02") for m in (self._brand_mols(j) or ()) for c in self.atc.get(m, ())):
                return False
        words = [t for t in toks if not t[:1].isdigit() and t not in self._STEM_STRIP_WORDS]
        ml = getattr(self, "_mol_light_names", None)
        if ml is None:
            ml = self._mol_light_names = {N.light(n) for n in self.names.values() if n}
        if " ".join(words) in ml:                # the stem is a molecule's own name ("diclofenac gel"), not a brand word: nothing to contradict
            return False
        stem = " ".join(words[:1]) if words and len(words[0]) >= 4 else " ".join(words[:2])
        if stem:                                 # the brand has a local product under a longer name ("Powergesic 2X Gel", "Digene Gel")
            for k, f in zip(self._bkey, self._bform):
                if k.startswith(stem + " ") or k == stem:
                    ff, _, rr = f.partition(",")
                    if N.canonical_form(ff) in self._NON_ORAL_FORMS or N._local_result(N.canonical_form(ff)) or (N.canonical_route(rr) or rr) in self._NON_ORAL_ROUTES:
                        return False
        return True

    def _dr_exact_mols(self, line, unmapped=False):
        """fix 21 (D2): the table molecules of the DR product whose own full name is this line (pack size aside); () when DR has no
        such product, holds two compositions under the name, or none of its constituents is a table molecule. Needs the DR
        constituent file the API uses (env DDI_DR_CONSTITUENTS); without it nothing changes.
        unmapped: only a product DR holds as unmapped text throughout, which the API's own DR lookup therefore cannot read."""
        drc = getattr(self, "_drc_file", False)
        if drc is False:
            drc = None
            if os.environ.get("DDI_DR_CONSTITUENTS"):
                from api.drconst import DRConst
                drc = DRConst.open(os.environ["DDI_DR_CONSTITUENTS"], os.environ.get("DDI_DR_CONSTITUENTS_SHA256"))
            self._drc_file = drc
        if drc is None:
            return ()
        rec, _why = drc.match(" ".join(_PACK_SIZE.sub(" ", line).split()))
        if not rec or not rec.get("full_name") or (unmapped and any(c["kind"] != "unknown" for c in rec["constituents"])):
            return ()
        by_name = getattr(self, "_mol_by_light", None)
        if by_name is None:
            by_name = self._mol_by_light = {N.light(n): m for m, n in self.names.items() if n}
        mols = set()
        for c in rec["constituents"]:
            if c["kind"] == "molecule":
                mols.add(int(c["target_id"]))
                continue
            if c["kind"] != "unknown":
                continue
            words = N.light(_DR_TOPICAL_TAIL.sub("", (c["name"] or "").lower())).split()
            while words:
                key = " ".join(words)
                m = by_name.get(key)
                if m is None:
                    v = self.alias.get(key)
                    m = v[0][0] if v and v[0] and len(v[0]) == 1 else None
                if m is not None:
                    mols.add(m)
                    break
                if words[-1] not in SALT_WORDS:
                    break
                words.pop()
        return tuple(sorted(m for m in mols if m in self.names and N.light(self.names[m]) not in _NOT_MEANT))

    def _form_picks_base(self, toks, base, pf):
        """res11d (C): the line names a form ('Amlozaar TAB') and a row of the exact stem has that form: the line is that
        row's own name, so longer siblings ('Amlozaar-H') are no candidates.  A bare stem ('Dristan') picks nothing."""
        if not pf or not any(t in N.FORM_TOKENS for t in toks) or " ".join(toks) not in self.item_text:
            return False            # only a line that IS a formulary item's text ("AMLOZAAR TAB"); "Tab Cefisun" is a bare stem
        return any(N.canonical_form(self._bform[j].partition(",")[0]) == pf for j in base)

    def _siblings(self, qb, have):
        """res11d (C): brand rows whose name starts with the stem's words and then carries MORE variant words
        ('dristan' -> 'dristan expectorant'); rows already in `have` are skipped.  -> (rows, overflow)."""
        sb = self._sorted_brand
        key = " ".join(qb)
        lo = bisect_left(sb, key)
        out, seen = [], set(have)
        n = len(qb)
        while lo < len(sb):
            k = sb[lo]
            if k == key or k.startswith(key + " "):
                q2 = self._vtoks(k.split())
                if len(q2) > n and q2[:n] == qb:
                    for j in [self._brand_idx[k]] + list(self.brand_dup.get(k, ())[1:]):
                        if j not in seen:
                            seen.add(j)
                            out.append(j)
                    if len(out) > _PREFIX_CAP:
                        return out, True
            elif not k.startswith(key):
                break
            lo += 1
        return out, False

    def _base_with_siblings(self, toks, key_toks, base, st, pfx, nums):
        """_widened's answer.  The v1.0.0 `candidates` of this step are those of one family answer over the base rows
        and their siblings together."""
        before = list(st.get("v1", ()))
        h = self._widened(toks, key_toks, base, st, pfx, nums)
        st["v1"] = before
        fpb = self._form_picks_base(toks, base, st.get("pf_v1"))
        sib, over = ([], False) if fpb else self._siblings(key_toks, base)
        if not over:
            self._v1_family(base + sib, st, nums, not fpb)
        return h

    def _widened(self, toks, key_toks, base, st, pfx, nums):
        """res11d (iii): the exact-stem rows decide exactly as in r11c; longer siblings ('Fole I', 'Coldex AM')
        may only WIDEN that answer to ambiguous - a sibling is never the narrowed pick, and a stem whose own rows carry
        no ingredient set never borrows a sibling's.  A line that IS a formulary item's text with the item's form on a
        stem row (or an exact formulary text whose own family is one set) names that row, so siblings are no candidates."""
        key = " ".join(key_toks)
        h0 = self._fam_hit(base, st, pfx, key, nums,               # the r11c answer, under the guard's rule
                           not self._form_picks_base(toks, base, pfx))
        if h0 is None or h0.mols is None:
            return h0
        if self._form_picks_base(toks, base, pfx) or st.get("line") in self.item_text:
            return h0
        sib, over = self._siblings(key_toks, base)
        if over:
            return _Hit(None, "ambiguous")
        core = tuple(sorted(h0.brand[0])) if h0.brand else tuple(sorted(h0.mols))
        other = {m for m in (self._brand_mols(j) for j in sib) if m and tuple(sorted(m)) != core}
        if other:
            st.setdefault("candidates", []).extend([core] + sorted(other)[:5])
            return _Hit(None, "ambiguous")
        return h0

    def _line_nums(self, toks):
        return set(self._NUM.findall(" ".join(toks)))

    def _stripped_conflict(self, whole, v, h, strip=None, stripped=True):
        """res11d (A/B/C): the matched key `v` is a STRIPPED variant of the line (strength / form / release words
        removed).  The line's own words, variant words kept, may name a brand family whose ingredient sets do not
        agree with the hit.  -> the candidate sets (list of tuples) when they conflict, else None.
        alias hit: a family set that lacks the alias molecule(s) conflicts; item / brand hit: a set that is not
        inside the hit's set conflicts."""
        self.warm()
        self._ensure_vindex()
        toks = whole.split()
        q = self._vtoks(strip.split() if strip else toks)       # strengths ("0.03% w/v") out, variant words kept
        qb = tuple(t for t in q if t not in N.RELEASE_MODIFIERS)
        if not qb or " ".join(qb) in self.nondrug:
            return None
        if q != qb:
            rows = list(self._vidx.get(q) or (self._vidx.get(qb, []) + self._vidx_bare.get(qb, [])))
        else:
            rows = self._vidx.get(q, []) + self._vidx_bare.get(q, [])
        alias_hit = h.tier in ("exact_alias", "interaction_link")
        if alias_hit and v in self._inn:
            # v101t: a brand whose name BEGINS with a word the stripping drops ('Daily Iron') is not in the family of a
            # molecule's own name when the line lacks that word
            rows = [j for j in rows if self._bkey[j].split()[0] not in self._CUT or self._bkey[j].split()[0] in toks]
        short_abbr = alias_hit and len(v.replace(" ", "")) <= 4 and v not in self._inn
        if short_abbr and stripped:
            # an abbreviation of <= 4 letters never resolves from a line that also carries a form word,
            # a strength or a brand position: could-not-check, the family sets listed as candidates
            cand = [tuple(sorted(h.mols))]
            if q:
                fr = list(self._vidx.get(q, [])) + list(self._vidx_bare.get(qb, []))
                sets0, _ = self._fam_sets(fr)
                cand += sorted(sets0)[:5]
            return cand
        if alias_hit and len(v.replace(" ", "")) <= 4 and q == qb:
            sib, over = self._siblings(qb, rows)
            if over:
                return [tuple(h.mols)]
            rows = rows + sib
        pf = N.parse_form([t for t in toks if t not in N.RELEASE_MODIFIERS])
        if alias_hit and v in self._inn and pf and any(t in N.FORM_TOKENS for t in toks) and not any(
                N.canonical_form(self._bform[j].partition(",")[0]) == pf for j in rows):
            return None          # the line names a form no brand of that name has: it is the plain molecule name + a form
        sets, _ = self._fam_sets(rows, pf, self._line_nums(toks)) if rows else ([], rows)
        if alias_hit and v not in self._inn:
            sets = list(sets) + [m for m in self._item_good().get(v, ())]       # a formulary stem with other ingredients
        H = set(h.mols)
        bad = [s_ for s_ in sets if ((not H <= set(s_)) if alias_hit else (not set(s_) <= H))]
        if not bad:
            return None
        return [tuple(sorted(H))] + sorted(bad)[:5]

    # ------------------------------------------------------------------ r13: brand stem matching
    def _pid_mols(self, pid):
        if not self._ing_loaded:
            self._load_ingredients()
        return tuple(sorted(set(self._ing_mol[bisect_left(self._ing_pid, pid):bisect_right(self._ing_pid, pid)])))

    def _ensure_stems(self):
        """stem -> [(product_id, brand_name)], over every brand product name.  Built from the table rows
        by product_id (never by position: the fast brand reader may reorder quoted rows)."""
        if getattr(self, "_stems", None) is not None:
            return
        h, rows = self._table("brands")
        d = {}
        if rows and "brand_name" in h and "product_id" in h:
            ip, ib = h.index("product_id"), h.index("brand_name")
            for r in rows:
                k = N.brand_stem(r[ib])
                if k:
                    d.setdefault(k, []).append((int(r[ip]), r[ib]))
        self._stems = d

    def _stem_match(self, folded):
        """The input's stem EQUALS a product stem exactly.  -> None (no product has that stem), or
        ('match', mols, products) when every product with that stem (that lists ingredients) has the same ingredient
        set, or ('ambiguous', sets, products) when they differ.  No fuzzy, no substring, no edit distance."""
        key = N.brand_stem(folded)
        if not key:
            return None
        self._ensure_stems()
        prods = self._stems.get(key)
        if not prods:
            return None
        sets = {}
        for pid, nm in prods:
            m = self._pid_mols(pid)
            if m:
                sets.setdefault(m, nm)
        if not sets:
            return None
        if len(sets) == 1:
            return ("match", next(iter(sets)), prods)
        return ("ambiguous", sorted(sets), prods)


    def _stem_rules(self, folded):
        """The earlier (non-stem) rules' answer for the bare stem of the line."""
        return self._resolve(N.brand_stem(folded), _use_stem=False, _orig=folded)

    def _stem_allowed(self, folded, mols):
        """v101: a stem may name its set only where the earlier rules, asked about the bare stem itself, do not know it
        or read the same set.  'Opra x 5 days': 'opra' alone is could-not-check, so the stripped line is too."""
        r = self._stem_rules(folded)
        if r["status"] == "resolved":
            return {i["mol_id"] for i in r["ingredients"]} == set(mols)
        if r["unresolved_reason"] not in ("no_match", "empty"):
            return False
        # a stem of <= 4 characters ('o', 'MP', 'mlo', 'A2B') never names a set from stripped text
        return len(N.brand_stem(folded).replace(" ", "")) > 4 or self._exact_line(N.light(folded))

    def _stem_readings(self, folded):
        r = self._stem_rules(folded)
        if r["ingredients"]:
            return [tuple(i["mol_id"] for i in r["ingredients"])]
        return [tuple(c["mol_ids"]) for c in r.get("candidate_sets", ())]

    def _brand_prefix(self, vs, st=None, line_toks=None):
        st = st if st is not None else {}
        h = self._brand_prefix0(vs, st, line_toks)
        if h is not None and h.mols and h.tier == "brand":
            un = self._shadow_union(st, h.mols)
            if un:
                h.mols = un
                h.extras = dict(h.extras, _disagree=True)
        return h

    def _brand_prefix0(self, vs, st=None, line_toks=None):
        """Brand family.  The line's variant words (MR, CV, CT, H, S, D, P, PLUS, FORTE, GOLD, SPAS ...) are KEPT:
        rows with that exact variant key are used; when the family's rows disagree on the ingredient set the line is
        ambiguous (candidates recorded in st), never collapsed to a common subset (C2)."""
        self.warm()
        self._ensure_vindex()
        st = st if st is not None else {}
        toks = line_toks if line_toks is not None else vs[0].split()
        pf = N.parse_form(list(toks))
        pfx = N.parse_form([t for t in toks if t not in N.RELEASE_MODIFIERS])   # res11d: MR / XL alone imply no form for narrowing
        q = self._vtoks(toks)
        qb = tuple(t for t in q if t not in N.RELEASE_MODIFIERS)
        if not qb or len(" ".join(qb)) < 4 or " ".join(qb) in self.nondrug:
            return None
        nums = self._line_nums(toks)
        st["pf_v1"] = pfx                           # the form word v1.0.0 narrowed with (its `candidates` list)
        if st.get("line") not in self.item_text:
            # res11d (iii): a bare form word ('Tab', 'Syr', 'Inj') is no full name: it never picks one product of a
            # family whose rows disagree on the ingredient set.  Only a line that IS a formulary item's text may narrow.
            pfx = None
        if q != qb:                                 # the line carries a release/variant word (MR, XR ...)
            rows = self._vidx.get(q)
            if rows:
                return self._fam_hit(rows, st, pfx, " ".join(q), nums)      # rows with exactly that variant
            base = self._vidx.get(qb, []) + self._vidx_bare.get(qb, [])
            if base:                                    # the word is on no row: it was dropped, so the family must agree
                return self._base_with_siblings(toks, qb, base, st, pfx, nums)
        else:
            base = self._vidx.get(q, []) + self._vidx_bare.get(q, [])
            if base:
                return self._base_with_siblings(toks, q, base, st, pfx, nums)       # res11d (C)
        # whole-word prefix family: the line is the start of longer brand keys (all sets must agree)
        sb = self._sorted_brand
        key = " ".join(qb)
        lo = bisect_left(sb, key)
        fam = []
        while lo < len(sb) and len(fam) <= _PREFIX_CAP:
            k = sb[lo]
            if k == key or k.startswith(key + " "):
                fam.append(self._brand_idx[k])
                fam.extend(self.brand_dup.get(k, ())[1:])
            elif not k.startswith(key):
                break
            lo += 1
        if not fam or len(fam) > _PREFIX_CAP:
            return None
        return self._fam_hit(fam, st, pfx, key, nums, True)

    def _part(self, folded_part, own=False):
        """Resolve one combination part -> (mols | None, reason, extras).  fix3: a brand DR corrects or the sacubitril /
        valsartan brands are read as in a whole line; a part nothing else reads is read from an exact DR product name."""
        alt = self._dr_fixed(self._sv_brand(folded_part))
        if alt != folded_part:
            r = self._resolve_line(alt)
            if r.get("status") == "resolved":
                return tuple(sorted(i["mol_id"] for i in r["ingredients"])), None, {}
            return None, "no_match", {}
        res = self._part0(folded_part, own)
        if res[1] == "no_match" and self._dr_alias:
            for v in N.variants(N.fold(folded_part)):
                mols = self._dr_alias.get(v)
                if mols:
                    return mols, None, {m: {"dr_alias": True} for m in mols}
        return res

    def _part0(self, folded_part, own=False):
        vs = N.variants(folded_part)
        dosed = self._dosed_read(folded_part)
        if dosed:
            return dosed[0], None, {"_disagree": True} if dosed[1] else {}
        ruled = self._ruled_name(folded_part)
        if ruled and ruled[0] == _HELD:
            return None, _AMBIG, {}
        if not vs:
            return (), None, {}       # nothing in this part (e.g. just "tab"): ignore it
        pst = {"strip": N.light(N.strip_text(folded_part)), "own": own}
        h = self._exact_variants(vs, pst)
        if N.droppable(folded_part) and (not h or (h.mols and all(
                self.status.get(m) == "name_only" and not self.has_pairs(m) for m in h.mols))):
            return (), None, {"_dropped": [folded_part.strip()]}       # not a checkable component
        if h and h.mols and h.tier in ("brand", "token_longest", "formulary_code") \
                and self._typo_conflict(folded_part, h.mols):
            return None, _AMBIG, {}
        if h:
            if h.mols and "(" in folded_part and all(self.status.get(m) == "name_only" and not self.has_pairs(m)
                                                     for m in h.mols):
                alt = self._alt_alias(folded_part, vs)      # a name_only label with bracketed INNs: use the INNs
                if alt and any(self.has_pairs(m) for m in alt):
                    return alt, None, {}
            return (h.mols, None, h.extras) if h.mols else (None, _AMBIG, {})
        if pst.get("brand_no_ing"):
            return None, "brand_without_ingredients", {}
        if any(v in self.nondrug for v in vs):
            return None, "non_drug", {}
        bp = self._brand_prefix(vs, pst)
        if bp is not None and bp.mols:
            if self._typo_conflict(folded_part, bp.mols):
                return None, _AMBIG, {}
            return bp.mols, None, bp.extras
        alt = self._alt_alias(folded_part, vs)
        if alt:
            lost = self._bracket_trailer(folded_part)
            return alt, None, {"_unchecked": lost} if lost else {}
        if bp is not None or pst.get("shadow"):
            return None, (_AMBIG if (bp is not None or any(k == "partial" for k, _ in pst["shadow"]))
                          else "name_only_no_pairs"), {}
        toks = N.stripped(folded_part).split()
        if len(toks) >= 2 and toks[-1] in N.FDC_SUFFIXES:
            base = N.variants(" ".join(toks[:-1]))
            if self._exact_variants(base, {}):
                return None, _AMBIG, {}        # base known, FDC suffix adds unnamed ingredient(s)
            if any(v in self.nondrug for v in base):
                return None, "non_drug", {}
            return None, "no_match", {}
        return None, _AMBIG if pst.get("ambiguous") else "no_match", {}

    def _split_parts(self, nostr):
        """Split on + & , / ; and plus, but never inside brackets and never at a digit/digit slash (30/70)."""
        masked = self._plus_as_sep(nostr)
        while True:
            m = _PAREN.sub(lambda x: re.sub(r"[+&,/;]", "\x00", x.group(0)), masked)
            if m == masked:
                break
            masked = m
        return [p.replace("\x00", ",") for p in _SEP.split(masked)]

    def known_combinations(self):
        """Every ingredient set (frozenset of mol ids, two or more) the table names as ONE product: a formulary item or a brand."""
        s = self._combos
        if s is None:
            s = set()
            for items in self.item_text.values():
                for it in items:
                    if len(set(it.mols)) >= 2:
                        s.add(frozenset(it.mols))
            self._ensure_brands()
            if not self._ing_loaded:
                self._load_ingredients()
            cur, grp = None, set()
            for pid, mol in zip(self._ing_pid, self._ing_mol):
                if pid != cur:
                    if len(grp) >= 2:
                        s.add(frozenset(grp))
                    cur, grp = pid, set()
                grp.add(mol)
            if len(grp) >= 2:
                s.add(frozenset(grp))
            self._combos = s
        return s

    def _med_pieces(self, text):
        """The strong separators of a line (+ ＋ & , ; | and with plus, a repeated leading form word), never inside brackets and
        never between digits of one number (1,000).  -> list of piece texts (untrimmed of form words)."""
        text = self._plus_as_sep(text.translate(_FULLWIDTH))
        masked = text
        while True:
            m = _PAREN.sub(lambda x: "".join(_MASK.get(c, c) for c in x.group(0)), masked)
            if m == masked:
                break
            masked = m
        masked = re.sub(r"(?<=\d),(?=\d)", "\x00", masked)
        pieces = []
        for p in _MED_SEP.split(masked):
            for q in (_FORM_AGAIN.split(p) if _FORM_STARTS.match(p) else [p]):
                q = "".join(_UNMASK.get(c, c) for c in q)
                pieces.append(_ABBR.sub(lambda m: {"t": "Tab ", "c": "Cap "}[m.group(1).lower()], q.strip(" -.")))
        return [p for p in pieces if p]

    def _bare_generic(self, text):
        """True for a part written as a bare generic name: no number (a strength of its own) and not a brand.  Two such parts
        that are together a known combination ("amoxicillin, clavulanic acid") are the combination; two parts that each carry
        a strength or a brand ("Ecosprin 75; Clopilet 75") are two products, whatever a combination product they could be."""
        if re.search(r"\d", text):
            return False
        return not any(v in self.brand_idx and v not in self.alias for v in N.variants(N.fold(text)))

    def _part_read(self, p):
        """One part -> (mols | None, why).  A part only a one-edit spelling guess reads is taken as that guess (the line of the
        part then says so, as a line of its own does)."""
        mols, why, _ex = self._part(p)
        if why is not None:
            r = self.resolve(p)
            if r.get("status") == "resolved" and r.get("ingredients") and all(i.get("match") == _ASSUMED for i in r["ingredients"]):
                return tuple(sorted(i["mol_id"] for i in r["ingredients"])), None
            if r.get("status") == "resolved" and r.get("ingredients") and why == _AMBIG:
                # fix4 (B1): a brand the table marks not_in_every_product (Manforce, Simvotin, Lizolid ...), or one a leading form
                # word settles ("Tab Manforce 50"), reads as a line of its own with its shared ingredients checked and the others
                # listed; as a part it is the same medicine, not an unreadable part, so the pair with its neighbour is checked.
                return tuple(sorted(i["mol_id"] for i in r["ingredients"])), None
        return mols, why

    def _weak_split(self, piece, known):
        """A piece with " / ", "/" before a letter, " - " or a newline: its sides when every side that names something is a
        medicine of its own, there are two or more of them, and the piece is neither a product's own name nor a known
        combination (sacubitril/valsartan)."""
        subs = [x for x in _WEAK_SEP.split(piece) if x.strip()]
        if len(subs) < 2:
            return [piece]
        read, bad = [], []
        for x in subs:
            mols, why = self._part_read(x)
            if why is None and not mols:
                continue                                 # a dose, a form, a sig word
            if why is not None and not [w for w in self._name_words(x) if w not in _TIME_WORDS]:
                continue                                 # fix4: "mg/day", "5 mg/week": a time unit after the slash, not a medicine
            if why is not None:
                bad.append(x)                            # fix4: an unreadable side no longer hides the readable one (it is listed)
                read.append((x, None))
                continue
            read.append((x, frozenset(mols)))
        good = [m for _, m in read if m is not None]
        if len(read) < 2 or not good:
            return [piece]
        key = N.light(piece)
        if key in self.item_text or key in self.brand_idx or key in self.alias:
            return [piece]
        if bad:
            return [x for x, _ in read]                  # a readable side beside an unreadable one: both are parts
        union = frozenset().union(*good)
        sets = self._product_sets(piece)
        if union in sets or (sum(len(m) for m in good) == len(union) and union in known):
            return [piece]
        return [x for x, _ in read]

    def split_medicines(self, text, known=None):
        """A free-text line naming two or more medicines joined by , + ; & | " and " " with " " plus ", by " / " or "/" or
        " - " or a newline between two names that each resolve, or by a form word repeated with no separator.
        -> None when the line is to be read as it always was (fewer than two medicines, or the line is ONE product: its name
        is a known combination's and its molecules are that product's); else a list of {"text", "ok"}: one entry per part
        that names something, in order; ok False = the part does not resolve.  Two parts may name the same molecule
        (two strengths of one drug) or overlap (a combination brand beside one of its ingredients): they are still
        separate medicines.  A line with one readable part and an unreadable one is split too when the whole line reads as
        nothing, so the readable part is checked.
        `known`: more ingredient sets (frozensets of mol ids) that are one product, e.g. the catalog's."""
        if not text or not isinstance(text, str):
            return None
        known = self.known_combinations() | (known or set())
        pieces = []
        for p in self._med_pieces(text):
            pieces.extend(self._weak_split(p, known) if _WEAK_SEP.search(p) else [p])
        if len(pieces) < 2:
            return None
        key = N.light(text)
        if key in self.item_text or key in self.brand_idx or key in self.alias:
            return None                              # the whole line is a product's own name
        whole = self.resolve(text)
        whole_ok = whole.get("status") == "resolved"
        if whole_ok and not whole.get("unchecked_parts"):
            wm = frozenset(i["mol_id"] for i in whole.get("ingredients") or [])
            if len(wm) >= 2 and wm in self._product_sets(text):
                return None                          # the name of a known combination product, and exactly its molecules
        formed = whole_ok and bool(whole.get("form") or whole.get("route"))
        parts = []
        for p in pieces:
            mols, why = self._part_read(p)
            if why is None and not mols:
                continue                             # nothing to check in it (a dose, a form, a sig word)
            parts.append({"text": p, "mols": frozenset(mols) if why is None else None, "ok": why is None})
        merged = True
        while merged:                                # "amoxicillin, clavulanic acid" next to others stays one product
            merged = False
            for i in range(len(parts) - 1):
                a, b = parts[i], parts[i + 1]
                if a["ok"] and b["ok"] and not (a["mols"] & b["mols"]) and (a["mols"] | b["mols"]) in known \
                        and self._bare_generic(a["text"]) and self._bare_generic(b["text"]):
                    parts[i:i + 2] = [{"text": a["text"] + " + " + b["text"], "mols": a["mols"] | b["mols"], "ok": True}]
                    merged = True
                    break
        if formed and not (len(parts) >= 2 and all(p["ok"] for p in parts)):
            return None                              # a product listing (a form word: spray, lotion, capsule ...) is not a list of medicines

        def has_form(s):
            ws = N.light(s).split()
            if ws and ws[0] in N.FORM_TOKENS:
                ws = ws[1:]                          # a form word that leads a part ("Tab Zzqx 10") is a prescription's, not a listing's
            return any(w in N.FORM_TOKENS for w in ws)
        if any(not p["ok"] and has_form(p["text"]) for p in parts) or (
                re.search(r"\swith\s", text, re.I) and has_form(re.split(r"\swith\s", text, 1, flags=re.I)[0])):
            return None                              # "<Product> Capsule with a, b & c": a product listing, not a list of medicines
        good = [p for p in parts if p["ok"]]
        if len(parts) < 2:
            return None
        if len(good) < 2 and whole_ok:
            return None                              # one readable part: the line reads as it always did (its unchecked parts are listed)
        seen = set()
        for p in good:
            seen |= p["mols"]
        if good and len(good) == len(parts) and frozenset(seen) in known and sum(len(p["mols"]) for p in good) == len(seen) \
                and all(self._bare_generic(p["text"]) for p in good):
            return None                              # the whole line is a known combination product (disjoint parts)
        return [{"text": p["text"], "ok": p["ok"]} for p in parts]

    def multi_unknown(self, text, known=None):
        """True when a line reads as two or more distinct medicines joined by a separator, every part resolving, and the whole is
        neither a product's own name nor one known combination product."""
        try:
            if not text:
                return False
            known = self.known_combinations() | (known or set())
            pieces = []
            for p in self._med_pieces(text):
                pieces.extend(self._weak_split(p, known) if _WEAK_SEP.search(p) else [p])
            if len(pieces) < 2:
                return False
            key = N.light(text)
            if key in self.item_text or key in self.brand_idx or key in self.alias:
                return False
            if self.resolve(text).get("status") != "resolved":
                return False                         # an unresolved line is already listed
            sets = []
            for p in pieces:
                mols, why = self._part_read(p)
                if why is None and not mols:
                    continue
                if why is not None:
                    return False
                sets.append(frozenset(mols))
            if len(sets) < 2:
                return False
            union = frozenset().union(*sets)
            return not self.one_product(text, union, known)
        except Exception:
            return False

    def _plus_as_sep(self, nostr):
        """r15g (F3b): the word 'plus' joining two drugs is written as '+'.  It stays a word of the name when the whole
        line is a table name ('Telma Plus ...'), when it stands inside brackets, or when nothing but form, strength,
        sig or variant words follow it ('Spasmonil Plus Tab', 'Renerve Plus Forte')."""
        if not _PLUS.search(nostr):
            return nostr
        for key in (N.light(nostr), N.stripped(nostr)):
            if key in self.item_text or key in self.brand_idx or key in self.alias:
                return nostr

        def sep(m):
            before = nostr[:m.start()]
            if before.count("(") > before.count(")") or not N.light(before):
                return m.group(0)
            after = _SEP.split(_PLUS.split(nostr[m.end():])[0])[0]
            return " + " if self._name_words(after) else m.group(0)
        return _PLUS.sub(sep, nostr)

    def _name_words(self, text):
        """The words of `text` that could name something: not form / route / sig / release / variant words or numbers."""
        return [t for t in N.light(N.strip_text(text)).split()
                if len(t) > 2 and not any(c.isdigit() for c in t)
                and t not in N.STRIP_TOKENS and t not in N.NOISE and t not in N.FDC_SUFFIXES
                and t not in self._GENERIC_SUFFIX and t != "plus"]

    def _bracket_trailer(self, folded):
        """r15g (F3b): bracketed INNs were read; any name word written after the first bracket group and outside brackets
        was not.  -> unchecked entries ([] when there is none)."""
        t = N.strip_text(folded)
        if not _PAREN.search(t):
            return []
        masked = t
        while _PAREN.search(masked):
            masked = _PAREN.sub("\x00", masked)
        out = []
        for seg in masked.split("\x00")[1:]:
            if self._name_words(seg):
                out.append({"text": seg.strip(" -+,;/&"), "reason": "combination_component_unresolved"})
        return out

    def _combination(self, folded):
        nostr = N.strip_text(folded)
        parts = self._split_parts(nostr)
        toks = N.stripped(nostr).split()
        suffix_line = len(toks) >= 2 and toks[-1] in N.FDC_SUFFIXES
        if len([x for x in parts if N.light(x)]) < 2 and not suffix_line:
            return None
        mols, reasons, extras, dropped, unch, dis = set(), [], {}, [], [], False
        for part in parts:
            m, why, ex = self._part(part)
            if why:
                reasons.append(why)
            else:
                mols.update(m)
                dropped.extend(ex.get("_dropped", ()))
                unch.extend(ex.get("_unchecked", ()))
                dis = dis or bool(ex.get("_disagree"))
                extras.update({k: v for k, v in ex.items() if k not in ("_dropped", "_unchecked", "_disagree")})
        if reasons:
            for pick in (_AMBIG, "brand_without_ingredients", "no_match", "non_drug"):
                if pick in reasons:
                    return (None, pick, {})
        if mols and dropped:
            extras["_dropped"] = dropped
        if mols and unch:
            extras["_unchecked"] = unch
        if mols and dis:
            extras["_disagree"] = True
        return (tuple(sorted(mols)), None, extras) if mols else None

    def _tl_keys(self):
        if self._tl is None:
            keys = set(self.alias) | set(self.brand_idx)
            self._tl = {k for k in keys if " " in k or len(k) >= 4}
            self._max_ngram = min(max([k.count(" ") + 1 for k in self._tl] or [1]), 8)
        return self._tl

    def _token_longest(self, v):
        self._tl_keys()
        toks = v.split()
        n, i, found, ok = len(toks), 0, [], True
        while i < n:
            for L in range(min(self._max_ngram, n - i), 0, -1):
                key = " ".join(toks[i:i + L])
                if key in self._tl:
                    found.append(key)
                    i += L
                    break
            else:
                t = toks[i]
                if not ((any(c.isdigit() for c in t) and not re.search(r"[a-z]{3,}\d|\d[a-z]{4,}", t)) or t in N.NOISE):
                    ok = False      # res11d (H3): a name-like token with digits ('vitipnb12') is no strength: not droppable
                i += 1
        if not found or not ok:
            return None
        if "insulin" in found and len(found) > 1:      # the bare word next to a named insulin adds nothing
            def _is_ins(k):
                a = self.alias.get(k)
                m = a[0] if a is not None else (self._brand_rec(k) or (None,))[0]
                return bool(m) and all("insulin" in self.names.get(x, "").lower() for x in m)
            if any(k != "insulin" and _is_ins(k) for k in found):
                found = [k for k in found if k != "insulin"]
        mols = set()
        for key in found:
            a = self.alias.get(key)
            m = a[0] if a is not None else (self._brand_rec(key) or (None,))[0]
            if m is None:
                return (None, _AMBIG)
            mols.update(m)
        return (tuple(sorted(mols)), None)

    _GENERIC_SUFFIX = frozenset({"forte", "plus", "ds", "dt", "xl", "kid", "junior", "mr", "sr"})

    def _fuzzy_ok(self, q, stem_key):
        """Fuzzy matching is for generic names only: a stem counts when one of its keys is an alias or a
        non-drug term.  Brand-only neighbours are never a match; see _suggest."""
        return any(k in self.alias or k in self.nondrug for k in self._stem_keys[stem_key])

    def _suggest(self, vs):
        """Up to 3 near names for an unresolved line, a swap of neighbours counting as one edit: held generic names
        first.  A substance synonym is offered only when it shares a molecule with a generic or product name that is
        near too.  A product name is offered when it shares a molecule with a near generic, or when it is one edit off
        and no generic is as near.  A one-edit generic held back from resolving by a rival name is offered with it.
        Display only, never used for checking."""
        self.warm()
        gen = self._generics()
        for v in vs:
            q = stem(v) or v
            held = self._one_edit(v)
            if held and held[3]:
                return list(dict.fromkeys([held[2]] + held[3]))[:3]
            dist, stems = self._fz.nearest(q, swaps=True)
            if not stems:
                continue
            keys = sorted({k for s in stems for k in self._stem_keys[s]})
            generic = [k for k in keys if k in gen]
            product = [k for k in keys if k not in gen and (k not in self.alias or self.alias[k][1] == "confirmed_fix")]
            near = {m for k in generic + self._near_generics(q) for m in gen[k]}
            shown = [k for k in product if (dist == 1 and not generic)
                     or any(near & set(s_) for s_ in self._key_sets(k))]
            anchor = set(near)
            anchor.update(m for k in shown for s_ in self._key_sets(k) for m in s_)
            synonym = [k for k in keys if k not in gen and k not in product and k in self.alias
                       and anchor & set(self.alias[k][0] or ())]
            out = (generic + synonym + shown)[:3]
            if out:
                return out
        for v in vs:                       # nothing nearer: a held generic two edits off is suggested, never read
            q = stem(v) or v
            if len(q) >= _ASSUME_MIN:
                out = self._near_generics(q)[:3]
                if out:
                    return out
        return []

    def _key_sets(self, key):
        """Molecule sets of a product-like key: its brand rows, else the confirmed name fix."""
        a = self.alias.get(key)
        return self._brand_sets(key) or ([a[0]] if a and a[0] else [])

    def _part_suggestions(self, folded):
        """One entry per component of a combination line that has a spelling suggestion of its own."""
        out = []
        for part in self._split_parts(N.strip_text(folded)):
            vs = N.variants(part)
            if not vs or not N.stripped(part) or self._part(part)[1] not in ("no_match", _AMBIG):
                continue
            near = self._suggest(vs)
            if near:
                out.append({"text": part.strip(), "suggestions": near})
        return out

    def _fuzzy(self, vs):
        self.warm()
        qs = []
        for v in vs:
            q = stem(v) or v          # the index holds form-stripped stems
            if q not in qs:
                qs.append(q)
        for q in qs:
            _, stems = self._fz.nearest(q, accept=lambda s, q=q: self._fuzzy_ok(q, s))
            if not stems:
                continue
            keys = [k for s in stems for k in self._stem_keys[s]]
            res = set()
            for k in keys:
                if k in self.alias:
                    res.add(self.alias[k][0] if self.alias[k][0] is not None else _AMBIG)
                elif k in self.brand_idx:
                    r = self._brand_rec(k)
                    res.add(r[0] if r and r[0] is not None else _AMBIG)
                else:
                    res.add("non_drug")
            if len(res) == 1:
                r = next(iter(res))
                if r in (_AMBIG, "non_drug"):
                    return (None, r)
                return (r, None)           # callers use only the reason: no molecule from fuzzy
            return (None, _AMBIG)
        return None

    # ------------------------------------------------------------------ public
    def _antacid_mols(self):
        if self._antacid is None:
            s = set()
            for t in ANTACID_TERMS:
                a = self.alias.get(t)
                if a and a[0]:
                    s.update(a[0])
            self._antacid = s
        return self._antacid

    def _item_stripped(self):
        """stripped(item text) -> set of molecule tuples, to catch a short key shared by different products."""
        if self._istripped is None:
            d = {}
            for items in self.item_text.values():
                for it in items:
                    k = N.stripped(N.fold(it.text))
                    if k and it.mols:
                        d.setdefault(k, set()).add(it.mols)
            self._istripped = d
        return self._istripped

    def _item_good(self):
        """stripped(item text) -> molecule tuples of the items whose set is usable (not a shadow label / partial)."""
        if getattr(self, "_igood", None) is None:
            d = {}
            for items in self.item_text.values():
                for it in items:
                    k = N.stripped(N.fold(it.text))
                    if k and it.mols and self._item_bad(it) is None:
                        d.setdefault(k, set()).add(it.mols)
            self._igood = d
        return self._igood

    _GLUED = re.compile(r"([a-z]{3,})(\d+(?:[.,]\d+)?(?:mg|mcg|gm|g|ml|iu|u|l|kg|%)?)(?![a-z0-9])")

    def _vocab(self):
        if getattr(self, "_voc", None) is None:
            v = set()
            for k in self.alias:
                v.update(k.split())
            self._voc = v
        return self._voc

    def _name_tokens(self):
        """Word tokens of the brand names and formulary texts ('lpg1', 'gmp2'): a glued number that is part of such a
        token is the name's own digit, never a strength (res11d (ii))."""
        if getattr(self, "_ntok", None) is None:
            v = set()
            for k in self.brand_idx:
                v.update(k.split())
            for k in self.item_text:
                v.update(k.split())
            self._ntok = v
        return self._ntok

    def _unglue(self, folded):
        """res11d (H1): a number glued to a name ('Sodium Bicarbonate500mg', 'Zinc Sulphate650') is split off BEFORE any
        salt handling, when the part before it is a word of some molecule name and the whole token is not a name itself."""
        if not re.search(r"[a-z]\d", folded):
            return folded
        voc = self._vocab()
        names = self._name_tokens()

        def fix(m):
            w, n = m.group(1), m.group(2)
            if (w + n) in voc or (w + n) in self.alias or w not in voc or (w + n) in names:
                return m.group(0)
            return w + " " + n
        return self._GLUED.sub(fix, folded)

    def _unreadable(self, text, error):
        """A line whose read failed: not checked, and said so.  One such line never fails the request."""
        logging.getLogger("ddi.resolver").error("a line could not be read: %s", type(error).__name__)
        return {"input": text, "status": "unresolved", "ingredients": [], "form": None, "route": None,
                "form_source": None, "unresolved_reason": "read_error", "candidate_sets": []}

    _CLASS_WORDS = {"insulin": "insulin", "insulins": "insulin", "statin": "statin", "statins": "statin",
                    "antibiotic": "antibiotic", "antibiotics": "antibiotic", "antibacterial": "antibiotic",
                    "steroid": "steroid", "steroids": "steroid", "nsaid": "NSAID", "nsaids": "NSAID",
                    "opioid": "opioid", "opioids": "opioid", "beta blocker": "beta blocker", "beta blockers": "beta blocker",
                    "anticoagulant": "anticoagulant", "anticoagulants": "anticoagulant", "diuretic": "diuretic",
                    "diuretics": "diuretic", "antidepressant": "antidepressant", "antidepressants": "antidepressant",
                    "antihypertensive": "antihypertensive", "antihypertensives": "antihypertensive"}
    _CLASS_NOISE = frozenset({"pen", "pens", "vial", "vials", "cartridge", "cartridges", "penfill", "iu", "ml", "unit", "units", "u"})

    def class_word(self, text):
        """The class a bare class word names ("insulin", "insulin injection", "statin", "antibiotic tablet"), else None. Strength,
        form and device words beside it are ignored; any other word (a product, a salt, "human") makes it a name, not a class."""
        if not isinstance(text, str) or not text.strip():
            return None
        try:
            folded = N.fold(text)
            toks = [x for x in N.stripped(folded).split() if not x.isdigit() and x not in self._CLASS_NOISE]
            key = " ".join(toks)
            cls = self._CLASS_WORDS.get(key)
            if cls is None or N.light(folded) in self.item_text or N.light(folded) in self.brand_idx:
                return None                      # not a bare class word, or the table holds this exact text as a product
            return cls
        except Exception:
            return None

    def _classed(self, r, cls):
        """The answer for a bare class word: never a guessed molecule."""
        out = dict(r, status="unresolved", ingredients=[], unresolved_reason="which %s? name the product" % cls, candidate_sets=[])
        for k in ("suggestions", "candidates", "part_suggestions", "sources_disagree", "unchecked_parts"):
            out.pop(k, None)
        return out

    def resolve(self, text, code=None, form=None, route=None):
        try:
            if isinstance(text, str) and text.strip() and not (code or "").strip() \
                    and not re.sub(r"(?<![a-z])(?:and|with|plus)(?![a-z])", "", N.light(text)).strip():
                # fix3: a line of nothing but separators (" + , ; & and with ") names nothing; it is never read as a drug
                return dict(self._resolve_line("", code=code, form=form, route=route), input=text)
            fixed = self._dr_fixed(self._sv_brand(_CONC_TAIL.sub("", text) if isinstance(text, str) and _CONC_TAIL.search(text) else text, code), code)
            r = self._resolve_line(fixed, code=code, form=form, route=route)
            if r.get("unresolved_reason") == "empty" and isinstance(text, str) and text.strip() and fixed != text:
                r = dict(r, unresolved_reason="no_match", input=text)      # fix 13: a word the brand fix read as nothing ("tulsi") is not an empty line
            if self._code_item(code) is None:
                cls = self.class_word(text)
                if cls:
                    r = self._classed(r, cls)
            return r
        except Exception as e:
            return self._unreadable(text, e)

    def _sv_brand(self, text, code=None):
        """Sacubitril + valsartan brands (Entresto and the Indian brands of the catalog files) that the table has no row for:
        the brand word is read as the two ingredients, the rest of the line (strength, form) is kept."""
        if not isinstance(text, str) or self._code_item(code) is not None or not _SV_BRAND.search(text):
            return text
        m = _SV_BRAND.search(text)
        rest = _SV_TAILFORM.sub("", (text[:m.start()] + " " + text[m.end():]).strip())
        if re.search(r"sacubitril|valsartan", text, re.I) or re.sub(r"[^a-z]", "", _SV_FILLER.sub(" ", rest.lower())):
            return text                    # the line names the molecules itself, or carries another word (a variant): not read here
        rest = re.sub(r"\s+", " ", re.sub(r"(?<![a-z])(?:tabs?|tablets?)\.?(?![a-z])", " ", rest, flags=re.I)).strip()
        return ("Tab sacubitril/valsartan " + rest).strip()   # the form word leads: a form word after a strength is read as a part

    def _resolve_line(self, text, code=None, form=None, route=None):
        """One line (_resolve_line0), then, only when it came back unresolved and no item code was given, the name
        rescue of v6n: release / product words, a salt beside the generic, a brand beside its generic, a brand with a
        bare number, the components of a combination."""
        r = self._resolve_line0(text, code=code, form=form, route=route)
        if r.get("status") == "unresolved" and self._code_item(code) is None:
            r = v6n.rescue(self, text, r, form=form, route=route)
            r = self._dr_read(text, r, code)
        return r

    def _resolve_line0(self, text, code=None, form=None, route=None):
        """One line: what the table reads (_read), then the stated one-edit spelling assumption (_assume_read).  A
        skin product's brand is then put on a local line, and a composition from a public listing is said."""
        seen = self._gate_seen
        outer, seen.hit = getattr(seen, "hit", False), False
        r = self._assume_read(text, self._read(text, code=code, form=form, route=route), code)
        r = self._complete_read(text, self._brand_form(text, r, code))
        gated = False          # fix 22: the gate emptied the brand read, and what the line holds now comes from DR (or nothing yet)
        if seen.hit and self._code_item(code) is None:
            before, r = r, self._dr_instead(text, r, code)
            gated = r["status"] == "unresolved" and not r.get("route")      # fix 23: a line DR filled here (r is not before) keeps the 79957fa rule
        seen.hit = seen.hit or outer
        return self._also_close(text, self._listed(text, self._skin_brand(text, r, gated)), code)

    def _dr_instead(self, text, r, code=None):
        """fix 21 (D2): a skin line the fix-19 gate took the oral family from reads the composition of the DR product of exactly
        that name, when what is left is nothing or only a part of that composition. Any other reading stands. Only for a
        product the API's DR lookup cannot read: the others it reads itself, with their form left as written."""
        if self._code_item(code) is not None or not isinstance(text, str):
            return r
        mols = self._dr_exact_mols(N.fold(text), unmapped=True)
        have = {i["mol_id"] for i in r.get("ingredients") or ()} if r.get("status") == "resolved" else set()
        if not mols or not have <= set(mols):
            return r
        out = {k: v for k, v in r.items() if k not in ("unchecked_parts", "partly_checked", "candidate_sets", "candidates")}
        out.update(status="resolved", unresolved_reason=None,
                   ingredients=[{"mol_id": m, "name": self.names.get(m, "mol:%d" % m), "match": "brand", "has_pairs": self.has_pairs(m),
                                 "mol_status": self.status.get(m, "")} for m in mols])
        return out

    def _read(self, text, code=None, form=None, route=None):
        """The answer of the tiers (_resolve), then, r15g, the shared-ingredient read of an ambiguous brand."""
        r = self._resolve(text, code=code, form=form, route=route)
        if self._code_item(code) is None:                       # a code-matched item keeps its own rules
            r = self._shared_read(text, r)
        r = self._item_union(text, self._iron_folate_read(text, r), code)
        return self._typo_read(text, r, code)

    def _iron_folate_items(self):
        """Formulary items that hold BOTH iron and a folate, by each way their own text writes the name: the whole item
        text, and the brand after "<generic>-" with and without its form and strength words.  A key two such items read
        differently is dropped."""
        if getattr(self, "_ironfol", None) is None:
            found = {}
            for it in self.item_code.values():
                names = [self.names.get(m, "").lower() for m in it.mols]
                if not (any(_IRON_NAME.match(n) for n in names) and any(n in _FOLATE_NAMES for n in names)):
                    continue
                keys = {N.light(it.text)}
                generic = N.light(it.generic)
                for i, c in enumerate(it.text):
                    if c == "-" and generic and N.light(it.text[:i]) == generic:
                        brand = N.fold(it.text[i + 1:])
                        keys.update((N.light(brand), N.light(N.strip_text(brand))))
                for k in keys - {""}:
                    found.setdefault(k, []).append(it)
            self._ironfol = {k: v[0] for k, v in found.items() if len({i.mols for i in v}) == 1}
        return self._ironfol

    def _iron_folate_read(self, text, r):
        """A line the tiers could not read that is the name of an iron and folic acid formulary item: read as that item,
        so both are checked.  A line that already resolved, and a bare "folic acid", are never touched."""
        if r["status"] == "resolved":
            return r
        folded = self._unglue(N.fold(text if isinstance(text, str) else ("" if text is None else str(text))))
        it = self._iron_folate_items().get(N.light(folded))
        if it is None:
            return r
        new = self._resolve(it.generic, code=it.code)     # the item's own composition, as the item reads it
        if new["status"] != "resolved":
            return r
        new = dict(new, input=r["input"], form=r["form"], route=r["route"], form_source=r["form_source"],
                   ingredients=[dict(i, match="brand") for i in new["ingredients"]])
        if r.get("code_unknown"):
            new["code_unknown"] = True
        return new

    def _item_union(self, text, r, code=None):
        """A brand name whose own rows disagree ("Duolin Inhaler"), where a formulary item writes exactly that brand
        after "<generic>-" and holds exactly everything the rows hold: all of it is checked and the line is flagged
        sources_disagree.  Anything less than that exact agreement stays could-not-check."""
        if r["status"] == "resolved" or r.get("unresolved_reason") != _AMBIG or r.get("sources_disagree") \
                or self._code_item(code) is not None:
            return r
        line = N.light(self._unglue(N.fold(text if isinstance(text, str) else ("" if text is None else str(text)))))
        sets = [set(x) for x in self._brand_sets(line)]
        if len(sets) < 2:
            return r
        if getattr(self, "_ibtext", None) is None:
            d = {}
            for items in self.item_text.values():
                for it in items:
                    for i, c in enumerate(it.text):
                        if c == "-" and it.generic and N.light(it.text[:i]) == N.light(it.generic):
                            d.setdefault(N.light(it.text[i + 1:]), []).append(it)
            self._ibtext = d
        every = set().union(*sets)
        items = self._ibtext.get(line, ())
        if not items or any(set(it.mols) != every or self._item_bad(it) is not None for it in items):
            return r
        new = self._resolve(items[0].text, code=items[0].code)
        if new["status"] != "resolved" or {i["mol_id"] for i in new["ingredients"]} != every:
            return r
        new = dict(new, input=r["input"], form=r["form"], route=r["route"], form_source=r["form_source"],
                   ingredients=[dict(i, match="brand") for i in new["ingredients"]], sources_disagree=True)
        if r.get("code_unknown"):
            new["code_unknown"] = True
        return new

    # ---- a typo never resolves to a different drug
    def _generics(self):
        """Generic names the table holds -> their molecule ids: every molecule's preferred name, every INN / RxNorm
        alias, and a formulary item's one-name generic text.  With the index of their one- and two-letter deletions."""
        if getattr(self, "_gen", None) is None:
            gen = {}
            for m, n in self.names.items():
                gen.setdefault(N.light(n), set()).add(m)
            for k, ms in self._inn_mols.items():
                gen.setdefault(k, set()).update(ms)
            for it in self.item_code.values():
                k = N.light(it.generic)
                a = self.alias.get(k)
                if len(it.mols) == 1 and not it.reason:
                    gen.setdefault(k, set()).update(it.mols)
                elif a and a[0] and len(a[0]) == 1:
                    gen.setdefault(k, set()).update(a[0])
            gen.pop("", None)
            idx = {}
            for k in sorted(gen):
                if _NEAR_MIN <= len(k) <= _NEAR_MAX:
                    for d in _deletes(k):
                        idx.setdefault(d, []).append(k)
            self._gen, self._gidx = gen, idx
        return self._gen

    def _near_generics(self, q):
        """Held generic names within two edits of q (a swap of neighbours is one edit), nearest first."""
        if not _NEAR_MIN <= len(q) <= _NEAR_MAX + 2:
            return []
        self._generics()
        found = {k for d in _deletes(q) for k in self._gidx.get(d, ())}
        near = [(0 if k == q else 1 if _osa(q, k, 1) else 2, k) for k in found if _osa(q, k, 2)]
        return [k for _, k in sorted(near)]

    def _signature(self, text):
        """A product name or line as (name words, strength numbers, form): a pack volume ("100 ml") is no strength."""
        light = N.light(N.fold(text))
        nums = frozenset(self._NUM.findall(_PACK_VOLUME.sub(" ", light)))
        return self._vtoks(light.split()), nums, N.parse_form(light.split())

    def _item_brands(self):
        """Name words -> signatures of the brand text the loaded formulary writes after "<generic>-"."""
        if getattr(self, "_ibrands", None) is None:
            d = {}
            for items in self.item_text.values():
                for it in items:
                    head, dash, brand = it.text.rpartition("-")
                    while dash and N.light(head) != N.light(it.generic):
                        head, dash, more = head.rpartition("-")
                        brand = more + "-" + brand
                    if dash:
                        sig = self._signature(brand)
                        if sig[0]:
                            d.setdefault(sig[0], []).append(it.mols)
            self._ibrands = d
        return self._ibrands

    def _whole_product_name(self, *lines):
        """True when one of the texts is, whole, a held product string: a formulary item text or a brand name.  A name
        with a strength or a form word that is not such a string is an inexact match."""
        return any(k in self.item_text or k in self.brand_idx for k in (N.light(x) for x in lines))

    def _name_readings(self, folded):
        """The name words of a line, form / strength / route / frequency words out: as written, then without release
        modifiers, then without pharmacopoeia initials."""
        q = self._vtoks(N.light(N.strip_text(folded)).split())
        qb = tuple(t for t in q if t not in N.RELEASE_MODIFIERS)
        qp = tuple(t for t in qb if t not in _PHARMACOPOEIA)
        return [" ".join(w) for w in dict.fromkeys((q, qb, qp)) if w]

    def _therapeutic(self, m):
        """A molecule a prescriber could mean: it carries a therapeutic ATC code, or the formulary gives it
        systemically; gases, solvents, excipients and consumer products are not."""
        name = N.light(self.names.get(m, ""))
        if name in _NOT_MEANT or name.startswith(_NOT_MEANT_START):
            return False
        if any(not c.startswith(_NOT_MEANT_ATC) for c in self.atc.get(m, ())):
            return True
        return m in self.systemic

    @staticmethod
    def _agrees(a, b):
        return bool(a) and bool(b) and (set(a) <= set(b) or set(b) <= set(a))

    def _stocked(self, words, mols):
        """True when a formulary item writes a brand (after any "-" of its text) that is, or starts with, exactly these
        name words, and the item's drugs agree with what was read."""
        if getattr(self, "_stock", None) is None:
            d = {}
            for items in self.item_text.values():
                for it in items:
                    for i, c in enumerate(it.text):
                        if c == "-" and it.mols:
                            w = self._signature(it.text[i + 1:])[0]
                            if w:
                                d.setdefault(w, set()).add(it.mols)
            self._stock, self._stockkeys = d, sorted(d)
        keys, n = self._stockkeys, len(words)
        i = bisect_left(keys, words)
        while words and i < len(keys) and keys[i][:n] == words:
            if any(self._agrees(m, mols) for m in self._stock[keys[i]]):
                return True
            i += 1
        return False

    def _brand_named(self, words, mols):
        """True when these are, word for word, the name words of a held brand (any strength, any form) whose drugs agree
        with what was read, or of a brand the formulary stocks."""
        w = tuple(words.split())
        self.warm()
        self._ensure_vindex()
        rows = list(self._vidx.get(w, ())) + list(self._vidx_bare.get(w, ())) + self._tailed().get(w, [])
        return any(self._agrees(self._brand_mols(j), mols) for j in rows) or self._stocked(w, mols)

    def _tailed(self):
        """Brand name words without a trailing word a written line leaves off (_BRAND_TAIL) -> brand rows."""
        if getattr(self, "_tails", None) is None:
            self._ensure_vindex()
            d = {}
            for words, rows in self._vidx.items():
                w = words
                while len(w) > 1 and (w[-1] in _BRAND_TAIL or _COUNTED.match(w[-1])):
                    w = w[:-1]
                    d.setdefault(w, []).extend(rows)
            self._tails = d
        return self._tails

    def _damage_index(self):
        """Every one-character deletion and neighbour swap of every generic name -> the names it was made from."""
        if getattr(self, "_dmg", None) is None:
            d = {}
            for k in sorted(self._generics()):
                if _NEAR_MIN <= len(k) <= 160:
                    made = {k[:i] + k[i + 1:] for i in range(len(k))}
                    made.update(k[:i] + k[i + 1] + k[i] + k[i + 2:] for i in range(len(k) - 1))
                    made.discard(k)
                    for x in made:
                        d.setdefault(" ".join(x.split()), []).append(k)
            self._dmg = d
        return self._dmg

    def _cores(self, folded):
        """The runs of a written line that could be a drug name with its own numbers ("dextra 40"): form words taken off
        the front, then strength, form and release words off the end one at a time; longest first."""
        toks = N.light(folded).split()
        out = []
        starts = [toks]
        while toks and toks[0] in self._DROP:
            toks = toks[1:]
            starts.append(toks)
        for t in starts[-1:] + [N.light(N.strip_text(folded)).split()]:
            t = list(t)
            while t:
                out.append(" ".join(t))
                last = t[-1]
                if not (last in self._DROP or last in N.RELEASE_MODIFIERS or last in _PHARMACOPOEIA
                        or _STRENGTH_TOKEN.match(last)):
                    break
                t.pop()
            bare = [x for x in starts[-1] if x not in self._DROP]
            if bare:
                out.append(" ".join(bare))
        return sorted(dict.fromkeys(out), key=lambda x: -len(x))

    def _letter_damage(self, folded, mols, part=False):
        """-> [molecule tuples] when the line writes a generic name with one letter dropped or two swapped and what was
        read is another drug; else None.  Excused only where the damaged string is itself a held name of what was read:
        an alias; the exact full name of a held or stocked brand; a brand the formulary stocks; or a held brand
        whose near molecules no prescriber would mean."""
        dmg, gen, held = self._damage_index(), self._generics(), set(mols)
        full = self._name_readings(folded)[:1]
        for w in self._cores(folded):
            # the whole name as written is a brand: the guard is over.  Longer runs that keep a number of the
            # line ("dextra 40") come first and are still judged as the generic they damage.
            if [w] == full and self._exact_brand(w, held):
                return None
            a = self.alias.get(w)
            named = (gen.get(w), set((a and a[0]) or ()))
            if any(x and (held <= x or x <= held) for x in named):
                return None                   # a held name of what was read, or of one drug of it
            src = []
            for k in dmg.get(w, ()):
                al = self.alias.get(k)
                right = gen[k] | set((al and al[0]) or ())
                if not (held & right if part else held <= right):
                    src.append(tuple(sorted(gen[k])))
            if not src:
                continue
            if not any(c.isdigit() for c in w):
                words = self._vtoks(w.split())
                if self._stocked(words, mols):
                    continue
                if not any(self._therapeutic(m) for s in src for m in s) and self._brand_named(w, mols):
                    continue
            return list(dict.fromkeys(src))
        return None

    def _exact_brand(self, name, mols):
        """True when `name` is, word for word and with no word left over, the name of a held brand (any strength, any
        form) or of a brand the formulary stocks, whose drugs agree with what was read."""
        words = tuple(name.split())
        if not words or any(c.isdigit() for c in name) or self._vtoks(words) != words:
            return False
        self.warm()
        self._ensure_vindex()
        if any(self._agrees(self._brand_mols(j), mols) for j in self._vidx.get(words, ())):
            return True
        self._stocked(words, mols)                          # builds the stock index
        return any(self._agrees(m, mols) for m in self._stock.get(words, ()))

    def _also_close(self, text, r, code=None):
        """a line read through the exact name of a brand that is also a generic name with one letter dropped or
        two swapped says so: `also_close_to`.  The near generic is shown beside the reading and is never checked."""
        if r["status"] != "resolved" or self._code_item(code) is not None:
            return r
        read = {i["mol_id"] for i in r["ingredients"]}
        brand = {i["mol_id"] for i in r["ingredients"]
                 if i["match"] in ("brand", "token_longest", "brand_name", "formulary_code", "combination")}
        if not brand:
            return r
        folded = self._unglue(N.fold(text if isinstance(text, str) else ("" if text is None else str(text))))
        parts = self._split_parts(N.strip_text(folded)) if self._line_multi(folded) else [folded]
        found = []
        for part in parts:
            full = self._name_readings(part)[:1]
            if not full or not self._exact_brand(full[0], brand):
                continue
            gen, name = self._generics(), full[0]
            a = self.alias.get(name)
            if name in gen or (a and a[0] and set(a[0]) <= read):
                continue                                    # a held name of what was read: nothing else is meant
            for k in self._damage_index().get(name, ()):
                al = self.alias.get(k)
                ids = gen[k]
                if read & (ids | set((al and al[0]) or ())) or not any(self._therapeutic(m) for m in ids):
                    continue
                for m in sorted(ids):
                    if self._therapeutic(m) and m not in [x[1] for x in found]:
                        found.append((part.strip(), m))
        if not found:
            return r
        names = list(dict.fromkeys(self.names.get(m, "mol:%d" % m) for _, m in found))
        return dict(r, also_close_to={"names": names, "mol_ids": [m for _, m in found],
                                      "note": "also close to " + ", ".join(names)})

    def _near_drugs(self, words, held):
        """Molecule tuples of the generic names within two edits of the name readings that a prescriber could mean and
        that name something outside `held`."""
        gen, out = self._generics(), []
        for w in words:
            for k in self._near_generics(w):
                ids = tuple(sorted(gen[k]))
                if not held <= set(ids) and ids not in out and any(self._therapeutic(m) for m in ids if m not in held):
                    out.append(ids)
        return out

    def _salt_misspelt(self, words, held):
        """Molecule tuples of the therapeutic generic names one edit from a name that is written with a salt word and
        ends in the same one: such a line is a generic name misspelt, not a brand."""
        gen, out = self._generics(), []
        for w in words:
            last = w.split()[-1]
            if len(w.split()) < 2 or last not in SALT_WORDS or w in gen or w in self.alias:
                continue
            for k in self._near_generics(w):
                ids = tuple(sorted(gen[k]))
                if k.split()[-1].replace("sulphate", "sulfate") == last.replace("sulphate", "sulfate") \
                        and _osa(w.replace("sulphate", "sulfate"), k.replace("sulphate", "sulfate"), 1) \
                        and not held <= set(ids) and ids not in out and any(self._therapeutic(m) for m in ids):
                    out.append(ids)
        return out

    def _typo_conflict(self, folded, mols, raw=None):
        """-> [molecule tuples of the near generic names] when an inexact brand or product match read `mols` and the line
        looks like a damaged generic name of something else; else None.  A line that is, whole, a held product string is
        exempt.  So is a held brand name, or a stocked one, written with any strength or form, unless it is a generic
        name with a letter dropped or swapped (_letter_damage)."""
        if self._whole_product_name(folded, raw if raw is not None else folded):
            return None
        damaged = self._letter_damage(folded, mols)
        if damaged:
            return damaged
        words = self._name_readings(folded)
        if not words:
            return None
        gen = self._generics()
        for w in words:
            a = self.alias.get(w)
            if set(mols) <= gen.get(w, set()) or (a and a[0] is not None and set(a[0]) == set(mols)):
                return None                   # the line writes a held name of what was read: no typo
        salted = self._salt_misspelt(words, set(mols))
        if salted:
            return salted                     # "Magnisium Sulphate" is a misspelt salt name, whoever stocks it
        if any(self._brand_named(w, mols) for w in words):
            return None
        return self._near_drugs(words, set(mols)) or None

    def _parts_conflict(self, folded, mols, raw):
        """The same rule for a combination line read whole through one product: no component's name may look like a
        damaged generic name of a molecule outside what was read."""
        if self._whole_product_name(folded, raw):
            return None
        gen, held, out = self._generics(), set(mols), []
        whole = self._name_readings(folded)
        if any(self._brand_named(w, mols) for w in whole):
            return None
        if any(c.isdigit() for c in folded):                # a graded name written whole ("... 2 1 600000 mw and ...")
            out.extend(self._letter_damage(folded, mols, True) or ())
        for part in self._split_parts(N.strip_text(folded)):
            own = self._part(part)[0]
            damaged = (self._letter_damage(part, own) if own else None) or self._letter_damage(part, mols, True)
            if damaged:
                out.extend(s for s in damaged if s not in out)
                continue
            words = self._name_readings(part)
            if any((w in gen and gen[w] <= held) or (w in self.alias and self.alias[w][0] is not None
                                                     and set(self.alias[w][0]) <= held)
                   or self._brand_named(w, mols)
                   for w in [N.light(part)] + words):          # as written too: a number can be part of the name
                continue
            out.extend(s for s in self._near_drugs(words, held) if s not in out)
        return out or None

    def _typo_read(self, text, r, code=None):
        """A resolved answer for a line that looks like a damaged generic name of another molecule is could-not-check
        carrying both: the near generic(s) first, then what was read."""
        if r["status"] != "resolved" or self._code_item(code) is not None:
            return r
        every = tuple(sorted(i["mol_id"] for i in r["ingredients"]))
        brand = tuple(sorted(i["mol_id"] for i in r["ingredients"]
                             if i["match"] in ("brand", "token_longest", "formulary_code")))
        raw = N.fold(text if isinstance(text, str) else ("" if text is None else str(text)))
        folded = self._unglue(raw)
        if self._line_multi(folded):
            near = self._parts_conflict(folded, every, raw) if brand else None
        elif brand:
            near = self._typo_conflict(folded, brand, raw)
        else:
            near = None if self._whole_product_name(folded, raw) else self._letter_damage(folded, every)
        if not near and raw != folded and not self._whole_product_name(folded, raw):
            near = self._letter_damage(raw, every)          # a digit swapped across a space ("carbomer9 74p")
        brand = brand or every
        if not near:
            return r
        out = {"input": r["input"], "status": "unresolved", "ingredients": [], "form": r["form"], "route": r["route"],
               "form_source": r["form_source"], "unresolved_reason": _AMBIG,
               "candidate_sets": self._candidate_list(near[:4] + [brand]),
               "near_generic": [self.names.get(m, "mol:%d" % m) for m in near[0]]}
        if r.get("code_unknown"):
            out["code_unknown"] = True
        return out

    # ---- a brand that is a skin product is a local line
    def _brand_rows(self, line):
        """Rows of the brand(s) a written line (or one part of it) names, by the closest key that has any: the whole
        text, its stripped variants, its name words with any strength, the product stem, then longer names."""
        self.warm()
        self._ensure_vindex()
        folded = self._unglue(N.fold(line))
        rows = []
        for v in N.variants(folded):
            if v in self.brand_idx:
                rows = list(self.brand_dup.get(v, (self.brand_idx[v],)))
                break
        if rows:
            return rows
        for w in self._name_readings(folded):
            q = tuple(w.split())
            rows = list(self._vidx.get(q, ())) + list(self._vidx_bare.get(q, ())) + self._tailed().get(q, [])
            if rows:
                return rows
        words = self._name_readings(folded)
        if words:
            q = tuple(words[0].split())
            rows = self._vkey_family(q)
        return rows

    def _skin_brand(self, text, r, gated=False):
        """A line read through a brand, whose own words (or whose whole brand name's row) say liniment, gel, cream,
        ointment, lotion or spray, and nothing about the mouth, eye, nose or any other way in, is handed to the engine
        as a skin line.  The engine's local-route rules then decide, unchanged.  Not done: where the client or a
        formulary item states the form; a swallowed gel (antacids, a brand listed as oral); miconazole gel, which has
        an oral-gel exception; a spray unless every drug in it is a skin drug and none is a nose or lung one.
        gated (fix 22): the fix-19 gate emptied the brand read.  An unresolved line is judged on the DR composition the API reads
        next (none: left as it is), and its spray needs one skin drug, not all of them (_gated_spray_is_skin); never a nitrate."""
        if r.get("form_source") not in ("line_word", "none"):
            return r
        if gated and r["status"] == "unresolved":
            mols = list(self._dr_exact_mols(N.fold(text)))
            if not mols or not self._dr_is_skin_product(N.fold(text), mols):
                return r
        elif r["status"] == "resolved" and all(i["match"] in ("brand", "token_longest") for i in r["ingredients"]):
            mols = [i["mol_id"] for i in r["ingredients"]]
        else:
            return r
        if gated and any(c.startswith(_NITRATE_ATC) for m in mols for c in self.atc.get(m, ())):
            return r
        folded = self._unglue(N.fold(text if isinstance(text, str) else ("" if text is None else str(text))))
        toks = set(N.light(folded).split())
        if toks & _NOT_SKIN or self._line_multi(folded):
            return r
        said = toks & _LOCAL_WORDS
        self.warm()
        exact = N.light(folded)
        rows = list(self.brand_dup.get(exact, (self.brand_idx[exact],))) if exact in self.brand_idx else []
        cells = [self._bform[j].partition(",") for j in rows]
        if any(N.canonical_form(c[0]) in _ORAL_FORMS or N.canonical_route(c[2]) in ("oral", "parenteral")
               for c in cells):
            return r
        if not said:
            # the line has no such word: the whole brand name must be a row of such a form, and so must every other
            # product of that name ("Voveran" is also tablets: it stays as it was)
            if not rows:
                return r
            self._ensure_vindex()
            family = set(rows)
            for w in self._name_readings(folded):
                family.update(self._vkey_family(tuple(w.split())))
            listed = {self._bform[j].partition(",")[0].strip().lower() for j in family}
            if not listed <= _LOCAL_WORDS:
                return r
            said = listed
        names = {N.light(self.names.get(m, "")) for m in mols}
        if self._antacid_mols() & set(mols) or ("gel" in said and "miconazole" in names):
            return r
        if said <= {"spray"} and not (self._gated_spray_is_skin(mols) if gated else all(
                any(c.startswith(("D", "M02A")) for c in self.atc.get(m, ()))
                and not any(c.startswith(_INHALED_ATC) for c in self.atc.get(m, ())) for m in mols)):
            return r
        if r.get("form_source") == "line_word" and r.get("form") in ("cream", "ointment", "lotion"):
            return r                                    # already a local line word
        return dict(r, form=_SKIN_FORM, route="topical", form_source="line_word")

    def _dr_is_skin_product(self, line, mols):
        """fix 23: positive evidence, from the DR record itself, that a gate-emptied line is a skin product.  All of: DR's product form is
        a skin form (and so is every form under that key); no drug has an absolute per-dose amount (percent, w/w, w/v and per-g / per-ml
        concentrations, or no amount at all, are fine); no drug is a cancer drug or immunosuppressant (L), sex hormone (G03), opioid
        (N02A) or nitrate (C01DA), or has a dental code (A01) and no skin (D) code (monofluorophosphate; neomycin has D06); the record was found by the line's full name, form word kept."""
        drc = getattr(self, "_drc_file", None)
        if not drc:
            return False
        rec, _why = drc.match(" ".join(_PACK_SIZE.sub(" ", line).split()))
        if not rec or not rec.get("full_name") or not rec.get("exact_key"):
            return False
        if (rec.get("product_form") or "").strip().lower() not in _DR_SKIN_FORMS or \
                any((f or "").strip().lower() not in _DR_SKIN_FORMS for f in rec.get("all_forms") or ()):
            return False
        if any(c.get("amount_value") is not None and self._absolute_unit(c.get("amount_unit")) for c in rec["constituents"]):
            return False
        return self._atc_allows_skin(mols)

    @staticmethod
    def _absolute_unit(unit):
        """fix 23 (shared by fix 24): a per-dose amount unit: one with no "%" and no "/" (mg, mcg, g, IU; "% w/w", "mg/gm" are not)."""
        u = unit or ""
        return "%" not in u and "/" not in u

    def _atc_allows_skin(self, mols):
        """fix 23 (shared by fix 24): no drug has an ATC code starting L, G03, N02A or C01DA, and none has an A01 code and no D code."""
        for m in mols:
            codes = self.atc.get(m, ())
            if any(c.startswith(_DR_NOT_SKIN_ATC) for c in codes) or (any(c.startswith("A01") for c in codes) and not any(c.startswith("D") for c in codes)):
                return False
        return True

    def skin_line_kind(self, ingredients, form, route, text=None):
        """fix 24: True when a resolved line is a skin line whatever the source of its composition (brand index, DR record, client
        catalogue row).  Route topical, or a skin form word (gel, emulgel, cream, ointment, lotion, liniment, spray, solution, powder,
        dusting powder, topical solution, for external use); never a vaginal, rectal, oral, dental, nasal, eye or ear form (those words
        beat the rule, and a route that is stated and is not topical blocks too); no per-dose amount (fix 23's _absolute_unit);
        no drug of fix 23's _atc_allows_skin.  ingredients carry `dr_amount` ("50mg", "1% w/w") where DR or the catalogue gave one."""
        f, r = (form or "").strip().lower(), (route or "").strip().lower()
        if _SKIN_NOT_FORM.search(f) or _SKIN_NOT_FORM.search(r):
            return False
        if r and N.canonical_route(route) != "topical":
            return False
        if text:        # the words written on the line say a way in too ("Mouth Spray", "Gel Capsule", "expectorant")
            folded = N.light(N.fold(str(text)))
            if (set(folded.split()) & _SKIN_TEXT_NOT) or _GEL_CAP.search(folded):
                return False
        if not (r or f) or not (N.canonical_route(route) == "topical" or _SKIN_FORM_WORD.search(f)):
            return False
        mols = []
        for i in ingredients or ():
            m = _AMOUNT.match(str(i.get("dr_amount") or ""))
            if m and self._absolute_unit(m.group(1)):
                return False
            mols.append(int(i["mol_id"]))
        # beyond the four rules (measured on the population: levalbuterol, budesonide and beclomethasone sprays are inhalers): a drug with a nose
        # or lung code (R01, R03: fix 21's _INHALED_ATC) never makes a skin line here
        if any(c.startswith(_INHALED_ATC) for m in mols for c in self.atc.get(m, ())):
            return False
        if not mols or not self._atc_allows_skin(mols):
            return False
        # and, where the line states no topical route (a form word only), one drug is a skin one (D or M02A): measured on the population, a
        # brand + "spray" of an oral or injected product (etoricoxib, vaccines, FSH, iron) must not become a skin line on the word alone
        return N.canonical_route(route) == "topical" or any(c.startswith(("D", "M02A")) for m in mols for c in self.atc.get(m, ()))

    def _gated_spray_is_skin(self, mols):
        """fix 22: at least one drug has a D or M02A code, none has a nose or lung one, and every other coded drug carries only
        _SPRAY_BENIGN_ATC.  A constituent with no ATC code (menthol, methyl salicylate) does not block."""
        skin = False
        for m in mols:
            codes = self.atc.get(m, ())
            if any(c.startswith(_INHALED_ATC) for c in codes):
                return False
            if any(c.startswith(("D", "M02A")) for c in codes):
                skin = True
            elif not all(c.startswith(_SPRAY_BENIGN_ATC) for c in codes):
                return False
        return skin

    # ---- a composition taken from a public product listing is said
    def _listings(self):
        """product_id -> {mol_id: (source, url)} for the brand ingredient rows that came from a public listing."""
        if getattr(self, "_listing", None) is None:
            d = {}
            ft = self._fast_text("brand_ingredients")
            if ft:
                header = ft[0]
                rows = (next(csv.reader([l])) for l in ft[1].split("\n") if _LISTING in l)
            else:
                header, rows = self._table("brand_ingredients")
            if "source" in header:
                ip, im, isr = (header.index(k) for k in ("product_id", "mol_id", "source"))
                iu = header.index("source_url") if "source_url" in header else None
                for x in rows:
                    if str(x[isr]).startswith(_LISTING):
                        url = str(x[iu]) if iu is not None and x[iu] not in (None, "None") else ""
                        d.setdefault(int(x[ip]), {})[int(x[im])] = (str(x[isr]), url)
            self._listing = d
        return self._listing

    def _listed_mols(self):
        if getattr(self, "_lmols", None) is None:
            self._lmols = {m for x in self._listings().values() for m in x}
        return self._lmols

    def _listed(self, text, r):
        """Adds `composition_source` to a reading that holds an ingredient which, among the brand rows the line names,
        only rows taken from a public product listing give."""
        if r["status"] != "resolved" or not self._listings():
            return r
        brand = {i["mol_id"] for i in r["ingredients"]
                 if i["match"] in ("brand", "token_longest", "brand_name", "combination", _ASSUMED)
                 or (i["match"] == "formulary_code" and r.get("sources_disagree"))}
        if not brand & self._listed_mols():
            return r
        raw = text if isinstance(text, str) else ("" if text is None else str(text))
        folded = self._unglue(N.fold(raw))
        parts = [folded]
        if self._line_multi(folded):
            parts += [p for p in self._split_parts(N.strip_text(folded)) if N.light(p)]
        own = set()
        for it in self.item_text.get(N.light(folded), ()):
            own.update(it.mols)
        found, plain = {}, set()
        for part in parts:
            for j in self._brand_rows(part):
                pid = self._bpid[j]
                from_listing = self._listings().get(pid, {})
                for m in self._pid_mols(pid):
                    if m in brand and m in from_listing:
                        found.setdefault(m, set()).add(from_listing[m])
                    elif m in brand:
                        plain.add(m)
        mols = sorted(m for m in found if m not in plain and m not in own)
        if not mols:
            return r
        pages = sorted({x for m in mols for x in found[m]})
        sites = sorted({x[0].partition(":")[2].strip() for x in pages} - {""})
        names = [self.names.get(m, "mol:%d" % m) for m in mols]
        note = ("The ingredients of this brand (%s) were taken from a public product listing%s, not from the hospital "
                "formulary or a regulator. Check the pack." %
                (", ".join(names), " (%s)" % ", ".join(sites) if sites else ""))
        return dict(r, composition_source={"note": note, "mol_ids": mols, "ingredients": names,
                                           "urls": sorted({x[1] for x in pages} - {""})[:5]})

    # ---- one edit off one held generic, one drug fitting, is read, and the answer says so
    def _held_drugs(self, name):
        """-> set of molecule tuples the table holds under exactly this name (generic, alias, interaction link, brand
        name words, formulary brand text, non-drug term); () stands for a held name with no known molecules; empty set:
        the table does not hold the name."""
        out = set()
        gen = self._generics()
        if name in gen:
            out.add(tuple(sorted(gen[name])))
        a = self.alias.get(name)
        if a:
            out.update([a[0]] if a[0] is not None else [(m,) for m in self.alias_amb.get(name, ())] or [()])
        if name in self.link:
            out.add(self.link[name] or ())
        if name in self.nondrug:
            out.add(())
        words = tuple(name.split())
        rows = list(self._vidx.get(words, ())) + list(self._vidx_bare.get(words, ()))
        rows += list(self.brand_dup.get(name, ())) or ([self.brand_idx[name]] if name in self.brand_idx else [])
        out.update(self._brand_mols(j) for j in set(rows))
        out.update(tuple(m) for m in self._item_brands().get(words, ()))
        if name in self.item_text:
            out.update(tuple(i.mols) for i in self.item_text[name])
        return out

    def _held_sorted(self):
        if getattr(self, "_heldkeys", None) is None:
            keys = set(self._generics()) | set(self.alias) | set(self.link) | set(self.brand_idx)
            keys.update(" ".join(w) for w in self._vidx)
            keys.update(" ".join(w) for w in self._item_brands())
            keys.update(self.nondrug)
            keys.update(self.item_text)
            self._heldset = frozenset(keys)
            self._heldkeys = sorted(keys)
        return self._heldkeys

    def _rivals(self, q, target, mol):
        """Held names within two edits of q, starting like q or like the target, that stand for drugs without `mol`."""
        keys, out = self._held_sorted(), []
        for p in dict.fromkeys((q[:_RIVAL_PREFIX], target[:_RIVAL_PREFIX])):
            i = bisect_left(keys, p)
            while i < len(keys) and keys[i].startswith(p):
                k = keys[i]
                i += 1
                if k != target and k not in out and _osa(q, k, 2) \
                        and any(s and mol not in s for s in self._held_drugs(k)):
                    out.append(k)
        return sorted(out)

    def _one_edit(self, part):
        """One drug name, damaged -> (mol_id, typed name words, generic name, rival names, dropped) when the table does
        not hold the typed name, a held generic is one edit from it and every held name one edit from it stands for that
        one molecule; else None.  With rival names (see _rivals) the caller must not resolve.  `dropped`: the typed name
        is that generic with its last letter or one inner vowel dropped and the drug is on the formulary systemically;
        then a held name of another drug one edit away stops the read (the checks here), not a rival two edits away."""
        words = self._name_readings(self._unglue(part))
        if not words:
            return None
        q = words[-1]                          # release modifiers and pharmacopoeia initials are no part of the name
        if not _ASSUME_MIN <= len(q) <= _NEAR_MAX + 1:
            return None
        self.warm()
        self._ensure_vindex()
        if any(self._held_drugs(w) for w in words):
            return None
        toks = N.light(part).split()
        first = next((i for i, t in enumerate(toks) if t == q.split()[0]), len(toks))
        if any(t.isdigit() for t in toks[:first]):
            return None                        # a number before the name is part of a longer name, not a strength
        gen = self._generics()
        near = sorted(_one_edits(q))
        targets = [k for k in near if k in gen]
        if not targets:
            return None
        mols = {tuple(sorted(gen[k])) for k in targets}
        if len(mols) != 1 or len(next(iter(mols))) != 1:
            return None
        mol = next(iter(mols))[0]
        dmg = self._damage_index()
        if any(mol not in gen[k] for w in self._cores(part) for k in dmg.get(w, ())):
            return None                        # the line as written also damages the name of another drug
        if self.status.get(mol) == "name_only" and not self.has_pairs(mol):
            return None
        self._held_sorted()
        for k in near:
            if k in self._heldset and k not in targets and any(s != (mol,) for s in self._held_drugs(k)):
                return None
        shaped = [k for k in targets if _dropped_letter(q, k)]
        # only a drug the formulary gives systemically is read past a rival two edits off ("coumari" is not coumarin
        # while coumadin is near), and not where a longer run of the line damages a name holding anything else
        # ("hyprmellose ophthalmic" is a held name of its own)
        if shaped and mol in self.systemic and all(gen[k] == {mol} for w in self._cores(part) for k in dmg.get(w, ())):
            return mol, q, shaped[0], [], True
        target = targets[0]
        return mol, q, target, self._rivals(q, target, mol), False

    def _assume_parts(self, folded, dropped_only=False):
        """-> (mols, assumptions, unchecked, disagree) when every component of the line reads and at least one of them
        only through a one-edit assumption; else None.  `dropped_only`: one component, a dropped letter or nothing."""
        parts = [p for p in self._split_parts(N.strip_text(folded)) if N.light(p)]
        mols, told, unch, dis = [], [], [], False
        if dropped_only and len(parts) != 1:
            return None
        for part in parts:
            m, why, ex = self._part(part) if len(parts) > 1 else (None, "no_match", {})
            if why == "no_match":
                a = self._one_edit(part)
                if a is None or a[3] or (dropped_only and not a[4]):
                    return None
                m, why, ex = (a[0],), None, {}
                told.append(a[:3])
            if why:
                return None
            mols.extend(x for x in (m or ()) if x not in mols)
            unch.extend({"text": d, "reason": "not_checkable_component"} for d in ex.get("_dropped", ()))
            unch.extend(ex.get("_unchecked", ()))
            dis = dis or bool(ex.get("_disagree"))
        if not told:
            return None
        return tuple(sorted(mols)), told, unch, dis

    def _assume_read(self, text, r, code=None):
        """A line nothing could read, whose unread name is one edit from exactly one held generic and one drug, is
        read as that drug.  The answer carries `spelling_assumed`: what was typed, what it was read as, a sentence."""
        why = r.get("unresolved_reason")
        # "ambiguous" with no reading at all comes from near spellings of the same name disagreeing among themselves:
        # such a line may still be a generic with a letter dropped.  One that names any candidate is left alone.
        bare = why == _AMBIG and not any(r.get(k) for k in ("candidate_sets", "candidate_products", "candidates",
                                                            "near_generic", "sources_disagree"))
        if r["status"] == "resolved" or not (why == "no_match" or bare) or self._code_item(code) is not None:
            return r
        folded = self._unglue(N.fold(text if isinstance(text, str) else ("" if text is None else str(text))))
        got = self._assume_parts(folded, bare)
        if got is None:
            return r
        mols, told, unch, dis = got
        assumed = {m: (typed, name) for m, typed, name in told}
        res = {"input": r["input"], "status": "resolved",
               "ingredients": [{"mol_id": m, "name": self.names.get(m, "mol:%d" % m),
                                "match": _ASSUMED if m in assumed else "combination",
                                "has_pairs": self.has_pairs(m), "mol_status": self.status.get(m, "")} for m in mols],
               "form": r["form"], "route": r["route"], "form_source": r["form_source"], "unresolved_reason": None,
               _ASSUMED: [{"typed": typed, "read_as": name, "mol_id": m,
                           "note": "Spelling assumed: '%s' was read as '%s', one letter off. Check the name." %
                                   (typed, name)} for m, typed, name in told]}
        if unch:
            res["unchecked_parts"] = unch
        if dis:
            res["sources_disagree"] = True
        if r.get("code_unknown"):
            res["code_unknown"] = True
        return res

    def plain_word(self, text):
        """True when the line is a food / herb word that a brand stem or a DR product name would otherwise read (tulsi, cumin, lemon ...):
        it reads as nothing. A brand written whole ("Tulsi DX Syrup", "Cumin 200 Tablet") is not a plain word."""
        if not getattr(self, "_plain_words", None) or not isinstance(text, str) or _brandish(text):
            return False
        vs = N.variants(N.fold(text))
        return any(k in vs for k in self._plain_words) and not any(v not in self._plain_words and v in self.brand_idx for v in vs)

    def known_code(self, code):
        """13 Dec (fix 13): True only when the formulary knows this code. A Pulse catalogue id the formulary does not hold is no code at all:
        it never stops the DR product read, the DR brand fix or the sacubitril/valsartan brand read (uid + text reads at least what the text alone reads)."""
        return self._code_item(code) is not None

    def _code_item(self, code):
        return self.item_code.get(str(code).strip().casefold()) if code is not None and str(code).strip() else None

    def _non_drug_name(self, q):
        """True when a non-drug formulary item's name (whole text, or its brand part after the last '-') starts with the
        words q."""
        if getattr(self, "_ndnames", None) is None:
            self._ndnames = sorted({self._vtoks(N.light(N.strip_text(N.fold(x))).split())
                                    for it in self.item_code.values() if it.reason == "non_drug"
                                    for x in (it.text, it.text.rpartition("-")[2])} - {()})
        lo = bisect_left(self._ndnames, q)
        return lo < len(self._ndnames) and self._ndnames[lo][:len(q)] == q

    def _vkey_family(self, q):
        """Rows of every brand whose number-free name starts with the words q: also the longer names a number stands inside
        ('C-10 Cold & Total' for 'c cold'), which the written-key sibling search does not reach."""
        if getattr(self, "_vkeys", None) is None:
            self._vkeys = sorted(set(self._vidx) | set(self._vidx_bare))
        keys, n, out = self._vkeys, len(q), []
        lo = bisect_left(keys, q)
        while lo < len(keys) and keys[lo][:n] == q:
            out.extend(self._vidx.get(keys[lo], ()))
            out.extend(self._vidx_bare.get(keys[lo], ()))
            lo += 1
        return out

    # ---- r15h (R1): one substance under two molecule ids
    @staticmethod
    def _substance_name(name):
        """A molecule name as words for the same-substance test: one spelling, "-ic acid" as "-ate", hydrate / form words out."""
        t = [_SPELL.get(w, w) for w in N.light(N.fold(name)).split()]
        i = 1
        while i < len(t):
            if t[i] == "acid" and t[i - 1].endswith("ic"):
                t[i - 1:i + 1] = [t[i - 1][:-2] + "ate"]
            else:
                i += 1
        return tuple(w for w in t if w not in _SUB_HYDRATE and w not in N.FORM_WORDS) or tuple(t)

    def _substance_names(self, m):
        """The word forms of molecule m: its name, and the name of the molecule the table's aliases give its salt-free words."""
        if getattr(self, "_subn", None) is None:
            self._subn = {}
        if m not in self._subn:
            x = self._substance_name(self.names.get(m, "mol:%d" % m))
            out = {x}
            a = self.alias.get(" ".join(w for w in x if w not in _SUB_SALT))
            if a and a[0] is not None and len(a[0]) == 1:
                out.add(self._substance_name(self.names.get(a[0][0], "mol:%d" % a[0][0])))
            self._subn[m] = frozenset(out)
        return self._subn[m]

    @staticmethod
    def _same_words(x, y):
        """x and y name one base substance: equal, or equal once salt words are removed; a name made of salt / ion words
        only ("magnesium") matches a longer one that starts with it and adds only such words ("magnesium hydroxide"),
        and any two such names led by calcium or magnesium match."""
        if x == y:
            return True
        cx, cy = [w for w in x if w not in _SUB_SALT], [w for w in y if w not in _SUB_SALT]
        if cx or cy:
            return cx == cy
        if x[0] == y[0] and x[0] in _ION_BASE:
            return True
        short, long_ = sorted((x, y), key=len)
        return short[0] == long_[0] and set(short) <= set(long_)

    def _split_substance(self, rest, held):
        """True when a molecule of `rest` is the same substance as another id in `held`."""
        return any(m != n and any(self._same_words(x, y) for x in self._substance_names(m) for y in self._substance_names(n))
                   for m in rest for n in held)

    # ---- r15g: an ambiguous brand whose candidates all share ingredients
    def _shared_read(self, text, r):
        """r is could-not-check `ambiguous` with 2+ candidates and the line is ONE brand name (all its words, strength and
        form words aside, start brand product names).  The molecules present in EVERY reading the table holds for it
        (all products of that name and its longer siblings, the listed candidates, stem, item and alias readings) are
        checked; every other candidate molecule is listed in unchecked_parts (reason not_in_every_product) and the line says
        partly_checked.  Nothing shared, or r15h: a left-out molecule is a shared or other held one under a second id
        (salt / hydrate / form word): r unchanged."""
        if r["status"] == "resolved" or r["unresolved_reason"] != _AMBIG or r.get("sources_disagree") \
                or len(r.get("candidate_sets", ())) < 2:
            return r
        folded = self._unglue(N.fold(text if isinstance(text, str) else str(text)))
        if self._line_multi(folded) or self._ruled_name(folded) or self._dosed_read(folded):
            return r
        vs = N.variants(folded)
        q = self._vtoks(N.light(N.strip_text(folded)).split())
        key = " ".join(q)
        if len(key) < 4 or key in self.nondrug or any(v in self.nondrug for v in vs):
            return r
        if any(v in self.brand_idx and not self._brand_sets(v) for v in vs):
            return r                                    # the line is a brand name that lists no ingredients
        if self._non_drug_name(q):
            return r                # a formulary product of this name holds no drug ('Prega News', a kit): nothing shared
        self.warm()
        self._ensure_vindex()
        rows = list(self._vidx.get(q, [])) + list(self._vidx_bare.get(q, []))
        if not rows:
            return r
        sib, over = self._siblings(q, rows)
        if over:
            return r
        family = {self._brand_mols(j) for j in rows + sib + self._vkey_family(q)} - {()}
        if len(family) < 2:
            return r
        sets = set(family)
        sets.update(tuple(c["mol_ids"]) for c in r["candidate_sets"])
        sm = self._stem_match(folded)
        if sm is not None:
            sets.update([sm[1]] if sm[0] == "match" else sm[1])
        for v in vs + [key]:
            sets.update(self._brand_sets(v))
            sets.update(i.mols for i in self.item_text.get(v, ()) if i.mols and self._item_bad(i) is None)
            sets.update(self._item_good().get(v, ()))
            a = self.alias.get(v)
            if a:
                sets.update([a[0]] if a[0] is not None else [(m,) for m in self.alias_amb.get(v, ())])
        sets = [set(x) for x in sets if x]
        shared = tuple(sorted(self._checkable(set.intersection(*sets))))
        if not shared:
            return r
        line = N.light(folded)
        if self._dropped_name(line, shared) or self._contradicted_by_generic(line, shared):
            return r
        held = set().union(*sets)
        rest = sorted(held - set(shared), key=lambda m: (self.names.get(m, "mol:%d" % m), m))
        if self._split_substance(rest, held):
            return r            # r15h (R1): "aluminum" / "aluminum hydroxide": what is shared cannot be told by id
        form, route = r["form"], r["route"]
        if form == "gel" and r["form_source"] == "line_word" and self._antacid_mols() & set().union(*sets):
            form = "oral gel"                       # antacid gels are swallowed (the rule of any resolved line)
            route = route or N.parse_route(N.light(folded).split(), form)
        res = {"input": r["input"], "status": "resolved",
               "ingredients": [{"mol_id": m, "name": self.names.get(m, "mol:%d" % m), "match": "brand",
                                "has_pairs": self.has_pairs(m), "mol_status": self.status.get(m, "")} for m in shared],
               "form": form, "route": route, "form_source": r["form_source"], "unresolved_reason": None,
               "unchecked_parts": [{"text": self.names.get(m, "mol:%d" % m), "reason": _NOT_ALL} for m in rest]}
        if rest:
            res["partly_checked"] = True
        if r.get("code_unknown"):
            res["code_unknown"] = True
        return res

    def _resolve(self, text, code=None, form=None, route=None, _use_stem=True, _verify=True, _orig=None):
        s = text if isinstance(text, str) else ("" if text is None else str(text))
        folded = self._unglue(N.fold(s))
        ftoks = N.light(folded).split()
        st = {"line": N.light(folded), "multi": self._line_multi(folded), "strip": N.light(N.strip_text(folded))}
        if _orig:
            st["orig_line"] = N.light(_orig)            # the stem is asked about for this whole line: its written form still counts
        mols, tier, reason, brand, item, extras = (), None, None, None, None, {}
        full = False
        pf = N.parse_form(ftoks)
        lw_state, lw_phrase = N.line_word_form(ftoks)
        if code is not None and str(code).strip():
            item = self.item_code.get(str(code).strip().casefold())
        cbad = self._item_bad(item) if item is not None else None
        if item is not None and item.mols and cbad is None:
            mols, tier = item.mols, "formulary_code"
            full = True
            conflict = self._item_vs_brand(item)          # union with the brand rows' molecules
            if conflict is not None:
                mols = tuple(sorted(set(mols) | set(conflict)))
                extras = {"_disagree": True}
        elif cbad == "partial" and (text or "").strip() and item.mols:
            # r13: code + text, the code's item is a partial combination.  Its own checkable
            # molecules are checked, every generic-text part that does not resolve to them is listed unchecked; the
            # text's extra ingredients are NOT added here (a text naming others is judged below as sources_disagree)
            mols, tier, full = item.mols, "formulary_code", True
            own = None
            if item in self.item_text.get(N.light(folded), ()):
                own = self._resolve(text)
                if own["status"] == "resolved":
                    # v101: the item's OWN text is no disagreeing text: where it reads on its own (AMLONG H TAB -> both
                    # drugs of its brand rows) that set is checked; the code's partial set never cuts it down
                    mols = tuple(sorted(i["mol_id"] for i in own["ingredients"]))
            if own is None and self._own_text(item, text):
                # r15e: the item's own GENERIC text sent with its code: what it reads alone, with the code's set
                own = self._resolve(text)
                if own["status"] == "resolved":
                    mols = tuple(sorted(set(mols) | {i["mol_id"] for i in own["ingredients"]}))
            un = []
            for part in self._split_parts(N.strip_text(N.fold(item.generic))):
                if not N.light(part):
                    continue
                m, why, _ = self._part(part)
                if why or not m or not set(m) <= set(item.mols):
                    un.append({"text": part.strip(), "reason": "combination_component_unresolved"})
            if own is not None and own["status"] == "resolved":
                un += [u for u in own.get("unchecked_parts", ()) if not any(x["text"] == u["text"] for x in un)]
            extras = {"_unchecked": un} if un else {}
            if own is not None and own.get("sources_disagree"):
                extras["_disagree"] = True
        elif cbad is not None and not (text or "").strip():
            # a code whose molecule set is a typo label (C3) or a partial combination (C2) is not a resolution
            reason = _AMBIG if cbad == "partial" else "name_only_no_pairs"
            if cbad == "partial":
                st["candidates"], st["v1"] = [item.mols], [item.mols]
        else:
            vs = N.variants(folded)
            st["variants"] = vs
            ruled = self._ruled_name(folded)
            dosed = self._dosed_read(folded)
            if dosed:
                mols, tier, extras = dosed[0], "confirmed_fix", {"_disagree": True} if dosed[1] else {}
            elif ruled and ruled[0] == _HELD:       # a name held back: could-not-check, never one of its readings
                reason = _AMBIG
                st["candidates"] = [ruled[1]]
            elif ruled:
                mols, tier = ruled[1], "confirmed_fix"
            elif not vs:
                reason = "empty"
            elif not N.stripped(folded):          # only form / packaging / strength words ("Cream", "Amp", "Tab")
                reason = "non_drug" if any(v in self.nondrug for v in vs) else "empty"
            else:
                h = self._exact_variants(vs, st)
                if h is not None and h.mols is None:
                    reason = _AMBIG
                elif h:
                    mols, tier, brand, extras = h.mols, h.tier, h.brand, h.extras
                    item = h.item or item
                    full = h.full
                    if tier == "brand":
                        named = self._named_missing(folded, mols)       # res11c D2
                        if named:
                            mols = tuple(sorted(set(mols) | set(named)))
                            extras = dict(extras, _disagree=True)
                    if h.tier == "exact_alias" and all(self.status.get(m) == "name_only" and not self.has_pairs(m)
                                                       for m in mols) and _COMBO_SEP.search(folded):
                        # a name_only label with no pair rows reached by combination text must not hide
                        # anchored molecules: use the split parts when ALL resolve to anchored molecules, else not checked
                        sp = self._combination(folded)
                        if sp and sp[1] is None and sp[0] and all(
                                self.status.get(m) != "name_only" or self.has_pairs(m) for m in sp[0]):
                            mols, tier, extras, full = sp[0], "token_longest", sp[2], False
                        else:
                            mols, tier, reason, extras = (), None, "name_only_no_pairs", {}
                    if "(" in folded and h.tier == "exact_alias" and all(
                            self.status.get(m) == "name_only" and not self.has_pairs(m) for m in mols):
                        alt = self._alt_alias(folded, vs)       # name_only label with bracketed INNs: use the INNs
                        if alt and any(self.has_pairs(m) for m in alt):
                            mols, tier = alt, "token_longest"
                else:
                    item = item or st.get("item")
                    sm = None if not _use_stem or any(v in self.nondrug for v in vs) else self._stem_match(folded)
                    got = (_AMBIG if st.get("ambiguous") else "brand_without_ingredients" if st.get("brand_no_ing")
                           else self._deep(folded, vs, st)) \
                        if N.stripped(folded) else ("non_drug" if any(v in self.nondrug for v in vs) else "empty")
                    # v101: brand-stem matching (r13) only adds to a line the earlier rules resolve or do not know at all.
                    # Where they answer could-not-check on purpose (ambiguous family / sibling, brand without ingredients,
                    # label-only item), that answer wins: the stem never picks a set there.
                    stem_ok = sm is not None and (got == "no_match" or (
                        isinstance(got, tuple) and not (sm[0] == "ambiguous" and self._exact_line(st["line"]))))
                    if stem_ok and sm[0] == "match" and not self._stem_allowed(folded, sm[1]):
                        stem_ok, sm = False, None
                        if got == "no_match":
                            got = _AMBIG
                            st.setdefault("candidates", []).extend(self._stem_readings(folded))
                    if stem_ok and sm[0] == "match":
                        mols, tier, brand, extras = sm[1], "brand", (sm[1], None, None), {}
                        # r11 rules unchanged: the formulary item(s) / shadow labels that disagree with the brand rows
                        # make the check the UNION of both sources, flagged sources_disagree
                        isets = set(self._item_good().get(N.stripped(folded), ()))
                        isets.update(self._item_good().get(N.brand_stem(folded), ()))
                        un = set(mols).union(*isets)
                        sh = self._shadow_union(st, mols)
                        if sh:
                            un |= set(sh)
                        if un != set(mols):
                            mols, extras = tuple(sorted(un)), {"_disagree": True}
                    elif stem_ok:
                        reason = _AMBIG
                        st["candidates"] = list(sm[1])
                        st["candidate_products"] = [nm for _, nm in sm[2][:6]]
                    elif isinstance(got, tuple):
                        mols, brand, extras = got[0]
                        tier = got[1]
                    else:
                        reason = got
                        if sm is not None and sm[0] == "ambiguous" and got == _AMBIG:
                            st.setdefault("candidates", []).extend(sm[1])
                            st["candidate_products"] = [nm for _, nm in sm[2][:6]]
        if mols and not self._by_code(code, item):
            # r15c: an exact formulary item text whose own set is unusable loses a name-based read its generic text
            # contradicts ('PREGA', generic 'Upt Kit', is not pregabalin)
            if _verify and self._contradicted_by_generic(st["line"], mols):
                st.setdefault("candidates", []).insert(0, tuple(self._checkable(mols)))
                for it in self.item_text.get(st["line"], ()):            # r15d (N1): the generic's own reading too
                    g = self._resolve(it.generic, _verify=False)
                    st["candidates"].insert(1, tuple(sorted(i["mol_id"] for i in g["ingredients"])))
                mols, tier, brand, extras, reason, full = (), None, None, {}, _AMBIG, False
        if mols and not self._by_code(code, item):
            # r15b (2): a name whose own word the stripping dropped ('S amlodipine', 'Daily Iron') is not the bare rest
            lost = self._dropped_name(st["line"], mols)
            if lost:
                st["candidates"] = lost + [mols]
                mols, tier, brand, extras, reason, full = (), None, None, {}, _AMBIG, False
        # r15d (the r11 rule): a request with a code that matched an item AND text, where the text reads anything
        # outside that item's checkable molecules (a label-only / empty item has none), is could-not-check
        code_text_disagree = False
        citem = self.item_code.get(str(code).strip().casefold()) if code is not None and str(code).strip() else None
        if citem is not None and (text or "").strip():
            own = self._checkable(citem.mols)
            beyond, unread = [], []
            tm = {i["mol_id"] for i in self._resolve(text)["ingredients"]}       # the text on its own, no code
            if self._own_text(citem, text):
                # r15e: the item's own name or generic is no disagreeing text: it answers as it would
                # alone (with the code's set where the paths above add it); a difference is only flagged
                if citem.mols and tm and tm != set(mols or citem.mols):
                    code_text_disagree = True
                    if mols:
                        extras = dict(extras or {}, _disagree=True)
                tm = set()
            else:
                if not own:
                    tm |= set(self._checkable(mols))
                beyond, unread = self._text_parts(citem, text)      # r15f (F2): a part is never silently dropped
            if (tm and not tm <= set(own)) or beyond:
                code_text_disagree = True
                st["candidates"] = ([tuple(sorted(tm))] if tm and not tm <= set(own) else []) + beyond \
                    + ([tuple(own)] if own else [])
                mols, tier, brand, extras, reason, full, item = (), None, None, {}, _DISAGREE, False, citem
            elif unread and mols:
                have = list((extras or {}).get("_unchecked", ()))
                extras = dict(extras or {}, _unchecked=have + [u for u in unread
                                                               if not any(x["text"] == u["text"] for x in have)])
        if not mols and item is not None and item.reason == "non_drug" and reason in (None, "no_match", "empty"):
            reason = "non_drug"
        # form/route come ONLY from (i) a formulary item matched by code or by its exact full
        # text, (ii) the request's own fields, (iii) words in the line.  Brand rows and stripped-variant matches
        # identify ingredients only.
        by_code = code is not None and bool(str(code).strip()) and item is not None and bool(item.mols)
        item_src = "formulary_code" if by_code else ("formulary_exact" if (full and item is not None) else None)
        i_form = item.form if item_src else None
        i_route = item.route if item_src else None
        if form is not None and N.canonical_form(form):
            out_form, form_source = N.canonical_form(form), "request"
        elif i_form:
            out_form, form_source = i_form, item_src
        elif lw_state == "ok":
            out_form, form_source = lw_phrase, "line_word"      # the exact matched list phrase
        elif lw_state == "ambiguous":
            out_form, form_source = None, "none"                 # F3: two phrases / a second form or route word
        elif pf:
            out_form, form_source = pf, "line_word"
        else:
            out_form, form_source = None, "none"
        if mols and out_form == "gel" and form_source == "line_word" and self._antacid_mols() & set(mols):
            out_form = "oral gel"                # antacid gels (aluminium/magnesium hydroxide ...) are swallowed
        junk_route = route is not None and bool(str(route).strip()) and not N.canonical_route(route) \
            and not N.light(str(route)) and str(route).strip().lower() not in N.UNKNOWN_ROUTES
        if route is not None and N.canonical_route(route):
            out_route = N.canonical_route(route)
        elif junk_route:
            out_route = str(route).strip()      # E1: '?' and other junk is passed on as given, never replaced by a local guess
        elif i_route:
            out_route = i_route
        elif lw_state == "ambiguous":
            out_route = None             # an ambiguous line yields no route from its own words either
        else:
            out_route = N.parse_route(ftoks, out_form if (form_source == "line_word" and lw_state != "ok") else pf)
        if out_form == "oral gel" and out_route is None and form_source == "line_word":
            out_route = "oral"                   # GRADING v2 line words: an antacid gel read by its 'gel' word is still swallowed
        if form_source == "none":
            if route is not None and (N.canonical_route(route) or junk_route):
                form_source = "request"
            elif i_route:
                form_source = item_src
        if junk_route and form_source in ("line_word", "none"):
            form_source = "request"                # the client spoke: a junk route gives the engine no known local kind
            out_form = out_form if form_source == "request" and form is not None else None
        if out_route in ("topical", None) and out_form in ("nasal", "ophthalmic", "otic") and form_source != "request":
            out_route = out_form                 # site words win over the table's generic "topical"
        if out_route is None and out_form in ("topical", "ophthalmic", "otic", "nasal"):
            out_route = out_form if out_form != "topical" else "topical"
        if (out_form == "gel" and form_source == "line_word" and out_route is None
                and (set(ftoks) & _ORAL_WORDS or _GEL_CAP.search(N.light(folded)))):
            form_source = "none"             # GRADING v2: 'gel caps' / 'gel tab' is a swallowed product, never local by 'gel'
        if form_source == "none":
            out_route = None                 # no known form -> no route derived from the line's own words
        if (mols and out_form == "gel" and form_source == "line_word" and out_route is None
                and not (set(ftoks) & _ORAL_WORDS or _GEL_CAP.search(N.light(folded)))
                and all(N.light(self.names.get(m, "")) in _NSAID_GEL_MOLS for m in mols)):
            out_form, out_route = _SKIN_FORM, "topical"   # base 6.0.1 (E): "<NSAID> gel" is a skin gel, as "<NSAID> cream" is
        unchecked = []
        extras = dict(extras or {})
        disagree = bool(extras.pop("_disagree", False))
        unchecked.extend({"text": t, "reason": "not_checkable_component"} for t in extras.pop("_dropped", ()))
        unchecked.extend(u for u in extras.pop("_unchecked", ()) if not any(x["text"] == u["text"] for x in unchecked))
        if mols and item is not None and tier == "formulary_code" and item.reason == "combination_component_unresolved":
            unchecked.extend({"text": t, "reason": "not_checkable_component"} for t in self._item_pc(item)[1]
                             if not any(u["text"] == t for u in unchecked))
        if mols:
            # a label with no pair rows is never a result; a partial result keeps its checkable
            # molecules and lists each label as a could-not-check part, with its reason, in the same line
            lab = [m for m in mols if self.status.get(m) == "name_only" and not self.has_pairs(m)]
            if lab and len(lab) == len(mols):
                mols, extras = (), {}
                reason = "non_drug" if ((item is not None and item.reason == "non_drug")
                                        or any(v in self.nondrug for v in N.variants(folded))) else "name_only_no_pairs"
            elif lab:
                unchecked.extend({"text": self.names.get(m, "mol:%d" % m), "reason": "name_only_no_pairs"} for m in lab)
                mols = tuple(m for m in mols if m not in lab)
        if mols:
            ings = []
            for m in mols:
                e = dict(extras.get(m, ()))
                ing = {"mol_id": m, "name": self.names.get(m, "mol:%d" % m),
                       "match": e.pop("match", tier), "has_pairs": self.has_pairs(m),
                       "mol_status": self.status.get(m, "")}
                ing.update(e)
                ings.append(ing)
            res = {"input": text, "status": "resolved", "ingredients": ings,
                   "form": out_form, "route": out_route, "form_source": form_source,
                   "unresolved_reason": None}
            if unchecked:
                res["unchecked_parts"] = unchecked
            if disagree:
                res["sources_disagree"] = True
            return res
        out = {"input": text, "status": "unresolved", "ingredients": [],
               "form": out_form, "route": out_route, "form_source": form_source,
               "unresolved_reason": reason or "no_match"}
        if st.get("v1") and out["unresolved_reason"] == _AMBIG:        # as v1.0.0: lists of names, only here
            seen = []
            for c in st["v1"]:
                if c not in seen:
                    seen.append(c)
            out["candidates"] = [[self.names.get(m, "mol:%d" % m) for m in c] for c in seen[:6]]
        out["candidate_sets"] = self._candidate_list(
            [] if out["unresolved_reason"] in ("non_drug", "empty") else
            list(st.get("candidates", ())) + self._known_readings(st))
        if code_text_disagree:
            out["sources_disagree"] = True
        if out["unresolved_reason"] == "no_match" and out["candidate_sets"] and _use_stem and _verify:
            out["unresolved_reason"] = _AMBIG                   # r15d (N3)
        if st.get("candidate_products") and out["unresolved_reason"] == _AMBIG:
            out["candidate_products"] = st["candidate_products"]
        if st.get("multi") and _use_stem and _verify and out["unresolved_reason"] in ("no_match", _AMBIG):
            parts = self._part_suggestions(folded)
            if parts:
                out["part_suggestions"] = parts   # display only, like suggestions: first of each component first
                out["suggestions"] = list(dict.fromkeys(
                    p["suggestions"][i] for i in range(3) for p in parts if i < len(p["suggestions"])))
        elif out["unresolved_reason"] == "no_match":
            vs = N.variants(folded)
            sug = self._suggest(vs) if vs and N.stripped(folded) else []
            if sug:
                out["suggestions"] = sug          # display only: NEVER used to check interactions
        return out

    # ---- r14: a line with generic_name, brand_name, code, route as separate fields
    _BRACKETS = re.compile(r"\([^)]*\)|\[[^\]]*\]|\{[^}]*\}")

    @staticmethod
    def _field(v):
        """A name field as text, or ''.  The text after the first ' | ' is marketing copy and is dropped."""
        if v is None:
            return ""
        t = v if isinstance(v, str) else str(v)
        return t.split(" | ", 1)[0].strip()

    def _brand_field(self, b, shell):
        """The brand_name field -> (mols, candidate sets, could-not-check reason | None, sources_disagree, unchecked).
        v101: exact brand name / formulary text wins (the plain resolve answer).  Otherwise brand_name must equal a product
        stem (r13); a stem the text rules answer as could-not-check stays could-not-check."""
        folded = self._unglue(N.fold(b))
        sm = self._stem_match(folded)
        got = tuple(sorted(i["mol_id"] for i in shell["ingredients"]))
        cand = [tuple(c["mol_ids"]) for c in shell.get("candidate_sets", ())]
        if got:
            return got, [], None, bool(shell.get("sources_disagree")), list(shell.get("unchecked_parts", ()))
        if sm is not None and sm[0] == "ambiguous":
            cand = cand + list(sm[1])
        return (), cand, shell["unresolved_reason"], False, []

    def _generic_field(self, g, share=True):
        """generic_name -> (mols, unchecked, reasons).  v101: where the '+' reading leaves a part unread, the plain text
        reading of the whole field ('/' , '&' 'and' lists, bracketed INNs) is added: the field never reads less than the
        same string sent as text."""
        mols, unch, reasons = self._generic_parts(g)
        lost = self._dropped_name(N.light(N.fold(g)), mols) if mols else []
        if lost:
            return (), [{"text": g, "reason": _AMBIG}], [_AMBIG]
        read = {m for m in mols if self.status.get(m) != "name_only" or self.has_pairs(m)}    # labels are no reading
        if not unch and mols and len(read) == len(mols):
            return mols, unch, reasons
        whole = self._read(g) if share else self._resolve(g)
        got = {i["mol_id"] for i in whole["ingredients"]}
        if not got:
            return mols, unch, reasons
        if read <= got:
            return tuple(sorted(got)), list(whole.get("unchecked_parts", ())), []
        return tuple(sorted(got | set(mols))), unch, reasons

    def _generic_parts(self, g):
        """(mols, unchecked, reasons): generic_name read as a '+' list; brackets and doses stripped; each part resolved
        with the same part resolver the combination text uses.  A part that does not resolve is listed, never dropped."""
        mols, unch, reasons = [], [], []
        flat = g
        while True:
            n = self._BRACKETS.sub(" ", flat)
            if n == flat:
                break
            flat = n
        for raw in flat.split("+"):
            part = N.strip_text(N.fold(raw))
            if not N.light(part):
                continue
            m, why, ex = self._part(part)
            if why:
                unch.append({"text": raw.strip(), "reason": why})
                reasons.append(why)
                continue
            for d in ex.get("_dropped", ()):
                unch.append({"text": d, "reason": "not_checkable_component"})
            for u in ex.get("_unchecked", ()):
                unch.append(u)
            mols.extend(x for x in (m or ()) if x not in mols)
        return tuple(sorted(mols)), unch, reasons

    def resolve_fields(self, text=None, code=None, form=None, route=None, generic_name=None, brand_name=None, brand_text=None):
        try:
            r = self._resolve_named(text, code, form, route, generic_name, brand_name)
            if v6n.is_active() and self._field(brand_name):
                r = self._brand_as_text(r, self._field(brand_text) or self._field(brand_name), code, form, route)
            if self._code_item(code) is None:
                given = [x for x in (generic_name, brand_name, text) if isinstance(x, str) and x.strip()]
                if given and all(self.class_word(x) for x in given):
                    return self._classed(r, self.class_word(given[0]))
            if v6n.is_active() and r.get("status") != "resolved" and (text or "").strip():
                #  order: generic, then brand, then the free text: text sent beside fields that read nothing is read
                rt = self.resolve(text, code=code, form=form, route=route)
                if rt.get("status") == "resolved":
                    r = dict(rt, resolved_by="text")
            return r
        except Exception as e:
            return self._unreadable(text or brand_name or generic_name, e)

    def _brand_as_text(self, r, b, code, form, route):
        """ (V6 path): the brand field is resolved exactly as the same text would be. Whatever the text path reads from it and the field
        path did not is added (a line the field path left unread takes the text reading whole)."""
        t = self.resolve(b, code=None, form=form, route=route)
        if t.get("status") != "resolved":
            return r
        have = {i["mol_id"] for i in r.get("ingredients") or []}
        add = [dict(i, match="brand_name") for i in t.get("ingredients") or [] if i["mol_id"] not in have]
        if not add:
            return r
        if r.get("status") == "resolved":
            r = dict(r, ingredients=list(r["ingredients"]) + add, resolved_by=(r.get("resolved_by") or "generic_name") + "+brand_name")
            if not have <= {i["mol_id"] for i in t["ingredients"]}:
                r["sources_disagree"] = True
            return r
        keep = {k: r[k] for k in ("form", "route", "form_source", "code_unknown") if k in r}
        out = dict(t, input=r.get("input") or b, resolved_by="brand_name")
        for k_, v_ in keep.items():
            if v_ is not None:
                out[k_] = v_
        return out

    def _resolve_named(self, text, code, form, route, generic_name, brand_name):
        """resolve() for a line that carries name fields (_fields), with the same two notes on a brand_name."""
        g, b = self._field(generic_name), self._field(brand_name)
        r = self._fields(text, code=code, form=form, route=route, generic_name=generic_name, brand_name=brand_name)
        if not (g or b) or not b:
            return r
        if not g:
            r = self._skin_brand(b, r)
        return self._listed(b, self._complete_read(b, r))

    def _fields(self, text=None, code=None, form=None, route=None, generic_name=None, brand_name=None):
        """Per-line resolution for a request that carries generic_name / brand_name:
        (a) a known item code (a name field that names a drug outside the item is could-not-check, sources_disagree); (b) generic_name as a '+' list of ingredients; (c) brand_name
        equal to a product name after the brand-stem normalisation.  (b) and (c) both resolving to different sets = the
        UNION, sources_disagree.  `text` is not read when a name field is given.  An unknown code (AH + digits, DRG-nnn,
        other_kx_medicine ...) is ignored and the answer says code_unknown.  With neither name field this is exactly
        resolve()."""
        g, b = self._field(generic_name), self._field(brand_name)
        if not g and not b:
            return self.resolve(text, code=code, form=form, route=route)
        has_code = code is not None and bool(str(code).strip())
        known = has_code and str(code).strip().casefold() in self.item_code
        unknown = has_code and not known
        if known:
            citem = self.item_code[str(code).strip().casefold()]
            own = set(self._checkable(citem.mols))
            reads = []                          # r15d (F1): what each name field reads on its own
            if g and not self._own_text(citem, g):
                reads.append(set(self._checkable(self._generic_field(g, share=False)[0])))
            missed = []
            if b and not self._own_text(citem, b):
                reads.append({i["mol_id"] for i in self._resolve(b)["ingredients"]})
                if g:                                   # without g, resolve(b, code) below does this itself
                    beyond, missed = self._text_parts(citem, b)
                    reads.extend(set(x) for x in beyond)
            out = [x for x in reads if x and not x <= own]
            r = self._read(g or b, code=code, form=form, route=route)
            if out and r.get("unresolved_reason") != _DISAGREE:
                r = {"input": g or b, "status": "unresolved", "ingredients": [], "form": r.get("form"),
                     "route": r.get("route"), "form_source": r.get("form_source"), "unresolved_reason": _DISAGREE,
                     "sources_disagree": True}
            if r.get("unresolved_reason") == _DISAGREE:
                r.pop("candidates", None)                  # the name fields are new: only candidate_sets
                r["candidate_sets"] = self._candidate_list([tuple(sorted(x)) for x in out]
                                                       + [tuple(c["mol_ids"]) for c in r.get("candidate_sets", ())]
                                                       + ([tuple(sorted(own))] if own else []))
                return r
            if r.get("status") == "resolved":
                if g and b and self._own_text(citem, b):
                    # r15e: both fields sent with the code: the own name never reads less beside the generic
                    o = self._read(b, code=code, form=form, route=route)
                    have = {i["mol_id"] for i in r["ingredients"]}
                    r["ingredients"] = r["ingredients"] + [i for i in o["ingredients"] if i["mol_id"] not in have]
                if missed:
                    have = r.get("unchecked_parts", [])
                    r["unchecked_parts"] = have + [u for u in missed if not any(x["text"] == u["text"] for x in have)]
                if self._by_code(code, citem):
                    r["resolved_by"] = "code"
                return r
        gm, gun, gwhy = self._generic_field(g, share=not known) if g else ((), [], [])
        # the form / route / form_source of the line: the request's own fields, else words of the product name
        read = self._resolve if known else self._read              # a code-matched item keeps its own rules
        shell = read(b or g, form=form, route=route)
        bm, bcand, bwhy, bflag, bun = self._brand_field(b, shell) if b else ((), [], None, False, [])
        by = [n for n, m in (("generic_name", gm), ("brand_name", bm)) if m]
        mols = tuple(sorted(set(gm) | set(bm)))
        # r15g: a brand name read only through its shared ingredients is partial: inside the generic's set it is no
        # disagreement, and a molecule that is checked is never also listed as unchecked
        partial = bool(b and bm) and not known and not self._resolve(b, form=form, route=route)["ingredients"]
        disagree = bool(gm and bm and set(gm) != set(bm) and not (partial and set(bm) <= set(gm))) or bflag
        unchecked = list(gun) + [u for u in bun if u not in gun]
        if bwhy and gm:
            unchecked.append({"text": b, "reason": bwhy})       # v101: a brand name that was not read is never silent
        if mols:
            lab = [m for m in mols if self.status.get(m) == "name_only" and not self.has_pairs(m)]
            if lab and len(lab) == len(mols):
                mols = ()
            elif lab:
                unchecked.extend({"text": self.names.get(m, "mol:%d" % m), "reason": "name_only_no_pairs"} for m in lab)
                mols = tuple(m for m in mols if m not in lab)
        if partial:
            checked = {self.names.get(m, "mol:%d" % m) for m in mols}
            unchecked = [u for u in unchecked if not (u["reason"] in (_AMBIG, _NOT_ALL) and u["text"] in checked)]
        out_form, out_route, fsrc = shell.get("form"), shell.get("route"), shell.get("form_source")
        if mols and fsrc in ("formulary_exact", "formulary_code") and {i["mol_id"] for i in shell["ingredients"]} != set(mols):
            # a formulary form belongs to the product the formulary item names, not to a different resolution of the line
            cf = N.canonical_form(form) if form is not None else None
            cr = N.canonical_route(route) if route is not None else None
            out_form, out_route, fsrc = cf, cr, ("request" if (cf or cr) else "none")
        if mols:
            ings = [{"mol_id": m, "name": self.names.get(m, "mol:%d" % m),
                     "match": "generic_name" if m in gm else "brand_name", "has_pairs": self.has_pairs(m),
                     "mol_status": self.status.get(m, "")} for m in mols]
            res = {"input": g or b, "status": "resolved", "ingredients": ings, "form": out_form, "route": out_route,
                   "form_source": fsrc, "unresolved_reason": None, "resolved_by": "+".join(by) if by else "generic_name"}
            if unchecked:
                res["unchecked_parts"] = unchecked
                if any(u["reason"] == _NOT_ALL for u in unchecked):
                    res["partly_checked"] = True
            if disagree:
                res["sources_disagree"] = True
        else:
            reasons = list(gwhy)
            if bwhy:
                reasons.append(bwhy)
            fold_all = [N.fold(x) for x in (g, b) if x]
            if _AMBIG in reasons:
                reason = _AMBIG
            elif any(v in self.nondrug for f in fold_all for v in N.variants(f)) or "non_drug" in reasons:
                reason = "non_drug"
            else:
                reason = next((x for x in ("brand_without_ingredients", "name_only_no_pairs") if x in reasons), "no_match")
            if gm or bm:
                reason = "name_only_no_pairs"        # every molecule found is a label with no pair rows
            res = {"input": g or b, "status": "unresolved", "ingredients": [], "form": out_form, "route": out_route,
                   "form_source": fsrc, "unresolved_reason": reason}
            gcand = []
            if g:
                gr = self._resolve(g) if known else self._read(g)
                gcand = [c["mol_ids"] for c in gr.get("candidate_sets", ())]
            res["candidate_sets"] = self._candidate_list([] if reason == "non_drug" else bcand + gcand)
            if reason == "no_match" and res["candidate_sets"]:
                res["unresolved_reason"] = _AMBIG
            if not known:
                res = self._assume_fields(g, b, res)
        if unknown:
            res["code_unknown"] = True
        return res

    def _assume_fields(self, g, b, res):
        """The one-edit assumption for name fields nothing else read.  generic_name decides; a brand_name that was not
        read is listed as not checked, and one whose own assumption names another drug leaves the line unread."""
        if res["status"] == "resolved" or res.get("unresolved_reason") != "no_match":
            return res
        got = [(x, self._assume_read(x, dict(res, input=x))) for x in (g, b) if x]
        read = [(x, a) for x, a in got if a["status"] == "resolved"]
        if not read or len({tuple(i["mol_id"] for i in a["ingredients"]) for _, a in read}) != 1:
            return res
        out = dict(read[0][1], input=g or b, resolved_by="generic_name" if read[0][0] == g else "brand_name")
        out.pop("candidate_sets", None)
        unread = [{"text": x, "reason": "no_match"} for x, a in got if a["status"] != "resolved"]
        if unread:
            out["unchecked_parts"] = list(out.get("unchecked_parts", ())) + unread
        return out

    # ---- r15b: what a formulary item's generic text names
    def _mol_keys(self):
        if getattr(self, "_mkeys", None) is None:
            d = {}
            for k, (ms, _) in self.alias.items():
                for m in ms or ():
                    d.setdefault(m, set()).add(k)
            for m, n in self.names.items():
                d.setdefault(m, set()).add(N.light(n))
            self._mkeys = d
        return self._mkeys

    def _generic_names(self, g, mols):
        """The molecules of `mols` that the generic text g names: it reads to them, or writes one of their names, also
        misspelt (names of 6+ characters, 1 edit, 2 from 8 characters; a word that is another drug's name never counts).
        The spelling tolerance only confirms a molecule already read; it never finds one."""
        if not g.strip():
            return set()
        read = set(self._generic_parts(g)[0]) | {i["mol_id"] for i in self._resolve(g, _verify=False)["ingredients"]}
        out = {m for m in mols if m in read}
        words = N.light(g).split()
        text = " %s " % " ".join(words)
        for m in set(mols) - out:
            keys = self._mol_keys().get(m, ())
            for k in list(keys) + [k[:-5] for k in keys if k.endswith(" acid")]:      # 'Salicylic', 'Ascorbic'
                if not k:
                    continue
                n = k.count(" ") + 1
                if " %s " % k in text or (n == 1 and len(k) >= 8 and any(w.startswith(k) for w in words)):
                    out.add(m)
                    break
                if len(k) >= 6:
                    wins = (" ".join(words[i:i + n]) for i in range(len(words) - n + 1))
                    if any(not self._checkable_name(w) and _osa(w, k, 1 if len(k) < 8 else 2) for w in wins):
                        out.add(m)
                        break
        return out

    def _checkable(self, mols):
        """The molecules of `mols` that are more than a label: an anchor or pair rows."""
        return [m for m in mols if self.status.get(m) != "name_only" or self.has_pairs(m)]

    def _text_parts(self, item, text):
        """A text sent with an item's code that is not the item's own, part by part ('+', '&', ',', '/', ';', 'and')
        -> (readings outside the item's checkable molecules, unchecked entries for the parts that read nothing)."""
        own = set(self._checkable(item.mols))
        beyond, unread = [], []
        # parts keep their own strength / sig words, so each reads as the same words sent alone would
        for part in self._split_parts(self._unglue(N.fold(str(text)))):
            if not N.light(part) or not N.stripped(N.strip_text(part)):
                continue                                            # only form / strength words
            alone = self._resolve(part)
            got = {i["mol_id"] for i in alone["ingredients"]}
            unread.extend(alone.get("unchecked_parts", ()))         # what the part itself could not check stays listed
            fallback = not got
            if fallback:
                got = set(self._checkable(self._part(part)[0] or ()))
            if not got <= own:
                beyond.append(tuple(sorted(got)))
            elif fallback:
                # r15g (F3a): a read by the part fallback alone may have ignored words of the part: never covered
                unread.append({"text": part.strip(), "reason": "combination_component_unresolved"})
        return beyond, unread

    def _own_text(self, item, text):
        """True when text, normalised as an exact name, is the item's formulary name or its generic text (the accepted
        client mapping sends the generic name with the code), now or before the item's text was corrected."""
        line = N.light(self._unglue(N.fold(str(text))))
        if line in self._earlier and set(self.alias[line][0] or ()) == set(item.mols):
            return True
        return bool(line) and line in {N.light(self._unglue(N.fold(x))) for x in (item.text, item.generic) if x}

    def _by_code(self, code, item):
        """True when the request's own code matched an item whose molecule set the code itself answers with (usable or
        partial): not an item whose set is only a label ('Upt Kit'), where the text path answers."""
        return code is not None and bool(str(code).strip()) and item is not None and bool(item.mols) \
            and item.code.casefold() == str(code).strip().casefold() and self._item_bad(item) in (None, "partial")

    def _checkable_name(self, w):
        """w is the correctly written name of a molecule with pair rows or a standard anchor (a typo label is not)."""
        a = self.alias.get(w)
        return bool(a and a[0] and any(self.status.get(m) != "name_only" or self.has_pairs(m) for m in a[0]))

    _NON_DRUG_TERM = re.compile(r"\b(kits?|water|devices?|diluents?)\b")

    def _reads_fully(self, g):
        """True when the generic text reads, with no part left over, to molecules at least one of which is checkable
        (an anchor or pair rows): not empty, not a mere label, not partly unreadable."""
        x = self._resolve(g, _verify=False)
        return not x.get("unchecked_parts") and any(
            i["mol_status"] != "name_only" or i["has_pairs"] for i in x["ingredients"])

    def _contradicted_by_generic(self, line, mols):
        """r15c: True when `line` is exactly a formulary item's text, no item of that text has a usable set of its own,
        and every such item's generic text positively contradicts the name-based read `mols`: some molecule is named by
        none of them, and the generic is a non-drug term (kit, water, device, diluent) or reads in full to other
        molecules.  An empty, label or unreadable generic keeps the read."""
        items = self.item_text.get(line)
        if not items or any(i.mols and self._item_bad(i) is None for i in items):
            return False
        left = {m for m in mols if self.status.get(m) != "name_only" or self.has_pairs(m)}    # labels are no reading
        for it in items:
            left -= {m for m in it.mols if self.status.get(m) != "name_only" or self.has_pairs(m)}
        for it in items:
            if left:
                left -= self._generic_names(it.generic, left)
        return bool(left) and all(
            self._NON_DRUG_TERM.search(N.light(it.generic)) or (it.generic.strip() and self._reads_fully(it.generic))
            for it in items)

    # ---- r15b: names the noise stripping would cut apart
    _CUT = frozenset(N.FREQ_TOKENS) | {"s"}

    def _name_sets(self, key):
        """Ingredient sets the table holds under exactly this name: alias, or brand / formulary text that is the name
        followed only by strength, number and form words."""
        out = set()
        a = self.alias.get(key)
        if a:
            out.update([a[0]] if a[0] is not None else [(m,) for m in self.alias_amb.get(key, ())])
        self.warm()
        if getattr(self, "_sorted_items", None) is None:
            self._sorted_items = sorted(self.item_text)
        for keys, sets in ((self._sorted_brand, lambda k: self._brand_sets(k)),
                           (self._sorted_items, lambda k: [i.mols for i in self.item_text[k]
                                                           if i.mols and self._item_bad(i) is None])):
            lo = bisect_left(keys, key)
            while lo < len(keys) and keys[lo].startswith(key):
                k = keys[lo]
                rest = k[len(key):]
                if (not rest or rest[0] == " ") and all(
                        t in self._DROP or t.isdigit() or self._NUMTOK.match(t) for t in rest.split()):
                    out.update(sets(k))
                lo += 1
        return {tuple(s) for s in out if s and any(self.has_pairs(m) for m in s)}

    def _dropped_name(self, line, mols):
        """-> readings (list of molecule tuples) of a multi-word table name inside the line that holds a word the noise
        stripping removes (stray 's', frequency words) and carries a molecule `mols` lacks; [] when there is none.
        A line that is itself an exact brand name / formulary text is never second-guessed."""
        if self._exact_line(line):
            return []
        toks = line.split()
        out = []
        for i, t in enumerate(toks):
            if t not in self._CUT:
                continue
            for a, b in ((i, i + 2), (i - 1, i + 1), (i, i + 3), (i - 2, i + 1), (i - 1, i + 2)):
                if a < 0 or b > len(toks):
                    continue
                span = toks[a:b]
                others = [w for w in span if w not in self._CUT]
                if not others or any(w in N.FORM_TOKENS or w in N.ROUTE_TOKENS or not w.isalpha() or len(w) < 3
                                     for w in others):
                    continue
                for s_ in sorted(self._name_sets(" ".join(span))):
                    if not set(m for m in s_ if self.has_pairs(m)) <= set(mols) and s_ not in out:
                        out.append(s_)
        return out

    # ---- v101: did_you_mean support.  Readings the table itself holds for a line that was not checked; never fuzzy.
    def _candidate_list(self, sets):
        """molecule tuples -> at most 5 distinct readings [{"mol_ids": [...], "names": [...]}], order kept."""
        seen = []
        for c in sets:
            c = tuple(sorted(c))
            if c and c not in seen:
                seen.append(c)
        return [{"mol_ids": list(c), "names": [self.names.get(m, "mol:%d" % m) for m in c]} for c in seen[:5]]

    def _known_readings(self, st):
        """Disagreeing sets met on the way by exact lookups of the line's own variants (brand rows, formulary items)."""
        out = list(st.get("amb_sets", ()))
        for v in st.get("variants", ()):
            items = {i.mols for i in self.item_text.get(v, ()) if i.mols}
            if len(items) > 1:
                out.extend(sorted(items))
            if v in self.alias and self.alias[v][0] is None:
                out.extend((m,) for m in sorted(self.alias_amb.get(v, ())))
            if v and len(v) <= 4 and " " not in v:
                # a short key ('RL'): every product the table holds under it, brand family and item texts
                a = self.alias.get(v)
                if a and a[0] is not None:
                    out.append(a[0])
                out.extend(sorted(self._item_stripped().get(v, ())))
                self.warm()
                self._ensure_vindex()
                out.extend(sorted({self._brand_mols(j) for j in self._vidx.get((v,), [])} - {()}))
        return out

    def _alt_alias(self, folded, vs):
        """Two exact-alias fallbacks that need no table row: (1) the words in brackets are an INN
        ("Insulin Soluble(Human Insulin, Regular Insulin)" -> human insulin); (2) the same words in another
        order ("Isophane Insulin" = "insulin isophane"), only for 2+ words and a unique molecule."""
        found = []
        for inner in re.findall(r"\(([^)]*)\)", folded):
            for piece in re.split(r"[,;/]| and ", inner):
                k = N.stripped(piece)
                h = self.alias.get(k) if k else None
                if h and h[0]:
                    found.extend(m for m in h[0] if m not in found)
        if found:
            return tuple(found)
        if self._word_order is None:
            wo = {}
            for k, h in self.alias.items():
                ws = k.split()
                if len(ws) >= 2 and h[0]:
                    wo.setdefault(" ".join(sorted(ws)), set()).update(h[0])
            self._word_order = wo
        for v in vs:
            ws = v.split()
            if len(ws) >= 2:
                ms = self._word_order.get(" ".join(sorted(ws)))
                if ms and len(ms) == 1:
                    return tuple(ms)
        return None

    def _deep(self, folded, vs, st):
        """Tiers after the exact group.  Returns (((mols, brand_rec|None, extras), tier)) or a reason str."""
        if any(v in self.nondrug for v in vs):
            return "non_drug"
        h = self._brand_prefix(vs, st)
        if h is not None and h.mols:
            return ((h.mols, h.brand, h.extras), "brand")
        fam_amb = h is not None                 # the brand family disagrees: only an explicit generic parse may still win
        comb = self._combination(folded)
        if comb is not None and comb[1] == _AMBIG:
            return _AMBIG                       # FDC suffix: never guess the second ingredient
        if comb is not None and comb[1] is None:
            return ((comb[0], None, comb[2]), "combination")
        tl = self._token_longest(N.stripped(folded))
        if tl is not None:
            if tl[1] is not None:
                return tl[1]
            if st.get("multi"):                  # parts token_longest did not use are never dropped silently
                cm, unch = self._cover(folded, tl[0])
                return ((cm, None, {"_unchecked": unch} if unch else {}), "token_longest")
            return ((tl[0], None, {}), "token_longest")
        if comb is None:                        # a failed combination is never rescued by one part's bracket
            alt = self._alt_alias(folded, vs)
            if alt:
                lost = self._bracket_trailer(folded)
                return ((alt, None, {"_unchecked": lost} if lost else {}), "token_longest")
        if fam_amb or st.get("ambiguous"):
            return _AMBIG
        fz = self._fuzzy(vs)                    # a fuzzy neighbour is a suggestion, never a molecule
        if fz is not None and fz[1] is not None:
            return fz[1]
        sh = st.get("shadow")
        if sh:
            return _AMBIG if any(k == "partial" for k, _ in sh) else "name_only_no_pairs"
        return comb[1] if comb is not None else "no_match"


def load(table_dir, warm=False):
    """Load a table folder.  Eager: everything except brand_ingredients.csv and the fuzzy /
    brand-prefix / token indexes, which build on first use (or all at once with warm=True)."""
    was = gc.isenabled()
    gc.disable()                      # millions of small objects: no collector passes while loading
    try:
        r = Resolver()
        r._build(table_dir)
        if warm:
            r.warm()
    finally:
        if was:
            gc.enable()
    gc.freeze()                       # long-lived tables stay out of later collections
    return r
