# How a V sign-off enters the product

Principle: **the product never edits a grade.** A sign-off changes data in the knowledge track; the product only receives it inside a new table and proves it alerts.

## 1. Path
1. V signs a pair (a grade decision on a sheet). The sheet and signature are recorded by the knowledge track (deputy).
2. The deputy's merge ingests it (see `MERGE.md`): the pair goes into the signed set (`signed_set.csv`: mol_a, mol_b, name_a, name_b, signed_grade, signed_by, signed_on, sheet) and `pairs.csv` carries it with `signed=true` and the signed grade (grade_basis `signed_v`, or `policy_v_signed` for policy signatures).
3. The deputy exports a new table folder with a new `table_id`; `RELEASE.json` counts show the new `signed n`.
4. Product side: the golden pack (P4) takes that table's `signed_set.csv` and checks that EVERY row alerts at its `signed_grade` through the real resolver and engine path. Green = the sign-off is proven live in staging. Red = reported to the deputy; nothing is edited here.
5. Only then is the table switched in (RUNBOOK section 5).

## 2. What the product does and does not do
- Does: read `signed` and `grade_basis` from the table, pass them through in every alert (`signed`, `grade_basis`, `review_v`), and fail the golden pack if a signed pair is missing, ungraded, wrong-graded, or lost to a form_condition.
- Does not: change a grade, add a pair, remove a pair, lower or raise on its own, resolve `review_v`, or hold a private override list. No hot-fix file exists on the product side by design.
- A signed pair with a `form_condition` must still alert in the golden pack for the form the sheet signed; if it needs a form to be known, the golden input supplies it.

## 3. Reading the golden result
- Pass line: `N signed rows, N alerted at signed_grade` (N equals `signed n` in `RELEASE.json`). Anything less is a failed sign-off delivery.
- A mismatch report lists the pair (mol ids and names only; no patient data exists anywhere in this flow), expected grade, got grade (or none), and the reason (unresolved name, grade differs, suppressed by form condition, missing from pairs).
- Resolution failures for a signed pair name are a resolver/alias issue: report to the deputy's alias data (`aliases.csv`), not fixed by a product alias hack.

## 4. Status
Golden pack: exists on tests-v1 (`tests/product/t1_golden.py`; both name orders, resolver-fed). Its committed result (355/355 on the v0.9 table) used a fake resolver and api, so it is not a product proof; a run on `ddi-table-v1.0-2a67417c` (376 signed) with the real stack: PENDING.
Rule used there: 296 signed-grade rows must alert at `signed_grade`; 59 rows raised by a regulator must alert at the exported grade (v1.0 RELEASE: 59 raised). Check the current rule in `t1_golden.py` before relying on this. `signed_set.csv` in the repo (merge/signed_set.csv and merge/signed_set_062.csv) is knowledge-track input and is not read by the product; the product reads only the copy inside the release folder.
