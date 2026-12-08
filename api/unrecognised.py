"""Unrecognised names: the did_you_mean list of an answer, and the service's optional log of unrecognised strings.

Neither is ever read by the check: the candidates are copied out of the resolver's answer for the client to show,
and the log is written for the operator.
"""
import hashlib
import os
import sys
import threading

DID_YOU_MEAN_MAX = 5
ENV_LOG = "DDI_UNRECOGNISED_LOG"
MAX_STRINGS = 50000     # distinct strings kept; after that only the counts of strings already kept grow
STRING_MAX = 200        # characters of one string that are kept
FLUSH_SECONDS = 5.0
HEADER = "# ddi unrecognised names v1: count<TAB>string"


def _shown(name):
    """A name fit to show, or ''. 'mol:<number>' stands for a molecule with no name and is never shown."""
    n = name.strip()
    return "" if n.startswith("mol:") else n


def _candidate_name(c):
    """One candidate as one name, or ''. A candidate is a name, a list of ingredient names (one product: joined with
    ' + ', never split into alternatives) or an object holding 'name' or 'ingredients'."""
    if isinstance(c, str):
        return _shown(c)
    if isinstance(c, dict):
        n = c.get("name")
        if isinstance(n, str):
            return _shown(n)
        c = c.get("ingredients") or c.get("names")
    if isinstance(c, (list, tuple)):
        parts = [_candidate_name(x) for x in c]
        return " + ".join(parts) if parts and all(parts) else ""
    return ""


def did_you_mean(candidates):
    """The resolver's 'candidate_sets' (or 'candidates' / 'suggestions') value -> at most DID_YOU_MEAN_MAX distinct names, in the resolver's order.
    Absent, empty or of an unknown shape -> []."""
    out = []
    if isinstance(candidates, (list, tuple)):
        for c in candidates:
            n = _candidate_name(c)
            if n and n not in out:
                out.append(n)
                if len(out) == DID_YOU_MEAN_MAX:
                    break
    return out


def clean(s):
    """One log string: control and line-break characters and runs of white space become one space; cut at STRING_MAX."""
    s = "".join(ch if ch.isprintable() else " " for ch in s)
    return " ".join(s.split())[:STRING_MAX].rstrip()


def redact(s):
    """Text that stays out of every log: a sha256 prefix (12 hex) and the length, never the text."""
    s = s if isinstance(s, str) else str(s or "")
    return "sha256:%s len=%d" % (hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()[:12], len(s))


class UnrecognisedLog:
    """Counts of unrecognised strings, kept in memory and written to `path` as `count<TAB>string`, sorted by string
    (the order therefore says nothing about which strings arrived together). The file is replaced atomically, mode
    0600, at most every `interval` seconds and on close(). An existing file is read first and its counts continue.
    Raises ValueError for an existing file that is not such a log (it is never overwritten), OSError when the file
    cannot be written."""

    def __init__(self, path, max_strings=MAX_STRINGS, interval=FLUSH_SECONDS):
        self.path = os.path.realpath(path)
        self.max_strings = max_strings
        self._counts = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._dirty = True
        self._warned_full = self._warned_write = False
        self._load()
        self._write()                   # fail at start, not silently later
        self._dirty = False
        self._stop = threading.Event()
        self._thread = None
        if interval:
            self._thread = threading.Thread(target=self._run, args=(interval,), daemon=True)
            self._thread.start()

    def _load(self):
        if not os.path.exists(self.path):
            return
        if not os.path.isfile(self.path):
            raise ValueError("the unrecognised-name log is not a regular file")
        if os.path.getsize(self.path) == 0:
            return
        bad = ValueError("the unrecognised-name log file exists and is not such a log; it is left untouched")
        try:
            with open(self.path, encoding="utf-8", newline="\n") as f:
                if f.readline().rstrip("\n") != HEADER:
                    raise bad
                for line in f:
                    n, tab, s = line.rstrip("\n").partition("\t")
                    if not (tab and s and n.isascii() and n.isdigit()):
                        raise bad
                    self._counts[s] = self._counts.get(s, 0) + int(n)
        except UnicodeDecodeError:
            raise bad from None

    def add(self, strings):
        """Count each string once per occurrence. Never raises."""
        try:
            for s in strings:
                s = clean(s)
                if not s:
                    continue
                s = redact(s)
                full = False
                with self._lock:
                    if s in self._counts:
                        self._counts[s] += 1
                        self._dirty = True
                    elif len(self._counts) < self.max_strings:
                        self._counts[s] = 1
                        self._dirty = True
                    else:
                        full = not self._warned_full
                        self._warned_full = True
                if full:
                    self._warn("unrecognised-name log is full (%d distinct strings): new strings are not added"
                               % self.max_strings)
        except Exception:       # logging must never break an answer
            pass

    @staticmethod
    def _warn(message):         # never carries a logged string
        try:
            print("WARNING: " + message, file=sys.stderr, flush=True)
        except (OSError, ValueError):
            pass

    def _write(self):
        with self._lock:
            rows = sorted(self._counts.items())
        tmp = "%s.tmp.%d" % (self.path, os.getpid())
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", errors="backslashreplace", newline="\n") as f:
                f.write(HEADER + "\n")
                f.writelines("%d\t%s\n" % (n, s) for s, n in rows)
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def flush(self):
        """Write the file if anything changed. Never raises."""
        with self._write_lock:
            with self._lock:
                if not self._dirty:
                    return
                self._dirty = False
            try:
                self._write()
                self._warned_write = False
            except Exception as e:
                with self._lock:
                    self._dirty = True
                if not self._warned_write:
                    self._warned_write = True
                    self._warn("cannot write the unrecognised-name log (%s)" % type(e).__name__)

    def _run(self, interval):
        while not self._stop.wait(interval):
            self.flush()

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self.flush()
