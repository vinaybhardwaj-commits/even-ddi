"""V7 assembly pieces that need no packs: the DR index (pre-built state, pin and sidecar checks)."""
import hashlib, os, pickle, sqlite3, tempfile, unittest

from api import dridx


def _index(rows, state=None):
    d = tempfile.mkdtemp()
    path = os.path.join(d, "ddi-drindex-test.sqlite")
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    db.execute("CREATE TABLE state (part INTEGER PRIMARY KEY, data BLOB NOT NULL)")
    blob = pickle.dumps(state or {"x": 1})
    db.execute("INSERT INTO state VALUES (0, ?)", (blob,))
    db.executemany("INSERT INTO meta VALUES (?,?)", [("format", dridx.FORMAT), ("state_sha256", hashlib.sha256(blob).hexdigest()),
                                                     ("checker_fingerprint", "fp"), ("dr_content_sha256", "abc")])
    db.commit(); db.close()
    with open(path + ".sha256", "w") as f:
        f.write("file_sha256 %s\n" % dridx.sha256_file(path))
    return path


class TestDrIndex(unittest.TestCase):
    def setUp(self):
        self.path = _index([])
        self.ix = dridx.DrIndex.open(self.path, None, "abc")

    def test_state_and_fingerprint(self):
        self.assertEqual(self.ix.state("fp"), {"x": 1})
        self.assertIsNone(self.ix.state("other"))

    def test_refusals(self):
        with self.assertRaises(ValueError):
            dridx.DrIndex.open(self.path, "0" * 64, "abc")          # wrong pin
        with self.assertRaises(ValueError):
            dridx.DrIndex.open(self.path, None, "different")        # built from another DR pack
        with open(self.path + ".sha256", "w") as f:
            f.write("file_sha256 %s\n" % ("1" * 64))
        with self.assertRaises(ValueError):
            dridx.DrIndex.open(self.path, None, "abc")              # sidecar mismatch


if __name__ == "__main__":
    unittest.main()
