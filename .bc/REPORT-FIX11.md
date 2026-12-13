# REPORT FIX11 — no grade lower than 7.0.1. Branch work/7.0.2-fix9, new commit on 0b7b30b. Not pushed. No map edits, no c4.
Model: Sonnet 5.5 (global.anthropic.claude-sonnet-5-5). My servers: 18231 no-map, 18232 map v5 (sha 6e936462...5e3b); 7.0.1 = 18173.

## Cause and change (api/core.py, tests/test_v702.py)
- Only one path lost "calcium": _p702_prefix cuts "Shelcal 500 Calcium+Vitamin D3 Tablet" to the brand prefix "Shelcal 500" (calcium carbonate + cholecalciferol). 7.0.1 read calcium + calcium carbonate + cholecalciferol, so calcium's own rows (digoxin, CPS CI; penicillamine major) were gone and FIX10 capped the inherited CPS pair.
- L1: new _p702_keep_calcium. When the title (word "calcium") or the base read names calcium and the prefix read holds a calcium salt but not calcium, calcium is kept as an ingredient next to the salt. Its own rows fire with their table grade; FIX10 M3 still merges calcium + calcium carbonate (higher grade).
- _several_medicines ignores the kept calcium in the one_product test (else the line would be listed as "several medicines"). The read carries kept_written=[mol_id].
- L2: no change to the caps. They only touch inherited pairs; a line that carries plain calcium never inherits for that pair, and no inherited cap now sits under a 7.0.1 grade (L3 below).

## Results (Shelcal 500 Ca+D3, no-map and map identical to 7.0.1)
digoxin: calcium CI (carbonate own row merged into it); CPS: calcium CI; penicillamine: calcium major; ceftriaxone: none (as 7.0.1). 0 inherited CI.
Calcicura-D3 + digoxin CI; "Calcium + Vitamin D3", "Calcium & Magnesium" + digoxin CI; calcium carbonate 500 mg + digoxin moderate (own row, as 7.0.1); calcium carbonate + ceftriaxone none; Evion 600 + warfarin moderate.

## Verify (foreground)
- test_v702 + test_dose_d228: Ran 103 OK (3 new fix11 tests; the existing "split title reads its brand" test caught the several-medicines side effect, fixed). Plain suite: Ran 1170, same 3 pre-existing failures (zz_log_documented_fields_only, tree_is_clean, planted_api_key), skipped 396.
- L3 check (/tmp/r4/l3.py, l3cmp.py): 490 texts that read a calcium / iron / tocopherol family name (replay + code sweep, any server), each with 10 partners (digoxin, ceftriaxone, CPS, warfarin, levothyroxine, ciprofloxacin, doxycycline, ferrous ascorbate, alendronate, dolutegravir), grade per partner vs 7.0.1: lowerings 0 on no-map, 0 on map (before the fix: 1 text, Shelcal 500 Ca+D3, digoxin + CPS). Re-selection from the final replay: 0 new texts. D-228 pairs are not among the partners.
- Code sweep 9,259 (uid+text, v6) and text-only, and replay 11,303 texts = 226,758 uses, no-map and map v5: vs 7.0.1 0 read/partly -> unread/NM; map vs no-map 0 ingredient loss, 0 read/partly -> unread/NM; uid+text vs text-only 0 lines read less; 0 request errors.
- REFUTE5B.md: one blocker (B1 = Shelcal 500 Ca+D3: digoxin, CPS, penicillamine) fixed above. Its other findings are pass; the Supradyn Immuno+ (wrong-read -> none) and Rosumac Gold (D-228) lowerings are not changed.
- adv1-5 not rerun: the change is limited to the prefix path of titles that read a calcium salt.
Files: /tmp/r4/l3_head{2,3,4}.json, f11_*.jsonl, f11_gate.py, /tmp/f11_t3.out, /tmp/f11_plain.out.
