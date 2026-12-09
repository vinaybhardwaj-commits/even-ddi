"""The Data Requisite (DR) pack: an optional, read-only SQLite file (pack_format "ddidrdata-1") next to its sidecar.

    <name>.ddipack + <name>.ddipack.sha256 ("file_sha256 <hex>" and "content_sha256 <hex>")

Opened with mode=ro&immutable=1; nothing is ever written to it. Pinned like the other packs: the file bytes are checked
against the sidecar and the content sha256 (meta table = sidecar) against the pin. The per-table row digests are
checked when the pack is built (build_drpack.py), not again at start-up.
"""
import builtins
import os
import sqlite3
from urllib.parse import quote

from .pack import PackError, VerifyError, sha256_file

PACK_FORMAT = "ddidrdata-1"
TABLES = ("products", "product_ingredients", "product_classes", "product_safety", "product_interactions",
          "otc_products", "otc_ingredients", "images")


class DrPack:
    def __init__(self, path, db, meta):
        self.path, self.db, self.meta = path, db, meta
        self.table_id = meta.get("table_id", "")
        self.content_sha256 = meta.get("content_sha256", "")
        self.period = meta.get("period", "")

    def close(self):
        self.db.close()


def _sidecar(path):
    side = path + ".sha256"
    if not os.path.isfile(side):
        raise VerifyError("missing sidecar: %s" % side)
    d = {}
    with builtins.open(side, "r", encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) == 2:
                d[parts[0]] = parts[1].lower()
    if "file_sha256" not in d or "content_sha256" not in d:
        raise VerifyError("sidecar %s lacks file_sha256/content_sha256 lines" % side)
    return d


def load(path, expect_content_sha256=None):
    """Open, check against the sidecar (and the pin, if given). Raises PackError / VerifyError on any mismatch.
    -> DrPack (an open read-only connection; the caller keeps it for the life of the service)."""
    path = os.fspath(path)
    if not os.path.isfile(path):
        raise PackError("no such DR pack file: %s" % path)
    with builtins.open(path, "rb") as f:
        if f.read(16) != b"SQLite format 3\x00":
            raise PackError("not a DR pack (no SQLite header): %s" % path)
    side = _sidecar(path)
    got = sha256_file(path)
    if side["file_sha256"] != got:
        raise VerifyError("file sha256 mismatch for %s: sidecar %s, file %s" % (path, side["file_sha256"], got))
    uri = "file:%s?mode=ro&immutable=1" % quote(os.path.abspath(path))
    db = sqlite3.connect(uri, uri=True, check_same_thread=False)
    db.text_factory = str
    try:
        meta = dict(db.execute("SELECT key, value FROM meta"))
        held = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    except sqlite3.DatabaseError as e:
        db.close()
        raise PackError("not a DR pack: %s (%s)" % (path, e))
    try:
        if meta.get("pack_format") != PACK_FORMAT:
            raise PackError("unsupported DR pack_format %r (this reader: %s)" % (meta.get("pack_format"), PACK_FORMAT))
        missing = sorted(set(TABLES) - held)
        if missing:
            raise PackError("DR pack lacks tables: %s" % ", ".join(missing))
        if side["content_sha256"] != meta.get("content_sha256"):
            raise VerifyError("sidecar content_sha256 %s != pack meta %s" % (side["content_sha256"], meta.get("content_sha256")))
        if expect_content_sha256 and expect_content_sha256.lower() != side["content_sha256"]:
            raise VerifyError("content_sha256 %s is not the expected %s" % (side["content_sha256"], expect_content_sha256))
    except PackError:
        db.close()
        raise
    meta["file_sha256"] = got
    return DrPack(path, db, meta)
