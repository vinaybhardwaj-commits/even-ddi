# The interaction table

**Who this is for:** a pharmacist who must know what the checker knows, and whoever downloads or updates the table.
**What you will have:** table v1.1.4b downloaded and checked, the meaning of its contents, and a way to report a wrong grade.

Version 1.0.0 is for integration and testing, not for live prescribing. Read [KNOWN-ISSUES.md](../KNOWN-ISSUES.md) first.

Commands were run on Linux. On macOS: **not yet tested** (use `shasum -a 256` where a command says `sha256sum`; macOS ships the older shell bash 3.2). On Windows: **not yet tested**.

Contents: [Words](#words-used-here) · [refuted](#what-refuted-means) · [Get and check](#get-the-table-and-check-it) · [Contents of the table](#what-the-table-holds) · [Grades](#the-grades) · [Where grades come from](#where-a-grade-comes-from-grade-basis) · [Signed pairs](#signed-pairs-are-protected) · [Actions](#action-kinds-and-action-text) · [Forms](#local-forms-rule) · [New tables](#how-a-new-table-is-released) · [Wrong grade](#report-a-wrong-grade) · [Troubleshooting](#troubleshooting) · [File layout](#the-file-layout-ddipack-1)

## Words used here

| Word | Meaning |
|---|---|
| Table | The data the checker looks things up in. One release is one fixed set of data. |
| Pair | Two ingredients and what the table says about them together. |
| Molecule | One active drug ingredient. |
| Grade | How serious the interaction is. |
| Checksum (SHA-256) | A 64-character fingerprint of a file or of its contents. If anything changes, it changes. |
| Pin | The checksum you give the service, so that it refuses any other table. |
| Sidecar | The small `.sha256` file beside the table. It holds the checksums. |
| Release | The files published together on GitHub under one tag (a name for that version). |
| `RELEASE.json` | The table's description file: counts, checksums and the review flag. JSON is a text format for structured data. |
| EMR | The electronic medical record system where prescriptions are written. |
| Clinical lead | The physician who decides and signs the clinical rules. |

## What `refuted` means

`RELEASE.json` holds one flag called `refuted`. **The name reads backwards, so read this carefully.**

| Value | Meaning |
|---|---|
| `true` | Someone who did not build the table tried to prove it wrong, did not succeed, **and that result is written into the table file.** This is the good value. |
| `false` | The table file records no passed review. It does **not** mean that the table was proven wrong. It also does not show that it was checked. |

**Table v1.1.4b, the table of v1.0.1, reports `refuted: false`.** The field is written when the table is built. Its review was done separately, after the build, and passed. You cannot confirm that from the file itself: the `refutation` line inside it still says the review is pending.

What this means for you:

- Use table v1.1.4b for integration and testing only.
- A table meant for live prescribing must show `refuted: true`.
- **The software does not enforce this.** The service starts and answers with a `false` table. It shows the value in its first line of output, in `/v1/health` and in every check answer. Your monitoring must look at it.
- `refuted: true` would not mean that every grade is right. [KNOWN-ISSUES.md](../KNOWN-ISSUES.md) lists known errors.

## Get the table and check it

A table is not stored in git (the tool that holds the code). Each table is published as files on a GitHub Release. The tag is `table-<table-id>`. For the current table it is `table-ddi-table-v1.1.4b-2933a696`.

| File | What it is |
|---|---|
| `ddi-table-v1.1.4b-2933a696.ddipack` | The whole table in one file, 56 MiB (59.1 MB). The service loads this. |
| `ddi-table-v1.1.4b-2933a696.ddipack.sha256` | The sidecar. |
| `RELEASE.json` | The description of the release. |

You need `curl`, Python 3.10 or newer, and a clone (your own copy) of the checker repository: [INSTALL.md](INSTALL.md), steps A1 and A2. Run every command from the top folder of the clone, in one terminal window.

**1. Download.**

```bash
mkdir -p "$HOME/ddi-guide/tables"
B=https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/table-ddi-table-v1.1.4b-2933a696
for f in ddi-table-v1.1.4b-2933a696.ddipack ddi-table-v1.1.4b-2933a696.ddipack.sha256 RELEASE.json; do
  curl -fsSL -o "$HOME/ddi-guide/tables/$f" "$B/$f"
done
export T="$HOME/ddi-guide/tables/ddi-table-v1.1.4b-2933a696.ddipack"
export PIN=d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb
ls "$HOME/ddi-guide/tables"
```

You should see:

```text
RELEASE.json
ddi-table-v1.1.4b-2933a696.ddipack
ddi-table-v1.1.4b-2933a696.ddipack.sha256
```

**2. Check the download.**

```bash
sha256sum "$T" | cut -d' ' -f1
cat "$T.sha256"
```

```text
5dccd0fd903adbbe141d3f8be134ecd991b2c1b74abcb7a66465bcc8234ea435
file_sha256 5dccd0fd903adbbe141d3f8be134ecd991b2c1b74abcb7a66465bcc8234ea435
content_sha256 d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb
```

On macOS, use this for the first line (**not yet tested**): `shasum -a 256 "$T" | cut -d' ' -f1`.

The first line must equal the `file_sha256` value. If not, download again. `content_sha256` is the checksum of the table's rows. It says *which table this is*. It must equal your `PIN`. Take the pin from the release page or this guide, not only from the sidecar: someone who replaces the table can replace the sidecar too.

**3. Check the contents** (reads every row; allow about 10 seconds).

```bash
python3 -c '
import os, ddipack
p = ddipack.open(os.environ["T"])
print(p.table_id)
print("refuted:", p.release["refuted"])
print("rows match checksums:", p.verify(full=True, expected_content_sha256=os.environ["PIN"]))'
```

```text
ddi-table-v1.1.4b-2933a696
refuted: False
rows match checksums: True
```

## What the table holds

```bash
python3 -c '
import json, os
r = json.load(open(os.path.expanduser("~/ddi-guide/tables/RELEASE.json")))
print(r["table_id"], r["created_ist"], "refuted:", r["refuted"])
c = r["counts"]
for k in ("pairs", "molecules", "brands", "formulary_items", "signed"):
    print(k, c[k])
for g in ("contraindicated", "major", "moderate", "minor", "insufficient"):
    print(" ", g, c["by_grade"][g])'
```

```text
ddi-table-v1.1.4b-2933a696 2026-12-03T14:15:00+05:30 refuted: False
pairs 191776
molecules 6510
brands 255481
formulary_items 2615
signed 411
  contraindicated 474
  major 40160
  moderate 138444
  minor 12692
  insufficient 6
```

- One row for each pair. A with B is the same row as B with A.
- Each row has a grade, an action kind, and often an **action text**: the words shown to the prescriber. Some rows have a short explanation of the mechanism.
- Grades are fixed in the table. The service never raises or lowers one while it runs.
- **A pair with no row means "no data", not "safe".**
- The same ingredient on two lines is a duplicate. It is not a row. The service reports it separately.
- The formulary items (a formulary is a hospital's list of medicines with item codes) come from one hospital's formulary. Send item codes only if yours is the loaded one.

## The grades

| Grade | Meaning | What your system should do | Pairs in v1.1.4b |
|---|---|---|---|
| `contraindicated` | Do not give together. | Hard stop. The doctor types a reason to continue; store it. | 474 |
| `major` | Serious. Needs a clinician's decision. | Pop-up the doctor must acknowledge. | 40,160 |
| `moderate` | Often managed with monitoring. | Notice that does not interrupt. | 138,444 |
| `minor` | Small effect. | Hidden unless asked for. Never in `alerts`. | 12,692 |
| `insufficient` | The sources support no grade. | Never alerts. Listed in `suppressed_pairs`. | 6 |

`RELEASE.json` lists `minor` among its `alerting_grades`. The service still keeps `minor` out of `alerts`: you get it in `information`, when you ask.

## Where a grade comes from (grade basis)

Every pair has a `grade_basis`: a code that says who or what set the grade. This command groups the codes into four kinds:

```bash
python3 -c '
import json, os
c = json.load(open(os.path.expanduser("~/ddi-guide/tables/RELEASE.json")))["counts"]["by_basis"]
g = {"clinical lead": 0, "regulator or label": 0, "published source": 0, "drafted": 0}
for code, n in c.items():
    if code.startswith(("rule_signed", "policy_v_signed", "v_signed")): k = "clinical lead"
    elif code in ("source_stated_regulator", "source_stated_label_contra"): k = "regulator or label"
    elif code == "source_stated": k = "published source"
    else: k = "drafted"
    g[k] += n
for k, n in g.items(): print(k, n)
print("total", sum(g.values()))'
```

```text
clinical lead 1233
regulator or label 901
published source 184427
drafted 5215
total 191776
```

| Kind | What it means |
|---|---|
| Clinical lead | Signed by the clinical lead (pair by pair, or as a rule for a whole group of drugs), or decided on the clinical lead's delegated authority. |
| Regulator or label | A medicines regulator or an official product label states the level. |
| Published source | A published interaction source gives the grade and it is kept. This is most of the table. |
| Drafted | No source gave a usable grade, or the draft was higher than the source. The project drafted the grade, and kept it only after its own checks. A few were accepted by the clinical lead at a spot check. |

The code `evidence_panel` means: evidence panel, quotes verified. An AI model panel set the grade, its quotes were checked against the sources, and no clinician has accepted it. Count it as drafted. The quotes and links ship in a file beside the table.

The code itself is for a pharmacist or support person who asks "why this grade?". Do not show it to the prescriber. A "drafted" basis is no reason to hide an alert.

### What changed since v1.0.5

Compared with table v1.0.5: 4,210 pairs were added, 94 are no longer there and 38 changed grade. **No grade was lowered.** The table also holds more brand products and formulary items (255,481 and 2,615, up from 253,973 and 2,174) and more molecules (6,510, up from 6,494). The last step to v1.1.4b added brand ingredient rows and five names, and changed no pair. Because medicine names are read differently, the same line can answer differently than with v1.0.5: some lines are now read, and a few that were read are now listed as not checked. Test your own names again.

## Signed pairs are protected

The clinical lead signed a set of 411 pairs, each with a grade. The rule: **a signed pair must alert at its signed grade or higher.** This command checks it in your copy:

```bash
python3 -c '
import os, sqlite3
db = sqlite3.connect("file:%s?mode=ro&immutable=1" % os.environ["T"], uri=True)
rank = {"contraindicated": 3, "major": 2, "moderate": 1, "minor": 0}
rows = db.execute("""select s.signed_grade, p.grade from signed_set s
                     left join pairs p on p.mol_a = s.mol_a and p.mol_b = s.mol_b""").fetchall()
low = sum(1 for s, g in rows if rank.get(g, -1) < rank[s])
high = sum(1 for s, g in rows if rank.get(g, -1) > rank[s])
print("signed pairs:", len(rows), "| below signed grade:", low, "| above signed grade:", high)'
```

```text
signed pairs: 411 | below signed grade: 0 | above signed grade: 57
```

Some signed pairs alert higher than signed, because a regulator states a higher level. `RELEASE.json` lists them under `signed_raised_by_regulator`.

## Look up one pair

Useful before you report a grade. Names must be the table's ingredient names in lower case (for example `acetaminophen` for paracetamol).

```bash
python3 -c '
import os, sqlite3, sys
db = sqlite3.connect("file:%s?mode=ro&immutable=1" % os.environ["T"], uri=True)
a, b = sys.argv[1:3]
q = "select name_a, name_b, grade, signed, action, action_text from pairs where (name_a=? and name_b=?) or (name_a=? and name_b=?)"
rows = db.execute(q, (a, b, b, a)).fetchall()
for r in rows: print(" | ".join(r))
if not rows: print("no row: no data, which is not the same as safe")' amiodarone domperidone
```

```text
amiodarone | domperidone | contraindicated | true | avoid | Avoid the combination; choose an alternative
```

The columns are: first drug, second drug, grade, signed, action kind, action text.

## Action kinds and action text

| `action` in the answer | Meaning |
|---|---|
| `avoid` | Do not use together, or only as the text allows. |
| `change_dose` | Change the dose of one medicine. |
| `cap_dose` | Do not go above a stated dose. |
| `separate_timing` | Give the medicines at different times. |
| `monitor` | Give, and watch the patient or a blood test. |
| `review` | No specific action. A pharmacist should review. |
| `none` or empty | No action recorded. |

In v1.1.4b all 474 contraindicated pairs have the action `avoid`. If a later table holds a contraindicated pair with no action, the answer sets `action_missing` to `true`: say a pharmacist must review, and do not invent an action.

Of the 40,160 major pairs, 37,613 have no sentence of their own. They have the action `review` and this text:

> Major interaction. Review before prescribing together.

It is still a real major interaction. The `text_basis` field (an audit code) records where each text came from. `generic` means the standard sentence above.

## Local forms rule

Many medicines act only where they are put: an eye drop or a skin cream. Two separate things in the table deal with this.

**1. A form condition on a pair** limits which forms the pair applies to.

| `form_condition` | Meaning | Pairs in v1.1.4b |
|---|---|---|
| empty | Any form. | 191,327 |
| `systemic_only` | Only a form that reaches the whole body. | 416 |
| `oral_only` | Only a form taken by mouth. | 16 |
| `iv_only` | Only a form given into a vein. | 11 |
| `solid_oral_only` | Only a tablet, capsule or other solid taken by mouth. | 6 |

If the service cannot tell the form, it keeps the alert and adds a note.

**2. The local rule.** The service sets a pair aside only when it **knows** the product is local **and every ingredient** in it acts locally. It knows from a formulary code or exact formulary item, from a confirmed `form` or `route` in the request, or from a clear word such as "eye drops" or "cream". The table also lists exceptions that keep an alert, such as timolol eye drops with verapamil.

A pair set aside appears in `suppressed_pairs`, for a pharmacist to read. Send `form` and `route` only when the prescriber confirmed them: a wrong one can hide a real alert. See [API.md](API.md#local-products-eye-drops-creams-gels).

## How a new table is released

1. **Build.** The table is built from the source data and the clinical decisions.
2. **Automatic checks.** Among them: files match their checksums, and signed pairs alert at their signed grade or higher.
3. **Independent review.** Someone who did not build the table tries to prove it wrong. A table that fails is fixed and built again.
4. **Record the result.** A table for live prescribing must show `refuted: true`. Table v1.1.4b shows `false`: see [What `refuted` means](#what-refuted-means).
5. **Publish.** The files go on a GitHub Release with a new tag. A published table is not edited. A fix is a new table with a new id.

To change or go back to a table, follow "Update the table" and "Roll back" in [INSTALL.md](INSTALL.md).

## Report a wrong grade

Open an issue in the checker repository on GitHub, or use the contact the release owner gave you. **The repository is public: anyone can read an issue.** Include:

1. Both drug names, as you sent them.
2. The grade you saw, and the grade you expected, with your reason.
3. `table_id` and `engine_version` from the answer.

```text
Drugs: <drug A> + <drug B>
Grade seen: <grade>
Expected: <grade>, because <reason>
table_id: ddi-table-v1.1.4b-2933a696
engine_version: 1.0.1
```

Never include patient names, ids or other patient details. A confirmed error is fixed in a new table.

## Troubleshooting

| What you see | Likely cause | What to do |
|---|---|---|
| `curl: (22) The requested URL returned error: 404` | A wrong tag or file name. | Copy step 1 exactly. |
| `ModuleNotFoundError: No module named 'ddipack'` | You are not in the top folder of the clone. | `cd` there and run again. |
| `KeyError: 'T'` or `KeyError: 'PIN'` | A new terminal window. | Run the `export` lines of step 1 again. |
| `VerifyError: missing sidecar: ...` | The `.sha256` file is not beside the table. | Download it into the same folder. |
| `VerifyError: file sha256 mismatch for ...` | The table file is damaged or was changed. | Download both files again. |
| `PackError: not a ddipack file: ... (database disk image is malformed)` (step 3) | The download was cut short. `scripts/run.sh` reports a sha256 mismatch for the same file. | Download both files again. |
| `VerifyError: content_sha256 ... is not the expected ...` | This is not the table your pin names. | Check the table and the pin. Do not just copy the new value. |
| `PackError: no such pack file: ...` (the service says `no such table folder or pack`) | The path is wrong. | Check `T`. |
| `refuted: False` | Expected for v1.1.4b. | Testing only. See [What `refuted` means](#what-refuted-means). |

## The file layout (`ddipack-1`)

This part is for a programmer who wants to read the table from another language. You need SQLite 3 (a database kept in one file) and SHA-256.

### The container

- The file is a SQLite 3 database. Its first 16 bytes are `SQLite format 3` and a zero byte.
- Text is UTF-8. The page size is 4096. Open it read-only.
- `pack_meta.pack_format` is `ddipack-1`. Stop on any other value.

### The tables inside

| Database table | Holds |
|---|---|
| `aliases`, `brand_ingredients`, `brands`, `class_rules`, `formulary_items`, `interaction_links`, `local_form_exceptions`, `molecules`, `non_drug_terms`, `pairs`, `signed_set` | The data, one for each original data file (`.csv`, a comma-separated text file). |
| `release` | Columns `key`, `value`. One row: `RELEASE.json` and its full text. |
| `pack_meta` | Columns `key`, `value`: `pack_format`, `table_id`, `content_sha256`, `built_ist` (build time), `builder_commit` (ignore). |
| `source_files` | Columns `file`, `sha256` (of the original file), `rows`, `content_sha256` (the digest below). |

### A data table

- The first column, `ord`, is a row number and not data. Leave it out, and read rows in `ord` order.
- Every cell is text. An empty cell is the empty string.
- The columns `mol_id`, `mol_a`, `mol_b`, `product_id` and `to_mol_id` are stored as whole numbers when all their values are. Turn them back into plain decimal text.
- A table can be empty (`class_rules` and `interaction_links` are, in v1.1.4b).

### How `content_sha256` is computed

A digest is the SHA-256 of a stream of bytes, written in lower-case hex (digits 0-9 and a-f).

1. **For each data table:** first a line holding a JSON list of two things, the table name and the list of column names (without `ord`). Then one line for each row: a JSON list of its cells as text. Each line ends with a newline byte. The JSON has no spaces. Every character from number 127 upward is written as `\uXXXX` in lower-case hex (two of these for characters above U+FFFF). Quote, backslash and control characters use the usual JSON escapes. `/` is not escaped.
2. **For `RELEASE.json`:** the SHA-256 of its text from the `release` table, as UTF-8 bytes.
3. **Overall:** sort the table names plus the name `RELEASE.json` by character code. Hash the text `ddipack-content-1`, newline, the `table_id`, newline. Then for each name: the name, a tab, its digest, a newline.

`file_sha256` is simply the SHA-256 of the whole file. Another build of the same rows can have a different `file_sha256`; `content_sha256` stays the same.

### A reader in another way

This program uses none of the checker's code. Python's `json.dumps` with these settings writes the JSON form described above.

```bash
cat > "$HOME/ddi-guide/read_pack.py" <<'PY'
import hashlib, json, sqlite3, sys
path = sys.argv[1]
db = sqlite3.connect("file:%s?mode=ro&immutable=1" % path, uri=True)
meta = dict(db.execute("select key, value from pack_meta"))
assert meta["pack_format"] == "ddipack-1"
files = {f[:-4]: d for f, d in db.execute("select file, content_sha256 from source_files")}
line = lambda x: (json.dumps(x, separators=(",", ":"), ensure_ascii=True) + "\n").encode()
digests = {}
for name in files:
    cur = db.execute('select * from "%s" order by ord' % name)
    h = hashlib.sha256(line([name, [c[0] for c in cur.description][1:]]))
    for row in cur:
        h.update(line([str(v) for v in row[1:]]))
    digests[name] = h.hexdigest()
text = db.execute("select value from release where key='RELEASE.json'").fetchone()[0]
digests["RELEASE.json"] = hashlib.sha256(text.encode()).hexdigest()
total = "ddipack-content-1\n%s\n" % meta["table_id"]
total += "".join("%s\t%s\n" % (n, digests[n]) for n in sorted(digests))
content = hashlib.sha256(total.encode()).hexdigest()
side = dict(l.split() for l in open(path + ".sha256"))
print("table digests matching:", sum(digests[n] == files[n] for n in files), "of", len(files))
print("content_sha256:", content)
print("equals pack_meta and sidecar:", content == meta["content_sha256"] == side["content_sha256"])
print("file_sha256 equals sidecar:", hashlib.sha256(open(path, "rb").read()).hexdigest() == side["file_sha256"])
PY
python3 "$HOME/ddi-guide/read_pack.py" "$T"
```

```text
table digests matching: 15 of 15
content_sha256: d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb
equals pack_meta and sidecar: True
file_sha256 equals sidecar: True
```

A reader should refuse the table if any of these checks fails, or if `content_sha256` differs from your pin.

### Fields of `RELEASE.json`

| Field | Meaning |
|---|---|
| `table_id` | The table's name. Every answer carries it. |
| `schema` | The layout of the data: `DDI-TABLE-SCHEMA-v1`. |
| `created_ist` | Build time, India time. |
| `refuted`, `refutation` | The review flag and a one-line note. See [above](#what-refuted-means). |
| `counts` | Numbers of pairs, molecules, brands, formulary items and signed pairs; pairs by grade and by basis code. |
| `alerting_grades`, `insufficient` | Notes on which grades can be reported. |
| `basis_vocab`, `form_condition_vocab`, `text_basis_by_grade` | Explanations and counts for the audit codes. |
| `signed_raised_by_regulator` | Signed pairs exported higher than signed. |
| `diff_vs_previous`, `patch` | What changed from the table before, and how. |
| `sha256` | Checksum of each source data file. |
| `build_hash`, `kb_version`, `merge_commit`, `merge_build_hash`, `merge_dir`, `actiongate` | Build records. You can ignore them. |
