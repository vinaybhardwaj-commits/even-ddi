# How a table is rebuilt and picked up (product side)

Round 2: the checker is standalone (ORDER 071); the table is one versioned, checksummed `.ddipack` file (section 6). The step-by-step update after a V sign-off, the swap and the rollback are in RUNBOOK sections 3 and 4.

The BUILD (KB, merge, signed set, export) belongs to the knowledge track. Do not describe or repeat it here. Read:
- `MERGE.md` (repo root; the deputy's merge run commands and outputs) for how pairs and grades are produced.
- `DDI-TABLE-SCHEMA-v1` (`.bc/DDI-TABLE-SCHEMA-v1.md`, copy of the deputy's schema) for every file and column of the release folder.
This page covers only what the product does with a finished folder.

## 1. How a new `data/tables/<id>/` is picked up
- The product reads ONLY the release folder `data/tables/<table_id>/` (`table_id = ddi-table-v<MAJOR>.<MINOR>-<build_hash8>`). It never reads merge internals (`pair_v3.csv` etc.), `crosswalk/`, `merge/`, `fgrade/`, `vsheets/`.
- A release is complete only when `RELEASE.json` exists (written last). A folder without it is never served and never tested.
- Folders are immutable once `RELEASE.json` exists. A rebuild produces a NEW folder with a new id; the old one stays, which is what makes rollback possible.
- Nothing is hot-reloaded. A service serves the one table passed with `--table` at start (RUNBOOK section 5).
- Discovery order for tests and tools: env `DDI_TABLE_DIR`, else `data/tables/CURRENT`, else newest `data/tables/ddi-table-v0.9-*`; if none exists, tests skip and print the reason.
- Status: `data/tables/CURRENT` = `ddi-table-v1.0-2a67417c` (187,548 pairs, 376 signed, refuted PASS). `STAGING`, v0.9 and v0.95 folders also exist. Discovery order is now: env DDI_TABLE_DIR, CURRENT, STAGING, newest v0.9.

## 2. Checks on RELEASE.json
Before any use, confirm:
1. `schema` = `DDI-TABLE-SCHEMA-v1`. Another value means a breaking schema (v2): do not serve.
2. `table_id` equals the folder name.
3. `refuted` (bool) and the refutation path. `data/tables/CURRENT` names the latest REFUTED release; a staging table may carry `"refuted": false`. The service shows this in `/health` and in every `/check` answer; staging answers from a `false` table are labelled as such and are not for go-live.
4. `counts` (pairs by grade, by basis, signed n) match what `/health` reports (`pairs`, `signed`).
5. `basis_vocab` and `form_condition_vocab` contain every `grade_basis` and `form_condition` value found in `pairs.csv`. An unknown value is a table error, report it; the engine must not guess.
6. sha256 of every file listed matches the file on disk.
7. Required files exist: molecules, aliases, interaction_links, non_drug_terms, brands, brand_ingredients, formulary_items, pairs, class_rules (may be header-only), signed_set, RELEASE.json.

## 3. Product rules that make a table safe to serve
- Grades are final in the table. The engine never recomputes, raises or lowers one. A wrong grade is fixed by a new table, never in product code.
- `insufficient` never alerts; it is counted in `suppressed`.
- Unordered pairs: lookup is (min, max). Same molecule on two lines is a duplication, never a pairs row.
- `form_condition` empty = any form; else alert only if the line of `form_condition_drug` meets it; unknown form alerts fail-safe with a form note.
- `review_v` rows are shown as in the table; the product does not resolve them.

## 4. Switch gate: golden pack must be green
A new table is switched in only when the golden pack (P4, lane tests-v1) is green on it:
- every row of that table's `signed_set.csv` alerts at its `signed_grade`;
- property tests (symmetry, unresolved names reported not guessed) pass;
- load test within the p99 targets (RUNBOOK section 8).
Packs: tests-v1 `tests/product/` (T1 golden, T2 property, T3 load, T4 real pairs; runner `tests/product/run.py`). A run on v1.0 with the real api: PENDING. Unit form: `DDI_TABLE_DIR=data/tables/<id> python3 -m unittest discover -s tests -t .`.
Red pack = do not switch. Tell the knowledge track which signed pair failed; do not patch anything on the product side.

## 5. Order of a rebuild cycle
1. Knowledge track builds and refutes a new folder, writes `RELEASE.json` last (not a product step).
2. Product: run section 2 checks, then section 4 gate on the new folder, offline, service untouched.
3. If green: switch (RUNBOOK section 5). If red: stay on the current table.
4. Shadow replay (P5, `python3 -m shadow.replay --table DIR --input FILE --out REPORT.md [--json F] [--top N] [--rx-total N] [--not-a-result WHY]`, on shadow-v1; input per DDI-SHADOW-INPUT-FORMAT, Form A per-prescription or Form B pair counts) is re-run on the new table so alert rates can be compared with the previous table.

## 6. The table as a single file (`.ddipack`)
Format and verify rules: `git show pack-v1:docs/product/DDIPACK-FORMAT.md` (copy on api-v1). Build: `python3 -m ddipack.build --table data/tables/<id> --out dist/<id>.ddipack`. Identity = `content_sha256` (stable for a table_id), taken from the published folder and pinned outside the pack; the file sha only detects corruption. The service loading a pack and pinning the sha: PENDING (api-v1 still reads a folder). The pack holds the schema CSVs only; `training_export.jsonl` in a table folder is for the knowledge track and is not product input. Extra columns in `formulary_items.csv` (`generic_text`, `generic_light`) are ignored by the product.
