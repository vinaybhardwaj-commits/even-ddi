"""The data of the V6 layer (patient- and dose-aware checks) as a ddipack-1 file: shipped, checked and pinned like the
interaction table.

    <table_id>.ddipack + <table_id>.ddipack.sha256 ("file_sha256 <hex>" and "content_sha256 <hex>")

Each row holds one entry as compact JSON text, so what is read back is what was written.
"""
import csv
import hashlib
import json
import os
import tempfile

from .build import build
from .pack import Pack, PackError, VerifyError, sha256_file

KIND = "v6-layer-data"
PREFIX = "ddi-v6data-1-"
# name -> True when the table is a {key: value} map, False when it is a list
TABLES = {"meta": True, "role": True, "exposure": True,
          "renal": True, "hepatic": True, "acb": True, "qt": True, "pregnancy": True, "lactation": True, "stacks": True,
          "beers": False, "classes": True, "pgx_rules": True, "diplo": True, "fda_bio": True, "pheno": False,
          "timing": True, "qt_score": True, "qt_score_bands": True, "lactmed": True, "stack_rules": True, "products": True, "condx": True}


def _text(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def write(data, out_dir):
    """data: {table name: dict or list} -> a pack in out_dir. Deterministic. -> the build report of ddipack.build."""
    with tempfile.TemporaryDirectory() as t:
        sums, rows = {}, {}
        for name, is_map in TABLES.items():
            v = data[name]
            rows[name] = sorted(v.items()) if is_map else [(str(n), x) for n, x in enumerate(v)]
            p = os.path.join(t, name + ".csv")
            with open(p, "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f, lineterminator="\n")
                w.writerow(("key", "json"))
                w.writerows((k, _text(x)) for k, x in rows[name])
            sums[name + ".csv"] = sha256_file(p)
        ident = hashlib.sha256(_text(sorted(sums.items())).encode("utf-8")).hexdigest()
        table_id = PREFIX + ident[:8]
        folder = os.path.join(t, table_id)
        os.mkdir(folder)
        for fn in sums:
            os.rename(os.path.join(t, fn), os.path.join(folder, fn))
        with open(os.path.join(folder, "RELEASE.json"), "w", encoding="utf-8", newline="\n") as f:
            f.write(_text({"table_id": table_id, "kind": KIND, "refuted": False, "sha256": sums}) + "\n")
        return build(folder, os.path.join(out_dir, table_id + ".ddipack"), commit="unknown")


def read(pack):
    if pack.release.get("kind") != KIND:
        raise PackError("not a V6 data pack: %s" % pack.path)
    held = {n[:-4] for n in pack.names()}
    missing = sorted(set(TABLES) - held)
    if missing:
        raise PackError("V6 data pack lacks: %s" % ", ".join(missing))
    out = {}
    for name, is_map in TABLES.items():
        rows = [(r["key"], json.loads(r["json"])) for r in pack.rows(name)]
        out[name] = dict(rows) if is_map else [v for _, v in rows]
    return out


def load(path, expect_content_sha256=None, expect_file_sha256=None):
    """Open, check against the sidecar (and the pins, if given) and read a V6 data pack. Raises on any mismatch."""
    pack = Pack(path)
    try:
        fsha = sha256_file(pack.path)
        if expect_file_sha256 and fsha != expect_file_sha256:
            raise VerifyError("file sha256 %s is not the expected %s" % (fsha, expect_file_sha256))
        pack.verify(full=bool(expect_content_sha256 or expect_file_sha256),
                    expected_content_sha256=expect_content_sha256)
        data = read(pack)
        data["table_id"], data["content_sha256"] = pack.table_id, pack.content_sha256
        return data
    finally:
        pack.close()
