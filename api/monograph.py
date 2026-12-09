"""GET /v1/monograph and GET /v1/search: a MIMS-style lookup over the Data Requisite (DR) pack plus the checker's packs.

Deterministic lookups only (SQLite reads, dict lookups, the existing resolver). Nothing here calls a model, and nothing here
changes /v1/check: the interaction section is information only.

Built once at start-up (Monograph.__init__), in memory, never written into the DR pack:
  * the search index (names, words, popularity),
  * the substitute index (ingredient set + strengths -> products),
  * the DR interaction summary per single-ingredient molecule,
  * the representative DR product per molecule (text sections).
"""
import bisect
import hashlib
import heapq
import json
import re
import sys
import time
from collections import Counter, defaultdict
from difflib import get_close_matches

SRC_DR = "Data Requisite"          # + period, see Monograph._dr
SRC_TABLE = "Even DDI table"       # + table id suffix
MAX_CHOOSE = 10
MAX_SUBS = 25
MAX_LIMIT = 50
MIN_Q = 2
CHECKER_RANK = {"contraindicated": 4, "major": 3, "moderate": 2, "minor": 1}
DR_RANK = {"life-threatening": 4, "severe": 3, "moderate": 2, "mild": 1}
DR_TO_CHECKER = {"life-threatening": "contraindicated", "severe": "major", "moderate": "moderate", "mild": "minor"}
SAFETY_DOMAINS = ("alcohol", "pregnancy", "lactation", "driving", "kidney", "liver")
MONTHS = ("", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_NON = re.compile(r"[^a-z0-9]+")
_ID = re.compile(r"^(DRS?\d+)$", re.I)
_FORM_WORDS = {"tablet", "tablets", "tab", "capsule", "capsules", "cap", "syrup", "suspension", "injection", "cream", "gel",
               "ointment", "drops", "powder", "solution", "lotion", "spray", "inhaler", "sachet", "granules", "liquid"}
_STRENGTH = re.compile(r"\d+(?:\.\d+)?\s*(?:mg|mcg|ug|g|gm|ml|iu|%|units?)?", re.I)


def norm(s):
    return _NON.sub(" ", (s or "").lower()).strip()


def _num(x):
    return None if x is None else (int(x) if float(x) == int(x) else x)


class Monograph:
    # V7 asm: the attributes the five DR-derived builders make; stored at pack-build time in ddi-drindex-<hash8>.sqlite (tools/build_drindex.py)
    STATE = ("name_count", "pop_mol", "brand_ent", "e_name", "e_disp", "e_kind", "e_id", "e_score", "e_exact", "w_words", "w_ent",
             "n_names", "n_ent", "top_any", "top_name", "sub_sig", "prod_sig", "rep", "dr_int")

    def __init__(self, dr, resolver, engine, v4=None, v5=None, v6=None, say=None, state=None):
        """dr: ddipack.drdata.DrPack. resolver / engine: the checker's. v4 / v5 / v6: the raw data dicts of those packs (or None)."""
        t0 = time.perf_counter()
        self.dr, self.db = dr, dr.db
        self.resolver, self.engine = resolver, engine
        self.v4, self.v5, self.v6 = v4, v5, v6
        self.merged = {int(k): int(v) for k, v in (getattr(engine, "merged", None) or {}).items()}
        self.names = {int(k): v for k, v in engine.mol_names.items()}
        self.dr_label = self._dr_label()
        self.table_label = "%s %s" % (SRC_TABLE, engine.table_id)
        self.t = {}
        self._cache = {}
        if state is not None:   # pre-built at pack-build time (the index file was checked against its pin before it was read)
            for k in self.STATE:
                setattr(self, k, state[k])
            self.t["from_index"] = 0.0
        else:
            self._build_names()
            self._build_search()
            self._build_substitutes()
            self._build_text_reps()
            self._build_dr_interactions()
        self._build_checker()
        self.load_ms = round((time.perf_counter() - t0) * 1000.0)
        if say:
            say("monograph index built in %.1f s: %s" % (self.load_ms / 1000.0, ", ".join("%s %.1fs" % kv for kv in self.t.items())))

    def export_state(self):
        return {k: getattr(self, k) for k in self.STATE}

    @staticmethod
    def fingerprint_of(resolver, engine):
        class _P:
            pass
        o = _P()
        o.resolver = resolver
        o.names = {int(k): v for k, v in engine.mol_names.items()}
        o.merged = {int(k): int(v) for k, v in (getattr(engine, "merged", None) or {}).items()}
        return Monograph.fingerprint(o)

    def fingerprint(self):
        """What the pre-built state depends on besides the DR pack: the checker's molecule names, merges and brand table."""
        h = hashlib.sha256()
        h.update(repr(sorted(self.names.items())).encode())
        h.update(repr(sorted(self.merged.items())).encode())
        try:
            h.update(("\n".join(self.resolver._bkey) + "\n" + "\n".join(map(str, self.resolver._bpid))).encode())
        except Exception:
            h.update(b"nobrands")
        return h.hexdigest()

    # ------------------------------------------------------------------ labels
    def _dr_label(self):
        p = (self.dr.period or "")
        if len(p) == 6 and p.isdigit() and 1 <= int(p[4:]) <= 12:
            return "Data Requisite %s %s" % (MONTHS[int(p[4:])], p[:4])
        return "Data Requisite %s" % p if p else "Data Requisite"

    def _mol_name(self, m):
        return self.names.get(m) or self.names.get(self.merged.get(m, m)) or ""

    def _m(self, m):
        return self.merged.get(int(m), int(m))

    def info(self):
        return {"table_id": self.dr.table_id, "content_sha256": self.dr.content_sha256, "period": self.dr.period,
                "file_sha256": self.dr.meta.get("file_sha256")}

    def _timed(self, name, t0):
        self.t[name] = time.perf_counter() - t0

    # ------------------------------------------------------------------ build: names / search
    def _build_names(self):
        """name_norm -> product ids (drug and otc). Memory copy of the name columns, used by search and by the resolver bridge."""
        t0 = time.perf_counter()
        self.p_name, self.p_kind, self.p_id, self.p_pop = [], [], [], []
        self.by_name = defaultdict(list)       # name_norm -> [entry index]
        cnt = Counter()
        rows = []
        for pid, nn, name, mrp in self.db.execute("SELECT product_id, name_norm, name, mrp FROM products"):
            rows.append((0, pid, nn, name, mrp is not None))
            cnt[nn] += 1
        for pid, nn, name, price in self.db.execute("SELECT id, name_norm, name, price FROM otc_products"):
            rows.append((1, pid, nn, name, price is not None))
            cnt[nn] += 1
        self._rows_names = rows
        self.name_count = cnt
        self._timed("names", t0)

    def _build_search(self):
        t0 = time.perf_counter()
        # molecule -> number of DR products
        pop_mol = Counter()
        for (m,) in self.db.execute("SELECT molecule_id FROM product_ingredients WHERE molecule_id IS NOT NULL"):
            pop_mol[self._m(m)] += 1
        self.pop_mol = pop_mol
        ent_name, ent_disp, ent_kind, ent_id, ent_score = [], [], [], [], []
        seen_names = set()
        for kind, pid, nn, name, has_price in self._rows_names:
            ent_name.append(nn)
            ent_disp.append(name)
            ent_kind.append("otc" if kind else "drug")
            ent_id.append(pid)
            ent_score.append(self.name_count[nn] * 2 + (1 if has_price else 0))
            seen_names.add(nn)
        for m, nm in sorted(self.names.items()):
            if m in self.merged:
                continue
            nn = norm(nm)
            if not nn:
                continue
            ent_name.append(nn)
            ent_disp.append(nm)
            ent_kind.append("generic")
            ent_id.append("mol:%d" % m)
            ent_score.append(pop_mol.get(m, 0) * 2 + 1)
        # checker brands that the DR pack does not already carry under the same name
        self.brand_ent = {}
        try:
            r = self.resolver
            idx = r.brand_idx
            bk, bp = r._bkey, r._bpid
            for i in range(len(bk)):
                nn = norm(bk[i])
                if not nn or nn in seen_names:
                    continue
                seen_names.add(nn)
                ent_name.append(nn)
                ent_disp.append(bk[i])
                ent_kind.append("drug")
                ent_id.append("brand:%d" % i)
                ent_score.append(1)
                self.brand_ent[len(ent_name) - 1] = (bk[i], bp[i])
        except Exception:               # the checker's brand table is optional for the search
            pass
        self.e_name, self.e_disp, self.e_kind, self.e_id, self.e_score = ent_name, ent_disp, ent_kind, ent_id, ent_score
        self.e_exact = defaultdict(list)
        for i, nn in enumerate(ent_name):
            self.e_exact[nn].append(i)
        # word index: sorted (word, entry) pairs
        pairs = []
        for i, nn in enumerate(ent_name):
            for w in set(nn.split()):
                if len(w) >= 1:
                    pairs.append((w, i))
        pairs.sort()
        self.w_words = [p[0] for p in pairs]
        self.w_ent = [p[1] for p in pairs]
        del pairs
        # name-prefix index
        order = sorted(range(len(ent_name)), key=ent_name.__getitem__)
        self.n_names = [ent_name[i] for i in order]
        self.n_ent = order
        # top-K caches for short prefixes whose range is large
        self.top_any, self.top_name = {}, {}
        score = ent_score
        for L in (1, 2, 3, 4):
            self._cache_prefixes(L, score)
        self._rows_names = None
        self._timed("search", t0)

    BIG = 1500
    TOPK = 400

    def _cache_prefixes(self, L, score):
        words, wi = self.w_words, self.w_ent
        n = len(words)
        i = 0
        while i < n:
            p = words[i][:L]
            j = bisect.bisect_left(words, p + "\U0010ffff", i)
            if j - i > self.BIG and len(p) == L:
                seen = set(wi[i:j])
                self.top_any[p] = heapq.nlargest(self.TOPK, seen, key=lambda e: (score[e], -e))
            i = j
        names, ne = self.n_names, self.n_ent
        i = 0
        n = len(names)
        while i < n:
            p = names[i][:L]
            j = bisect.bisect_left(names, p + "\U0010ffff", i)
            if j - i > self.BIG and len(p) == L:
                self.top_name[p] = heapq.nlargest(self.TOPK, ne[i:j], key=lambda e: (score[e], -e))
            i = j

    # ------------------------------------------------------------------ build: substitutes
    def _build_substitutes(self):
        t0 = time.perf_counter()
        sig = defaultdict(list)
        cur, key = None, []
        rows = self.db.execute("SELECT product_id, raw, molecule_id, strength_value, strength_unit FROM product_ingredients "
                               "ORDER BY product_id, position")
        mrp = dict(self.db.execute("SELECT product_id, mrp FROM products"))
        def flush(pid, k):
            if pid is not None:
                sig[tuple(sorted(k, key=str))].append(pid)
        for pid, raw, m, v, u in rows:
            if pid != cur:
                flush(cur, key)
                cur, key = pid, []
            key.append((self._m(m) if m is not None else norm(raw), v, (u or "").lower()))
        flush(cur, key)
        self.sub_sig = {}
        self.prod_sig = {}
        for k, pids in sig.items():
            if len(pids) < 2:
                continue
            pids.sort(key=lambda p: (mrp.get(p) is None, mrp.get(p) or 0, p))
            self.sub_sig[k] = pids
            for p in pids:
                self.prod_sig[p] = k
        self._timed("substitutes", t0)

    # ------------------------------------------------------------------ build: representative text product per molecule
    def _build_text_reps(self):
        t0 = time.perf_counter()
        use = defaultdict(Counter)
        first = {}
        for pid, m, pu in self.db.execute(
                "SELECT p.product_id, pi.molecule_id, p.primary_use FROM products p JOIN product_ingredients pi "
                "ON pi.product_id = p.product_id WHERE p.n_ingredients = 1 AND pi.molecule_id IS NOT NULL "
                "ORDER BY p.product_id"):
            m = self._m(m)
            use[m][pu] += 1
            first.setdefault((m, pu), pid)
        self.rep = {}
        for m, c in use.items():
            pu, n = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0]
            self.rep[m] = (first[(m, pu)], n, sum(c.values()))
        self._timed("text_reps", t0)

    # ------------------------------------------------------------------ build: DR interactions per single-ingredient molecule
    def _build_dr_interactions(self):
        t0 = time.perf_counter()
        best = {}
        cnt = Counter()
        q = ("SELECT pi.molecule_id, i.partner_molecule_id, i.partner_raw, i.severity, i.route, i.advice, i.product_id, i.entry_format "
             "FROM products p JOIN product_ingredients pi ON pi.product_id = p.product_id "
             "JOIN product_interactions i ON i.product_id = p.product_id "
             "WHERE p.n_ingredients = 1 AND pi.molecule_id IS NOT NULL AND i.severity != '' "
             "ORDER BY i.product_id, i.entry_ix")
        for m, pm, praw, sev, route, advice, pid, fmt in self.db.execute(q):
            m = self._m(m)
            pk = self._m(pm) if pm is not None else "raw:" + norm(praw)
            k = (m, pk)
            cnt[k] += 1
            rk = DR_RANK.get(sev.lower(), 0)
            cur = best.get(k)
            if cur is None or rk > cur[0]:
                best[k] = (rk, sev, route, advice, pid, praw)
        self.dr_int = defaultdict(dict)
        for (m, pk), (rk, sev, route, advice, pid, praw) in best.items():
            self.dr_int[m][pk] = {"severity": sev, "route": route, "advice": advice, "product_id": pid,
                                  "partner_raw": praw, "n_products": cnt[(m, pk)]}
        self._timed("dr_interactions", t0)

    # ------------------------------------------------------------------ build: the checker's pair index
    def _build_checker(self):
        t0 = time.perf_counter()
        part = defaultdict(list)
        for (a, b), r in self.engine._pairs.items():
            part[a].append(b)
            part[b].append(a)
        self.partners = part
        # V4 allergy classes per molecule
        self.allergy = defaultdict(list)
        if self.v4:
            for cls, mem in sorted((self.v4["allergy"].get("members") or {}).items()):
                for m in mem:
                    self.allergy[self._m(m)].append(cls)
        # V6 beers members by molecule name
        self.beers = defaultdict(list)
        if self.v6:
            for r in self.v6["beers"]:
                for x in r.get("members") or []:
                    self.beers[(x.get("mol") or "").lower()].append(r)
            self.pgx_by_drug = defaultdict(list)
            for key in sorted(self.v6["pgx_rules"]):
                gene, _, drug = key.partition("|")
                self.pgx_by_drug[drug.lower()].append(key)
        # V5 lookups
        self.v5_sub = []
        self.v5_rem = {}
        if self.v5:
            self.v5_sub = [(name, [re.compile(p, re.I) for p in pats]) for name, pats in sorted(self.v5["substances"].items())]
            self.v5_rem = self.v5["remedies"]
        self._timed("checker", t0)

    # ================================================================== search
    def _span(self, tok):
        w = self.w_words
        return bisect.bisect_left(w, tok), bisect.bisect_left(w, tok + "\U0010ffff")

    def search_ids(self, q, limit):
        """-> list of entry indexes, ranked: exact, name prefix, word prefix; then popularity (products sharing the name, MRP present)."""
        nq = norm(q)
        toks = nq.split()
        if not toks:
            return []
        score = self.e_score
        out, seen = [], set()

        def add(e):
            if e not in seen:
                seen.add(e)
                out.append(e)
            return len(out) >= limit

        for e in sorted(self.e_exact.get(nq, ()), key=lambda e: (-score[e], e)):
            if add(e):
                return out
        # name prefix tier
        names, ne = self.n_names, self.n_ent
        lo = bisect.bisect_left(names, nq)
        hi = bisect.bisect_left(names, nq + "\U0010ffff")
        if hi - lo > self.BIG and nq in self.top_name:
            cand = self.top_name[nq]
        elif hi - lo > self.BIG:
            cand = heapq.nlargest(max(limit, 60), ne[lo:hi], key=lambda e: (score[e], -e))
        else:
            cand = sorted(ne[lo:hi], key=lambda e: (-score[e], e))
        for e in cand:
            if add(e):
                return out
        # word prefix tier: every token must prefix-match a word of the name
        spans = sorted(((self._span(t), t) for t in toks), key=lambda s: s[0][1] - s[0][0])
        (a, b), t0 = spans[0]
        if b - a > self.BIG and t0 in self.top_any:
            cand = self.top_any[t0]
        elif b - a > self.BIG:
            cand = heapq.nlargest(max(limit, 60) * 4, set(self.w_ent[a:b]), key=lambda e: (score[e], -e))
        else:
            cand = sorted(set(self.w_ent[a:b]), key=lambda e: (-score[e], e))
        rest = toks
        for e in cand:
            if e in seen:
                continue
            ws = self.e_name[e].split()
            if all(any(w.startswith(t) for w in ws) for t in rest):
                if add(e):
                    return out
        return out

    def _entry_rows(self, ents):
        """entry indexes -> result dicts (id, name, kind, composition, form)."""
        drug = [self.e_id[e] for e in ents if self.e_kind[e] == "drug" and not self.e_id[e].startswith("brand:")]
        otc = [self.e_id[e] for e in ents if self.e_kind[e] == "otc"]
        comp = {}
        if drug:
            for pid, c, f, mk in self.db.execute("SELECT product_id, composition, product_form, marketer FROM products WHERE product_id IN (%s)"
                                                 % ",".join("?" * len(drug)), drug):
                comp[pid] = (c, f, mk)
        if otc:
            for pid, c, f, mk in self.db.execute("SELECT id, key_ingredients_raw, product_form, marketer FROM otc_products WHERE id IN (%s)"
                                                 % ",".join("?" * len(otc)), otc):
                comp[pid] = (c, f, mk)
        rows = []
        for e in ents:
            i, kind = self.e_id[e], self.e_kind[e]
            mk = None
            if kind == "generic":
                c, f = self.e_disp[e], ""
            elif i.startswith("brand:"):
                c, f = self._brand_comp(e)
            else:
                c, f, mk = comp.get(i, ("", "", ""))
            row = {"id": i, "name": self.e_disp[e], "kind": kind, "composition": c, "form": f}
            if mk is not None:
                row["marketer"] = mk
            rows.append(row)
        return rows

    def _brand_comp(self, e):
        bk, bpid = self.brand_ent[e]
        try:
            mols = self.resolver._brand_mols(self.resolver.brand_idx[bk])
            return " + ".join(self._mol_name(m) for m in mols), ""
        except Exception:
            return "", ""

    def search(self, q, limit=20):
        """-> (status, body, info). body: results [{id, name, kind, composition, form}]."""
        q = (q or "").strip()
        if len(norm(q)) < MIN_Q:
            return 400, {"error": "q must have at least %d characters" % MIN_Q}, None
        try:
            limit = int(limit) if limit not in (None, "") else 20
        except (TypeError, ValueError):
            return 400, {"error": "limit must be a whole number"}, None
        limit = max(1, min(limit, MAX_LIMIT))
        ents = self.search_ids(q, limit)
        return 200, {"q": q, "limit": limit, "n": len(ents), "results": self._entry_rows(ents),
                     "dr_pack": self.info()}, None

    # ================================================================== monograph: resolving q
    def _product_by_id(self, pid):
        r = self.db.execute("SELECT * FROM products WHERE product_id = ?", (pid,))
        row = r.fetchone()
        if row:
            return "drug", dict(zip([d[0] for d in r.description], row))
        r = self.db.execute("SELECT * FROM otc_products WHERE id = ?", (pid,))
        row = r.fetchone()
        if row:
            return "otc", dict(zip([d[0] for d in r.description], row))
        return None, None

    def _candidates(self, pids):
        """product ids -> candidate dicts (id, name, composition, form, marketer), drug then otc."""
        out = []
        for pid in pids:
            kind, p = self._product_by_id(pid)
            if p is None:
                continue
            if kind == "drug":
                out.append({"id": pid, "name": p["name"], "kind": "drug", "composition": p["composition"],
                            "form": p["product_form"], "marketer": p["marketer"]})
            else:
                out.append({"id": pid, "name": p["name"], "kind": "otc", "composition": p["key_ingredients_raw"],
                            "form": p["product_form"], "marketer": p["marketer"]})
        return out

    def _hint_fit(self, pid, hint):
        toks = norm(hint).split()
        if not toks:
            return True
        kind, p = self._product_by_id(pid)
        hay = norm("%s %s %s %s" % (p["name"], p.get("product_form", ""), p.get("composition", p.get("key_ingredients_raw", "")),
                                    p.get("strength_raw", "")))
        hw = hay.split()
        return all(any(w == t or (len(t) >= 3 and w.startswith(t)) for w in hw) or t in hay for t in toks)

    def _apply_hint(self, pids, hint):
        """Keep the products that fit a form/strength hint; the full list when the hint fits none (the answer says so: hint_matched)."""
        if not norm(hint) or len(pids) < 2:
            return pids
        return [p for p in pids if self._hint_fit(p, hint)] or pids

    def _suggest(self, q, r=None, n=5):
        nq = norm(q)
        if not nq:
            return []
        toks = nq.split()
        pool = set()
        for t in toks[:2]:
            for L in (len(t), 3, 2):
                a, b = self._span(t[:L])
                if 0 < b - a:
                    pool |= set(self.w_ent[a:min(b, a + 4000)])
                    if len(pool) > 300:
                        break
        names = sorted({self.e_name[e] for e in pool})[:3000]
        out = []
        for m in get_close_matches(nq, names, n=n * 2, cutoff=0.6):
            e = self.e_exact[m][0]
            out.append({"name": self.e_disp[e], "kind": self.e_kind[e], "id": self.e_id[e]})
            if len(out) >= n:
                break
        rs = []
        for sg in ((r or {}).get("did_you_mean") or (r or {}).get("suggestions") or []):
            nm = sg.get("name") if isinstance(sg, dict) else str(sg)
            if nm and all(nm != o["name"] for o in out):
                rs.append({"name": nm, "kind": "generic", "id": None})
        return (out + rs)[:max(n, len(out))][:n + 3]

    def _resolve_q(self, q, hint):
        """-> ("product", kind, pid) | ("choose", [pids]) | ("molecules", [mol ids], note) | ("not_found",)"""
        s = q.strip()
        m = _ID.match(s)
        if m:
            pid = m.group(1).upper()
            kind, p = self._product_by_id(pid)
            if p is not None:
                return ("product", kind, pid)
        nq = norm(s)
        # exact DR / OTC name
        ents = [e for e in self.e_exact.get(nq, ()) if self.e_kind[e] in ("drug", "otc") and not self.e_id[e].startswith("brand:")]
        if ents:
            pids = self._apply_hint([self.e_id[e] for e in sorted(ents, key=lambda e: (-self.e_score[e], e))], hint)
            if len(pids) == 1:
                return ("product", self._kind_of(pids[0]), pids[0])
            return ("choose", pids)
        # the checker's resolver (its fuzzy rescue of unreadable text is slow: skip it when a word of q is the start of no indexed name,
        # the did-you-mean list then answers)
        mols, via = [], None
        r = {}
        if self._readable(nq, s):
            try:
                r = self.resolver.resolve(s)
            except Exception:
                r = {}
        else:
            return ("not_found", None)
        if r.get("status") == "resolved":
            mols = [self._m(i["mol_id"]) for i in r.get("ingredients") or [] if i.get("mol_id") is not None]
        if mols:
            matches = {i.get("match") for i in r.get("ingredients") or []}
            brandy = bool(matches & {"brand", "combination", "brand_form"}) or nq in getattr(self.resolver, "brand_idx", {})
            if brandy or re.search(r"\d", nq) or norm(hint):
                # a brand, or a name with a strength, or a hint: DR products first
                pids = self._prefix_products(nq, set(mols)) if brandy else []
                if not pids:
                    pids = [self.e_id[e] for e in self.search_ids(s, 60)
                            if self.e_kind[e] in ("drug", "otc") and not self.e_id[e].startswith("brand:")]
                    if not brandy:
                        pids = self._keep_same(pids, set(mols))
                if not pids and norm(hint) and not brandy:
                    pids = self._products_of(set(mols))
                if pids:
                    pids = self._apply_hint(pids, hint)
                    if len(pids) == 1:
                        return ("product", self._kind_of(pids[0]), pids[0])
                    return ("choose", pids)
            return ("molecules", sorted(set(mols)), r)
        # prefix / word-prefix over DR names
        ents = [e for e in self.search_ids(s, 60) if self.e_kind[e] in ("drug", "otc") and not self.e_id[e].startswith("brand:")]
        tier = [e for e in ents if self.e_name[e].startswith(nq)]
        pool = (tier + [e for e in ents if e not in set(tier)]) if tier else ents
        if pool:
            pids = self._apply_hint([self.e_id[e] for e in pool], hint)
            if len(pids) == 1:
                return ("product", self._kind_of(pids[0]), pids[0])
            return ("choose", pids)
        return ("not_found", r)

    def _readable(self, nq, s):
        """Worth the resolver's (slow, fuzzy) read: every word starts some indexed name or is a word of the checker's aliases, or the
        resolver has a special rule for the text (the sacubitril/valsartan brands)."""
        if all(self._span(t)[1] > self._span(t)[0] or t in self._alias_words() for t in nq.split()):
            return True
        sv = getattr(sys.modules.get("resolver.core"), "_SV_BRAND", None)
        return bool(sv and sv.search(s))

    def _alias_words(self):
        """The words of the checker's own aliases (generic synonyms the DR names may not carry)."""
        v = self.__dict__.get("_aw")
        if v is None:
            try:
                v = frozenset(self.resolver._vocab())
            except Exception:
                v = frozenset()
            self._aw = v
        return v

    def _kind_of(self, pid):
        return "drug" if self.db.execute("SELECT 1 FROM products WHERE product_id = ?", (pid,)).fetchone() else "otc"

    def _name_of(self, pid):
        kind, p = self._product_by_id(pid)
        return p["name"] if p else ""

    def _keep_same(self, pids, mols):
        """A generic name asked with a strength: keep the OTC products and the drug products that hold exactly these molecules."""
        drug = [p for p in pids if p.startswith("DRS")][:200]
        have = defaultdict(set)
        for i in range(0, len(drug), 500):
            chunk = drug[i:i + 500]
            for pid, m in self.db.execute("SELECT product_id, molecule_id FROM product_ingredients WHERE product_id IN (%s)" % ",".join("?" * len(chunk)), chunk):
                if m is not None:
                    have[pid].add(self._m(m))
        return [p for p in pids if not p.startswith("DRS") or have.get(p) == mols]

    def _products_of(self, mols, limit=3000):
        """DR drug products whose molecules are exactly these (a generic name asked with a form/strength hint)."""
        first = sorted(mols)[0]
        pids = [r[0] for r in self.db.execute("SELECT product_id FROM product_ingredients WHERE molecule_id = ? ORDER BY product_id LIMIT ?", (first, limit))]
        out = []
        for i in range(0, len(pids), 500):
            chunk = pids[i:i + 500]
            have = defaultdict(set)
            for pid, m in self.db.execute("SELECT product_id, molecule_id FROM product_ingredients WHERE product_id IN (%s)" % ",".join("?" * len(chunk)), chunk):
                if m is not None:
                    have[pid].add(self._m(m))
            out += [p for p in chunk if have.get(p) == mols]
        out.sort(key=lambda p: (self.name_count.get(norm(self._name_of(p)), 0) * -1, p))
        return out[:300]

    def _prefix_products(self, nq, mols):
        """DR drug products whose name starts with the text and whose molecules are exactly the resolved molecules."""
        names, ne = self.n_names, self.n_ent
        lo = bisect.bisect_left(names, nq)
        hi = bisect.bisect_left(names, nq + "\U0010ffff")
        if hi - lo == 0 or hi - lo > 2000:
            return []
        ents = [e for e in ne[lo:hi] if self.e_kind[e] == "drug" and not self.e_id[e].startswith("brand:")]
        ents.sort(key=lambda e: (-self.e_score[e], e))
        pids = [self.e_id[e] for e in ents]
        if not pids:
            return []
        have = defaultdict(set)
        for pid, m in self.db.execute("SELECT product_id, molecule_id FROM product_ingredients WHERE product_id IN (%s)"
                                      % ",".join("?" * len(pids)), pids):
            if m is not None:
                have[pid].add(self._m(m))
        same = [p for p in pids if have.get(p) == mols]
        return same

    # ================================================================== monograph: sections
    def _images(self, pid):
        r = self.db.execute("SELECT urls FROM images WHERE product_id = ?", (pid,)).fetchone()
        return [u.strip() for u in r[0].split(" | ") if u.strip()] if r else []

    def _src(self, what=None):
        return self.dr_label

    def _product_section(self, kind, p):
        pid = p["product_id"] if kind == "drug" else p["id"]
        if kind == "drug":
            ings = []
            for pos, raw, m, sraw, sval, sunit, meth in self.db.execute(
                    "SELECT position, raw, molecule_id, strength_raw, strength_value, strength_unit, resolve_method "
                    "FROM product_ingredients WHERE product_id = ? ORDER BY position", (pid,)):
                ings.append({"name": raw, "strength": sraw, "strength_value": _num(sval), "strength_unit": sunit,
                             "molecule_id": None if m is None else self._m(m), "molecule": None if m is None else self._mol_name(self._m(m)),
                             "resolve_method": meth})
            cls = {"therapeutic": None, "chemical": None, "action": None}
            for ct, cn in self.db.execute("SELECT class_type, class_name FROM product_classes WHERE product_id = ? ORDER BY position", (pid,)):
                key = ct.split()[0].lower()
                if key in cls and cls[key] is None:
                    cls[key] = cn
            return {"section": "product", "source": self._src(), "kind": "drug", "id": pid, "name": p["name"],
                    "composition": p["composition"], "ingredients": ings, "form": p["product_form"], "pack": p["packaging_detail"],
                    "package": p["package"], "quantity": p["qty"], "marketer": p["marketer"], "mrp": p["mrp"], "mrp_text": p["mrp_text"],
                    "medicine_type": p["medicine_type"], "prescription_required": p["prescription_required"],
                    "classes": cls, "habit_forming": p["habit_forming"],
                    "discontinued": None, "discontinued_note": "the DR drop carries no discontinued flag",
                    "primary_use": p["primary_use"], "how_to_use": p["how_to_use"], "storage": p["storage"],
                    "safety": self._safety(pid),
                    "country_of_origin": p["country_of_origin"], "images": self._images(pid)}
        return {"section": "product", "source": self._src(), "kind": "otc", "id": pid, "name": p["name"],
                "category": {"raw": p["category_raw"], "l1": p["cat_l1"], "l2": p["cat_l2"], "l3": p["cat_l3"]},
                "product_type": p["product_type"], "form": p["product_form"], "pack": p["packaging"], "package": p["package"],
                "quantity": p["qty"], "marketer": p["marketer"], "mrp": p["price"], "mrp_text": p["price_text"],
                "key_ingredients": p["key_ingredients_raw"], "directions_for_use": p["directions_for_use"],
                "safety_information": p["safety_information"], "country_of_origin": p["country_of_origin"],
                "discontinued": None, "images": self._images(pid)}

    def _otc_ingredients(self, p):
        rows = []
        cache = {}
        for pos, raw, nm in self.db.execute("SELECT position, raw, normalised FROM otc_ingredients WHERE product_id = ? ORDER BY position", (p["id"],)):
            if len(rows) >= 40:
                break
            k = nm or raw
            if k not in cache:
                cache[k] = self._map_ingredient(raw, nm)
            rows.append(dict(cache[k], position=pos, name=raw))
        return {"section": "otc_ingredients", "source": "%s; %s; Even DDI V5" % (self._src(), self.table_label), "ingredients": rows,
                "truncated": len(rows) >= 40}

    def _map_ingredient(self, raw, nm):
        out = {"v5_remedy": None, "v5_substance": None, "molecule_id": None, "molecule": None}
        k = norm(nm or raw)
        rem = self.v5_rem.get(k) or self.v5_rem.get((nm or raw).lower().strip(" ."))
        if rem:
            out["v5_remedy"] = rem.get("name")
            if rem.get("substance"):
                out["v5_substance"] = rem["substance"]
            if rem.get("toxic"):
                out["v5_toxic"] = True
        if out["v5_substance"] is None:
            for name, pats in self.v5_sub:
                if any(p.search(k) or p.search(raw or "") for p in pats):
                    out["v5_substance"] = name
                    break
        # the table's own alias list (exact names only: the resolver's full read of free text is far too slow for 40 names a request)
        hit = (getattr(self.resolver, "alias", None) or {}).get(k)
        if hit and hit[0] and len(hit[0]) == 1:
            m = self._m(hit[0][0])
            out["molecule_id"], out["molecule"] = m, self._mol_name(m)
        return out

    # ---- per molecule
    def _safety(self, pid):
        out = {}
        for dom, cat, text in self.db.execute("SELECT domain, category, text FROM product_safety WHERE product_id = ? ORDER BY position", (pid,)):
            out.setdefault(dom, {"category": cat, "text": text})
        return {d: out.get(d) for d in SAFETY_DOMAINS}

    def _dr_text(self, m, product=None):
        """DR text sections for a molecule: from the product asked for when it holds the molecule alone, else the
        representative single-ingredient DR product (most frequent primary use)."""
        basis = "requested product"
        pid = None
        if product is not None and product.get("n_ingredients") == 1:
            pid = product["product_id"]
        elif m in self.rep:
            pid = self.rep[m][0]
            basis = "representative single-ingredient product (%d of %d such products share its primary use)" % (self.rep[m][1], self.rep[m][2])
        elif product is not None:
            pid, basis = product["product_id"], "requested product (combination)"
        if pid is None:
            return {"section": "dr_text", "source": self._src(), "available": False}
        kind, p = self._product_by_id(pid)
        return {"section": "dr_text", "source": self._src(), "available": True, "basis": basis, "from_product": {"id": pid, "name": p["name"]},
                "uses": p["primary_use"], "how_to_use": p["how_to_use"],
                "how_it_works": None, "side_effects": None,
                "not_in_pack": ["how_it_works", "side_effects", "introduction", "benefits"],
                "safety": self._safety(pid)}

    def _v6(self, m):
        name = self._mol_name(m).lower()
        v6 = self.v6
        if not v6:
            return {"section": "v6", "source": None, "available": False}
        sec = {"section": "v6", "source": "Even DDI V6 (%s)" % v6.get("table_id"), "available": True,
               "renal": v6["renal"].get(name, []), "hepatic": v6["hepatic"].get(name, []),
               "pregnancy": v6["pregnancy"].get(name, []), "lactation": v6["lactation"].get(name, []),
               "lactmed": v6["lactmed"].get(name, []),
               "beers": [dict(r, members=[x for x in r.get("members") or [] if (x.get("mol") or "").lower() == name]) for r in self.beers.get(name, [])],
               "qt": v6["qt"].get(name), "anticholinergic_burden": v6["acb"].get(name),
               "pgx_rules": {k: v6["pgx_rules"][k] for k in self.pgx_by_drug.get(name, [])}}
        return sec

    def _allergy(self, m):
        if not self.v4:
            return {"section": "allergy", "source": None, "available": False}
        return {"section": "allergy", "source": "Even DDI V4 (%s)" % self.v4.get("table_id"), "available": True,
                "cross_reactivity_groups": sorted(self.allergy.get(m, []))}

    def _interactions(self, m):
        eng = self.engine
        rows = {}
        n_insuff = 0
        for p in self.partners.get(m, ()):
            rec = eng.lookup(m, p)
            if rec is None:
                continue
            g = rec["grade"]
            if g not in CHECKER_RANK:
                n_insuff += 1
                continue
            pm = self._m(p)
            rows[pm] = {"partner_id": pm, "partner": self._mol_name(pm), "only_in": "checker",
                        "checker_grade": g, "checker_action": rec.get("action"), "checker_action_text": rec.get("action_text"),
                        "checker_mechanism": rec.get("mechanism"), "checker_grade_basis": rec.get("grade_basis"),
                        "checker_rule_ids": rec.get("rule_ids"), "checker_evidence": rec.get("evidence"),
                        "checker_source": self.table_label,
                        "dr_severity": None, "dr_advice": None, "dr_route": None, "dr_n_products": 0, "sources_disagree": False}
        dr_only = []
        for pk, d in self.dr_int.get(m, {}).items():
            if isinstance(pk, int) and pk in rows:
                r = rows[pk]
                r["only_in"] = "both"
                r.update(dr_severity=d["severity"], dr_advice=d["advice"], dr_route=d["route"], dr_n_products=d["n_products"],
                         dr_example_product=d["product_id"])
                cr = CHECKER_RANK[r["checker_grade"]]
                r["sources_disagree"] = DR_RANK.get(d["severity"].lower(), 0) > cr
            else:
                dr_only.append({"partner_id": pk if isinstance(pk, int) else None,
                                "partner": self._mol_name(pk) if isinstance(pk, int) else d["partner_raw"],
                                "only_in": "dr", "checker_grade": None, "checker_source": None,
                                "dr_severity": d["severity"], "dr_advice": d["advice"], "dr_route": d["route"],
                                "dr_n_products": d["n_products"], "dr_example_product": d["product_id"], "sources_disagree": False})
        key = lambda r: (-max(CHECKER_RANK.get(r["checker_grade"], 0), DR_RANK.get((r["dr_severity"] or "").lower(), 0)),
                         (r["partner"] or "").lower(), r["partner_id"] or 0)
        out = sorted(rows.values(), key=key) + sorted(dr_only, key=key)
        return {"section": "interactions", "source": "%s; %s" % (self.table_label, self._src()), "info_only": True,
                "note": "information only: /v1/check alerts are not changed by these rows",
                "rank_note": "DR Life-threatening=contraindicated, Severe=major, Moderate=moderate, Mild=minor; sources_disagree = DR higher than the checker",
                "n_partners": len(out), "n_both": sum(1 for r in out if r["only_in"] == "both"),
                "n_checker_only": sum(1 for r in out if r["only_in"] == "checker"), "n_dr_only": len(dr_only),
                "n_disagree": sum(1 for r in out if r["sources_disagree"]), "n_checker_ungraded": n_insuff,
                "dr_basis": "single-ingredient DR products of this molecule; the highest DR severity per partner",
                "partners": out}

    def _cached(self, key, fn, m):
        """The checker's and DR's rows of one molecule never change while the service runs: build each once (bounded)."""
        c = self._cache
        v = c.get((key, m))
        if v is None:
            if len(c) >= 4096:
                c.clear()
            v = c[(key, m)] = fn(m)
        return v

    def _molecule_sections(self, m, product=None):
        return {"section": "molecule", "source": "%s; %s" % (self._src(), self.table_label), "mol_id": m, "name": self._mol_name(m),
                "sections": [self._dr_text(m, product), self._cached("v6", self._v6, m), self._cached("al", self._allergy, m),
                             self._cached("int", self._interactions, m)]}

    def _substitutes(self, pid):
        k = self.prod_sig.get(pid)
        pids = [p for p in self.sub_sig.get(k, [])[:MAX_SUBS + 1] if p != pid][:MAX_SUBS] if k else []
        rows = []
        if pids:
            for r in self.db.execute("SELECT product_id, name, marketer, mrp, mrp_text FROM products WHERE product_id IN (%s)" % ",".join("?" * len(pids)), pids):
                rows.append({"id": r[0], "name": r[1], "marketer": r[2], "mrp": r[3]})
            order = {p: i for i, p in enumerate(pids)}
            rows.sort(key=lambda r: order[r["id"]])
        total = len(self.sub_sig.get(k, [])) - 1 if k else 0
        return {"section": "substitutes", "source": self._src(), "basis": "same ingredient set and strengths", "total": max(total, 0),
                "limit": MAX_SUBS, "products": rows}

    # ================================================================== monograph
    def monograph(self, q, hint=None):
        """-> (status, body, info)"""
        q = (q or "").strip()
        if not q:
            return 400, {"error": "q is required"}, None
        res = self._resolve_q(q, hint)
        base = {"q": q, "hint": hint or None, "dr_pack": self.info()}
        if res[0] == "not_found":
            base.update(status="not_found", did_you_mean=self._suggest(q, res[1]), sections=[])
            return 200, base, None
        if res[0] == "choose":
            pids = res[1][:MAX_CHOOSE]
            base.update(status="choose", n_matches=len(res[1]), candidates=self._candidates(pids), sections=[])
            if norm(hint):
                base["hint_matched"] = any(self._hint_fit(p, hint) for p in res[1])
            return 200, base, None
        secs = []
        if res[0] == "product":
            _, kind, pid = res
            kind2, p = self._product_by_id(pid)
            secs.append(self._product_section(kind2, p))
            if kind2 == "drug":
                mols = []
                for (m,) in self.db.execute("SELECT molecule_id FROM product_ingredients WHERE product_id = ? AND molecule_id IS NOT NULL ORDER BY position", (pid,)):
                    m = self._m(m)
                    if m not in mols:
                        mols.append(m)
                for m in mols:
                    secs.append(self._molecule_sections(m, p))
                secs.append(self._substitutes(pid))
            else:
                secs.append(self._otc_ingredients(p))
            base.update(status="ok", resolved_as=kind2, product_id=pid)
            if norm(hint):
                base["hint_matched"] = self._hint_fit(pid, hint)
        else:
            _, mols, r = res
            for m in mols:
                secs.append(self._molecule_sections(m))
            base.update(status="ok", resolved_as="generic")
        base["sections"] = secs
        base["sources"] = sorted({s["source"] for s in secs if s.get("source")})
        return 200, base, None
