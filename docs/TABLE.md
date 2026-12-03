# The interaction table

The checker is a lookup service. The **interaction table** is the data it looks up.
This page explains what is in the table, how grades are set, how a new table is released, and how to report a wrong grade.

> **Numbers on this page** are from table `ddi-table-v1.0.3-f7886242`. Table v1.0.4 (`ddi-table-v1.0.4-00ec364c`, 411 signed pairs) is now the current table and its counts differ; the counts below have not yet been re-measured for it. Read `by_basis` in your own `RELEASE.json` for the truth about the table you run.
>
> Anything on this page that can still change before the final release is marked.

## What the table is

- One row for each pair of medicines (an "unordered pair": A+B is the same row as B+A).
- Each row has a **grade**, a short **mechanism**, an **action** and an **action text** (the words shown to the prescriber).
- Grades are final in the table. The service never raises or lowers a grade at run time.
- Pairs with no row mean "no data", not "safe".
- The same medicine on two lines is a **duplicate**. That is not a table row. The service reports it separately.

Table v1.0.3 holds 187,548 pairs, 6,494 molecules, 253,973 brands and 2,174 formulary items.

## Files in a release

A table is **not stored in git**. Each release is a set of files attached to a GitHub Release on the tag `table-<table-id>`. For example, the tag `table-ddi-table-v1.0.3-f7886242` holds:

| File | What it is |
|---|---|
| `<table-id>.ddipack` | The table as one file (a SQLite database). This is what the service loads. About 52 MB for v1.0.3. |
| `<table-id>.ddipack.sha256` | Sidecar with two checksums (see below). |
| `RELEASE.json` | A description of the release: counts, grade bases, checksums, review result. |
| `training_export.jsonl` | Separate asset on the same tag. Only needed for model training. The service does not need it. |

### The sidecar

The sidecar has two lines:

```
file_sha256 <64 hex characters>
content_sha256 <64 hex characters>
```

- `file_sha256` is the checksum of the `.ddipack` file bytes. It catches a broken download.
- `content_sha256` is the checksum of the table's rows. It says *which table this is*, whatever tool built the file. Pin this one in your service.

Check the download. Run this in the folder that holds the files:

```bash
sha256sum <table-id>.ddipack
cat <table-id>.ddipack.sha256
```

Example output (one build of v1.0.3):

```
e97ff54a08c7e6b5dc1f68f1518f3f0b8ebcea3238ea914e1649127e4668a248  ddi-table-v1.0.3-f7886242.ddipack
file_sha256 e97ff54a08c7e6b5dc1f68f1518f3f0b8ebcea3238ea914e1649127e4668a248
content_sha256 d9d124e22d5a0ddb09743ef5c5d9360d842c6fd886daf699418c662f0e03ab11
```

The first hex string in line 1 must equal `file_sha256`. If not, download the file again. The `file_sha256` value above is the one measured for the pack used in these guides. A rebuilt file of the same table can have another `file_sha256`; `content_sha256` is the same for every build of the same table.

Check the contents too. Run this from the root of a clone of the checker repo:

```bash
python3 -c "
import ddipack
p = ddipack.open('<path-to>/<table-id>.ddipack')
print(p.table_id, p.release['refuted'], p.verify())
"
```

Expected output (takes about 8 to 10 seconds):

```
ddi-table-v1.0.3-f7886242 True True
```

`True True` means: the table was reviewed and passed, and the stored rows match the checksum. A damaged file raises an error instead.

### The file layout (`ddipack-1`)

This section is for a team that wants to read a `.ddipack` file from another language. You need a SQLite 3 library and a SHA-256 function. You do not need our code.

#### The container

- The file is a **SQLite 3 database**. It starts with the 16 bytes `SQLite format 3` followed by a zero byte.
- Text encoding is UTF-8. Page size is 4096. There is no journal or WAL file. Open it read-only and immutable.
- The container version is the text `ddipack-1`. If you see another value, stop. The layout may differ.

#### The tables inside

| Table | What it holds |
|---|---|
| One table per data file, named like the file without `.csv` | The table data. For v1.0.4: `aliases`, `brand_ingredients`, `brands`, `class_rules`, `formulary_items`, `interaction_links`, `local_form_exceptions`, `molecules`, `non_drug_terms`, `pairs`, `signed_set`. |
| `release` | Columns `key`, `value`. One row: key `RELEASE.json`, value the full text of `RELEASE.json`, byte for byte. |
| `pack_meta` | Columns `key`, `value`. Rows: `pack_format` (`ddipack-1`), `table_id`, `content_sha256`, `built_ist` (the `created_ist` value from `RELEASE.json`), `builder_commit` (a build note; ignore it). |
| `source_files` | Columns `file`, `sha256`, `rows`, `content_sha256`. One row per data file, with the name including `.csv`. `sha256` is the checksum of the original CSV file. `rows` is the row count. `content_sha256` is the per-table digest described below. |

The names `release`, `pack_meta` and `source_files` are reserved. Any other table is a data table. (A reader that lists all tables should skip names that start with `sqlite_`; there are none today.)

#### A data table

- The first column is always `ord`, an integer row number (1, 2, 3, ...). It is not data. **Leave it out** of what you read, and **read rows in `ord` order**. That order is the table's stated sort order and it matters for the checksum.
- The remaining columns are the original columns, in the original order.
- Every cell is text, with no NULL. An empty cell is the empty string.
- Exception: columns named `mol_id`, `mol_a`, `mol_b`, `product_id` or `to_mol_id` are stored as integers when every value in the column is a plain integer. An empty table has no values, so there its column may also be declared INTEGER (for example `to_mol_id` in `interaction_links` when that table has no rows). Do not use the declared type to decide whether a column ever held values. When you read one, write it back as its decimal text (no plus sign, no leading zeros). Then it matches the original text.
- A table can have zero rows (in v1.0.4 `class_rules` and `interaction_links` are empty). It still exists and still has its columns.

#### How `content_sha256` is computed

`content_sha256` says which table this is. It is computed from the cell text, not from the SQLite bytes, so two builds of the same table give the same value.

**Step 1: one digest for each data table.** Use SHA-256 over this byte stream:

1. One line: a JSON array of two items: the table name (no `.csv`) and the list of column names (without `ord`), then a newline byte (`\n`).
2. Then, for each row in `ord` order, one line: a JSON array of the row's cells as strings, then `\n`.

The JSON must be exactly: no spaces at all (separators `,` and `:` only), and **every character from 127 (DEL) upward written as a `\uXXXX` escape** in lower-case hex (a character above U+FFFF becomes two escapes, a surrogate pair). The result is pure ASCII. Quote, backslash and control characters use the usual JSON escapes (`\"`, `\\`, `\n`, `\r`, `\t`, `\b`, `\f`, others as `\u00XX`). A forward slash is not escaped. Characters 32 to 126 other than quote and backslash are written as they are. Character 127 (DEL) is not: it is written as `\u007f`, like every character above it.

**Step 2: the digest for `RELEASE.json`.** SHA-256 of the UTF-8 bytes of the `RELEASE.json` text from the `release` table.

**Step 3: the overall digest.** Make a list of names: every data table name (no `.csv`) plus the name `RELEASE.json`. Sort the names by plain character code (so `RELEASE.json` comes first, because capital letters sort before lower-case letters). Then SHA-256 over these bytes, in UTF-8:

1. The text `ddipack-content-1`, a newline, the `table_id` from `pack_meta`, a newline.
2. For each name in sorted order: the name, a tab, the digest in lower-case hex, a newline.

The result, in lower-case hex, is `content_sha256`. It must equal the value in `pack_meta` and in the sidecar. The per-table digests must equal the `content_sha256` column in `source_files`.

#### How `file_sha256` is computed

`file_sha256` is the plain SHA-256 of the whole `.ddipack` file, read as bytes. It is not stable between builds of the same table (the file records a build note and depends on the SQLite version that wrote it). Use it only to catch a broken download.

#### The sidecar

The sidecar is the file `<table-id>.ddipack.sha256`, next to the pack. It is UTF-8 text with two lines, each ending in a newline:

```
file_sha256 <64 lower-case hex characters>
content_sha256 <64 lower-case hex characters>
```

Each line is a name, one space, and a value. Read it by splitting each line on white space. A reader should refuse the pack when the file is missing, when either line is missing, or when `file_sha256` or `content_sha256` does not match what you computed.

#### What to check, in order

1. The first 16 bytes are the SQLite header, and `pack_meta.pack_format` is `ddipack-1`.
2. `table_id` in `pack_meta` equals `table_id` inside the `RELEASE.json` text.
3. `file_sha256` of the file equals the sidecar.
4. The `content_sha256` you compute equals the sidecar and `pack_meta`.
5. The per-table digests equal `source_files`.
6. `content_sha256` equals the value you have pinned for the table you mean to run. The pack and its sidecar can both be rewritten together, so the pinned value must come from somewhere else (for example, the release page).

Step 4 takes several seconds on a 56 MB table, because it reads every row. Steps 1 to 3 are fast.

#### Checked against a real pack

This page was checked by building a pack from table `ddi-table-v1.0.4-00ec364c` and then reading it with a 27-line program that used only SQLite, JSON and SHA-256 and followed this description. The program reproduced the sidecar's `file_sha256` and `content_sha256`, the `pack_meta` value, and all eleven per-table digests. For that table the `content_sha256` is:

```
99ac56452b03557d75a9c0a712ffd038860ee54f2ef456dc1a05be4ef34831fb
```

The `file_sha256` of that build was `3a17970fc8018c25b0b1a7156f090c7c8e994f1235d886b08af78b07e2a97e1e`. A pack of the same table built elsewhere may have another `file_sha256`. The `content_sha256` stays the same.

### RELEASE.json fields

| Field | Meaning |
|---|---|
| `table_id` | The name of the release, such as `ddi-table-v1.0.3-f7886242`. It is in every API answer as `table_id`. |
| `schema` | The table layout. Currently `DDI-TABLE-SCHEMA-v1`. |
| `created_ist` | When the table was built (India time). |
| `build_hash` | A fingerprint of the source data. The last 8 characters are in the `table_id`. |
| `kb_version`, `merge_commit`, `merge_build_hash`, `merge_dir` | Which source data and build produced it. For our audit; you can ignore them. |
| `refuted` | `true` when an independent reviewer tried to break the table and it passed. Run only `true` tables in production. |
| `refutation` | A one-line summary of that review. |
| `counts` | `pairs`, `molecules`, `brands`, `formulary_items`, `signed`, `by_grade`, `by_basis`. |
| `alerting_grades` | The grades that can alert. |
| `insufficient` | Pairs with grade `insufficient` never alert. They are only counted. |
| `basis_vocab` | One plain sentence for each grade basis code. |
| `form_condition_vocab` | What each form condition means (see "Forms" below). |
| `signed_raised_by_regulator` | Signed pairs whose exported grade is higher than the signed grade, because a regulator states a higher one. |
| `sha256` | The checksum of every source file. |
| `training_export` | File name and checksum of the training asset. |

## The grades

Three grades alert: `contraindicated`, `major` and `moderate`. `minor` never alerts. Here is what each grade means and what the EMR should do.

| Grade | Meaning | EMR should |
|---|---|---|
| `contraindicated` | Do not give together. | Hard stop. The doctor types a reason to continue; store it. |
| `major` | Serious risk. Needs a clinician's decision. | Pop-up the doctor must acknowledge. |
| `moderate` | Worth knowing. Often managed with monitoring. | Notice on screen that does not interrupt. |
| `minor` | Small effect. | Hidden unless the request sets `include_minor` to `true`. Then it comes back in `information`. |

A fifth value, `insufficient`, means the sources do not support a grade. It never alerts. It is only counted.

Counts in v1.0.3:

| Grade | Pairs |
|---|---|
| contraindicated | 508 |
| major | 39,723 |
| moderate | 136,848 |
| minor | 10,463 |
| insufficient | 6 |

## Where a grade comes from (grade basis)

Every pair carries a `grade_basis`. It says who or what set the grade. In plain words there are four kinds.

### 1. Signed by the clinical lead

A physician (the clinical lead) reviewed the pair or the rule and signed it. This includes:

- pairs signed one by one,
- class rules signed once and applied to all pairs in the class (for example, medicines that prolong the QT interval),
- signed lowerings, where the lead decided a source grade was too high.

Table v1.0.3: **774 pairs**. By code: `rule_signed` 278, `rule_signed_net` 435, `policy_v_signed` 58, `v_signed_source` 3.

### 2. Regulator-stated

A regulator or an official label states the level. We use that level. Examples: French regulator guidance, the contraindication section of a product label.

Table v1.0.3: **991 pairs**. By code: `source_stated_regulator` 973, `source_stated_label_contra` 18.

### 3. Source-stated

The published interaction source gives the grade, and we keep it as it is. This is most of the table.

Table v1.0.3: **184,375 pairs**. Code: `source_stated`.

### 4. Drafted and accepted

No source gave a usable grade. The project's own review step drafted one. It is kept only after the project's checks accepted it. In some cases the clinical lead accepted it at a spot check.

Table v1.0.3: **1,408 pairs**. By code, three kinds of drafted grade: drafted (1,252), drafted above the source grade (138), drafted and accepted by the clinical lead (18).

The basis code names are labels from the table's own data. Read the group heading, not the code name, for the meaning. A letter "v" in a code stands for the clinical lead.

The four groups add up to all 187,548 pairs.

The `grade_basis` and a `signed` flag are on every alert in the API answer. They are audit codes, for a pharmacist or support person who asks "why this grade?". They are not for display to the prescriber: show the doctor the grade, the action and the action text. Do not hide the grade from the prescriber because the basis is "drafted".

## Signed pairs are protected

The clinical lead signed a set of 376 pairs (v1.0.3). Each has a **signed grade**.

The rule: **a signed pair must alert at its signed grade or higher.** Before a table is released, a test checks every signed pair. If one is missing, or alerts below its signed grade, the release **fails** and is not published.

Some signed pairs alert *higher* than signed, because a regulator states a higher level. For example, `amiodarone + domperidone` was signed major and is exported as contraindicated. These are listed in `signed_raised_by_regulator` in `RELEASE.json`. In v1.0.3 there are 59.

## Action kinds and action text

Each pair has an `action` kind. It tells the prescriber what to do.

| Action | Meaning |
|---|---|
| `avoid` | Do not use together. Choose another medicine. |
| `change_dose` | Change the dose of one medicine. |
| `cap_dose` | Do not go above a stated dose. |
| `separate_timing` | Give the medicines at different times. |
| `monitor` | Give, and watch the patient or a lab value. |
| `none` | No action recorded. |

For a `contraindicated` pair with action `none` or empty, the API answer sets `action` to `null` and `action_missing` to `true`. Show the grade and the drug names, and say the action needs pharmacist review. Do not invent an action. A `major` pair with no action gets `action: "review"` and the generic sentence below.

### Where the text comes from (`text_basis`)

`action_text` is the sentence shown to the prescriber. The `text_basis` column of the table says where it came from, and the answer repeats it. In table v1.0.4 the values are `source` (from the source), `v_signed` (signed), `generic`, `none` (no text) and the label of a reviewed draft. If the table has no label for a pair, the answer says `table`. Two kinds matter to the reader.

- **Table text:** the table has its own sentence for this pair (for example: "Do not give domperidone to patients on amiodarone; choose a non-QT-prolonging alternative.").
- **Generic text:** the table has no pair-specific sentence. A major pair then shows this fixed text:

  > Major interaction. Review before prescribing together.

The answer says which one was used in `text_basis`. Treat generic text as a real alert. It only means the sentence is not specific.

## Local forms rule

Many medicines act only where they are applied. An eye drop or a skin cream rarely interacts with an oral medicine. The table can store that as a **form condition** on a pair. Allowed conditions:

| `form_condition` | Meaning |
|---|---|
| (empty) | Alert for any form. |
| `oral_only` | Alert only for an oral item. |
| `solid_oral_only` | Alert only for a solid oral item. |
| `systemic_only` | Alert only for a systemic item. |
| `iv_only` | Alert only for an intravenous item. |

A list inside the table (`local_form_exceptions`) names local forms whose alert is **kept** for a specific partner. For example, timolol eye drops with verapamil still alert.

The rule for silencing a pair is strict:

> A pair is **silenced only when the local kind of the item is known AND every ingredient in the item acts locally.** In every other case the alert stays, with this note (and `form_known` is `false` when the service could not tell the form):
>
> `Applies if the medicine is taken by mouth or injection. Ignore for skin, eye or ear products.`

"The local kind is known" means one of:

1. the item came by formulary code or an exact formulary match,
2. the request gave a structured `form` or `route`, or
3. the free text contains a word from the fixed list (for example "eye drops", "cream").

Free text alone can leave the form unknown. So **send the formulary code, or a structured `form` and `route`, whenever you have them.** Free text alone keeps the alert.

A silenced pair is never lost. It appears in `suppressed_pairs` with its reason, for a pharmacist to see.

## How a new table is released

1. **Build.** The knowledge team builds the table from the source data and signs the clinical decisions.
2. **Gates.** Automatic checks run: every file matches its checksum, every signed pair alerts at its signed grade, and every action text matches its grade.
3. **Refute.** A reviewer who did not build the table tries to break it. They compare it with the previous table, check what changed, and write a short review. The release must say `refuted: true`. A table that fails is fixed and rebuilt. It is never published as is.
4. **Package.** The table is built into one `.ddipack` file with its sidecar `.sha256` and `RELEASE.json`.
5. **Publish.** The files are attached to a GitHub Release on a new tag named `table-<table-id>`. A table is never changed after it is published. A fix is a new table with a new id.

To use a new table, follow "Update the table" and "Roll back" in `docs/INSTALL.md`.

## Report a wrong grade

If a grade looks wrong, open an issue in the checker repository. Include:

1. **Both drug names**, as you sent them.
2. **The grade you saw** (and the grade you expected, with a reason if you have one).
3. **`table_id` and `engine_version`** from the API answer. They are on every answer.

Example issue text:

```
Drugs: <drug A> + <drug B>
Grade seen: <grade>
Expected: <grade>, because <reason>
table_id: ddi-table-v1.0.3-f7886242
engine_version: <engine_version from the answer>
```

Do not put patient names, IDs or other patient details in the issue. The two drug names and the version fields are enough to reproduce the answer.

If the grade is confirmed wrong, the fix ships as a new table.
