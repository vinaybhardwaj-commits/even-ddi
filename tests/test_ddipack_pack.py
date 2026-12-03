import csv, glob, json, os, shutil, sqlite3, tempfile, time, unittest

import ddipack
from ddipack import build as B

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures", "pack_table")


def rd(path, mode="r", **kw):
    with open(path, mode, **kw) as f:
        return f.read()


def wr(path, text, mode="w", **kw):
    with open(path, mode, **kw) as f:
        f.write(text)


def folder_rows(folder, fn):
    with open(os.path.join(folder, fn), "r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


class FixtureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ddipack_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.out = os.path.join(self.tmp, "fixture.ddipack")
        B.build(FIX, self.out, commit="testcommit")

    def test_rows_equal_csv(self):
        with ddipack.open(self.out) as p:
            names = sorted(f for f in os.listdir(FIX) if f.endswith(".csv"))
            self.assertEqual(p.names(), names)
            for fn in names:
                want = folder_rows(FIX, fn)
                got = list(p.rows(fn))
                self.assertEqual(got, want, fn)
                self.assertEqual(p.count(fn), len(want))
                for g, w in zip(got, want):
                    self.assertEqual(list(g), list(w))          # key order
                    self.assertTrue(all(type(v) is str for v in g.values()))
            self.assertEqual(list(p.rows("molecules")), folder_rows(FIX, "molecules.csv"))  # no .csv

    def test_meta_and_release(self):
        with ddipack.open(self.out) as p:
            self.assertEqual(p.table_id, "ddi-table-v0.0-fixture1")
            self.assertEqual(p.release, json.loads(rd(os.path.join(FIX, "RELEASE.json"))))
            self.assertEqual(p.meta["pack_format"], "ddipack-1")
            self.assertEqual(p.meta["built_ist"], p.release["created_ist"])
            self.assertEqual(p.meta["builder_commit"], "testcommit")
            self.assertEqual(p.source_sha256(), p.release["sha256"])
            self.assertEqual(len(p.content_sha256), 64)
        db = sqlite3.connect(self.out)
        self.assertEqual(db.execute("select value from release where key='RELEASE.json'").fetchone()[0],
                         rd(os.path.join(FIX, "RELEASE.json"), encoding="utf-8"))
        self.assertEqual(db.execute("pragma page_size").fetchone()[0], 4096)

    def test_id_columns_are_ints_unless_not_canonical(self):
        db = sqlite3.connect(self.out)
        t = {r[1]: r[2] for r in db.execute("pragma table_info(pairs)")}
        self.assertEqual((t["mol_a"], t["mol_b"], t["grade"]), ("INTEGER", "INTEGER", "TEXT"))
        # fixture has mol_id '007' -> must stay text so it round-trips
        t = {r[1]: r[2] for r in db.execute("pragma table_info(molecules)")}
        self.assertEqual(t["mol_id"], "TEXT")

    def test_byte_identical_rebuild_and_sidecar(self):
        out2 = os.path.join(self.tmp, "sub", "fixture.ddipack")
        B.build(FIX, out2, commit="testcommit")
        a, b = rd(self.out, "rb"), rd(out2, "rb")
        self.assertEqual(a, b)
        self.assertEqual(rd(self.out + ".sha256"), rd(out2 + ".sha256"))
        sc = rd(self.out + ".sha256").split("\n")
        self.assertEqual(sc[0], "file_sha256 " + ddipack.sha256_file(self.out))
        with ddipack.open(self.out) as p:
            self.assertEqual(sc[1], "content_sha256 " + p.content_sha256)
        self.assertFalse(os.path.exists(self.out + ".tmp"))

    def test_verify(self):
        with ddipack.open(self.out) as p:
            self.assertTrue(p.verify())
        bad = os.path.join(self.tmp, "bad.ddipack")
        shutil.copy(self.out, bad)
        shutil.copy(self.out + ".sha256", bad + ".sha256")
        with open(bad, "r+b") as f:
            f.seek(-1, 2); c = f.read(1); f.seek(-1, 2); f.write(bytes([c[0] ^ 1]))
        with ddipack.open(bad) as p, self.assertRaises(ddipack.VerifyError):
            p.verify()
        with ddipack.open(bad) as p, self.assertRaises(ddipack.VerifyError):
            p.verify(full=False)
        os.remove(bad + ".sha256")
        with ddipack.open(bad) as p, self.assertRaises(ddipack.VerifyError):
            p.verify()

    def test_content_sha_independent_of_commit(self):
        o2 = os.path.join(self.tmp, "c2.ddipack")
        B.build(FIX, o2, commit="othercommit-dirty")
        self.assertNotEqual(ddipack.sha256_file(o2), ddipack.sha256_file(self.out))   # file sha differs
        with ddipack.open(o2) as a, ddipack.open(self.out) as b:
            self.assertEqual(a.content_sha256, b.content_sha256)
            self.assertEqual(a.recompute_content()[0], a.content_sha256)
            self.assertEqual(a.meta["builder_commit"], "othercommit-dirty")
            self.assertTrue(a.verify(expected_content_sha256=b.content_sha256))
            with self.assertRaises(ddipack.VerifyError):
                a.verify(expected_content_sha256="0" * 64)
        # the folder gives the same canonical digest
        from ddipack.canon import content_digests
        with ddipack.source(FIX) as f:
            self.assertEqual(content_digests(f)[0], a.content_sha256)

    def test_tampered_row_with_regenerated_sidecar_is_caught(self):
        t = os.path.join(self.tmp, "tamper.ddipack")
        shutil.copy(self.out, t)
        db = sqlite3.connect(t)
        db.execute("update pairs set grade='minor' where ord=1")
        db.commit(); db.close()
        # attacker regenerates the file sha line but cannot know a matching content line
        side = rd(self.out + ".sha256").split("\n")
        wr(t + ".sha256", "file_sha256 %s\n%s\n" % (ddipack.sha256_file(t), side[1]))
        with ddipack.open(t) as p:
            self.assertTrue(p.verify(full=False))           # file sha alone is fooled
            with self.assertRaises(ddipack.VerifyError):
                p.verify()
        with self.assertRaises(ddipack.VerifyError):
            ddipack.source(t)
        ddipack.source(t, verify=False).close()

    def test_trailing_newline_id_stays_text(self):
        d = self._variant("trailnl", "molecules.csv", lambda t: t.replace("\n1,warfarin", '\n"1\n",warfarin'))
        out = os.path.join(self.tmp, "tn.ddipack")
        B.build(d, out, commit="x")
        with ddipack.open(out) as p:
            self.assertEqual(list(p.rows("molecules")), folder_rows(d, "molecules.csv"))
            self.assertEqual(list(p.rows("molecules"))[0]["mol_id"], "1\n")

    def _variant(self, name, fn, edit):
        d = os.path.join(self.tmp, name)
        shutil.copytree(FIX, d)
        p = os.path.join(d, fn)
        t = rd(p, encoding="utf-8", newline="")
        wr(p, edit(t), "w", encoding="utf-8", newline="")
        rel = json.loads(rd(os.path.join(d, "RELEASE.json")))
        rel["sha256"][fn] = ddipack.sha256_file(p)
        wr(os.path.join(d, "RELEASE.json"), json.dumps(rel))
        return d

    def test_huge_id_refused(self):
        d = self._variant("big", "pairs.csv", lambda t: t.replace("\n1,2,", "\n9223372036854775808,2,"))
        with self.assertRaises(ddipack.PackError):
            B.build(d, os.path.join(self.tmp, "big.ddipack"))
        self.assertEqual(B.main(["--table", d, "--out", os.path.join(self.tmp, "big.ddipack")]), 2)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "big.ddipack")))

    def test_reserved_column_refused(self):
        for col in ("rowid", "ord"):
            d = self._variant("res" + col, "non_drug_terms.csv", lambda t: t.replace("term_light", col))
            with self.assertRaises(ddipack.PackError, msg=col):
                B.build(d, os.path.join(self.tmp, "r.ddipack"))

    def test_order_is_explicit_ord(self):
        db = sqlite3.connect(self.out)
        self.assertEqual([r[0] for r in db.execute("select ord from pairs order by ord")], [1, 2])
        self.assertEqual(db.execute("pragma table_info(pairs)").fetchone()[1:3], ("ord", "INTEGER"))
        with ddipack.open(self.out) as p:
            self.assertNotIn("ord", p.columns("pairs"))

    def test_expected_content_sha(self):
        with ddipack.open(self.out) as p:
            good = p.content_sha256
        for src in (self.out, FIX):
            ddipack.source(src, expected_content_sha256=good).close()
            ddipack.source(src, verify=False, expected_content_sha256=good).close()
            with self.assertRaises(ddipack.VerifyError):
                ddipack.source(src, expected_content_sha256="0" * 64)
            with self.assertRaises(ddipack.VerifyError):
                ddipack.source(src, verify=False, expected_content_sha256="0" * 64)

    def test_fast_verify_crosschecks_sidecar_and_meta(self):
        t = os.path.join(self.tmp, "x.ddipack")
        shutil.copy(self.out, t)
        side = rd(self.out + ".sha256").split("\n")
        wr(t + ".sha256", "%s\ncontent_sha256 %s\n" % (side[0], "0" * 64))
        with ddipack.open(t) as p, self.assertRaises(ddipack.VerifyError):
            p.verify(full=False)

    def test_reserved_table_names_refused(self):
        for name in ("release", "pack_meta", "source_files", "RELEASE.json", "Release"):
            d = os.path.join(self.tmp, "n_" + name)
            shutil.copytree(FIX, d)
            wr(os.path.join(d, name + ".csv"), "a\n1\n")
            rel = json.loads(rd(os.path.join(d, "RELEASE.json")))
            rel["sha256"][name + ".csv"] = ddipack.sha256_file(os.path.join(d, name + ".csv"))
            wr(os.path.join(d, "RELEASE.json"), json.dumps(rel))
            with self.assertRaises(ddipack.PackError, msg=name):
                B.build(d, os.path.join(self.tmp, "n.ddipack"))
        for name in ("a\tb", "a\nb"):
            d = os.path.join(self.tmp, "w_%d" % len(name) + str(ord(name[1])))
            shutil.copytree(FIX, d)
            wr(os.path.join(d, name + ".csv"), "a\n1\n")
            rel = json.loads(rd(os.path.join(d, "RELEASE.json")))
            rel["sha256"][name + ".csv"] = ddipack.sha256_file(os.path.join(d, name + ".csv"))
            wr(os.path.join(d, "RELEASE.json"), json.dumps(rel))
            with self.assertRaises(ddipack.PackError, msg=repr(name)):
                B.build(d, os.path.join(self.tmp, "n.ddipack"))

    def test_builder_commit_dirty_marker(self):
        c = B.builder_commit()
        self.assertTrue(c == "unknown" or c.split("-")[0].isalnum(), c)

    def test_readonly(self):
        before = ddipack.sha256_file(self.out)
        with ddipack.open(self.out) as p:
            for sql in ("insert into pairs values (9,9,9,'a','b','x','x','x','x','x','x','x','x','x','x','x','x')",
                        "delete from molecules", "drop table pairs", "create table z(a)",
                        "update pack_meta set value='x'"):
                with self.assertRaises(sqlite3.OperationalError, msg=sql):
                    p._db.execute(sql)
        self.assertEqual(ddipack.sha256_file(self.out), before)
        self.assertEqual(sorted(os.listdir(self.tmp)), ["fixture.ddipack", "fixture.ddipack.sha256"])

    def test_sha_mismatch_refused(self):
        bad = os.path.join(self.tmp, "t")
        shutil.copytree(FIX, bad)
        with open(os.path.join(bad, "pairs.csv"), "a", encoding="utf-8") as f:
            f.write("\n")
        out = os.path.join(self.tmp, "bad.ddipack")
        with self.assertRaises(ddipack.PackError) as cm:
            B.build(bad, out)
        self.assertIn("pairs.csv", str(cm.exception))
        self.assertFalse(os.path.exists(out))
        self.assertEqual(B.main(["--table", bad, "--out", out]), 2)

    def test_refusals(self):
        # missing file, unlisted csv, no RELEASE.json
        for case in ("missing", "extra", "norelease"):
            d = os.path.join(self.tmp, case)
            shutil.copytree(FIX, d)
            if case == "missing":
                os.remove(os.path.join(d, "brands.csv"))
            elif case == "extra":
                wr(os.path.join(d, "stray.csv"), "a\n1\n")
            else:
                os.remove(os.path.join(d, "RELEASE.json"))
            with self.assertRaises(ddipack.PackError, msg=case):
                B.build(d, os.path.join(self.tmp, case + ".ddipack"))

    def test_source_adapter(self):
        with ddipack.source(FIX) as f, ddipack.source(self.out) as p:
            self.assertEqual(f.table_id, p.table_id)
            self.assertEqual(f.release, p.release)
            for fn in f.names():
                self.assertEqual(list(f.rows(fn)), list(p.rows(fn)))
        # pointer file
        ptr_dir = os.path.join(self.tmp, "tables")
        os.makedirs(ptr_dir)
        shutil.copytree(FIX, os.path.join(ptr_dir, "ddi-table-v0.0-fixture1"))
        wr(os.path.join(ptr_dir, "STAGING"), "ddi-table-v0.0-fixture1\n")
        with ddipack.source(os.path.join(ptr_dir, "STAGING")) as s:
            self.assertEqual(s.table_id, "ddi-table-v0.0-fixture1")
            self.assertTrue(s.verify())
        out = os.path.join(self.tmp, "viaptr.ddipack")
        B.build(os.path.join(ptr_dir, "STAGING"), out, commit="testcommit")
        self.assertEqual(rd(out, "rb"), rd(self.out, "rb"))
        with self.assertRaises(ddipack.PackError):
            ddipack.source(os.path.join(self.tmp, "nothing"))

    def test_not_a_pack(self):
        junk = os.path.join(self.tmp, "junk.ddipack")
        wr(junk, b"hello", "wb")
        with self.assertRaises(ddipack.PackError):
            ddipack.open(junk)
        db = sqlite3.connect(os.path.join(self.tmp, "other.db"))
        db.execute("create table x(a)"); db.commit(); db.close()
        with self.assertRaises(ddipack.PackError):
            ddipack.open(os.path.join(self.tmp, "other.db"))


def _is_pack_file(p):
    try:
        with open(p, "rb") as f:
            return f.read(16).startswith(b"SQLite format 3")
    except OSError:
        return False


def discover_real():
    """The real table FOLDER (these tests compare the pack with the folder's CSV files). A .ddipack given as
    DDI_TABLE_DIR has no folder to compare with: None, and the tests skip with that reason."""
    d = os.environ.get("DDI_TABLE_DIR")
    if d and os.path.isfile(d) and _is_pack_file(d):
        return None
    cands = [d] if d else []
    cands += [os.path.join(ROOT, "data", "tables", "CURRENT"), os.path.join(ROOT, "data", "tables", "STAGING")]
    for c in cands:
        if c and os.path.exists(c):
            try:
                return B.resolve_table_dir(c)
            except ddipack.PackError:
                pass
    g = sorted(glob.glob(os.path.join(ROOT, "data", "tables", "ddi-table-v0.9-*")))
    return g[-1] if g else None


class RealTableTests(unittest.TestCase):
    def test_real(self):
        tdir = discover_real()
        if not tdir:
            self.skipTest("needs a table FOLDER to compare with (DDI_TABLE_DIR is a .ddipack, or no real table found)")
        tmp = tempfile.mkdtemp(prefix="ddipack_real_")
        self.addCleanup(shutil.rmtree, tmp, True)
        out = os.path.join(tmp, os.path.basename(tdir) + ".ddipack")
        t0 = time.perf_counter(); r = B.build(tdir, out, commit="realtest"); tb = time.perf_counter() - t0
        t0 = time.perf_counter(); p = ddipack.open(out); to = time.perf_counter() - t0
        self.addCleanup(p.close)
        print("\n[real %s] size=%d build=%.2fs open=%.4fs" % (p.table_id, r["size"], tb, to))
        t0 = time.perf_counter(); self.assertTrue(p.verify()); tv = time.perf_counter() - t0
        t0 = time.perf_counter(); self.assertTrue(p.verify(full=False)); tf = time.perf_counter() - t0
        print("[real] verify(full)=%.2fs verify(full=False)=%.2fs content=%s" % (tv, tf, p.content_sha256))
        rc = p.release["counts"]
        for fn, key in (("pairs.csv", "pairs"), ("molecules.csv", "molecules"),
                        ("brands.csv", "brands"), ("formulary_items.csv", "formulary_items")):
            self.assertEqual(p.count(fn), rc[key], fn)
        with open(os.path.join(tdir, "signed_set.csv"), newline="", encoding="utf-8") as f:
            self.assertEqual(p.count("signed_set.csv"), sum(1 for _ in csv.DictReader(f)))
        self.assertEqual(sum(1 for x in p.rows("pairs") if x["signed"] == "true"), rc["signed"])
        for fn in p.names():
            a, b = p.rows(fn), iter(folder_rows(tdir, fn))
            n = 0
            for x, y in zip(a, b):
                self.assertEqual(x, y, fn); n += 1
            self.assertEqual(n, p.count(fn))
            self.assertEqual(n, len(folder_rows(tdir, fn)))


    def test_content_digest_is_a_property_of_the_table(self):
        """Two builds, a build read back, and the folder read directly all give ONE content digest."""
        from ddipack.canon import content_digests
        tdir = discover_real()
        if not tdir:
            self.skipTest("needs a table FOLDER to compare with (DDI_TABLE_DIR is a .ddipack, or no real table found)")
        tmp = tempfile.mkdtemp(prefix="ddipack_pin_")
        self.addCleanup(shutil.rmtree, tmp, True)
        outs = []
        for i, c in enumerate(("pin-a", "pin-b")):
            o = os.path.join(tmp, "p%d.ddipack" % i)
            B.build(tdir, o, commit=c)
            outs.append(o)
        with ddipack.open(outs[0]) as a, ddipack.open(outs[1]) as b, ddipack.source(tdir) as f:
            folder = content_digests(f)[0]
            self.assertEqual(a.content_sha256, b.content_sha256)
            self.assertEqual(a.content_sha256, folder)
            self.assertEqual(a.recompute_content()[0], folder)
            self.assertEqual(content_digests(a)[0], folder)


if __name__ == "__main__":
    unittest.main()
