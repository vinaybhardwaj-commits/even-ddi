"""Repo scan: no secret, personal path, private address, patient-like field or internal term may ship.

Run by scripts/export-checker-repo.sh on the exported tree (DDI_SCAN_ROOT=<tree>); the export refuses on any hit.
Inside a normal checkout of the exported repo (a PROVENANCE file at the root) it scans that checkout.
In the development repository (no PROVENANCE file, no DDI_SCAN_ROOT) the tree check is skipped; the self-test still runs.

The patterns below are built from pieces so that this file does not match its own rules.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)

_J = "".join
RULES = [
    ("key: provider token", re.compile(_J(["(?:sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{20,}|",
                                         "github_pat_[A-Za-z0-9_]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{30,})"]))),
    ("key: private key block", re.compile("-----BEGIN [A-Z ]*PRIV" + "ATE KEY-----")),
    ("key: bearer value", re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{20,}")),
    ("key: assigned secret", re.compile(r"(?i)\b(?:api[_-]?key|secret|token|passw(?:or)?d)\b[\"']?\s*[:=]\s*[\"'][A-Za-z0-9._~+/=-]{16,}[\"']")),
    ("home path", re.compile(r"(?:/ho" + r"me/|/Us" + r"ers/)")),
    ("api key (api.keys format: 43-character urlsafe token)", re.compile(
        r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*[A-Z])(?=[A-Za-z0-9_-]*[a-z])(?=[A-Za-z0-9_-]*[0-9])[A-Za-z0-9_-]{43}(?![A-Za-z0-9_-])")),
    ("api keys file entry", re.compile(r"[\"']key_id[\"']\s*:\s*[\"']k_[0-9a-f]{8}[\"']")),
    ("process word", re.compile(_J(["(?i)\\bro", "und[ -][0-9]+|refut", "ation-|\\bref", "uter"]))),
    ("process word (reviewer)", re.compile(_J(["\\bV", "'s\\b|[\"']\\.b", "c[\"']"]))),
    ("100.x address", re.compile(r"(?<![0-9.])100\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}(?![0-9])")),
    ("host name", re.compile(_J(["(?i)(?:\\.ts\\.net\\b|\\btail", "net\\b|\\btail", "scale\\b)"]))),
    ("reference-source name", re.compile("(?i)cd" + "mss")),
    ("patient-like field", re.compile(r"(?i)\b(?:uh" + r"id|pho" + r"ne|mob" + r"ile)\b")),
    ("email address", re.compile(r"(?i)[A-Z0-9._%+-]+@(?!example\.(?:com|org|net)\b)[A-Z0-9-]+(?:\.[A-Z0-9-]+)+")),
    ("10+ digit run", re.compile(r"(?<![0-9A-Za-z.])[0-9]{10,}(?![0-9A-Za-z])")),
    ("machine name", re.compile(r"(?:(?<![\\\w-])t" + r"4\b|(?<![\\\w-])c" + r"4\b|\be2e-[A-Za-z0-9-]+|(?i:\bas" + r"us\b))")),
    ("internal term", re.compile(r"(?i:ORD" + r"ER[ -]?[0-9]{2,3}|\bla" + r"nes?\b)|\(P[1-4]\)|ddi-b" + r"us|her" + r"dr|\.b" + r"c/")),
    ("model name", re.compile(_J(["(?i)\\b(?:fa", "ble|op", "us|son", "net|hai", "ku|clau", "de|anthro", "pic|gpt-?[0-9]|gem", "ini|lla", "ma|mist", "ral)\\b|(?:fa", "ble)"]))),
    ("hospital name or item code", re.compile(_J(["\\bEv", "en (?:EMR|item|hospital|Hospital|Health|formulary|Drug|master)|\\bEv", "en\\b(?= (?:EMR|team|item))|M-[A-Z]-P", "H-[0-9]{4}|(?i:\\bpu", "lse\\b)"]))),
]
SKIP_DIRS = {".git", "__pycache__"}
# folders a reader makes by following the install steps (all in .gitignore); skipped at the top of the tree only
SKIP_TOP_DIRS = {"ddi-venv", ".venv", "venv", "build", "dist", "_to_delete", "keys", "tables", "logs"}
# files the README / INSTALL steps make at the top of a clone (all in .gitignore; test_reader_files_are_never_shipped)
SKIP_TOP_FILES = {"keys.json", "requests.log", "unrecognised.tsv"}
SKIP_TOP_SUFFIX = ".egg-info"
BINARY_EXT = {".ddipack", ".png", ".jpg", ".gif", ".ico", ".pdf", ".gz", ".zip", ".db", ".sqlite", ".pyc"}


def iter_files(root):
    for d, dirs, files in os.walk(root):
        top = d == root
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS
                         and not (top and (x in SKIP_TOP_DIRS or x.endswith(SKIP_TOP_SUFFIX))))
        for f in sorted(files):
            if top and f in SKIP_TOP_FILES:
                continue
            p = os.path.join(d, f)
            if os.path.islink(p) or os.path.splitext(f)[1].lower() in BINARY_EXT:
                continue
            yield p


def scan_tree(root):
    """-> list of 'relpath:line: rule: text' for every hit (file names are scanned too)."""
    hits = []
    for p in iter_files(root):
        rel = os.path.relpath(p, root)
        for name, rx in RULES:
            if rx.search(rel):
                hits.append("%s: %s: (in the file name)" % (rel, name))
        try:
            with open(p, "rb") as fh:
                raw = fh.read()
        except OSError as e:
            hits.append("%s: unreadable: %s" % (rel, e))
            continue
        if b"\0" in raw[:4096]:
            continue
        for n, line in enumerate(raw.decode("utf-8", "replace").splitlines(), 1):
            for name, rx in RULES:
                m = rx.search(line)
                if m:
                    shown = "<not shown>" if name.startswith(("key", "api key")) else repr(m.group(0)[:40])  # never print key text
                    hits.append("%s:%d: %s: %s" % (rel, n, name, shown))
    return hits


def _root():
    r = os.environ.get("DDI_SCAN_ROOT")
    if r:
        return r
    # the export writes a PROVENANCE file that starts "source release-v1"; the development tree has none
    v = os.path.join(REPO, "PROVENANCE")
    try:
        with open(v, encoding="utf-8") as f:
            return REPO if f.read(32).startswith("source release-v1") else None
    except OSError:
        return None


class TestRepoScan(unittest.TestCase):
    def test_tree_is_clean(self):
        root = _root()
        if root is None:
            self.skipTest("development repo: set DDI_SCAN_ROOT or run in the exported repo")
        hits = scan_tree(root)
        self.assertEqual(hits, [], "%d scan hit(s):\n  %s" % (len(hits), "\n  ".join(hits[:50])))

    def test_catches_planted_hits(self):
        planted = {
            "a.txt": "key = sk-" + "A" * 24 + "\n",
            "b.txt": "Authorization: Bearer " + "x" * 30 + "\n",
            "c.txt": "see " + "/ho" + "me/someone/file\n",
            "d.txt": "host 100." + "100.5.6\n",
            "e.txt": "from " + "CD" + "MSS\n",
            "f.txt": "uh" + "id: 12\n",
            "g.txt": "mail a.b@clinic" + ".in\n",
            "h.txt": "id 98" + "76543210\n",
            "i.txt": "box " + "t" + "4 and e2e" + "-134-1\n",
            "j.txt": "OR" + "DER 0" + "87 and dd" + "i-bus\n",
            "k.txt": "-----BEGIN RSA PRIV" + "ATE KEY-----\n",
            "l.txt": "OR" + "DER 1" + "13 and OR" + "DER-107a\n",
            "m.txt": "the la" + "ne P3 and a la" + "ne and Engine (P" + "2)\n",
            "n.txt": "text_basis fa" + "ble_draft\n",
            "o.txt": "Ev" + "en EMR team and M-N-" + "PH-0208\n",
            "p.txt": "host box.tail" + "net and 100." + "1.2.3\n",
            "q.txt": "model Cla" + "ude Op" + "us\n",
            "s.txt": "the V" + "'s answer and ROOT, \".b" + "c\", \"eng\"\n",
            "r.txt": "# ro" + "und 8 (C1) and the ref" + "uter and REFUT" + "ATION-089\n",
        }
        with tempfile.TemporaryDirectory() as t:
            for f, s in planted.items():
                with open(os.path.join(t, f), "w") as fh:
                    fh.write(s)
            hits = scan_tree(t)
            for f in planted:
                self.assertTrue(any(h.startswith(f + ":") for h in hits), "not caught: %s (hits: %s)" % (f, hits))
            for h in hits:                       # key text is never printed in a hit
                if h.startswith(("a.txt", "b.txt")):
                    self.assertNotIn("AAAA", h)
                    self.assertNotIn("xxxx", h)

    def test_planted_api_key_fails_the_scan_of_a_tree_copy(self):
        """A throwaway key in the api.keys format, planted in a copy of the tree (the exported repo when this runs
        there, else a small stand-in), is found; the copy without it is clean."""
        from api import keys as K
        root = _root()
        with tempfile.TemporaryDirectory() as t:
            tree = os.path.join(t, "tree")
            if root:
                shutil.copytree(root, tree, ignore=shutil.ignore_patterns(".git", "__pycache__"), symlinks=True)
            else:
                os.makedirs(os.path.join(tree, "docs"))
                with open(os.path.join(tree, "docs", "a.md"), "w") as fh:
                    fh.write("nothing here\n")
            clean = scan_tree(tree)
            if root:
                self.assertEqual(clean, [], "the tree itself must be clean first")
            kf = os.path.join(t, "throwaway-keys.json")
            while True:                          # the scan rule needs upper, lower and a digit (almost every key has all three)
                key_id, key = K.add_key(kf, "scan-test")
                if any(c.isupper() for c in key) and any(c.islower() for c in key) and any(c.isdigit() for c in key):
                    break
            self.assertEqual(len(key), 43)
            plants = {
                "docs/plant-bare.md": "export DDI_KEY=%s\n" % key,
                "docs/plant-shown.md": "key (shown once, store it safely): %s\n" % key,
                "docs/plant-entry.json": '[{"key_id": "%s", "sha256": "x", "client": "c"}]\n' % key_id,
            }
            for rel, text in plants.items():
                with open(os.path.join(tree, rel), "w") as fh:
                    fh.write(text)
            hits = scan_tree(tree)
            for rel in plants:
                self.assertTrue(any(h.startswith(rel + ":") for h in hits), "not caught: %s (hits: %s)" % (rel, hits))

    def test_skips_what_a_reader_makes_when_installing(self):
        """An installer's RECORD file is full of hashes that look like keys. The same line anywhere else is a hit."""
        token = "Ab1" + "x" * 40
        line = "pkg/module.py,sha256=%s,123\n" % token
        made = ["ddi-venv/lib/site-packages/pkg-1.dist-info/RECORD", ".venv/RECORD", "venv/RECORD",
                "build/lib/RECORD", "dist/RECORD", "ddi_checker.egg-info/RECORD"]
        kept = ["RECORD", "docs/venv/RECORD", "api/build/RECORD"]
        with tempfile.TemporaryDirectory() as t:
            for rel in made + kept:
                p = os.path.join(t, *rel.split("/"))
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w") as fh:
                    fh.write(line)
            found = {h.split(":", 1)[0].replace(os.sep, "/") for h in scan_tree(t)}
        self.assertEqual(found, set(kept))

    def test_skips_what_a_reader_makes_by_following_the_guides(self):
        """keys/ and tables/ (with the table's RELEASE.json) and the guides' own top-level files; elsewhere a hit."""
        line = '[{"key_id": "k_' + '0123abcd", "client": "c"}] built on ' + "/ho" + "me/someone/x\n"
        made = ["keys/keys.json", "tables/RELEASE.json", "tables/old/RELEASE.json", "logs/requests.log",
                "keys.json", "requests.log", "unrecognised.tsv"]
        kept = ["docs/keys/keys.json", "api/tables/RELEASE.json", "docs/keys.json", "RELEASE.json"]
        with tempfile.TemporaryDirectory() as t:
            for rel in made + kept:
                p = os.path.join(t, *rel.split("/"))
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w") as fh:
                    fh.write(line)
            found = {h.split(":", 1)[0].replace(os.sep, "/") for h in scan_tree(t)}
        self.assertEqual(found, set(kept))

    def test_reader_files_are_never_shipped(self):
        """What the scan skips above is in .gitignore, and none of it is tracked in this checkout."""
        with open(os.path.join(REPO, ".gitignore"), encoding="utf-8") as f:
            ignored = set(f.read().split())
        names = ["/%s/" % d for d in ("keys", "tables", "logs")] + ["/" + f for f in sorted(SKIP_TOP_FILES)]
        self.assertEqual([n for n in names if n not in ignored], [])
        if os.path.exists(os.path.join(REPO, ".git")) and shutil.which("git"):
            r = subprocess.run(["git", "ls-files", "--"] + [n.strip("/") for n in names], cwd=REPO,
                               capture_output=True, text=True, timeout=60)
            self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_allows_placeholders(self):
        with tempfile.TemporaryDirectory() as t:
            with open(os.path.join(t, "ok.md"), "w") as fh:
                fh.write("mail you@example.com\nBearer $KEY\nkey: <your key>\nsha 00ec364c9fa6e291dc1f0a4d2cd67c5886bca6e4adcb3ce9\n"
                         "host 127.0.0.1 and 100.63.1\nsort order 5, in order to, even if, Even if so\n")
            self.assertEqual(scan_tree(t), [])

    def test_scan_of_itself_is_clean(self):
        with tempfile.TemporaryDirectory() as t:
            with open(__file__, "rb") as src, open(os.path.join(t, "test_repo_scan.py"), "wb") as dst:
                dst.write(src.read())
            self.assertEqual(scan_tree(t), [])


if __name__ == "__main__":
    unittest.main()
