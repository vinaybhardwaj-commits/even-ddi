"""Canonical content hash of a table (the table's identity, independent of SQLite bytes).

per table:  sha256( json([name, [columns]]) "\\n"  then one compact-json list of the
            row's string cells per line, in stored (file) order )
overall:    sha256( "ddipack-content-1\\n" table_id "\\n"  then "<name>\\t<digest>\\n" for every
            table name sorted, including the pseudo-entry "RELEASE.json" = sha256 of its text )
All values are the strings csv.DictReader gives for the folder file.
"""
import hashlib
import json

CONTENT_VERSION = "ddipack-content-1"


def _line(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":")).encode("ascii") + b"\n"


def table_digest(name, columns, rows):
    """rows: iterable of sequences of str, in stored order."""
    h = hashlib.sha256()
    h.update(_line([name, list(columns)]))
    for r in rows:
        h.update(_line(list(r)))
    return h.hexdigest()


def release_digest(release_text):
    return hashlib.sha256(release_text.encode("utf-8")).hexdigest()


def overall_digest(table_id, digests):
    """digests: {table name (no .csv): hex}, with the 'RELEASE.json' entry included."""
    h = hashlib.sha256()
    h.update((CONTENT_VERSION + "\n" + table_id + "\n").encode("utf-8"))
    for k in sorted(digests):
        h.update(("%s\t%s\n" % (k, digests[k])).encode("utf-8"))
    return h.hexdigest()


def content_digests(src):
    """(overall, per-table dict) for any source (Pack or FolderSource)."""
    per = {}
    for fn in src.names():
        cols = src.columns(fn)
        per[fn[:-4]] = table_digest(fn[:-4], cols, (tuple(r[c] for c in cols) for r in src.rows(fn)))
    per["RELEASE.json"] = release_digest(src.release_text)
    return overall_digest(src.table_id, per), per
