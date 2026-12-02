"""Build a ddipack-1 file from a DDI table folder.

    python3 -m ddipack.build --table data/tables/<table_id> --out dist/<table_id>.ddipack

Deterministic: same table folder + same builder commit -> byte-identical file.
"""
import argparse
import csv
import json
import os
import re
import sqlite3
import subprocess
import sys
import time

from .canon import table_digest, release_digest, overall_digest
from .pack import PACK_FORMAT, META_TABLES, PackError, _qi, sha256_file

PAGE_SIZE = 4096
ID_COLUMNS = {"mol_id", "mol_a", "mol_b", "product_id", "to_mol_id"}
_INT = re.compile(r"(0|-?[1-9][0-9]*)")
INT_MAX = 2 ** 63 - 1
RESERVED_COLUMNS = {"rowid", "oid", "_rowid_", "ord"}


def builder_commit():
    """git short sha of HEAD, plus '-dirty' when the working tree has uncommitted changes
    (tracked or untracked, ignored files excluded); 'unknown' outside git."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        r = subprocess.run(["git", "-C", here, "rev-parse", "--short=12", "HEAD"],
                           capture_output=True, text=True, timeout=10)
        c = r.stdout.strip()
        if r.returncode != 0 or not c:
            return "unknown"
        st = subprocess.run(["git", "-C", here, "status", "--porcelain"],
                            capture_output=True, text=True, timeout=30)
        if st.returncode != 0:
            return c + "-unknownstate"
        return c + ("-dirty" if st.stdout.strip() else "")
    except Exception:
        return "unknown"


def resolve_table_dir(p):
    """A folder, or a pointer file (STAGING/CURRENT: one line, a sibling table_id)."""
    if os.path.isdir(p):
        return p
    if os.path.isfile(p):
        with open(p, "r", encoding="utf-8") as f:
            tid = f.readline().strip()
        sib = os.path.join(os.path.dirname(os.path.abspath(p)), tid)
        if tid and os.path.isdir(sib):
            return sib
    raise PackError("table folder not found: %s" % p)


def _read_csv(path):
    with open(path, "r", encoding="utf-8", newline="") as f:
        rd = csv.DictReader(f)
        header = rd.fieldnames
        if not header:
            raise PackError("empty csv (no header): %s" % path)
        if len(set(header)) != len(header):
            raise PackError("duplicate column names in %s" % path)
        bad = [c for c in header if c.lower() in RESERVED_COLUMNS]
        if bad:
            raise PackError("%s: reserved column name(s) %s" % (path, ", ".join(bad)))
        rows = []
        for rec in rd:
            if None in rec or any(v is None for v in rec.values()):
                raise PackError("%s: row %d has a different cell count than the header"
                                % (path, rd.line_num))
            rows.append(tuple(rec[c] for c in header))
    return header, rows


def build(table, out, commit=None):
    tdir = resolve_table_dir(table)
    rel_path = os.path.join(tdir, "RELEASE.json")
    if not os.path.isfile(rel_path):
        raise PackError("no RELEASE.json in %s (incomplete release)" % tdir)
    with open(rel_path, "rb") as f:
        rel_bytes = f.read()
    rel_text = rel_bytes.decode("utf-8")
    rel = json.loads(rel_text)
    table_id = rel.get("table_id")
    if not table_id:
        raise PackError("RELEASE.json has no table_id")
    base = os.path.basename(os.path.abspath(tdir))
    if base.startswith("ddi-table-") and base != table_id:
        raise PackError("folder name %s != RELEASE.json table_id %s" % (base, table_id))
    want = rel.get("sha256")
    if not isinstance(want, dict) or not want:
        raise PackError("RELEASE.json has no sha256 map")
    csvs = sorted(n for n in os.listdir(tdir) if n.endswith(".csv"))
    # verify BEFORE building: every listed file present + matching, no unlisted csv
    for fn in sorted(want):
        p = os.path.join(tdir, fn)
        if not os.path.isfile(p):
            raise PackError("listed in RELEASE.json but missing: %s" % fn)
        got = sha256_file(p)
        if got != want[fn]:
            raise PackError("sha256 mismatch for %s: RELEASE.json %s, file %s" % (fn, want[fn], got))
    extra = [n for n in csvs if n not in want]
    if extra:
        raise PackError("csv files not covered by RELEASE.json sha256: %s" % ", ".join(extra))
    reserved = {m.lower() for m in META_TABLES} | {"release.json"}
    for n in csvs:
        if n[:-4].lower() in reserved:
            raise PackError("csv name collides with a pack metadata table: %s" % n)
        if "\t" in n or "\n" in n or "\r" in n:
            raise PackError("csv name contains a tab/newline: %r" % n)

    out = os.path.abspath(out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".tmp"
    for p in (tmp, tmp + "-journal", tmp + "-wal", tmp + "-shm"):
        if os.path.exists(p):
            os.remove(p)
    db = sqlite3.connect(tmp, isolation_level=None)
    try:
        db.execute("PRAGMA page_size=%d" % PAGE_SIZE)
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA synchronous=OFF")
        db.execute("PRAGMA encoding='UTF-8'")
        db.execute("BEGIN")
        counts = {}
        digests = {}
        for fn in csvs:
            header, rows = _read_csv(os.path.join(tdir, fn))
            types = []
            for i, c in enumerate(header):
                isint = c in ID_COLUMNS and all(_INT.fullmatch(r[i]) for r in rows)
                if isint and any(abs(int(r[i])) > INT_MAX for r in rows):
                    raise PackError("%s: id value in column %s does not fit a 64-bit integer" % (fn, c))
                types.append("INTEGER" if isint else "TEXT")
            digests[fn[:-4]] = table_digest(fn[:-4], header, rows)
            db.execute("CREATE TABLE %s (ord INTEGER PRIMARY KEY, %s)" % (
                _qi(fn[:-4]), ", ".join("%s %s NOT NULL" % (_qi(c), t) for c, t in zip(header, types))))
            ins = "INSERT INTO %s VALUES (NULL,%s)" % (_qi(fn[:-4]), ",".join("?" * len(header)))
            conv = [t == "INTEGER" for t in types]
            if any(conv):
                rows = [tuple(int(v) if k else v for v, k in zip(r, conv)) for r in rows]
            db.executemany(ins, rows)   # file order == the schema's stated sort order
            counts[fn] = len(rows)
        db.execute("CREATE TABLE release (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID")
        db.execute("INSERT INTO release VALUES ('RELEASE.json', ?)", (rel_text,))
        digests["RELEASE.json"] = release_digest(rel_text)
        content = overall_digest(table_id, digests)
        db.execute("CREATE TABLE source_files (file TEXT PRIMARY KEY, sha256 TEXT NOT NULL, "
                   "rows INTEGER NOT NULL, content_sha256 TEXT NOT NULL) WITHOUT ROWID")
        db.executemany("INSERT INTO source_files VALUES (?,?,?,?)",
                       [(fn, want[fn], counts[fn], digests[fn[:-4]]) for fn in csvs])
        db.execute("CREATE TABLE pack_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID")
        db.executemany("INSERT INTO pack_meta VALUES (?,?)", sorted([
            ("pack_format", PACK_FORMAT),
            ("table_id", table_id),
            ("content_sha256", content),
            ("built_ist", str(rel.get("created_ist", ""))),
            ("builder_commit", commit if commit is not None else builder_commit()),
        ]))
        db.execute("COMMIT")
        db.execute("VACUUM")
    except BaseException:
        db.close()
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    db.close()
    os.replace(tmp, out)
    digest = sha256_file(out)
    with open(out + ".sha256", "w", encoding="utf-8", newline="\n") as f:
        f.write("file_sha256 %s\ncontent_sha256 %s\n" % (digest, content))
    return {"out": out, "table_id": table_id, "sha256": digest, "content_sha256": content, "size": os.path.getsize(out),
            "counts": counts}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m ddipack.build")
    ap.add_argument("--table", required=True, help="table folder (or STAGING/CURRENT pointer file)")
    ap.add_argument("--out", required=True, help="output .ddipack path")
    ap.add_argument("--builder-commit", default=None, help="override the recorded builder commit")
    a = ap.parse_args(argv)
    t0 = time.perf_counter()
    try:
        r = build(a.table, a.out, a.builder_commit)
    except PackError as e:
        print("REFUSED: %s" % e, file=sys.stderr)
        return 2
    print("built %s  table_id=%s  size=%d  file_sha256=%s  content_sha256=%s  %.2fs" % (
        r["out"], r["table_id"], r["size"], r["sha256"], r["content_sha256"], time.perf_counter() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
