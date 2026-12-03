"""Backends for the packs: real modules (resolver/engine/api) when importable, else the reference fakes."""
import atexit, hashlib, importlib.util, shutil, json, os, secrets, socket, subprocess, sys, tempfile, time, urllib.parse, urllib.request

from . import fakes
from .tabledata import ROOT


def real_available():
    """dict of which sibling packages are importable from the repo root."""
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    return {m: importlib.util.find_spec(m) is not None and os.path.isdir(os.path.join(ROOT, m)) for m in ("resolver", "engine", "api")}


_PACKS = {}


def pinned_pack(table_dir):
    """Build (once per table folder) a .ddipack in a temp dir and return (path, content_sha256). api.serve is always started on this
    pack with --expect-content-sha256 (never --no-pin-i-know). The pin is the content digest of the pack just built from the folder."""
    d = os.path.realpath(table_dir)
    if d not in _PACKS:
        tmp = tempfile.mkdtemp(prefix="p4pack-")
        atexit.register(shutil.rmtree, tmp, True)
        out = os.path.join(tmp, "table.ddipack")
        subprocess.run([sys.executable, "-m", "ddipack.build", "--table", d, "--out", out], cwd=ROOT, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        sha = None
        for line in open(out + ".sha256"):
            parts = line.split()
            if len(parts) == 2 and parts[0] == "content_sha256":
                sha = parts[1].lower()
        assert sha, "no content_sha256 in the sidecar"
        _PACKS[d] = (out, sha)
    return _PACKS[d]


class Modules:
    """Engine-level + resolver-level access. kind says what served it."""

    def __init__(self, table_dir, use_fakes=False, mutation=None):
        av = real_available()
        self.kind = {}
        if av["resolver"] and not use_fakes:
            import resolver; self.resolver = resolver.load(table_dir); self.kind["resolver"] = "real"
        else:
            self.resolver = fakes.FakeResolver(table_dir); self.kind["resolver"] = "fake"
        if av["engine"] and not use_fakes:
            import engine; self.engine = engine.load(table_dir); self.kind["engine"] = "real"
        else:
            self.engine = fakes.FakeEngine(table_dir, mutation); self.kind["engine"] = "fake" + ("(mutation=%s)" % mutation if mutation else "")
        self.table_id = self.engine.table_id

    def resolve(self, text, code=None, form=None, route=None):
        return self.resolver.resolve(text, code=code, form=form, route=route)

    def check_lines(self, lines):
        return self.engine.check(lines)

    def check_items(self, items, options=None):
        return fakes.compose(self.resolver, self.engine, items, options)


class HttpWithEngine:
    """HTTP for item-level properties; engine-level properties go straight to the engine module."""

    def __init__(self, http, mods):
        self.http, self.mods = http, mods
        self.check_items, self.check_lines, self.resolve = http.check_items, mods.check_lines, mods.resolve


class Http:
    kind = "http"

    def __init__(self, url, key=None):
        self.url = url.rstrip("/")
        self.key = key

    def _hdr(self):
        h = {"Content-Type": "application/json"}
        if self.key:
            h["Authorization"] = "Bearer " + self.key
        return h

    def check_items(self, items, options=None, **extra):
        body = dict(items=items, **extra)
        if options:
            body["options"] = options
        req = urllib.request.Request(self.url + "/v1/check", json.dumps(body).encode(), self._hdr())
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())

    def resolve(self, text, **kw):
        q = urllib.parse.urlencode(dict(q=text, **{k: v for k, v in kw.items() if v}))
        req = urllib.request.Request(self.url + "/v1/resolve?" + q, headers=self._hdr())
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())["resolved"]

    def health(self):
        with urllib.request.urlopen(self.url + "/v1/health", timeout=10) as r:
            return json.loads(r.read())

    def version(self):
        with urllib.request.urlopen(self.url + "/v1/version", timeout=10) as r:
            return json.loads(r.read())


class ThrowawayKey:
    """A random key + keys file (mode 0600) in a temp dir; never printed, deleted at stop()."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.key = secrets.token_urlsafe(32)
        self.keys_path = os.path.join(self.tmp.name, "keys.json")
        self.log_path = os.path.join(self.tmp.name, "requests.log")
        with open(os.open(self.keys_path, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
            json.dump([{"key_id": "k-test", "sha256": hashlib.sha256(self.key.encode()).hexdigest(), "client": "p4-tests", "created": "2026-12-02"}], f)
        open(self.log_path, "w").close()
        os.chmod(self.log_path, 0o600)


def start_api(table_dir, use_fakes=False, mutation=None, mods=None, rate="100000:100000", kt=None):
    """Start an API on an ephemeral port. Returns (url, stop, kind, key). Real api.serve (subprocess, throwaway key) when present."""
    if real_available()["api"] and not use_fakes:
        kt = kt or ThrowawayKey()
        pack, pin = pinned_pack(table_dir)
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        p = subprocess.Popen([sys.executable, "-m", "api.serve", "--table", pack, "--host", "127.0.0.1", "--port", str(port),
                              "--keys", kt.keys_path, "--log", kt.log_path, "--rate", rate, "--expect-content-sha256", pin],
                             cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        url = "http://127.0.0.1:%d" % port
        for _ in range(1800):
            try:
                Http(url).health(); break
            except Exception:
                if p.poll() is not None:
                    raise RuntimeError("api.serve exited early")
                time.sleep(0.1)
        else:
            p.terminate(); raise RuntimeError("api.serve did not come up")

        def stop():
            p.terminate(); p.wait(10); kt.tmp.cleanup()
        return url, stop, "real api.serve /v1 (subprocess, throwaway key, .ddipack + --expect-content-sha256 pin)", kt.key
    m = mods or Modules(table_dir, use_fakes, mutation)
    url, stop = fakes.serve_fake(table_dir, mutation, m.resolver, m.engine)
    return url, stop, "FAKE api wrapper over resolver=%s engine=%s" % (m.kind["resolver"], m.kind["engine"]), None
