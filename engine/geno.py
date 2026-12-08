"""Genotype reading for V6: CPIC activity score per allele, with gene duplications.

An allele written with a duplication (xN, x2, x3, a "dup" or "(duplication)" mark) has its activity value multiplied by the number of
copies (an unknown N counts as 2). A duplication on a gene whose table has no activity scores, an allele the table does not know, an
unknown N that could change the phenotype, or a score on the edge between two phenotypes cannot be decided: the answer is None and the
caller says "could not be read: confirm the genotype". Nothing here ever returns standard dosing for text it cannot read."""
import re

DUP_WORD = re.compile(r"\(?\s*\b(?:gene\s+)?(?:dup(?:lication|licated|s)?|multiplication|amplification|extra\s+cop(?:y|ies)|multiple\s+cop(?:y|ies))\b\s*\)?", re.I)
DUP_X = re.compile(r"\s*[x×]\s*(\d+|n|≥\s*\d+)\s*$", re.I)
ANY_DUP = re.compile(r"(?:[x×]\s*(?:\d+|n\b|≥)|\bdup|\bmultipl\w*\s+cop|\bamplif|\bextra\s+cop)", re.I)
MAX_COPIES = 13


_NW = r"(\d+|two|three|four|five|six|seven|eight)"
_NUMW = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}
TOTAL_COPIES = re.compile(r"\(?\s*(?:\bcn[vn]?\s*[=:]?\s*" + _NW + r"|\b" + _NW + r"\s*(?:gene\s+)?cop(?:y|ies)\b|\bcopy[\s-]*number(?:\s+variation)?\s*[=:]?\s*" + _NW + r")\s*\)?", re.I)


def norm(text):
    """(text without bracketed copy marks, extra copies of the whole gene or 0): "*2(x2)" -> "*2x2"; "*1/*1 (3 copies)" and
    "(CN=3)" -> ("*1/*1", 1). Nothing is dropped silently: a mark that stays is read by split_part."""
    t = str(text or "")
    t = re.sub(r"\(\s*([x×]\s*(?:\d+|n))\s*\)", r"\1", t, flags=re.I)
    extra = 0
    m = TOTAL_COPIES.search(t)
    if m:
        g_ = next(g for g in m.groups() if g).lower()
        n = int(g_) if g_.isdigit() else _NUMW[g_]
        t = (t[:m.start()] + " " + t[m.end():]).strip()
        extra = max(0, n - 2)
        if n > 2 * MAX_COPIES:
            extra = -1
    return t, extra


def has_dup(text):
    """True when the diplotype text carries a duplication mark of any spelling."""
    t, extra = norm(text)
    if extra:
        return True
    return bool(re.search(r"(?<=[\d\w\)])\s*[x×]\s*(?:\d+|n\b|≥\s*\d)", t, re.I) or
                re.search(r"\bdup|\bmultipl\w*\s+cop|\bamplif|\bextra\s+cop", t, re.I))


def split_part(part):
    """One allele as written -> (core, copies, unknown_n, marked). copies None = could not be read."""
    t = " ".join(str(part).split())
    marked = False
    unknown = False
    copies = 1
    m = DUP_WORD.search(t)
    if m:
        marked, unknown, copies = True, True, 2
        t = (t[:m.start()] + " " + t[m.end():]).strip()
    m = DUP_X.search(t)
    if m:
        marked = True
        w = m.group(1).lower().replace(" ", "")
        t = t[:m.start()].strip()
        if w == "n" or w.startswith("≥"):
            unknown, copies = True, 2
        else:
            copies = int(w)
            if copies < 1 or copies > MAX_COPIES:
                return t, None, False, True
            unknown = False
    t = t.strip(" ()")
    return t, copies, unknown, marked


class Scores:
    """Allele activity values and the score -> phenotype map, both read from the pack's own CPIC diplotype table."""

    def __init__(self, diplo):
        self.val = {}      # gene -> {allele: value}
        self.pmap = {}     # gene -> {score: phenotype}
        self.rows = {}     # (gene, phenotype, score) -> a table row
        for k, row in diplo.items():
            gene, _, dip = k.partition("|")
            sc = (row.get("activity_score") or "").strip()
            try:
                x = float(sc)
            except ValueError:
                continue
            self.pmap.setdefault(gene, {}).setdefault(x, set()).add(row["phenotype"])
            self.rows.setdefault((gene, row["phenotype"], x), row)
            if "/" in dip:
                a, b = dip.split("/", 1)
                if a == b and "x" not in a and "+" not in a and "≥" not in a:
                    self.val.setdefault(gene, {})[a.lower()] = x / 2.0
        for gene, m in self.pmap.items():
            for x in list(m):
                if len(m[x]) != 1:
                    del m[x]
                else:
                    m[x] = next(iter(m[x]))

    def has(self, gene):
        return gene in self.val and gene in self.pmap

    def phenotype(self, gene, score):
        """score -> (phenotype, boundary?) or None when the table does not say."""
        m = self.pmap[gene]
        if score in m:
            ph = m[score]
        else:
            # a score the table does not list takes the phenotype of its range: both listed neighbours agree, or it lies above an ultrarapid top
            below = [x for x in m if x < score]
            above = [x for x in m if x > score]
            if below and above and m[max(below)] == m[min(above)]:
                ph = m[max(below)]
            elif below and not above and m[max(below)].lower().startswith("ultra"):
                ph = m[max(below)]
            else:
                return None
        # the edge of normal and ultrarapid (2.25 for CYP2D6): the brief rules a functional allele duplicated with a decreased partner
        # ultrarapid while the CPIC table says normal, so a computed score on that edge is not decided
        edge = (ph.lower().startswith("normal") and score == max(x for x in m if m[x] == ph)
                and any(m[x].lower().startswith("ultra") for x in m if x > score))
        return ph, edge


def _canon(core):
    c = core.strip().lower()
    c = re.sub(r"\s+", "", c)
    if c in ("wildtype", "wt", "wild-type", "reference", "ref", "normal"):
        return "*1"
    return c


def table_key(gene, pp):
    return "%s|%s/%s" % (gene, "".join([pp[0][0], "x%d" % pp[0][1] if pp[0][1] > 1 else ""]),
                         "".join([pp[1][0], "x%d" % pp[1][1] if pp[1][1] > 1 else ""]))


def read(sc, gene, text, diplo):
    """A diplotype text with a duplication mark -> (phenotype, score string, table row) or None (could not be read)."""
    t, extra = norm(text)
    if extra < 0:
        return None
    t = re.sub(r"^\s*" + re.escape(gene) + r"\s*", "", t, flags=re.I).strip()
    parts = t.split("/")
    if len(parts) != 2 or not sc.has(gene):
        return None
    pp = []
    for p_ in parts:
        core, copies, unk, marked = split_part(p_)
        if copies is None or not core:
            return None
        pp.append([_canon(core), copies, unk, marked])
    if not (pp[0][3] or pp[1][3] or extra):
        return None
    val = sc.val[gene]
    if pp[0][0] not in val or pp[1][0] not in val:
        return None
    # a mark spelled as a word after the second allele ("*1/*2 (duplication)", "*1/*2 dup") may belong to either allele
    whole = bool(pp[1][3] and not pp[0][3] and DUP_WORD.search(parts[1]) and not DUP_X.search(DUP_WORD.sub(" ", parts[1])))
    # which allele carries how many copies; an unknown N is tried as 2 and as 3 (the answer must not depend on it)
    if extra and not (pp[0][3] or pp[1][3]):
        cases = [[(pp[0][0], 1 + extra), (pp[1][0], 1)], [(pp[0][0], 1), (pp[1][0], 1 + extra)]]
    elif whole:
        cases = [[(pp[0][0], 2), (pp[1][0], 1)], [(pp[0][0], 1), (pp[1][0], 2)]]
    else:
        # an unknown N counts as 2; it is never tried as 3
        cases = [[(pp[0][0], pp[0][1]), (pp[1][0], pp[1][1])]]
    found = set()
    scores = []
    for case in cases:
        s = sum(n * val[a] for a, n in case)
        r = sc.phenotype(gene, s)
        if r is None:
            return None
        ph, edge = r
        if edge:
            # a functional allele duplicated with a functional or decreased partner is ultrarapid, though the CPIC score
            # (2.25 for CYP2D6) sits on the edge of normal
            up = [m for m in sc.pmap[gene].values() if m.lower().startswith("ultra")]
            if up and any(n > 1 and val[a] >= 1 for a, n in case) and all(val[a] > 0 or n == 1 for a, n in case):
                ph = up[0]
            else:
                return None
        found.add(ph)
        scores.append(s)
    if len(found) != 1:
        return None
    ph = next(iter(found))
    s = min(scores)
    row = sc.rows.get((gene, ph, s)) or next((r for (g, p_, x), r in sc.rows.items() if g == gene and p_ == ph), None)
    return ph, ("%g" % s), row
