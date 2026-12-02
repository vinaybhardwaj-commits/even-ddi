# Engine performance (P2)

- table: `ddi-table-v1.0.3-f7886242` (187548 pairs in table, 0 from class-rule expansion)
- label: REAL STAGING ddi-table-v1.0.3-f7886242, round 10
- cold load (3 runs, ms): 1412, 1436, 1234 (min 1234)
- workload: 10000 seeded random prescriptions (seed 20261202), 10 lines each (30% with 2-3 ingredients, mixed forms/routes incl. topical), drawn from 849 on_formulary molecules
- check() latency ms: p50 0.200, p90 0.336, p99 0.911, max 140.923, mean 0.271
- mean alerts per prescription: 3.33
- target p99 < 10 ms: **PASS**

# Engine performance (P2)

- table: `ddi-table-v1.0.1-77ddf281` (187548 pairs in table, 0 from class-rule expansion)
- label: REAL CURRENT v1.0.1, round 11
- cold load (3 runs, ms): 1397, 1483, 1486 (min 1397)
- workload: 10000 seeded random prescriptions (seed 20261202), 10 lines each (30% with 2-3 ingredients, mixed forms/routes incl. topical), drawn from 849 on_formulary molecules
- check() latency ms: p50 0.214, p90 0.357, p99 0.940, max 135.601, mean 0.281
- mean alerts per prescription: 3.39
- target p99 < 10 ms: **PASS**

