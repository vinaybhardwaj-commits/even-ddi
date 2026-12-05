"""Find the released table file, or download it once, and accept only the released content."""
import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

import ddipack

TABLE_ID = "ddi-table-v1.1.4b-2933a696"
PACK_NAME = TABLE_ID + ".ddipack"
CONTENT_SHA256 = "d6157984611bce6f9282ef1eb98db83549e3bcc8a52991fcf383b0c57fe299fb"
# the release that holds the table is tagged "table-<table id>"; DDI_TABLE_BASE_URL points the download elsewhere
BASE_URL = "https://github.com/vinaybhardwaj-commits/even-ddi/releases/download/table-%s/" % TABLE_ID
BASE_URL_ENV = "DDI_TABLE_BASE_URL"


class Refused(Exception):
    """The demo will not start. The message is one plain sentence."""


def base_url(environ=None):
    """Where the table is downloaded from. Whatever the address, only the released content is accepted."""
    env = os.environ if environ is None else environ
    return (env.get(BASE_URL_ENV) or BASE_URL).rstrip("/") + "/"


def default_cache_dir(environ=None, platform=None, home=None):
    env = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    if env.get("DDI_CACHE_DIR"):
        return Path(env["DDI_CACHE_DIR"]).expanduser()
    home = Path.home() if home is None else Path(home)
    if platform.startswith("win"):
        return Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local") / "ddi-checker"
    if platform == "darwin":
        return home / "Library" / "Caches" / "ddi-checker"
    return Path(env.get("XDG_CACHE_HOME") or home / ".cache") / "ddi-checker"


def repo_root():
    """The checkout this code runs from (for an installed package: its site-packages folder, which has no data)."""
    return Path(__file__).resolve().parents[2]


def find_table(explicit=None, environ=None, cache_dir=None, root=None):
    """-> (path or None, where). Order: --table, DDI_TABLE, the cache folder, the checkout's data folder.
    A table that was named (--table, DDI_TABLE) and is not there is an error; nothing else is tried."""
    env = os.environ if environ is None else environ
    for value, where in ((explicit, "--table"), (env.get("DDI_TABLE"), "DDI_TABLE")):
        if value:
            p = Path(value).expanduser()
            if not p.exists():
                raise Refused("The table %s named by %s does not exist, so the demo will not start." % (p, where))
            return p, where
    cache = Path(cache_dir) if cache_dir else default_cache_dir(env)
    root = Path(root) if root else repo_root()
    for p, where in ((cache / PACK_NAME, "cache folder"), (root / "data" / PACK_NAME, "data folder"),
                     (root / "data" / "tables" / PACK_NAME, "data folder")):
        if p.is_file():
            return p, where
    return None, None


def require_checksum_file(path):
    path = Path(path)
    if path.is_file() and not Path(str(path) + ".sha256").is_file():
        raise Refused("The checksum file %s.sha256 is missing, so the demo will not start; put it next to the table "
                      "(it is on the same release page)." % path)


def verify(path):
    """Refuse anything but the released table: the file must match its .sha256 file, and the content recomputed
    from the rows must equal the pinned digest."""
    path = Path(path)
    require_checksum_file(path)
    try:
        src = ddipack.source(str(path), verify=False)
        try:
            if isinstance(src, ddipack.Pack):
                src.verify(full=True, expected_content_sha256=CONTENT_SHA256)
            else:
                from ddipack.canon import content_digests
                src.verify()
                if content_digests(src)[0] != CONTENT_SHA256:
                    raise Refused("not the released content")
        finally:
            src.close()
    except Exception:
        raise Refused("The table %s does not match the released checksum, so the demo will not start; delete it and "
                      "its .sha256 file, then run the command again." % path) from None


def _fetch(url, dest, out, opener):
    req = urllib.request.Request(url, headers={"User-Agent": "ddi-demo"})
    with opener(req, timeout=60) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got, step = 0, 0
        while True:
            block = r.read(1 << 16)
            if not block:
                break
            f.write(block)
            got += len(block)
            if total > (5 << 20) and got * 4 // total > step:
                step = got * 4 // total
                out("  %d%% of %d MB" % (min(100, step * 25), total >> 20))
    if total and got != total:
        raise OSError("the connection closed early (%d of %d bytes)" % (got, total))


def download(cache_dir, out=print, opener=None):
    """Download the table and its .sha256 file into the cache folder. Nothing is kept unless it verifies."""
    opener = opener or urllib.request.urlopen
    base = base_url()
    cache = Path(cache_dir)
    final = cache / PACK_NAME
    try:
        cache.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix="download-", dir=str(cache)))
    except OSError as e:
        raise Refused("The folder %s cannot be written (%s), so the table cannot be downloaded; choose another with "
                      "--cache-dir." % (cache, e.strerror or type(e).__name__)) from None
    try:
        out("The table is not on this computer yet. Downloading it once (about 59 MB).")
        try:
            for name in (PACK_NAME + ".sha256", PACK_NAME):
                out("Downloading %s" % (base + name))
                out("  to %s" % (cache / name))
                _fetch(base + name, work / name, out, opener)
        except Exception as e:
            why = str(getattr(e, "reason", e)) or type(e).__name__
            hint = ""
            if "CERTIFICATE_VERIFY_FAILED" in why:
                hint = " (on macOS, run the 'Install Certificates' command that came with Python)"
            raise Refused("The download failed: %s%s; connect to the internet and run the command again, or give a "
                          "table file with --table." % (why, hint)) from None
        try:
            verify(work / PACK_NAME)
        except Refused:
            raise Refused("The downloaded table does not match the released checksum, so nothing was kept and the "
                          "demo will not start.") from None
        os.replace(str(work / (PACK_NAME + ".sha256")), str(final) + ".sha256")
        os.replace(str(work / PACK_NAME), str(final))
    finally:
        shutil.rmtree(str(work), ignore_errors=True)
    return final


def formulary(path):
    """The formulary search list, read from the release table only."""
    src = ddipack.source(str(path), verify=False)
    try:
        return [{"c": r["item_code"], "t": r["item_text"], "r": r.get("route") or ""}
                for r in src.rows("formulary_items.csv") if r.get("item_code") and r.get("item_text")]
    finally:
        src.close()
