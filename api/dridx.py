"""V7 asm: the DR index file ddi-drindex-<hash8>.sqlite, built at pack-build time (tools/build_drindex.py).

It holds the pre-built search/monograph state of the DR pack (one pickle blob, so start-up does not scan the DR pack). There is no fuzzy index.
The file is checked against its sidecar (file sha256, the DR pack content sha256 it was built from, the checker fingerprint) and an optional pin
before anything is read from it; a mismatch is a refusal to use it (the service then builds the state in memory as before, ).
"""
import builtins
import hashlib
import os
import pickle
import sqlite3
from urllib.parse import quote

FORMAT = "ddidrindex-1"
SUGGEST_MAX = 3


def sha256_file(path, bufsize=1 << 22):
    h = hashlib.sha256()
    with builtins.open(path, "rb") as f:
        while True:
            b = f.read(bufsize)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def read_sidecar(path):
    d = {}
    with builtins.open(path + ".sha256", "r", encoding="utf-8") as f:
        for line in f:
            p = line.split()
            if len(p) == 2:
                d[p[0]] = p[1].lower()
    return d


class DrIndex:
    def __init__(self, path, db, meta, file_sha):
        self.path, self.db, self.meta, self.file_sha256 = path, db, meta, file_sha
        self._state = None

    @classmethod
    def open(cls, path, expect_file_sha=None, dr_content_sha=None):
        """-> DrIndex or None (no path). Any mismatch raises ValueError: a wrong index is never used silently."""
        if not path:
            return None
        if not os.path.isfile(path):
            raise ValueError("no such DR index file: %s" % path)
        side = read_sidecar(path) if os.path.isfile(path + ".sha256") else {}
        if "file_sha256" not in side:
            raise ValueError("missing or empty sidecar for the DR index: %s.sha256" % path)
        got = sha256_file(path)
        if got != side["file_sha256"]:
            raise ValueError("DR index file sha256 mismatch: sidecar %s, file %s" % (side["file_sha256"], got))
        if expect_file_sha and expect_file_sha.strip().lower() != got:
            raise ValueError("DR index file sha256 %s is not the pinned %s" % (got, expect_file_sha))
        db = sqlite3.connect("file:%s?mode=ro&immutable=1" % quote(os.path.abspath(path)), uri=True, check_same_thread=False)
        meta = dict(db.execute("SELECT key, value FROM meta"))
        if meta.get("format") != FORMAT:
            raise ValueError("unsupported DR index format %r" % meta.get("format"))
        if dr_content_sha and meta.get("dr_content_sha256") != dr_content_sha:
            raise ValueError("the DR index was built from DR pack %s, not %s" % (meta.get("dr_content_sha256"), dr_content_sha))
        return cls(path, db, meta, got)

    def state(self, fingerprint):
        """The pre-built monograph state, or None when the checker side differs from the one it was built with."""
        if self.meta.get("checker_fingerprint") != fingerprint:
            return None
        blob = b"".join(r[0] for r in self.db.execute("SELECT data FROM state ORDER BY part"))
        if hashlib.sha256(blob).hexdigest() != self.meta.get("state_sha256"):
            raise ValueError("DR index state blob does not match its recorded digest")
        return pickle.loads(blob)
