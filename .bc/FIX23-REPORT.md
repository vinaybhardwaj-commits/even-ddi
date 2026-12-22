# FIX23: a gate-emptied line is a skin line only when DR says the product is one

Served by Claude Sonnet 5.5 (`claude-sonnet-5-5`). Branch work/7.0.4-route, base 85d8ba9 (released parent 79957fa).

## Change (resolver/core.py, api/drconst.py, tests/test_fix19_crossform.py)
- `api/drconst.py`: `DRConst.match` records `exact_key` (True when the line's own words, form word kept, found the product; False when the
  shortened key "gel"/"spray" dropped did). Nothing else about matching changed.
- `_resolve_line0`: `gated` is now only "the gate emptied the read and the line is still unresolved with no route". A line `_dr_instead`
  filled (resolved) is no longer gated, so it takes the 79957fa rule (the refuter's point 1).
- `_skin_brand`: a gated line is marked only if `_dr_is_skin_product` holds (new, resolver/core.py), then fix 22's spray rule still applies:
  1. DR `product_form` and every form under the key is in {gel, spray, cream, ointment, lotion, liniment, emulgel}. Vaginal, dental, eye, nasal etc. fail.
  2. No constituent has an amount whose unit lacks "%" and "/" (mg, mcg, g, IU... block). No amount at all does not block.
  3. No drug with an ATC L, G03, N02A or C01DA code (a D code does not rescue it); no drug with an A01 code and no D code.
  4. `exact_key` is true.
- Interpretation flag (rule 3, A01): "only dental codes" taken per drug as "an A01 code and no D code". Chinvas Gel (monofluorophosphate
  A01AA02 + A12CD02, triclosan D08/D09, potassium nitrate none) is otherwise not blocked by any rule as written, and the brief says it must
  be unmarked. Leocan XL Gel's neomycin (A01AB08 but also D06) stays marked under this reading; a plain "any A01" would have unmarked it.

## Enumeration (the refuter's full population, 158,182 lines; list saved: .bc/fix23/pop23.txt, tab: src, line)
Run: `.bc/fix23/oref_enum.py` (copy of the refuter's) on this tree, compared with the refuter's 79957fa run (`/home/eta/dev/tmp/oref/base.jsonl`, same table).
```
lines 158182 both 158182 changed 181   by src/word {('dr','gel'): 171, ('dr','spray'): 10}
changed and NOT gated: []    ingredient/status changes: []
171 ('unresolved', None, 'gel') -> ('unresolved', 'topical', 'for external use');  10 same for 'spray'
```
Every changed line is gate-emptied; only route and form changed. Lists: changed23.txt, stay_marked.txt (181), unmarked.txt (13), attrib.txt.

## The refuter's 194 lines: 181 stay marked, 13 become unmarked
| line | rule |
|---|---|
| Capsy 50mg Gel | 2 (capecitabine 50 mg), 3 (L01) |
| Tridolo Gel | 2 (500/50/500 mg) |
| Tofadoz Gel, Tofadoz 20mg Gel | 2 (20 mg), 3 (L04) |
| Tofarus Gel | 3 (tofacitinib L04, 2% w/w) |
| Tiraj 0.5% Gel | 3 (tramadol N02AX02) |
| EV Active Gel, Prostium E 0.06% Gel | 3 (estradiol G03CA03) |
| Minagest Gel | 1 (Vaginal Gel), 3 (progesterone G03DA04) |
| Chinvas Gel | 3 (monofluorophosphate: A01, no D; see flag) |
| Etoriroz Gel | 2 (etoricoxib/menthol/methyl salicylate in mg) |
| Moviz 100mg Gel | 2 (aceclofenac 100 mg) |
| Olinac 50mg Gel | 2 (diclofenac 50 mg) |
Beyond the nine named: Tofarus, Etoriroz, Moviz, Olinac. **None of the refuter's 12 alert-losing lines became unmarked**: Systaflam Spray, Raligesic Spray,
Decovil Spray, Jusgo Spray, Jointace Spray, Panoxen Spray, Dolonase Spray, Wilcoxia Spray, Healdase-MR Gel, Leocan Xl Gel, Long Drive Spray, Intalon 70% Spray all stay marked.
All nine required lines are unmarked (tests added). Systaflam and Raligesic Spray: marked, no diclofenac major with lithium or methotrexate (tests).
Not re-run: the 40-partner A/B (234 differing cases) of the refuter; the marking is now a strict subset of fix 22's, so no new alert can be lost beyond the 13 lines above.

## Tests
- tests/test_fix19_crossform.py: 19 passed, 49 subtests (t_cross.log). New: 9 unmarked lines, the two sprays, nitrate sprays (Nitrocin, Nitrolingual, GTN, Sorbitrate) contraindicated with sildenafil, Digene Gel unchanged (in the fix 22 test).
- tests/test_v702.py: 3 failed, 100 passed, 195 subtests (t_v702.log): the same 3 as 79957fa (b1 prefixed title; m2 alendronate 70 x ferrous bisglycinate / heme iron polypeptide). File diff empty.
- tests/test_resolver_real.py: 3 failed, 23 passed. test_h2_gels fails on 79957fa too (refuter). **Flag:** test_cold_load_budget and test_formulary_items_deterministic_and_fast
  (timing) also failed, and failed again on a solo rerun, with host load average 16-18. The refuter saw the formulary one fail on both 79957fa and 85d8ba9 under load 7-10 and the cold-load one pass solo; I did not rerun them on 79957fa.
