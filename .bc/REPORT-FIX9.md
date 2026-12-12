# REPORT FIX9 — uid + text never reads worse than text alone
Branch work/7.0.2-fix9 (from 05f4629). Not pushed. No map edits, no c4. Model: Sonnet 5.5 (global.anthropic.claude-sonnet-5-5).

## Root causes (two, both generic)
1. api/core.py `_split_lines`: a line carrying uid / drug_code was never split (only name fields should exempt a line). Text alone is split
   (Symbicort "a+b", Calcimax "x with y & z", Moisturex "a & b | c", Cremaffin ...); with a uid the whole line was read and came back no_match/ambiguous.
   Fix: uid / drug_code no longer exempt a line from the split.
2. api/pulse702.py `lookup`: a uid row hid the text row (code row returned first). Text alone got the text row's ingredients/confidence,
   uid+text only the (often smaller, low-confidence) uid row (Powergesic, Lactifiber, Oxalgin, Thrombophob, Calcirol, Zerodol Mr, Centrum).
   Fix: when both exist the uid row gets the text row's extra ingredients, and the higher confidence of the two (`_with_text_row`);
   a non_medicine row is never merged.

## Verify (env.sh.t4 + real table; my servers 18201 no-map, 18202 v4 map sha 29a7acfd...; 7.0.1 = 18173)
1. Unit: new test_fix9_a_uid_with_a_text_never_reads_less_than_the_text_alone (Symbicort, Calcimax Forte+, Moisturex lotion; uid without a row and
   uid with a row): passes. 
2. test_v702 + test_dose_d228: Ran 95, OK. Plain suite (pins unset): Ran 1170, 3 failures = the same 3 pre-existing
   (test_zz_log_documented_fields_only, test_planted_api_key_fails_the_scan_of_a_tree_copy, test_tree_is_clean), skipped 396.
3. Code+text sweep, 9,259 code rows (v6, uid+text):
   vs 7.0.1: read/partly -> unread/NM 0 (no-map and map). map vs no-map: ingredient loss 0, read/partly -> unread/NM 0.
   uid+text vs text-only (same server, ingredients and status): 0 lines read less, no-map and map.
   (First run showed 9 map lines with uid+text < text-only; cause 2 above, fixed, re-swept: 0.)
   Text-only replay, 11,303 distinct texts (= the 226,758 uses; weights from run-701): vs 7.0.1 0 read/partly -> unread/NM (no-map, map);
   map vs no-map 0 ingredient loss, 0 read/partly -> unread/NM; 0 request errors.
4. adv 53 / adv2 55 / adv3 33 / adv4 45 (no-map and map servers vs the round-4 answers in ~/ddi702-run/out/m4_adv*.txt): no change in any answer
   (adv4 only differs by my print width). These sets are text-only, so the fix does not touch them, as expected.
Files: /tmp/r4/f9_code.jsonl, f9_codeT.jsonl, f9_replay.jsonl; /tmp/f9_gate.py, /tmp/f9_rgate.py, /tmp/f9_adv.py.
