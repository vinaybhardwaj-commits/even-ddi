# REPORT-FIX6MAP — Sonnet 5.5 (`global.anthropic.claude-sonnet-5-5`), host t4
Branch work/7.0.2-fix6map from 77a16a7 (this worktree). Foreground work only (the test runs were moved to the background by the shell after 120 s; I waited on them). Not pushed. Map file untouched. c4 untouched.
Files: api/core.py (`_p702_line`, `_p702_catalogue`, new `_p702_row_read`, `_p702_merge`, `_split_lines`), api/pulse702.py (`is_excipient`, `row_parts`), api/p702_excipients.py (new, 757 names from the KB triage classes excipient_or_base + cosmetic_only, minus any name also classed active_drug), tests/test_v702.py, CHANGELOG.md, docs/API.md.

## What changed (R1-R6)
- The checker's tiers now run first on every line (tiers, DR line, stem, prefix, flavour drop). The row is merged after: `_p702_merge`.
- R2/R3 checker read something: all its ingredients stay. HIGH row adds only substances that resolve, are not excipient/flavour/fruit extract/water/aloe/base/fragrance/colour, and whose mol_id is not already there (R5). Added: `match: client_catalogue_add`, `client_catalogue_add: true`, `client_catalogue.added`. A row part that is not a checker substance makes the line partly_checked. LOW adds nothing (loose reading: metadata `client_catalogue.applied: false` + low-confidence flag).
- R4 checker read nothing: HIGH row read; LOW row read, partly_checked (part reason `client_catalogue_low_confidence`) + flag. A `non_medicine` row applies only here (for a "|" title the head is tried first, the row applies after the whole title also read nothing).
- `_split_lines` no longer skips a line the catalogue names (that skip was what dropped the split reads of Moiz LMF 48 / Calcium Carbonate+cholecalciferol). A line is split exactly as without the map.
- R6: no grade code touched; added ingredients go through the same engine rules.

## Verify
a. New unit tests (real table, rows copied from the map): Amlopress AT keeps amlodipine; Lasilactone 50 keeps furosemide; Livogen-Z keeps iron, zinc, folic acid; Ryzodeg keeps degludec; Limcee gains no orange extract; Powergesic Plus Gel gains methyl salicylate + menthol (`client_catalogue_add`; flaxseed not added); Neurobion Forte read, no duplicate mol_id; Moiz LMF 48 and Calcium Carbonate+cholecalciferol stay medicines; a non_medicine row with nothing read still goes to not_medicine. Two old catalogue tests changed to the new rules (code row aspirin now ADDS to the paracetamol the checker read; a LOW row on an unread line is partly_checked).
b. test_v702 + test_dose_d228 (DDI_TABLE_DIR=real table, env.sh.t4): 84 tests OK. Plain suite (discover, whole tests/): same 3 pre-existing failures only (test_zz_log_documented_fields_only, 2 x test_repo_scan), 1170 run. NOTE: run with env.sh.t4 exported the plain suite gives 47 extra failures, all env leaks into fixture/pack/pin tests (DDI_TABLE_CONTENT_SHA256 etc.), so the plain run above is with the env.sh.t4 pins unset (as the earlier plain runs).
c. Replay 226,758 (11,709 distinct), server on **18179, not 18176**: 18176 is the fix3 lane's server (pid 1026, not started by me), so I did not stop it. Server: env.sh.t4 + DDI_CLIENT_CATALOGUE (+ sha 7a5c413b…, 20,192 rows). 7.0.1 = run-701, no-map = run-m2 (18172 merged).
| | 7.0.1 | merged no map | fix6 + map | (old map run) |
|---|---|---|---|---|
| read | 86.52 | 87.95 | **90.58** (9,681 distinct) | 92.56 |
| partly | 3.32 | 2.99 | 3.36 (491) | 1.38 |
| unread | 10.16 | 8.74 | 4.89 (1,311) | 4.57 |
| not a medicine | 0 | 0.33 | 1.17 (225) | 1.48 |
HARD GATE vs no-map: **0 texts lose a checker-read ingredient** (names after R5 canon: iron salts -> iron, pyridoxine -> vitamin B6 ...), **0 texts read/partly -> unread/not_medicine**. Status moves vs no-map: unread->read 384, unread->partly 113, unread->not_medicine 139, not_medicine->read 6, not_medicine->partly 3, partly->read 1, read->partly 2.
vs 7.0.1: 0 texts read/partly -> unread/not_medicine. 9 texts lose a name vs 7.0.1 (n=665); all 9 are in the no-map run too (11 there), none caused by the map: 7.0.2 rules on flavour words (Limcee x2 orange extract, Instaraft mint extract), "Sulphate-Free" claim (sulfate ion, 4 titles), wrong reads (Supradyn Immuno+ cetirizine/dextromethorphan, Aptamil doconexent). The map even restores calcium on Shelcal 500 (no-map lost it).
Gains vs no-map: 675 texts (n=10,905) gain an ingredient (Powergesic Plus Gel +menthol, methyl salicylate; Karvol Plus; Alcium calcium; Neurobion Forte; Zincovit; Femzact; Adgain Plus). 179 texts the old map run read now read less: those are the removed losses/low rows.
d. adv.py (53) and adv2.py (55) vs 18179 (map on), 7.0.1 on 18173: no line worse than 7.0.1; every dose line gives its `want` (D-228); all 3 shampoo/serum/soap "unresolved" lines stay unresolved (Ketostar, Keto, Zocon, Candid, Hair 4U, Minokem). Changes vs the no-map answers, all from map rows where the checker read nothing (R4): Soothex Gargle -> benzydamine, KZ shampoo and Ketocip 2% shampoo -> ketoconazole, A to Z NS tablet read, Feroglobin / Tricium gain ingredients, Limcee carries the low-confidence flag.
**Exceptions to review (map content, not code):** 4 lines the refuter wants "unresolved (acne / anti-dandruff)" are now `not_medicine` or read because a HIGH `non_medicine` row exists in the map and the checker read nothing: adv #33 Scalpe+ Anti Dandruff Shampoo, #41 Mandisa face wash (salicylic/azelaic), adv2 #54 Fash X-Face Wash Gel (acne), and adv2 #55 Actame Face Wash reads via the row (glycerin, salicylic acid, triclosan...) with a part unresolved. R4 as ordered allows this; please decide whether the map rows for acne / anti-dandruff products should be low or medicine. I did not edit the map.

## Deviations
Port 18179 instead of 18176 (see c). Replay sends the text only: code rows are not measured. No latency run.

# FIX6B — Sonnet 5.5 (`global.anthropic.claude-sonnet-5-5`), host t4
Change: a catalogue `non_medicine` row is ignored when the title (whole or head) has a medicated word or a table molecule name (`_p702_names_medicine(text, brand_check=False)`; the brand/ambiguity part of the name-rule test is left out, because with it Sebamed, Anaboom, Excela, Venusia sun and other plain cosmetics stopped being labelled). `MEDICATED` in api/pulse702.py gained antiseptic, antibacterial, salicylic, azelaic, benzoyl, triclosan, zinc pyrithione, coal tar, ciclopirox (this also makes the name rule stricter for the same words). Not pushed; map files untouched; 18176 and c4 untouched.
Servers: 18179 old map, **18181 v2 map** (18180 was taken by someone else); both stopped. v2 sha c903201f… confirmed in /v1/version (20,187 rows).
## Lines
adv #33 Scalpe+ Anti Dandruff, #41 Mandisa, adv2 #54 Fash X-Face Wash Gel: unresolved (v2 map and old map). adv2 #55 Actame: the row is medicine (high in the old map, low in v2): read (salicylic acid, triclosan, ...), "red beads" unresolved part (partly). adv #44 Knee Brace stays not_medicine (device name rule, as before). adv 53 + adv2 55 with the v2 map: no line worse than 7.0.1; dose lines unchanged (D-228 wants met).
## Replay (226,758 uses)
| | 7.0.1 | no map | fix6B old map | fix6B v2 map |
|---|---|---|---|---|
| read | 86.52 | 87.95 | 90.58 | 90.56 |
| partly | 3.32 | 2.99 | 3.36 | 3.38 |
| unread | 10.16 | 8.74 | 5.13 | 5.14 |
| not a medicine | 0 | 0.33 | 0.93 | 0.93 |
HARD GATE, both maps vs no-map: 0 texts lose a checker-read ingredient; 0 texts read/partly -> unread/not_medicine. vs 7.0.1: 0 read/partly -> unread/not_medicine; names lost vs 7.0.1: old map 9 texts (n=665), v2 map 11 (n=852). All are in the no-map run too (flavour words, "Sulphate-Free" claim, wrong reads) and v2 does not restore calcium on Shelcal 500 (the old map did). v2 map: read->partly 5 texts vs no-map (rows with an unresolved part), no ingredient lost.
## Tests
test_v702 + test_dose_d228 (real table): 85 OK (new: test_fix6b_a_non_medicine_row_never_labels_a_medicated_title, the 4 lines + Glowy Sun Gel SPF 50 still not_medicine). Plain suite: same 3 pre-existing failures (1170 run).
