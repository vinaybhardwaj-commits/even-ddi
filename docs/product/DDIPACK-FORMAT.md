# DDIPACK format (`ddipack-1`)

One versioned, single-file form of a DDI table release (`DDI-TABLE-SCHEMA-v1`). The checker loads ONE file, not a folder. Pure Python 3 stdlib (`sqlite3`, `csv`, `json`, `hashlib`); no network, no model.

## File
- Name: `<table_id>.ddipack`, e.g. `ddi-table-v0.95-ab2a6434.ddipack`, plus sidecar `<table_id>.ddipack.sha256`, two lines:
  ```
  file_sha256 <hex of the .ddipack bytes>
  content_sha256 <hex, the table's identity, see below>
  ```
- It is a SQLite 3 database (page size 4096, UTF-8, VACUUMed, no journal/WAL).
- One table per schema CSV, named like the file without `.csv` (`pairs`, `molecules`, `brands`, ...), with the CSV's columns in the CSV's order. Cells are TEXT exactly as in the CSV (empty cell = `''`, never NULL). Id columns (`mol_id`, `mol_a`, `mol_b`, `product_id`, `to_mol_id`) are INTEGER when every value is a canonical integer, so they round-trip as the same string. Each table has an explicit first column `ord INTEGER PRIMARY KEY` (1,2,3.. in CSV order, the schema's stated sort); readers use `ORDER BY ord` and never expose it. CSV file names may not be `release`, `pack_meta`, `source_files` or `RELEASE.json` (any case) or contain a tab/newline. CSVs may not have a column named `rowid`, `oid`, `_rowid_` or `ord`, and an id value outside 64-bit range is refused.
- `release(key, value)`: row `RELEASE.json` = the file's text verbatim.
- `source_files(file, sha256, rows, content_sha256)`: sha256 of each source CSV (already checked against RELEASE.json before building), its row count and its per-table content digest.
- `pack_meta(key, value)`: `pack_format` = `ddipack-1`, `table_id`, `built_ist` (= RELEASE.json `created_ist`), `content_sha256` (below), `builder_commit` (git short sha of the builder, `-dirty` appended when the working tree had uncommitted changes, `unknown` outside git; metadata only).

## Build
`python3 -m ddipack.build --table data/tables/<table_id> --out dist/<table_id>.ddipack` (`--table` may also be a pointer file such as `data/tables/STAGING`).
Refuses (exit 2, no output file) when: RELEASE.json is missing, a listed file is missing or its sha256 differs, a CSV is not listed in RELEASE.json, a row's cell count differs from the header, or the folder name (if `ddi-table-*`) differs from `table_id`.

## Identity: content_sha256 (not the file sha)
`content_sha256` is computed over the stored data, not the SQLite bytes (`ddipack/canon.py`):
- per table: sha256 of `json([name, columns])` + `\n`, then one compact JSON list of the row's string cells per line, in stored order;
- overall: sha256 of `ddipack-content-1\n<table_id>\n` then `<name>\t<digest>\n` for every table name sorted, including a pseudo-entry `RELEASE.json` (sha256 of its text).
The same `table_id` always has the same `content_sha256`, whatever the builder commit or SQLite version. The knowledge side can compute it from the CSV folder (`ddipack.canon.content_digests(ddipack.source(folder))`), so a client can compare a pack with the published table, not just with itself. Changing any cell, column name, row order or RELEASE.json changes the recomputed value, so a pack whose rows were edited fails `verify()` unless the attacker also rewrites the stored/sidecar `content_sha256` — which is why the value must be pinned outside the pack (see Deployment). The pack and its sidecar protect against corruption and mistakes, not against someone who can rewrite both files.

The FILE sha256 is not stable: it also depends on `builder_commit` (stored in the file) and on the SQLite library version that wrote it (3.37.2 here). Rebuilding with another commit or SQLite gives a different file sha for the same table. Use the file sha only to detect corruption in transit; use `content_sha256` to say which table it is.

Deterministic: no clock is read; the same folder, builder commit and SQLite version give a byte-identical file and sidecar (`--builder-commit` pins the commit).

## Versioning
- `pack_format` is the container version (`ddipack-1`); readers refuse anything else. Additive changes keep `-1`; a layout change becomes `ddipack-2`.
- The data version is the `table_id` (`ddi-table-v<MAJOR>.<MINOR>-<build_hash8>`). It is in the file name, in `pack_meta.table_id` and inside `RELEASE.json`; the reader refuses a file where the last two differ. Every service response should carry it.

## Reading
```python
import ddipack
p = ddipack.open("ddi-table-v0.9-6d1dfe31.ddipack")   # read-only: ?mode=ro&immutable=1
p.table_id; p.release                                   # str; dict (RELEASE.json)
for row in p.rows("pairs"): ...                         # dicts == csv.DictReader of the folder file
p.verify()                                              # file sha + recomputed content_sha256 vs sidecar and pack_meta; True or raises VerifyError
p.verify(full=False)                                    # file sha only (fast)
s = ddipack.source(path_or_dir)                         # packs: content_sha256 recomputed and checked; folders: file sha256s checked (verify=False skips). Same .table_id/.release/.rows(name) for a folder, a pointer file or a pack
```
Writes fail (`attempt to write a readonly database`). `rows()` accepts `pairs` or `pairs.csv`.

## How a client verifies a pack
1. `pack.verify(full=False)`: file sha256 equals the sidecar, and the sidecar's `content_sha256` equals `pack_meta`. Fast (0.15 s on 52 MB); catches corruption in transit.
2. `pack.verify()`: also recomputes `content_sha256` from the stored rows and requires it to equal the sidecar and `pack_meta`. About 7 s on the 185,790-pair table.
3. `pack.verify(expected_content_sha256=X)` / `ddipack.source(path, expected_content_sha256=X)`: additionally requires the pack's content to be X. With `verify=False`, `source()` only compares X with the value stored in the pack (no recompute).
4. `pack.table_id` equals the id in the file name and the id the client was told to run; `pack.release["refuted"]` is false for production; `pack.release["counts"]` equals `pack.count(name)` per file. `pack.source_sha256()` is only a copy of `release["sha256"]` (the source CSV hashes); it does not check the stored rows.

## Deployment rule
a. At deploy: `pack.verify(full=True, expected_content_sha256=X)`, with X taken from the published table folder (`ddipack.canon.content_digests(ddipack.source(folder))[0]`), not from the pack or its sidecar.
b. The service config pins `content_sha256` (and optionally `file_sha256`) for its `table_id` and refuses to start when the pack differs (`ddipack.source(path, expected_content_sha256=pinned)`; at start-up `verify(full=False)` plus the pinned comparison is enough if the 7 s recompute is too slow).
c. The pack directory is not writable by the service user (the pack is opened `immutable=1`, so nothing at runtime should ever change it).
