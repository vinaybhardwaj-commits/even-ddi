"""The Data Requisite (DR) overlay as a ddipack-1 file: shipped, checked and pinned like the V4/V5/V6 data packs.

    <table_id>.ddipack + <table_id>.ddipack.sha256 ("file_sha256 <hex>" and "content_sha256 <hex>")

One table, `pairs`: one row per molecule pair (mol_a < mol_b) the overlay may act on. Columns are in COLUMNS.
RELEASE.json (kind "dr-overlay") records the table pack the overlay was built against (table_content_sha256):
engine.dr_overlay refuses an overlay built against another table.
"""
import csv
import hashlib
import json
import os
import tempfile

from .build import build
from .pack import Pack, PackError, VerifyError, sha256_file

KIND = "dr-overlay"
PREFIX = "ddi-droverlay-"
COLUMNS = ("mol_a", "mol_b", "name_a", "name_b", "grade", "kind", "table_grade", "dr_severity", "dr_advice",
           "dr_entries", "dr_severity_counts", "inconsistent")
KINDS = ("raise", "new", "info")


def _text(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def write(rows, out_dir, period, meta):
    """rows: list of dicts with COLUMNS keys (str/int values) -> pack in out_dir named
    ddi-droverlay-<period>-<hash8>.ddipack. Deterministic. meta: extra RELEASE.json entries (counts, pins)."""
    rows = sorted(rows, key=lambda r: (int(r["mol_a"]), int(r["mol_b"])))
    with tempfile.TemporaryDirectory() as t:
        p = os.path.join(t, "pairs.csv")
        with open(p, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(COLUMNS)
            for r in rows:
                w.writerow([str(r[c]) for c in COLUMNS])
        sums = {"pairs.csv": sha256_file(p)}
        ident = hashlib.sha256(_text([sorted(sums.items()), meta]).encode("utf-8")).hexdigest()
        table_id = "%s%s-%s" % (PREFIX, period, ident[:8])
        folder = os.path.join(t, table_id)
        os.mkdir(folder)
        os.rename(p, os.path.join(folder, "pairs.csv"))
        rel = {"table_id": table_id, "kind": KIND, "refuted": False, "sha256": sums, "period": period}
        rel.update(meta)
        with open(os.path.join(folder, "RELEASE.json"), "w", encoding="utf-8", newline="\n") as f:
            f.write(_text(rel) + "\n")
        return build(folder, os.path.join(out_dir, table_id + ".ddipack"), commit="unknown")


def read(pack):
    if pack.release.get("kind") != KIND:
        raise PackError("not a DR overlay pack: %s" % pack.path)
    if pack.columns("pairs") != list(COLUMNS):
        raise PackError("DR overlay pack has unexpected columns: %s" % pack.path)
    out = []
    for r in pack.rows("pairs"):
        if r["kind"] not in KINDS:
            raise PackError("DR overlay row with unknown kind %r" % r["kind"])
        out.append(dict(r))
    return out


def load(path, expect_content_sha256=None, expect_file_sha256=None):
    """Open, check against the sidecar (and the pins, if given) and read a DR overlay pack. Raises on any mismatch.
    -> {"table_id", "content_sha256", "table_content_sha256", "rows"}"""
    pack = Pack(path)
    try:
        fsha = sha256_file(pack.path)
        if expect_file_sha256 and fsha != expect_file_sha256:
            raise VerifyError("file sha256 %s is not the expected %s" % (fsha, expect_file_sha256))
        pack.verify(full=bool(expect_content_sha256 or expect_file_sha256),
                    expected_content_sha256=expect_content_sha256)
        return {"table_id": pack.table_id, "content_sha256": pack.content_sha256,
                "table_content_sha256": pack.release.get("table_content_sha256", ""), "rows": read(pack)}
    finally:
        pack.close()
