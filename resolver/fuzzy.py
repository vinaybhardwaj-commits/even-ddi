"""Bounded edit distance + a lossless partition index (PassJoin style) for fuzzy lookup.

For distance d a key is cut into d+1 fixed segments; any string within d edits contains one
segment unchanged at a position shifted by at most d, so probing those (length, segment, text)
slots finds every candidate; each candidate is then verified with a banded Levenshtein.
Indexes are built lazily per d (d=1 for queries of 6..9 chars, d=2 for >= 10).
"""
from .normalise import STRIP_TOKENS

MAX_CANDIDATES = 1500
_MIN_LEN = {1: 5, 2: 8}
_SEGS = {}


def stem(key):
    """Key without trailing form / release / frequency words ("augmentin 625 duo tablet" -> "augmentin 625 duo")."""
    s = key
    while True:
        head, _, tail = s.rpartition(" ")
        if head and tail in STRIP_TOKENS:
            s = head
        else:
            return s


def bounded_lev(a, b, k):
    """Levenshtein distance if <= k else None (banded DP, early exit)."""
    la, lb = len(a), len(b)
    if abs(la - lb) > k:
        return None
    if a == b:
        return 0
    inf = k + 1
    prev = [j if j <= k else inf for j in range(lb + 1)]
    for i in range(1, la + 1):
        cur = [inf] * (lb + 1)
        best = inf
        if i <= k:
            cur[0] = i
            best = i
        ca = a[i - 1]
        for j in range(max(1, i - k), min(lb, i + k) + 1):
            v = prev[j - 1] + (ca != b[j - 1])
            t = prev[j] + 1
            if t < v:
                v = t
            t = cur[j - 1] + 1
            if t < v:
                v = t
            if v > inf:
                v = inf
            cur[j] = v
            if v < best:
                best = v
        if best > k:
            return None
        prev = cur
    d = prev[lb]
    return d if d <= k else None


def _segs(length, d):
    key = (length, d)
    s = _SEGS.get(key)
    if s is None:
        n = d + 1
        base, extra = divmod(length, n)
        s, pos = [], 0
        for i in range(n):
            ln = base + (1 if i >= n - extra else 0)
            s.append((pos, ln))
            pos += ln
        _SEGS[key] = s
    return s


class FuzzyIndex:
    def __init__(self, keys):
        self.keys = list(set(keys))   # order is irrelevant: candidates are sorted at query time
        self._idx = {}
        self._all = None

    def _build(self, d):
        idx, lo = {}, _MIN_LEN[d]
        get = idx.get
        for k in self.keys:
            n = len(k)
            if n < lo:
                continue
            for i, (s, ln) in enumerate(_segs(n, d)):
                slot = (n, i, k[s:s + ln])
                lst = get(slot)
                if lst is None:
                    idx[slot] = [k]
                else:
                    lst.append(k)
        self._idx[d] = idx
        return idx

    def build_all(self):
        for d in (1, 2):
            if d not in self._idx:
                self._build(d)

    def candidates(self, q, d):
        idx = self._idx.get(d) or self._build(d)
        lq, out = len(q), set()
        for n in range(max(_MIN_LEN[d], lq - d), lq + d + 1):
            for i, (s, ln) in enumerate(_segs(n, d)):
                for p in range(max(0, s - d), min(lq - ln, s + d) + 1):
                    lst = idx.get((n, i, q[p:p + ln]))
                    if lst:
                        out.update(lst)
        return out

    def nearest(self, q, accept=None, swaps=False):
        """-> (distance, sorted [keys at that distance]) or (None, []).  Max distance by length.
        swaps=True: a swap of two neighbouring characters counts as one edit."""
        n = len(q)
        if n < 6:
            return None, []
        d = 2 if n >= 10 else 1
        best, found = d + 1, []
        qt = q.count(" ")
        cands = self.candidates(q, d)
        if len(cands) > MAX_CANDIDATES:      # query made of very common fragments: no safe single answer
            return None, []
        swapped = set()
        if swaps:
            if self._all is None:
                self._all = frozenset(self.keys)
            for i in range(n - 1):
                s = q[:i] + q[i + 1] + q[i] + q[i + 2:]
                if s == q:
                    continue
                swapped.add(s)
                if s in self._all:
                    cands.add(s)
                if d == 2:
                    cands.update(self.candidates(s, 1))
        for c in sorted(cands):
            if c.count(" ") != qt:      # never add or drop a word
                continue
            if accept is not None and not accept(c):
                continue
            dist = bounded_lev(q, c, min(d, best))
            for s in swapped:                  # one swap, then the remaining edits
                more = bounded_lev(s, c, min(d, best) - 1) if min(d, best) >= 1 else None
                if more is not None and (dist is None or more + 1 < dist):
                    dist = more + 1
            if dist is None:
                continue
            if dist < best:
                best, found = dist, [c]
            elif dist == best:
                found.append(c)
        return (best, found) if found else (None, [])
