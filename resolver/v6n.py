"""Name rescue (build6n): a second look at a line the tiers could not read.

It runs only on a line that came back unresolved, so it never changes a line that already resolved.  Every
reading it makes is built from the resolver's own vocabulary (the line is read again with some words taken off, or
in parts); no medicine is added and a guess between products with different ingredients is never made.

  release / product words  "diclofenac delayed release 75 mg", "lamotrigine DT", "tapentadol extended release"
  salt, ester, hydrate     "pravastatin calcium", "escitalopram hydrobromide", "erythromycin estolate"
  brand beside generic     "Prozac fluoxetine 20 mg" (the brand holds exactly that generic)
  brand plus a bare number "Zocor 20" (read with a unit; only when the strength belongs to one product)
  fixed-dose combinations  every component that reads is read; one that does not is listed as not checked
"""
import contextlib
import re
import threading

from . import normalise as N

ENABLED = True
_state = threading.local()


@contextlib.contextmanager
def active(on=True):
    """the rescue runs only inside this block, which the API opens for a request with options.v6 true. Outside it
    (V6 absent or false) every line reads exactly as in v5.0.1."""
    before = getattr(_state, "on", False)
    _state.on = bool(on)
    try:
        yield
    finally:
        _state.on = before


def is_active():
    return bool(getattr(_state, "on", False))
RESCUE_REASONS = ("no_match", "ambiguous", "ambiguous_product", "name_only_no_pairs")
GENERIC_MATCH = frozenset(("exact_alias", "combination", "token_longest", "confirmed_fix", "interaction_link",
                           "formulary_code"))
UNMAPPED = "combination_component_unresolved"
_NOT_CHECKABLE = "not_checkable_component"

_RELEASE_PHRASE = re.compile(
    r"(?<![a-z0-9])(?:delayed|controlled|extended|modified|prolonged|sustained|slow|timed|immediate)[\s-]+release(?![a-z0-9])"
    r"|(?<![a-z0-9])(?:gastro[\s-]?resistant|enteric[\s-]+coated|film[\s-]+coated)(?![a-z0-9])")
_PRODUCT_WORD = re.compile(r"(?<![a-z0-9])(?:sr|er|xl|xr|cr|mr|od|dt|md|pr|dr|odt|retard|depot|forte|plus)(?![a-z0-9])")
_NUMW = r"(?:a|an|one|two|three|four|five|six|seven|eight|nine|ten|\d+(?:\.\d+)?)"
_TAIL = re.compile(r"(?<![a-z0-9])(?:(?:for|x|times?|since|till|until)\s*(?:the\s+)?" + _NUMW + r"\s*(?:day|week|wk|month|mth|year|yr)s?"
                   r"|for\s+(?:the\s+)?(?:next|rest|now|long\s*term)(?:\s+(?:few|of)\s+(?:days|weeks|months|the\s+week|the\s+month))?"
                   r"|to\s+continue|continue(?:d)?|continuing|ongoing|long[\s-]?term)(?![a-z0-9])")
_SIG = frozenset("bd bid tds tid qid od qd daily nocte mane hs qhs sos prn stat once twice weekly".split())
_NOTE_WORDS = frozenset(("plus",))      # a word that may stand for a second ingredient: the line says so
_SALT = frozenset(N.light(w) for w in """sodium potassium calcium magnesium hydrochloride dihydrochloride hcl hydrobromide
    mesylate mesilate sulfate sulphate phosphate maleate tartrate bitartrate citrate acetate succinate besylate besilate
    tosylate oxalate fumarate nitrate lactate gluconate diethylamine hydroxide carbonate bicarbonate chloride bromide
    iodide disodium dipotassium monosodium propionate dipropionate furoate valerate butyrate benzoate stearate palmitate
    estolate ethylsuccinate pamoate embonate malate ascorbate salicylate aspartate orotate pidolate meglumine
    tromethamine olamine ethanolamine lysine arginine hydrate hydrated hemihydrate sesquihydrate monohydrate dihydrate
    trihydrate tetrahydrate pentahydrate heptahydrate anhydrous etabonate fosamil marboxil lauroxil etexilate mofetil
    axetil proxetil medoxomil cilexetil pivoxil disoproxil alafenamide fumarate dimesylate""".split())
# what is left of a line may not be one of these alone: a salt of an ion is that ion's own product, not the ion
_ION_ONLY = frozenset(("calcium", "magnesium", "sodium", "potassium", "zinc", "iron", "lithium", "aluminum",
                       "aluminium", "copper", "silver", "ammonium", "water", "hydrogen", "oxygen", "carbon", "chloride"))
_FORM_WORDS = frozenset(N.FORM_TOKENS) | frozenset(("tablet", "capsule", "oral", "ip", "bp", "usp"))
_BARE = re.compile(r"(?<![\w.,/+%-])(\d+(?:\.\d+)?)(?![\w.,%])(?!\s*(?:/|\+|-)\s*\d)")
_UNIT_AFTER = re.compile(r"\s*(?:mg|mcg|g|gm|gms|ml|iu|%|u|units?|kg|l|meq|mmol)(?![a-z])")
_UNITS = ("mg", "mcg", "g", "iu")
_LOCAL = frozenset("""cream ointment lotion gel shampoo paste paint spray liniment drop drops eye ear nasal vaginal
    topical wash soap bar lozenge lozenges mouthwash gargle toothpaste inhaler""".split())


def _names_index(R):
    """ damage rule, built once per table: the written names of the table (light), every one-deletion / neighbour-swap of
    them, every proper word-prefix of a multi-word name, and the word-prefixes of names that carry a number."""
    ix = getattr(R, "_v6n_index", None)
    if ix is not None:
        return ix
    names, damaged, prefix, numprefix = set(), set(), set(), set()
    for n in set(R.names.values()):
        n = N.light(n)
        if not n:
            continue
        names.add(n)
        damaged.update(" ".join((n[:i] + n[i + 1:]).split()) for i in range(len(n)))
        damaged.update(" ".join((n[:i] + n[i + 1] + n[i] + n[i + 2:]).split()) for i in range(len(n) - 1))
        w = n.split()
        for k in range(1, len(w)):
            prefix.add(" ".join(w[:k]))
            if any(c.isdigit() for c in " ".join(w[k:])):
                numprefix.add(" ".join(w[:k]))
    ix = R._v6n_index = (names, damaged, prefix, numprefix)
    return ix


def _near_a_name(R, words, numeric=False):
    """True when the written name words ARE a table molecule name, one slip from one, or the start of a longer one (a typo of a
    molecule's own name is never rescued into another molecule: the damage gate).  numeric: only a start of a name that
    carries a number counts."""
    names, damaged, prefix, numprefix = _names_index(R)
    ws = [w.strip(".") for w in words if w.strip(".")]
    starts = [0]
    while starts[-1] < len(ws) and ws[starts[-1]].lower() in _FORM_WORDS | {"tab", "cap", "inj", "syp", "susp", "tabs", "caps"}:
        starts.append(starts[-1] + 1)           # a leading form word ("Tab.", "Cap") does not hide the name
    for i in starts:
        t = N.light(" ".join(ws[i:]))
        if t in numprefix or (not numeric and (t in names or t in damaged)):
            return True
    return False

def _is_generic(r):
    return r.get("status") == "resolved" and bool(r.get("ingredients")) \
        and all(i.get("match") in GENERIC_MATCH for i in r["ingredients"]) and not r.get("spelling_assumed")


def _mols(r):
    return tuple(sorted(i["mol_id"] for i in r.get("ingredients", ())))


def _done(R, text, r, **extra):
    out = dict(r, input=text)
    out.pop("candidates", None)
    out.update({k: v for k, v in extra.items() if v})
    return out


def _name_tokens(folded):
    """(name tokens, tail text): the leading words before the first number or form word, and the rest of the line."""
    toks = folded.split()
    while toks and toks[0] in _FORM_WORDS:
        toks = toks[1:]
    i = 0
    while i < len(toks) and not any(c.isdigit() for c in toks[i]) and toks[i] not in _FORM_WORDS \
            and toks[i] not in N.RELEASE_MODIFIERS:
        i += 1
    return toks[:i], " ".join(toks[i:])


def _drop_release(folded):
    """-> (text without release / product words, [words dropped]) or (None, [])."""
    got = [m.group(0) for m in _RELEASE_PHRASE.finditer(folded)]
    t = _RELEASE_PHRASE.sub(" ", folded)
    got += [m.group(0) for m in _PRODUCT_WORD.finditer(t)]
    t = _PRODUCT_WORD.sub(" ", t)
    if not got:
        return None, []
    return " ".join(t.split()), got


def _drop_tail(folded):
    """-> (text without a duration / "to continue" tail, [words dropped]) or (None, []). Used only after the lookup failed."""
    got = [m.group(0) for m in _TAIL.finditer(folded)]
    if not got:
        return None, []
    return " ".join(_TAIL.sub(" ", folded).split()), got


def _drop_salt(folded, R=None):
    """-> (text without the salt / ester / hydrate words that end or begin the name, [words dropped]) or (None, [])."""
    name, tail = _name_tokens(folded)
    lo, hi = 0, len(name)
    while hi > lo and N.light(name[hi - 1]) in _SALT:
        hi -= 1
    while lo < hi and N.light(name[lo]) in _SALT:
        lo += 1
    keep, gone = name[lo:hi], name[:lo] + name[hi:]
    if not gone or not keep or len(keep) == 1 and keep[0] in _ION_ONLY:
        return None, []
    if R is not None and _near_a_name(R, name):
        return None, []
    return " ".join(keep + ([tail] if tail else [])), gone


def _clean(R, folded):
    """True when every component of the line is written as a generic name of the table (release and salt words,
    strengths and form words aside): the line names no brand, flavour, cosmetic or descriptive word."""
    gens = R._generics()
    names = []
    for p in R._split_parts(N.strip_text(folded)):
        toks = [t for t in _name_tokens(p.strip())[0] if t not in N.RELEASE_MODIFIERS]
        while len(toks) > 1 and toks[-1] in _SIG:
            toks = toks[:-1]                # C1: a dose-timing word after the name ("apixaban 2.5 mg bd") is not a name word
        whole = " ".join(toks)
        if whole in gens:
            names.append(whole)
            continue
        toks = [t for t in toks if N.light(t) not in _SALT]
        if toks:
            names.append(" ".join(toks))
    return bool(names) and all(n in gens for n in names)


def _generic_read(R, text, form, route):
    folded = N.fold(text)
    if not _clean(R, folded):
        return None
    r = R._resolve_line0(text, form=form, route=route)
    return r if _is_generic(r) else None


def rescue(R, text, r, form=None, route=None):
    """r (an unresolved read of text) -> a better read, or r itself."""
    if not ENABLED or not is_active() or r.get("status") != "unresolved" or r.get("unresolved_reason") not in RESCUE_REASONS \
            or not isinstance(text, str):
        return r
    if getattr(R, "_v6n_busy", False):
        return r
    R._v6n_busy = True
    try:
        return _rescue(R, text, r, form, route)
    finally:
        R._v6n_busy = False


def _rescue(R, text, r, form, route):
    folded = N.fold(text)
    held = r.get("unresolved_reason") in ("ambiguous", "ambiguous_product") and not r.get("near_generic")
    if held:
        # a could-not-check between names the table holds (brands, abbreviations) is settled only by a generic written
        # beside the brand, or by a strength that belongs to one product
        got = _brand_beside(R, folded, form, route)
        if got is not None:
            return _done(R, text, got[0], ignored_words=[got[1]])
        return _bare_number(R, text, folded, form, route) or r
    # 1. release and product words, then a salt, ester or hydrate word beside the generic, then both
    rel, said = _drop_release(folded)
    tries = []
    if rel:
        tries.append((rel, said))
    # C1: a duration / "to continue" tail is dropped (with the release words too), after the plain lookup failed
    tl, tgone = _drop_tail(folded)
    if tl:
        tries.append((tl, tgone))
        tl2, rgone = _drop_release(tl)
        if tl2:
            tries.append((tl2, tgone + rgone))
    for base, was in ((folded, []), (rel, said), (tl, tgone)):
        if base:
            s, gone = _drop_salt(base, R)
            if s:
                tries.append((s, was + gone))
    for t, words in tries:
        g = _generic_read(R, t, form, route)
        if g is not None:
            extra = {"ignored_words": [w for w in (x.strip() for x in words) if w]}
            if any(w in _NOTE_WORDS for w in extra["ignored_words"]):
                parts = list(g.get("unchecked_parts", ()))
                parts.append({"text": "plus", "reason": _NOT_CHECKABLE})
                extra["unchecked_parts"] = parts
            return _done(R, text, g, **extra)
    # 2. a brand and its generic written together
    got = _brand_beside(R, folded, form, route)
    if got is not None:
        return _done(R, text, got[0], ignored_words=[got[1]])
    # 3. a brand and a bare number
    got = _bare_number(R, text, folded, form, route)
    if got is not None:
        return got
    # 4. the components of a combination
    return _components(R, text, folded, r, form, route) or r


def _brand_beside(R, folded, form, route):
    """-> (read, brand words) when the line is a brand next to a generic: the brand is a name the table holds that
    stands for exactly that generic (or is ambiguous among products one of which is exactly that generic).  A word
    the table does not hold is never taken for a brand."""
    name, tail = _name_tokens(folded)
    if len(name) < 2 or len(name) > 6:
        return None
    pairs = [(name[:i], name[i:]) for i in range(1, len(name))] + [(name[i:], name[:i]) for i in range(1, len(name))]
    for brand, gen in sorted(pairs, key=lambda p: -len(p[1])):
        if len(gen) == 1 and (N.light(gen[0]) in _SALT or gen[0] in _ION_ONLY):
            continue
        if any(len(t) < 4 or not t.isalpha() for t in brand):
            continue
        g = _generic_read(R, " ".join(gen + ([tail] if tail else [])), form, route)
        if g is None:
            continue
        want = _mols(g)
        b = R._resolve_line0(" ".join(brand), form=form, route=route)
        if b.get("status") == "resolved":
            same = _mols(b) == want
        else:
            same = any(tuple(sorted(c["mol_ids"])) == want for c in b.get("candidate_sets", ())) \
                and b.get("unresolved_reason") in ("ambiguous", "ambiguous_product")
        if same:
            return g, " ".join(brand)
    return None


def _bare_number(R, text, folded, form, route):
    nums = list(_BARE.finditer(folded))
    nums = [m for m in nums if not _UNIT_AFTER.match(folded, m.end())]
    if len(nums) != 1 or any(c in folded for c in "+/"):
        return None
    if _near_a_name(R, _name_tokens(folded)[0], numeric=True):
        return None                         # the start of a molecule name that carries a number (ceramide 6, polyvinyl alcohol 40000 mw)
    m = nums[0]
    if not any(len(t) >= 4 and t.isalpha() for t in _name_tokens(folded)[0]):
        return None                         # an abbreviation of three letters or fewer is never a brand
    seen = {}
    for u in _UNITS:
        t = folded[:m.end()] + " " + u + folded[m.end():]
        g = R._resolve_line0(t, form=form, route=route)
        if g.get("status") == "resolved" and g.get("ingredients") and not g.get("strength_not_matched") \
                and not g.get("spelling_assumed") and not g.get("unchecked_parts"):
            seen.setdefault(_mols(g), (g, u))
    if len(seen) != 1:
        return None
    g, u = next(iter(seen.values()))
    return _done(R, text, g, unit_assumed=u)


def _components(R, text, folded, r, form, route):
    """Every component of a combination line that reads, when each one that does not is one letter-slip from a
    generic name (the table's own suggestion): the unread one is listed as not checked."""
    if r.get("unresolved_reason") != "no_match":
        return None
    parts = [p for p in R._split_parts(N.strip_text(folded)) if N.light(p)]
    name, tail = _name_tokens(folded)
    if len(parts) < 2:
        # "pregabalin nt 75/10": one generic, one short unread word, then more numbers than the generic has
        nums = len(re.findall(r"\d+(?:\.\d+)?", tail))
        if len(name) != 2 or nums < 2 or not (name[1].isalpha() and 2 <= len(name[1]) <= 3) \
                or not re.search(r"\d\s*(?:mg|mcg|g|iu)?\s*[/+]\s*\d", tail):
            return None
        g = _generic_read(R, name[0], form, route)
        if g is None or nums <= len(g["ingredients"]) or not all(m in R.systemic and R.has_pairs(m) for m in _mols(g)):
            return None
        return _done(R, text, g, unchecked_parts=list(g.get("unchecked_parts", ())) +
                     [{"text": name[1], "reason": UNMAPPED}])
    mols, unchecked, bad = [], [], 0
    for p in parts:
        n, t = _name_tokens(p.strip())
        if not n:
            continue
        g = R._resolve_line0(p, form=form, route=route)
        if g.get("status") == "resolved" and g.get("ingredients") and not g.get("spelling_assumed") \
                and (_is_generic(g) or len(parts) == len(R._split_parts(N.strip_text(folded)))) and _clean(R, p):
            mols.extend(i for i in g["ingredients"] if i["mol_id"] not in {x["mol_id"] for x in mols})
            unchecked.extend(g.get("unchecked_parts", ()))
        elif g.get("suggestions") and len(n) == 1 and len(n[0]) >= 6:
            unchecked.append({"text": n[0], "reason": UNMAPPED})
            bad += 1
        else:
            return None
    if not mols or not bad:
        return None
    out = dict(r, status="resolved", ingredients=sorted(mols, key=lambda i: i["mol_id"]), unresolved_reason=None,
               unchecked_parts=unchecked, input=text)
    for k in ("candidate_sets", "candidates", "suggestions", "part_suggestions", "near_generic"):
        out.pop(k, None)
    return out
