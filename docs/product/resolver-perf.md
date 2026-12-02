# Resolver performance (P1, R4)

Table: `ddi-table-v1.0.3-f7886242` (CURRENT), refuted=True per its RELEASE.json.  **REAL table**
Measured 2026-12-02 21:38 IST on a shared host (load average 17.6, 16.6, 15.8, 12 cores); numbers move with contention.

## Cold load (fresh interpreter, `resolver.load(table)`)

| run | wall s | cpu s |
|---|---|---|
| 1 | 0.178 | 0.175 |
| 2 | 0.188 | 0.173 |
| 3 | 0.183 | 0.175 |

Target < 1 s: **met** (best wall 0.178 s, median 0.183 s).

`load()` reads only molecules, aliases, formulary items, links and non-drug terms.  Brands, brand ingredients, pairs (for `has_pairs`), the fuzzy / brand-prefix indexes and the token keys are built on first use; the first brand lookup after `load()` costs **4.35 s**.  `Resolver.warm()` builds everything at once: **5.27 s** after load (call it at service start and report ready only afterwards).  Per-line numbers below are measured after `warm()`.

Table size: 45720 alias keys, 253973 brand rows (249149 distinct keys), 2174 formulary items.

## Per-line latency (`Resolver.resolve`, in-process, GC off during timing)

| set | lines | p50 ms | p95 ms | p99 ms | max ms | p50<2 | p99<10 |
|---|---|---|---|---|---|---|---|
| formulary_item_texts | 2174 | 0.039 | 0.142 | 0.669 | 79.088 | yes | yes |
| brand_names_5000 | 5000 | 0.064 | 0.097 | 0.298 | 25.042 | yes | yes |
| typos_and_garbage_worst_case | 2300 | 0.286 | 9.485 | 18.630 | 43.778 | yes | NO |

Sets: every formulary item text of the table; 5,000 brand names (evenly spaced over brands.csv, raw `brand_name`); worst case = 2,000 brand names with the middle character dropped plus 300 garbage strings (these fall through to the fuzzy tier).
