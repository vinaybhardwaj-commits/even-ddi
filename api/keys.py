"""API keys: per-client keys kept OUTSIDE the repo, only sha256 hashes stored.

File: JSON list of {"key_id", "sha256", "client", "created"}, mode 0600.
  python3 -m api.keys add --client NAME --keys FILE   (prints the new key ONCE)
  python3 -m api.keys list --keys FILE                (key_id / client / created)
"""
import argparse
import hashlib
import hmac
import json
import os
import secrets
import stat
import sys
import tempfile
from datetime import datetime, timezone

DEFAULT_KEYS = os.path.join(os.path.expanduser("~"), "ddi-staging", "keys.json")


def _hash(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _check_mode(path):
    if os.stat(path).st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ValueError("keys file %s must be mode 0600 (no group/other access)" % path)


def read_entries(path):
    _check_mode(path)
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError("keys file must hold a JSON list")
    for e in data:
        if not (isinstance(e, dict) and isinstance(e.get("key_id"), str)
                and isinstance(e.get("sha256"), str)):
            raise ValueError("keys file entry needs key_id and sha256")
    return data


class KeyStore:
    """Authenticates a presented key. Re-reads the file when it changes (new keys need no restart)."""

    def __init__(self, path):
        self.path = path
        self._mtime = None
        self._entries = []
        self._reload(force=True)

    def _reload(self, force=False):
        try:
            st = os.stat(self.path)
            m = (st.st_mtime_ns, st.st_ino, st.st_size)
        except OSError:
            if force:
                raise
            return
        if force or m != self._mtime:
            self._entries = read_entries(self.path)
            self._mtime = m

    def authenticate(self, key):
        """-> key_id or None. Compares against every entry in constant time per entry."""
        try:
            self._reload()
        except (OSError, ValueError):
            return None  # unreadable/loosened file: nobody gets in until fixed
        if not isinstance(key, str) or not key:
            return None
        h = _hash(key)
        found = None
        for e in self._entries:
            if hmac.compare_digest(h, str(e["sha256"]).lower()):
                found = e["key_id"]
        return found


def add_key(path, client):
    """Create (or extend) the keys file; returns (key_id, key). The key is not stored."""
    entries = read_entries(path) if os.path.exists(path) else []
    key = secrets.token_urlsafe(32)
    key_id = "k_" + secrets.token_hex(4)
    entries.append({"key_id": key_id, "sha256": _hash(key), "client": client,
                    "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".keys-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(entries, f, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return key_id, key


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m api.keys")
    ap.add_argument("cmd", choices=["add", "list"])
    ap.add_argument("--keys", default=DEFAULT_KEYS)
    ap.add_argument("--client")
    a = ap.parse_args(argv)
    if a.cmd == "add":
        if not a.client:
            ap.error("add needs --client NAME")
        key_id, key = add_key(a.keys, a.client)
        print("key_id: %s\nclient: %s\nkey (shown once, store it safely): %s" % (key_id, a.client, key))
    else:
        for e in read_entries(a.keys):
            print("%s\t%s\t%s" % (e["key_id"], e.get("client", ""), e.get("created", "")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
