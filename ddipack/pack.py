"""Reader side of ddipack-1 (see docs/product/DDIPACK-FORMAT.md)."""
import builtins
import csv
import hashlib
import json
import os
import sqlite3
from urllib.parse import quote

from .canon import content_digests

PACK_FORMAT = "ddipack-1"
META_TABLES = ("release", "pack_meta", "source_files")
SQLITE_MAGIC = b"SQLite format 3\x00"


class PackError(Exception):
    """The file is not a usable ddipack-1 file / folder."""


class VerifyError(PackError):
    """The sidecar sha256 check failed."""


def sha256_file(path, bufsize=1 << 20):
    h = hashlib.sha256()
    with builtins.open(path, "rb") as f:
        while True:
            b = f.read(bufsize)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _qi(name):
    return '"' + name.replace('"', '""') + '"'


def _stem(name):
    return name[:-4] if name.endswith(".csv") else name


class Pack:
    """Read-only view of a .ddipack file."""

    def __init__(self, path):
        self.path = os.fspath(path)
        if not os.path.isfile(self.path):
            raise PackError("no such pack file: %s" % self.path)
        with builtins.open(self.path, "rb") as f:
            if f.read(16) != SQLITE_MAGIC:
                raise PackError("not a ddipack file (no SQLite header): %s" % self.path)
        uri = "file:%s?mode=ro&immutable=1" % quote(os.path.abspath(self.path))
        self._db = sqlite3.connect(uri, uri=True)
        self._db.text_factory = str
        try:
            meta = dict(self._db.execute("SELECT key, value FROM pack_meta"))
            rel = self._db.execute("SELECT value FROM release WHERE key='RELEASE.json'").fetchone()
            self._content_per = dict(self._db.execute("SELECT file, content_sha256 FROM source_files"))
        except sqlite3.DatabaseError as e:
            self._db.close()
            raise PackError("not a ddipack file: %s (%s)" % (self.path, e))
        if meta.get("pack_format") != PACK_FORMAT:
            self._db.close()
            raise PackError("unsupported pack_format %r (this reader: %s)"
                            % (meta.get("pack_format"), PACK_FORMAT))
        if rel is None:
            self._db.close()
            raise PackError("pack has no RELEASE.json row")
        self.meta = meta
        self.release_text = rel[0]
        self.content_sha256 = meta.get("content_sha256", "")
        self.table_id = meta["table_id"]
        self.release = json.loads(rel[0])
        if self.release.get("table_id") != self.table_id:
            self._db.close()
            raise PackError("table_id mismatch inside pack: %r vs %r"
                            % (self.table_id, self.release.get("table_id")))
        self._cols = {}
        self._int = {}
        for (name,) in self._db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
            if name in META_TABLES:
                continue
            info = [r for r in self._db.execute("PRAGMA table_info(%s)" % _qi(name)) if r[1] != "ord"]
            self._cols[name] = [r[1] for r in info]
            self._int[name] = [(r[2] or "").upper() == "INTEGER" for r in info]

    # -- reading ----------------------------------------------------------
    def names(self):
        """Schema file names (with .csv), sorted."""
        return [n + ".csv" for n in sorted(self._cols)]

    def columns(self, name):
        return list(self._cols[self._table(name)])

    def count(self, name):
        t = self._table(name)
        return self._db.execute("SELECT count(*) FROM %s" % _qi(t)).fetchone()[0]

    def _table(self, name):
        t = _stem(name)
        if t not in self._cols:
            raise KeyError("no such table in pack: %s" % name)
        return t

    def rows(self, name):
        """Yield dicts exactly as csv.DictReader over the folder file would
        (same keys, same order, all values str, same row order)."""
        t = self._table(name)
        cols = self._cols[t]
        isint = self._int[t]
        sql = "SELECT %s FROM %s ORDER BY ord" % (", ".join(_qi(c) for c in cols), _qi(t))
        conv = any(isint)
        for rec in self._db.execute(sql):
            if conv:
                rec = [str(v) if i else v for v, i in zip(rec, isint)]
            yield dict(zip(cols, rec))

    # -- integrity --------------------------------------------------------
    def _sidecar(self):
        side = self.path + ".sha256"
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

    def recompute_content(self):
        """Recompute the canonical content sha256 from the stored rows."""
        return content_digests(self)

    def verify(self, full=True, expected_content_sha256=None):
        """Check the file against its sidecar `<file>.sha256`.
        full=False: file sha256 only (fast, whole-file read).
        full=True (default): also recompute content_sha256 from the stored rows and
        require it to equal the sidecar, pack_meta and (if given) expected_content_sha256.
        Returns True; raises VerifyError otherwise."""
        d = self._sidecar()
        got = sha256_file(self.path)
        if d["file_sha256"] != got:
            raise VerifyError("file sha256 mismatch for %s: sidecar %s, file %s"
                              % (self.path, d["file_sha256"], got))
        if d["content_sha256"] != self.content_sha256:
            raise VerifyError("sidecar content_sha256 %s != pack_meta %s" % (d["content_sha256"], self.content_sha256))
        if expected_content_sha256 and expected_content_sha256.lower() != d["content_sha256"]:
            raise VerifyError("content_sha256 %s is not the expected %s"
                              % (d["content_sha256"], expected_content_sha256))
        if full:
            overall, per = self.recompute_content()
            if overall != d["content_sha256"] or overall != self.content_sha256:
                raise VerifyError("content_sha256 mismatch: recomputed %s, sidecar %s, pack_meta %s"
                                  % (overall, d["content_sha256"], self.content_sha256))
            for k, v in per.items():
                if k != "RELEASE.json" and self._content_per.get(k + ".csv") != v:
                    raise VerifyError("per-table content digest mismatch: %s" % k)
        return True

    def source_sha256(self):
        """{file name: sha256 of the source CSV} recorded at build time. This is a copy of
        release["sha256"], not a check of the stored rows: use content_sha256 / verify()."""
        return dict(self._db.execute("SELECT file, sha256 FROM source_files"))

    def close(self):
        self._db.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class FolderSource:
    """Same read surface as Pack, over a table folder (RELEASE.json + CSVs)."""

    def __init__(self, folder):
        self.path = os.fspath(folder)
        rp = os.path.join(self.path, "RELEASE.json")
        if not os.path.isfile(rp):
            raise PackError("no RELEASE.json in %s (incomplete release)" % self.path)
        with builtins.open(rp, "rb") as f:
            self.release_text = f.read().decode("utf-8")
        self.release = json.loads(self.release_text)
        self.table_id = self.release["table_id"]

    def names(self):
        return sorted(n for n in os.listdir(self.path) if n.endswith(".csv"))

    def _file(self, name):
        p = os.path.join(self.path, _stem(name) + ".csv")
        if not os.path.isfile(p):
            raise KeyError("no such file in table folder: %s" % name)
        return p

    def columns(self, name):
        with builtins.open(self._file(name), "r", encoding="utf-8", newline="") as f:
            return list(next(csv.reader(f), []))

    def rows(self, name):
        with builtins.open(self._file(name), "r", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                yield r

    def count(self, name):
        return sum(1 for _ in self.rows(name))

    def verify(self, full=True):
        """Check every file's sha256 against RELEASE.json."""
        for fn, want in sorted(self.release.get("sha256", {}).items()):
            p = os.path.join(self.path, fn)
            if not os.path.isfile(p) or sha256_file(p) != want:
                raise VerifyError("sha256 mismatch or missing file: %s" % fn)
        return True

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


def open(path):  # noqa: A001 - public API name required by the brief
    """Open a .ddipack file read-only."""
    return Pack(path)


def _checked(src, verify, expected=None):
    """A pack: recompute content_sha256 from the rows and refuse on mismatch with pack_meta
    (and the sidecar when present). A folder: check every file against RELEASE.json."""
    if not verify and not expected:
        return src
    try:
        if not verify:
            got = src.content_sha256 if isinstance(src, Pack) else content_digests(src)[0]
            if got != expected.lower():
                raise VerifyError("content_sha256 %s is not the expected %s" % (got, expected))
            return src
        if isinstance(src, Pack):
            overall, per = src.recompute_content()
            if overall != src.content_sha256:
                raise VerifyError("content_sha256 mismatch in %s: recomputed %s, stored %s"
                                  % (src.path, overall, src.content_sha256))
            for k, v in per.items():
                if k != "RELEASE.json" and src._content_per.get(k + ".csv") != v:
                    raise VerifyError("per-table content digest mismatch: %s" % k)
            if os.path.isfile(src.path + ".sha256"):
                d = src._sidecar()
                if d["content_sha256"] != overall:
                    raise VerifyError("sidecar content_sha256 differs from the stored rows")
            if expected and overall != expected.lower():
                raise VerifyError("content_sha256 %s is not the expected %s" % (overall, expected))
        else:
            src.verify()
            if expected:
                got = content_digests(src)[0]
                if got != expected.lower():
                    raise VerifyError("content_sha256 %s is not the expected %s" % (got, expected))
    except PackError:
        src.close()
        raise
    return src


def source(path_or_dir, verify=True, expected_content_sha256=None):
    """One adapter for a table folder, a .ddipack file, or a pointer file
    (data/tables/STAGING, one line: a table_id naming a sibling folder)."""
    p = os.fspath(path_or_dir)
    if os.path.isdir(p):
        return _checked(FolderSource(p), verify, expected_content_sha256)
    if os.path.isfile(p):
        with builtins.open(p, "rb") as f:
            blob = f.read(512)
        if blob[:16] == SQLITE_MAGIC:
            return _checked(Pack(p), verify, expected_content_sha256)
        try:
            lines = blob.decode("utf-8").strip().splitlines()
        except UnicodeDecodeError:
            raise PackError("not a pack, folder or pointer file: %s" % p)
        tid = lines[0].strip() if lines else ""
        sib = os.path.join(os.path.dirname(os.path.abspath(p)), tid)
        if tid and os.path.isdir(sib):
            return _checked(FolderSource(sib), verify, expected_content_sha256)
        raise PackError("pointer file %s does not name a table folder (%r)" % (p, tid))
    raise PackError("no such table folder or pack: %s" % p)
